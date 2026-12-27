# SPDX-License-Identifier: CERN-OHL-S-2.0
"""Places and routes the board. Runs with the Python of KiCad 9, because it needs the pcbnew module.

    <KiCad>/bin/python layout.py FOOTPRINT_DIR   write hw/kicad/openring25.kicad_pcb

FOOTPRINT_DIR is KiCad's own footprint folder. The script replaces the board file, and the design rules
and net classes in the project file. So once somebody has changed the board or its rules by hand in
KiCad, do not run it any more.

Coordinates are in mm from the middle of the Pmod header J1, x towards the fibre plug, y down.
"""

from __future__ import annotations

import heapq
import math
import pathlib
import sys

import numpy as np
import pcbnew

import board as circuit
from sheet import parse, sub

ORIGIN = (100.0, 100.0)              # of the coordinates below on KiCad's page
X1, Y1, X2, Y2 = -4.3, -19.4, 55.9, 7.6   # board outline. PMOD3 is below, so nothing extends there.
CLEAR, EDGE_CLEAR, HOLE_CLEAR = 0.15, 0.35, 0.25
SCREW = 4.0                          # radius around the mounting hole for the screw head, washer and standoff
QUIET = 0.6                          # tracks prefer this distance from the data and clock lines
VIA, VIA_DRILL = 0.6, 0.3
GRID = 0.1

# ref: (x, y, rotation in degrees counter-clockwise)
PLACE = {
    "J1": (0, 0, 0), "U1": (40, -4.8, 180), "H1": (19.0, -10.8, 0),
    # Receiver: along the top, from U1 pin 8 to J1 pin 1
    "R1": (28.6, -14.35, 0), "U3": (24.6, -14.35, 180), "C6": (24.2, -11.6, 0), "R2": (20.6, -15.3, 0),
    "R3": (21.2, -17.3, 0), "R4": (28.6, -11.81, 0), "J2": (17.2, -17.3, 270),
    # Filtered supplies, in line with U1 pins 5 and 3
    "L2": (23.4, -6.73, 0), "C4": (27.2, -7.68, 90), "C5": (29.2, -7.505, 90),
    "L1": (25.0, 0.73, 90), "C2": (27.2, 0.62, 270), "C3": (29.2, 0.445, 270), "R8": (29.2, -2.9, 90),
    # Transmitter: along the bottom, from J1 pin 4 to U1 pin 1
    "R5": (19.25, 2.975, 90), "U4": (22.05, 3.8, 0), "C7": (21.9, 1.3, 180), "R6": (25.9, 4.75, 0),
    "TP1": (28.8, 4.75, 0), "U5": (14.9, 5.0, 0), "C8": (17.7, 5.2, 270), "R7": (25.9, 6.35, 0),
    # Clock, next to J1 and away from the receiver
    "U2": (9.5, -4.2, 180), "Y1": (16.0, -3.9, 0), "C11": (15.7, -1.2, 0), "C12": (18.0, -6.4, 0),
    "R9": (3.6, -3.2, 180), "R10": (3.6, -5.2, 180), "C13": (9.7, -7.3, 0), "C10": (12.2, -1.0, 0),
    "C9": (8.0, -1.0, 180), "FB1": (9.0, 1.5, 0), "R13": (5.0, 1.5, 0), "R11": (13.6, -7.3, 0),
    "R12": (13.6, -8.9, 0), "TP2": (6.0, -11.0, 0), "TP3": (9.6, -11.0, 0), "TP4": (2.5, -11.0, 0),
    # Supply input
    "C14": (6.2, 5.6, 0), "C1": (11.1, 5.6, 90),
}

DATA, SIGNAL, THIN = 0.33, 0.2, 0.2   # 0.33 mm is about 50 ohm over 0.2 mm of FR4
# Routed one after the other, the most sensitive first: (net, track width, bottom layer allowed)
ROUTES = [
    ("RXD", DATA, False), ("RX_IN", DATA, False), ("TXD", DATA, False), ("TX_BUF", DATA, False),
    ("RX_BUF", DATA, False), ("XA", THIN, False), ("XB", THIN, False), ("CLK0", DATA, False),
    ("TX_GAIN", SIGNAL, False), ("STATUS_RAW", SIGNAL, False),
    ("+3V3_CLK", 0.3, False), ("CLK_FEED", 0.4, False), ("CLK_REF", DATA, True), ("CLK1", SIGNAL, True),
    ("FOT_TX", DATA, True), ("FOT_RX", DATA, True), ("CAP_RX", SIGNAL, True), ("CLK2", SIGNAL, True),
    ("I2C_SDA", SIGNAL, True), ("I2C_SCL", SIGNAL, True), ("SPARE", SIGNAL, True), ("RX_TEST", SIGNAL, True),
    ("FOT_STATUS", SIGNAL, True), ("CLK_RETIME", SIGNAL, True), ("TX_FF", SIGNAL, True),
]
FAST = {net for net, width, _ in ROUTES if width == DATA}
CRYSTAL = {"XA", "XB"}                # other tracks keep well away from these
# Supply pin of a buffer and its capacitor: joined directly on the top layer, not only through the plane
BYPASS = [(("C7", "1"), ("U4", "5")), (("C6", "1"), ("U3", "5")), (("C8", "1"), ("U5", "5"))]
# Copper areas on the top layer for the filtered supplies: net -> (x1, y1, x2, y2)
AREAS = {"+3V3_RX": [(23.95, -7.35, 34.8, -6.1)], "+3V3_TX": [(24.4, -0.95, 34.8, 0.3), (28.8, -2.6, 29.6, 0.0)]}
PLANE_33V_X2 = 28.0   # the 3.3 V plane ends before the transceiver; under it, that layer is ground


def mm(v):
    return pcbnew.FromMM(float(v))


def at(x, y):
    return pcbnew.VECTOR2I(mm(ORIGIN[0] + x), mm(ORIGIN[1] + y))


def rel(p):
    return pcbnew.ToMM(p.x) - ORIGIN[0], pcbnew.ToMM(p.y) - ORIGIN[1]


class Router:
    """Finds tracks on a grid with A*. Every item is known by its shape, net and layers."""

    F, B = 0, 1

    def __init__(self, b, nets):
        self.b, self.nets = b, nets
        self.nx, self.ny = round((X2 - X1) / GRID) + 1, round((Y2 - Y1) / GRID) + 1
        self.gx = X1 + GRID * np.arange(self.nx)[None, :]
        self.gy = Y1 + GRID * np.arange(self.ny)[:, None]
        self.items = []    # (net, layers, distance from every grid point to the edge of the item, is_hole)
        self.tracks = []   # (net, layer, distance) of the tracks alone

    def cell(self, x, y):
        return round((y - Y1) / GRID), round((x - X1) / GRID)

    def pos(self, r, c):
        return round(X1 + c * GRID, 4), round(Y1 + r * GRID, 4)

    def add_box(self, net, layers, x, y, w, h, angle=0.0):
        a = math.radians(angle)
        dx, dy = self.gx - x, self.gy - y
        u, v = dx * math.cos(a) - dy * math.sin(a), dx * math.sin(a) + dy * math.cos(a)
        ex, ey = np.abs(u) - w / 2, np.abs(v) - h / 2
        d = np.hypot(np.maximum(ex, 0), np.maximum(ey, 0)) + np.minimum(np.maximum(ex, ey), 0)
        self.items.append((net, layers, d, False))
        return d

    def add_line(self, net, layers, a, b, width, hole=False):
        ax, ay, bx, by = *a, *b
        n = (bx - ax) ** 2 + (by - ay) ** 2
        t = np.clip(((self.gx - ax) * (bx - ax) + (self.gy - ay) * (by - ay)) / n, 0, 1) if n else 0
        d = np.hypot(self.gx - ax - t * (bx - ax), self.gy - ay - t * (by - ay)) - width / 2
        self.items.append((net, layers, d, hole))
        return d

    def free(self, net, layer, half):
        """Grid points where copper of this net with this half width keeps every clearance."""
        ok = ((self.gx - X1 >= EDGE_CLEAR + half) & (X2 - self.gx >= EDGE_CLEAR + half)
              & (self.gy - Y1 >= EDGE_CLEAR + half) & (Y2 - self.gy >= EDGE_CLEAR + half))
        for other, layers, d, hole in self.items:
            if hole:
                ok = ok & (d >= HOLE_CLEAR + half)
            elif other != net and layer in layers:
                ok = ok & (d >= CLEAR + half + 0.008)   # a slanted track may come closer between two points
        return ok

    def near_tracks(self, net, layer, half):
        """How bad each grid point is: 1 close to a data or clock line, or to any track if this net is one
        itself, and 6 close to the crystal."""
        near = np.zeros((self.ny, self.nx), np.uint8)
        for other, on, d in self.tracks:
            if other != net and on == layer and (net in FAST or other in FAST):
                near = np.maximum(near, d < QUIET + half)
            if other in CRYSTAL and net not in CRYSTAL and on == layer:
                near = np.maximum(near, 6 * (d < QUIET + half).astype(np.uint8))
        return near

    def free_via(self, net):
        ok = self.free(net, self.F, VIA / 2) & self.free(net, self.B, VIA / 2)
        for other, layers, d, hole in self.items:
            if not hole:   # no via in or next to any pad, also of the same net, so that solder stays put
                ok = ok & (d >= (0.1 if other == net else CLEAR) + VIA / 2 - 1e-6)
        return ok

    def search(self, net, width, starts, goal, bottom):
        """Cheap path from the start cells to a cell where goal is true. Cells are (layer, row, column).

        The remaining distance counts 1.3 times, which is much faster and hardly makes a path longer.
        """
        size, nx, ny = self.nx * self.ny, self.nx, self.ny
        ok = b"".join((self.free(net, layer, width / 2) | goal[layer]).tobytes() for layer in (self.F, self.B))
        near = b"".join(self.near_tracks(net, layer, width / 2).tobytes() for layer in (self.F, self.B))
        via_ok = self.free_via(net).tobytes() if bottom else bytes(size)
        rows, cols = np.nonzero(goal[0] | goal[1])
        r1, r2, c1, c2 = rows.min(), rows.max(), cols.min(), cols.max()
        dr = np.maximum(np.maximum(r1 - np.arange(ny), np.arange(ny) - r2), 0)[:, None]
        dc = np.maximum(np.maximum(c1 - np.arange(nx), np.arange(nx) - c2), 0)[None, :]
        guess = (1.3 * (np.maximum(dr, dc) + 0.414 * np.minimum(dr, dc))).ravel().tolist()
        goal = goal.tobytes()
        steps = [(1, 1.0), (nx + 1, 1.414), (nx, 1.0), (nx - 1, 1.414),
                 (-1, 1.0), (-nx - 1, 1.414), (-nx, 1.0), (1 - nx, 1.414)]
        turns = [[(way, *steps[way], extra) for way, extra in
                  (((old + k) % 8, e) for k, e in ((0, 0.0), (1, 0.6), (7, 0.6), (2, 3.0), (6, 3.0)))] for old in range(8)]
        turns.append([(way, *steps[way], 0.0) for way in range(8)])   # 8: no direction yet
        best, came, heap = {}, {}, []
        for layer, r, c in sorted(starts):
            cell = layer * size + r * nx + c
            best[cell * 9 + 8] = 0.0
            heap.append((guess[cell % size], 0.0, cell * 9 + 8))
        heapq.heapify(heap)
        while heap:
            _, cost, state = heapq.heappop(heap)
            if cost > best[state]:
                continue
            cell, way = divmod(state, 9)
            if goal[cell]:
                path = [cell]
                while state in came:
                    state = came[state]
                    path.append(state // 9)
                return [(p // size, p % size // nx, p % size % nx) for p in reversed(path)]
            moves = [(cell + step, new, cost + length + extra + 4.0 * near[cell + step]) for new, step, length, extra in turns[way]
                     if 0 <= cell + step < 2 * size and ok[cell + step]]
            if via_ok[cell % size]:
                moves.append(((cell + size) % (2 * size), 8, cost + 25.0))
            for cell2, new, cost2 in moves:
                state2 = cell2 * 9 + new
                if cost2 < best.get(state2, 1e9):
                    best[state2], came[state2] = cost2, state
                    heapq.heappush(heap, (cost2 + guess[cell2 % size], cost2, state2))
        return None

    def draw(self, net, width, path):
        """Turn a path into tracks and vias, and remember them."""
        corners = [path[0]]
        for p, q, s in zip(path, path[1:], path[2:]):
            if (q[0] - p[0], q[1] - p[1], q[2] - p[2]) != (s[0] - q[0], s[1] - q[1], s[2] - q[2]):
                corners.append(q)
        corners.append(path[-1])
        for p, q in zip(corners, corners[1:]):
            if p[0] != q[0]:
                self.via(net, *self.pos(p[1], p[2]))
            else:
                self.track(net, p[0], self.pos(p[1], p[2]), self.pos(q[1], q[2]), width)

    def track(self, net, layer, a, b, width):
        t = pcbnew.PCB_TRACK(self.b)
        t.SetStart(at(*a))
        t.SetEnd(at(*b))
        t.SetWidth(mm(width))
        t.SetLayer(pcbnew.F_Cu if layer == self.F else pcbnew.B_Cu)
        t.SetNet(self.nets[net])
        self.b.Add(t)
        self.tracks.append((net, layer, self.add_line(net, {layer}, a, b, width)))

    def via(self, net, x, y):
        v = pcbnew.PCB_VIA(self.b)
        v.SetPosition(at(x, y))
        v.SetFrontWidth(mm(VIA))
        v.SetDrill(mm(VIA_DRILL))
        v.SetNet(self.nets[net])
        self.b.Add(v)
        self.add_line(net, {self.F, self.B}, (x, y), (x, y), VIA)

    def pad_goal(self, pads):
        """Cells at the middle of the given pads, per layer."""
        goal = np.zeros((2, self.ny, self.nx), bool)
        for x, y, layers, *_ in pads:
            for layer in layers:
                goal[layer][self.cell(x, y)] = True
        return goal

    def connect(self, net, width, pads, bottom):
        """Join all pads of a net, always the closest one next."""
        print("route", net, flush=True)
        done, rest = [pads[0]], list(pads[1:])
        cells = {(layer, *self.cell(x, y)) for x, y, layers, *_ in done for layer in layers}
        while rest:
            path = self.search(net, width, cells, self.pad_goal(rest), bottom)
            if path is None:
                raise SystemExit(f"no way found for {net} to {[p[3:] for p in rest]}")
            self.draw(net, width, path)
            end = path[-1]
            hit = next(p for p in rest if end[0] in p[2] and self.cell(p[0], p[1]) == end[1:])
            rest.remove(hit)
            cells |= set(path) | {(layer, *self.cell(hit[0], hit[1])) for layer in hit[2]}

    def to_plane(self, net, pad, width):
        """Give a pad its own via next to it, down to the plane."""
        x, y, layers, *name = pad
        goal = np.stack([self.free_via(net), np.zeros((self.ny, self.nx), bool)])
        path = self.search(net, width, {(self.F, *self.cell(x, y))}, goal, False)
        if path is None:
            raise SystemExit(f"no place for a via at {name}")
        self.draw(net, width, path)
        self.via(net, *self.pos(*path[-1][1:]))


def symbol_ids():
    """Reference -> identifier of the symbol in the schematic, so that KiCad can match both files."""
    sch = parse((circuit.OUT / f"{circuit.PROJECT}.kicad_sch").read_text(encoding="utf-8"))
    return {next(str(p[2]) for p in sub(s, "property") if p[1] == "Reference"): str(sub(s, "uuid")[0][1])
            for s in sub(sch, "symbol")}


def place_parts(b, s, library):
    net_of = {pin: net for net, members in s.nets.items() for pin in members}
    nets = {}
    for net in s.nets:
        nets[net] = pcbnew.NETINFO_ITEM(b, net if net in circuit.RAILS else "/" + net)
        b.Add(nets[net])
    ids, parts = symbol_ids(), {}
    for part in s.bom:
        ref = part["ref"]
        lib, name = part["footprint"].split(":")
        folder = (circuit.OUT if lib == circuit.LIB else library) / f"{lib}.pretty"
        f = pcbnew.FootprintLoad(str(folder), name)
        f.SetFPID(pcbnew.LIB_ID(lib, name))
        f.SetReference(ref)
        f.SetValue(part["value"])
        for key in ("MPN", "Note"):
            if key in part:
                f.SetField(key, part[key])
                f.GetFieldByName(key).SetVisible(False)
        f.SetPath(pcbnew.KIID_PATH("/" + ids[ref]))
        f.SetDNP(part["dnp"])
        b.Add(f)
        x, y, rot = PLACE[ref]
        f.SetPosition(at(x, y))
        f.SetOrientationDegrees(rot)
        for pad in f.Pads():
            if (ref, pad.GetNumber()) in net_of:
                pad.SetNet(nets[net_of[ref, pad.GetNumber()]])
        parts[ref] = f
    hole = pcbnew.FootprintLoad(str(library / "MountingHole.pretty"), "MountingHole_3.2mm_M3")
    hole.SetFPID(pcbnew.LIB_ID("MountingHole", "MountingHole_3.2mm_M3"))
    hole.SetReference("H1")
    hole.SetAttributes(pcbnew.FP_BOARD_ONLY | pcbnew.FP_EXCLUDE_FROM_BOM | pcbnew.FP_EXCLUDE_FROM_POS_FILES)
    b.Add(hole)
    hole.SetPosition(at(*PLACE["H1"][:2]))
    parts["H1"] = hole
    return nets, parts


def check_overlaps(parts):
    """Parts must not share space. KiCad's DRC tests this too, but only after everything is routed."""
    refs, bad = sorted(parts), []
    for i, ref in enumerate(refs):
        for other in refs[i + 1:]:
            common = pcbnew.SHAPE_POLY_SET(parts[ref].GetCourtyard(pcbnew.F_CrtYd))
            common.BooleanIntersection(parts[other].GetCourtyard(pcbnew.F_CrtYd))
            size = common.BBox()
            if common.OutlineCount() and min(size.GetWidth(), size.GetHeight()) > mm(0.01):
                bad.append(f"{ref} and {other} ({pcbnew.ToMM(size.GetWidth()):.2f} x {pcbnew.ToMM(size.GetHeight()):.2f})")
    if bad:
        raise SystemExit("parts overlap: " + ", ".join(bad))


def outline(b):
    points = [(X1, Y1), (X2, Y1), (X2, Y2), (X1, Y2), (X1, Y1)]
    for p, q in zip(points, points[1:]):
        s = pcbnew.PCB_SHAPE(b, pcbnew.SHAPE_T_SEGMENT)
        s.SetStart(at(*p))
        s.SetEnd(at(*q))
        s.SetLayer(pcbnew.Edge_Cuts)
        s.SetWidth(mm(0.1))
        b.Add(s)


def zone(b, net, layer, boxes, priority=0, solid=False, name=""):
    """Fill the area that the boxes cover together. DRC does not allow two zones that overlap."""
    z = pcbnew.ZONE(b)
    z.SetLayer(layer)
    z.SetNet(net)
    area = pcbnew.SHAPE_POLY_SET()
    for x1, y1, x2, y2 in boxes:
        area.NewOutline()
        for corner in (at(x1, y1), at(x2, y1), at(x2, y2), at(x1, y2)):
            area.Append(corner)
    area.Simplify()
    assert area.OutlineCount() == 1, f"the boxes of {name} do not form one area"
    z.AddPolygon(area.Outline(0))
    z.SetAssignedPriority(priority)
    z.SetLocalClearance(mm(0.2))
    z.SetMinThickness(mm(0.2))
    z.SetThermalReliefGap(mm(0.25))
    z.SetThermalReliefSpokeWidth(mm(0.4))
    z.SetPadConnection(pcbnew.ZONE_CONNECTION_FULL if solid else pcbnew.ZONE_CONNECTION_THERMAL)
    z.SetIslandRemovalMode(pcbnew.ISLAND_REMOVAL_MODE_ALWAYS)
    z.SetZoneName(name)
    b.Add(z)


def route(b, s, nets, parts):
    r = Router(b, nets)
    pads = {}
    for ref, f in parts.items():
        for pad in f.Pads():
            x, y = rel(pad.GetPosition())
            w, h = pcbnew.ToMM(pad.GetSize().x), pcbnew.ToMM(pad.GetSize().y)
            through = pad.GetAttribute() != pcbnew.PAD_ATTRIB_SMD
            net = pad.GetNetname().lstrip("/")
            if pad.GetAttribute() == pcbnew.PAD_ATTRIB_NPTH:
                size = 2 * (SCREW - HOLE_CLEAR) if ref == "H1" else pcbnew.ToMM(pad.GetDrillSize().x)
                r.add_line(None, {0, 1}, (x, y), (x, y), size, hole=True)
                continue
            layers = {0, 1} if through else {0}
            if pad.GetShape() == pcbnew.PAD_SHAPE_CIRCLE:
                r.add_line(net, layers, (x, y), (x, y), w)
            else:
                r.add_box(net, layers, x, y, w, h, pad.GetOrientationDegrees())
            pads.setdefault(net, []).append((x, y, layers, ref, pad.GetNumber()))
    for net, boxes in AREAS.items():
        for x1, y1, x2, y2 in boxes:
            r.add_box(net, {0}, (x1 + x2) / 2, (y1 + y2) / 2, x2 - x1, y2 - y1)
        zone(b, nets[net], pcbnew.F_Cu, boxes, 5, True, net)
    planes = [n for n, _, _ in ROUTES].index("CLK_REF")
    for net, width, bottom in ROUTES[:planes]:
        r.connect(net, width, pads[net], bottom)
    for pair in BYPASS:
        r.connect("+3V3", 0.4, [p for p in pads["+3V3"] if p[3:] in pair], False)
    for net in ("GND", "+3V3"):
        for pad in pads[net]:
            if pad[2] == {0}:
                narrow = pad[3] in ("U2",)
                r.to_plane(net, pad, 0.3 if narrow else 0.4)
    for net, width, bottom in ROUTES[planes:]:
        r.connect(net, width, pads[net], bottom)
    left = set(s.nets) - {n for n, _, _ in ROUTES} - set(AREAS) - {"GND", "+3V3"}
    if left:
        raise SystemExit(f"nets without a route: {sorted(left)}")
    return r


def ground_vias(r, texts):
    """Ground vias over the free area join the ground areas of all layers. They leave out the printed text."""
    step = 2.5
    for i in range(int((X2 - X1) / step)):
        for j in range(int((Y2 - Y1) / step) + 1):
            x, y = round(X1 + 0.8 + i * step, 1), round(Y1 + 0.8 + j * step, 1)
            p, hole = at(x, y), mm(VIA_DRILL / 2)
            if any(v[0] - hole < p.x < v[2] + hole and v[1] - hole < p.y < v[3] + hole for v in texts):
                continue
            if x < X2 and y < Y2 and r.free_via("GND")[r.cell(x, y)]:
                r.via("GND", x, y)


def silkscreen(b, parts):
    """Put every reference next to its part, where it covers nothing and cannot be taken for another part.

    Returns the areas of all texts on both sides.
    """
    def box(item, grow=0.0):
        v = item.GetEffectiveTextShape().BBox()   # the ink only
        g = mm(grow)
        return v.GetLeft() - g, v.GetTop() - g, v.GetRight() + g, v.GetBottom() + g

    def gap(v, w):
        return math.hypot(max(v[0] - w[2], w[0] - v[2], 0), max(v[1] - w[3], w[1] - v[3], 0))

    areas = {}
    for ref, f in parts.items():
        c = f.GetCourtyard(pcbnew.F_CrtYd).BBox()
        areas[ref] = (c.GetLeft(), c.GetTop(), c.GetRight(), c.GetBottom())
    texts, back = [], []
    holes = [t.GetPosition() for t in b.GetTracks() if t.Type() == pcbnew.PCB_VIA_T]
    low, high = at(X1 + 0.3, Y1 + 0.3), at(X2 - 0.3, Y2 - 0.3)

    def make(value, x, y, size, layer):
        t = pcbnew.PCB_TEXT(b)
        t.SetText(value)
        t.SetLayer(layer)
        t.SetTextSize(pcbnew.VECTOR2I(mm(size), mm(size)))
        t.SetTextThickness(mm(0.15))
        t.SetMirrored(layer == pcbnew.B_SilkS)
        t.SetPosition(at(x, y))
        b.Add(t)
        (texts if layer == pcbnew.F_SilkS else back).append(box(t, 0.1))

    # At most three letters, so that neighbouring names stay apart: received data, status, rx_test
    names = {"1": "RX", "2": "GND", "3": "STA", "4": "GND", "5": "TST", "6": "3V3"}
    for pad in parts["J2"].Pads():
        make(names[pad.GetNumber()], rel(pad.GetPosition())[0], -14.9, 0.8, pcbnew.F_SilkS)
    for name, x, y in (("TXD", 28.8, 6.2), ("CLK1", 6.0, -12.6), ("CLK2", 9.6, -12.6), ("P38", 2.5, -12.6)):
        make(name, x, y, 0.8, pcbnew.F_SilkS)
    make("+", 3.7, 3.3, 1.0, pcbnew.F_SilkS)   # C14 is polarised
    for y, value in ((-14.6, "OpenRing25 PHY A"), (-13.0, "For iCESugar PMOD2"), (-11.4, "Unplug USB before"),
                     (-9.8, "fitting or removing"), (-8.2, "CERN-OHL-S-2.0")):
        make(value, 5.5, y, 1.0, pcbnew.B_SilkS)

    def spots(ref):
        """Possible places for the label of a part, as (score, x, y, angle). Low scores are good."""
        text, own = parts[ref].Reference(), areas[ref]
        others = [v for other, v in areas.items() if other != ref]
        cx, cy = (own[0] + own[2]) // 2, (own[1] + own[3]) // 2
        small = [((v[0] + v[2]) / 2, (v[1] + v[3]) / 2) for v in others if max(v[2] - v[0], v[3] - v[1]) < mm(4.5)]
        found = []
        for far in range(4, 16):
            for shift in range(-24, 25, 2):
                d, e = mm(far * 0.1), mm(shift * 0.1)
                for x, y, angle in ((cx + e, own[1] - d, 0), (cx + e, own[3] + d, 0), (own[0] - d, cy + e, 90),
                                    (own[2] + d, cy + e, 90), (own[0] - d - mm(0.6), cy + e, 0),
                                    (own[2] + d + mm(0.6), cy + e, 0)):
                    text.SetPosition(pcbnew.VECTOR2I(int(x), int(y)))
                    text.SetTextAngleDegrees(angle)
                    v = box(text, 0.1)
                    if v[0] < low.x or v[1] < low.y or v[2] > high.x or v[3] > high.y:
                        continue
                    if any(gap(v, w) == 0 for w in others + [own]):
                        continue
                    mine, rival = gap(v, own), min(gap(v, w) for w in others)
                    # Wrong part closer, by the edges or by the middle, or label beyond the end of its own part
                    tx, ty = (v[0] + v[2]) / 2, (v[1] + v[3]) / 2
                    doubt = (rival < mine) + (min(math.hypot(tx - p, ty - q) for p, q in small) < math.hypot(tx - cx, ty - cy))
                    doubt += not (own[0] <= tx <= own[2] or own[1] <= ty <= own[3])
                    pierced = sum(v[0] < h.x < v[2] and v[1] < h.y < v[3] for h in holes)
                    found.append((mine + abs(e) * 0.3 + mm(5) * doubt + mm(0.5) * pierced + (mm(0.3) if angle else 0),
                                  x, y, angle, v))
        return sorted(found)

    waiting = []
    for ref, f in sorted(parts.items()):
        text = f.Reference()
        if ref in ("H1", "TP1", "TP2", "TP3", "TP4"):   # test points carry the name of their signal instead
            text.SetVisible(False)
            continue
        text.SetLayer(pcbnew.F_SilkS)
        text.SetTextSize(pcbnew.VECTOR2I(mm(0.8), mm(0.8)))
        text.SetTextThickness(mm(0.15))
        text.SetKeepUpright(True)
        if ref in ("U1", "J1"):
            text.SetPosition(at(45, -4.8) if ref == "U1" else at(-1.3, -9.0))
            text.SetTextAngleDegrees(0)
            texts.append(box(text, 0.1))
        else:
            waiting.append(ref)
    spot = {ref: spots(ref) for ref in waiting}
    first: list[str] = []
    for _ in range(50):   # the part with the fewest good places goes first; if one ends up without any, start again with it
        taken, chosen, stuck = list(texts), {}, None
        while len(chosen) < len(waiting) and not stuck:
            choice = {ref: [c for c in spot[ref] if all(gap(c[4], w) > 0 for w in taken)] for ref in waiting if ref not in chosen}
            ref = min(choice, key=lambda w: (first.index(w) if w in first else len(first), sum(c[0] < mm(5) for c in choice[w]), w))
            if choice[ref] and (choice[ref][0][0] < mm(5) or ref in first):
                chosen[ref] = choice[ref][0]
                taken.append(choice[ref][0][4])
            else:
                stuck = ref
        if not stuck:
            break
        first.append(stuck) if stuck not in first else first.insert(0, first.pop(first.index(stuck)))
    else:
        raise SystemExit(f"no place on the silkscreen for {stuck}")
    for ref, (score, x, y, angle, _) in chosen.items():
        if score > mm(5):
            print(f"the label of {ref} could be taken for another part's")
        text = parts[ref].Reference()
        text.SetPosition(pcbnew.VECTOR2I(int(x), int(y)))
        text.SetTextAngleDegrees(angle)
    texts = taken
    return texts + back


def rules(b):
    d = b.GetDesignSettings()
    d.SetCopperLayerCount(4)
    d.m_TrackMinWidth, d.m_MinClearance = mm(0.15), mm(0.15)
    d.m_ViasMinSize, d.m_MinThroughDrill = mm(0.5), mm(0.3)
    d.m_ViasMinAnnularWidth, d.m_CopperEdgeClearance = mm(0.13), mm(0.3)
    d.m_HoleClearance, d.m_HoleToHoleMin = mm(0.25), mm(0.25)
    netclass = d.m_NetSettings.GetDefaultNetclass()
    netclass.SetClearance(mm(CLEAR))
    netclass.SetTrackWidth(mm(SIGNAL))
    netclass.SetViaDiameter(mm(VIA))
    netclass.SetViaDrill(mm(VIA_DRILL))


def main():
    library = pathlib.Path(sys.argv[1])
    out = str(circuit.OUT / f"{circuit.PROJECT}.kicad_pcb")
    s = circuit.build()
    b = pcbnew.CreateEmptyBoard()
    rules(b)
    nets, parts = place_parts(b, s, library)
    check_overlaps(parts)
    outline(b)
    r = route(b, s, nets, parts)
    ground_vias(r, silkscreen(b, parts))
    inner = (X1 + 0.3, Y1 + 0.3, X2 - 0.3, Y2 - 0.3)
    for layer, name in ((pcbnew.F_Cu, "GND top"), (pcbnew.In1_Cu, "GND plane"), (pcbnew.In2_Cu, "GND inner"),
                        (pcbnew.B_Cu, "GND bottom")):
        zone(b, nets["GND"], layer, [inner], 0, name=name)
    zone(b, nets["+3V3"], pcbnew.In2_Cu, [(inner[0], inner[1], PLANE_33V_X2, inner[3])], 1, name="3V3 plane")
    title = b.GetTitleBlock()
    title.SetTitle(s.title)
    title.SetRevision("A")
    title.SetComment(0, "SPDX-License-Identifier: CERN-OHL-S-2.0")
    pcbnew.SaveBoard(out, b)
    b = pcbnew.LoadBoard(out)   # filling copper areas crashes on a board that was never loaded from a file
    pcbnew.ZONE_FILLER(b).Fill(b.Zones())
    pcbnew.SaveBoard(out, b)
    print(f"{len(b.GetTracks())} tracks and vias, {len(r.items)} items")


if __name__ == "__main__":
    main()

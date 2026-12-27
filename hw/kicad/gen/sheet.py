# SPDX-License-Identifier: CERN-OHL-S-2.0
"""Writes a KiCad 9 schematic and the matching symbol library. Standard library only.

Output depends only on the input, so CI can regenerate the files and compare them.
"""

from __future__ import annotations

import math
import re
import uuid

SCH_VERSION, LIB_VERSION, GENERATOR_VERSION = "20250114", "20241209", "9.0"
GENERATOR = "openring25_gen"
LIB = "or25"
NAMESPACE = uuid.UUID("6f70656e-7269-6e67-3235-000000000001")


class Q(str):
    """A quoted string in an S-expression."""


_TOKEN = re.compile(r'"((?:[^"\\]|\\.)*)"|([()])|([^\s()"]+)')


def parse(text: str) -> list:
    stack: list[list] = [[]]
    for m in _TOKEN.finditer(text):
        if m.group(2) == "(":
            stack.append([])
        elif m.group(2) == ")":
            done = stack.pop()
            stack[-1].append(done)
        elif m.group(3) is not None:
            stack[-1].append(m.group(3))
        else:
            stack[-1].append(Q(re.sub(r"\\(.)", lambda k: "\n" if k[1] == "n" else k[1], m.group(1))))
    return stack[0][0]


def _atom(a) -> str:
    if isinstance(a, Q):
        return '"' + a.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'
    return f"{round(a, 4):g}" if isinstance(a, float) else str(a)


def dump(x: list, indent: int = 0) -> str:
    tab = "\t" * indent
    if not any(isinstance(i, list) for i in x):
        return tab + "(" + " ".join(_atom(i) for i in x) + ")"
    first = next(i for i, v in enumerate(x) if isinstance(v, list))
    out = tab + "(" + " ".join(_atom(i) for i in x[:first])
    for v in x[first:]:
        out += "\n" + (dump(v, indent + 1) if isinstance(v, list) else "\t" * (indent + 1) + _atom(v))
    return out + "\n" + tab + ")"


def sub(x: list, name: str) -> list:
    return [i for i in x if isinstance(i, list) and i and i[0] == name]


FONT = ["font", ["size", 1.27, 1.27]]
STROKE = ["stroke", ["width", 0.254], ["type", "default"]]
NOFILL = ["fill", ["type", "none"]]


def rect(x1, y1, x2, y2, fill="none"):
    return ["rectangle", ["start", float(x1), float(y1)], ["end", float(x2), float(y2)], STROKE, ["fill", ["type", fill]]]


def line(*pts, fill="none"):
    return ["polyline", ["pts"] + [["xy", float(a), float(b)] for a, b in pts], STROKE, ["fill", ["type", fill]]]


class Symbol:
    """A symbol of the project library: graphics plus pins (number, name, type, x, y, angle, length)."""

    def __init__(self, name, ref, pins, graphics, ref_at, value_at, *, power=False, show_names=True,
                 show_numbers=True, left=False, in_bom=True, description="", footprint=""):
        self.name, self.ref, self.pins, self.graphics = name, ref, pins, graphics
        self.ref_at, self.value_at, self.power = ref_at, value_at, power
        self.show_names, self.show_numbers = show_names, show_numbers
        self.left = left   # texts start at their position instead of being centred on it
        self.in_bom = in_bom and not power
        self.description, self.footprint = description, footprint

    def outline(self) -> list:
        """Points that span the symbol: the outer ends of its pins and the corners of its drawing."""
        pts = [(p[3], p[4]) for p in self.pins]
        for g in self.graphics:
            if g[0] == "circle":
                (x, y), r = sub(g, "center")[0][1:], sub(g, "radius")[0][1]
                pts += [(x - r, y - r), (x + r, y + r)]
            elif g[0] == "polyline":
                pts += [tuple(p[1:]) for p in sub(g, "pts")[0][1:]]
            else:
                pts += [tuple(p[1:3]) for p in g[1:] if p[0] in ("start", "mid", "end")]
        return pts

    def sexpr(self, qualified: bool) -> list:
        def prop(key, val, at, hide):
            return ["property", Q(key), Q(val), ["at", float(at[0]), float(at[1]), 0],
                    ["effects", FONT] + ([["justify", "left"]] if self.left and not hide else [])
                    + ([["hide", "yes"]] if hide else [])]
        out = ["symbol", Q(f"{LIB}:{self.name}" if qualified else self.name)]
        if self.power:
            out.append(["power"])
        if not self.show_numbers:
            out.append(["pin_numbers", ["hide", "yes"]])
        out.append(["pin_names", ["offset", 1.016]] + ([] if self.show_names else [["hide", "yes"]]))
        out += [["exclude_from_sim", "no"], ["in_bom", "yes" if self.in_bom else "no"], ["on_board", "yes"],
                prop("Reference", self.ref, self.ref_at, self.power),
                prop("Value", self.name, self.value_at, False),
                prop("Footprint", self.footprint, (0, 0), True), prop("Datasheet", "", (0, 0), True),
                prop("Description", self.description, (0, 0), True)]
        out.append(["symbol", Q(self.name + "_0_1")] + self.graphics)
        out.append(["symbol", Q(self.name + "_1_1")] + [
            ["pin", typ, "line", ["at", float(x), float(y), ang], ["length", length],
             ["name", Q(nam), ["effects", FONT]], ["number", Q(num), ["effects", FONT]]]
            for num, nam, typ, x, y, ang, length in self.pins])
        out.append(["embedded_fonts", "no"])
        return out


def box(name, ref, left=(), right=(), top=(), bottom=(), width=10.16, top_at=None, **kw) -> Symbol:
    """A rectangular symbol. Each side lists (number, name, type), or None for a gap.

    top_at is the x position of the first pin in the top and bottom rows (default: centred).
    """
    rows = max(len(left), len(right), 1)
    half_h = round((rows + 1) * 1.27 / 2.54 + 0.499) * 2.54
    pins = []
    for side, x, ang in ((left, -width - 2.54, 0), (right, width + 2.54, 180)):
        for i, p in enumerate(side):
            if p:
                pins.append((*p, x, half_h - 2.54 * (i + 1), ang, 2.54))
    for side, y, ang in ((top, half_h + 2.54, 270), (bottom, -half_h - 2.54, 90)):
        start = -2.54 * (len(side) // 2) if top_at is None else top_at
        for i, p in enumerate(side):
            if p:
                pins.append((*p, start + 2.54 * i, y, ang, 2.54))
    dy = half_h + 1.27
    return Symbol(name, ref, pins, [rect(-width, half_h, width, -half_h, "background")],
                  (-width + 2.54, dy + 2.54), (-width + 2.54, dy), **kw)


class Sheet:
    def __init__(self, project: str, title: str, symbols: list[Symbol], paper: str = "A3"):
        self.project, self.title, self.paper = project, title, paper
        self.symbols = {s.name: s for s in symbols}
        self.items: list = []
        self.pins: dict = {}   # ref -> number -> (x, y, outward angle)
        self.nets: dict = {}   # net -> [(ref, number)]
        self.unconnected: set = set()
        self.bom: list[dict] = []
        self.used: set = set()
        self.boxes: dict = {}   # ref -> (x1, y1, x2, y2) of the drawn part, without its texts
        self.wires: list = []   # (net, start, end)
        self._count = self._power = 0
        self.uuid = str(uuid.uuid5(NAMESPACE, project))

    def _uuid(self, key):
        self._count += 1
        return ["uuid", Q(uuid.uuid5(NAMESPACE, f"{self.project}/{key}/{self._count}"))]

    def place(self, name, ref, x, y, value=None, footprint="", rot=0, dnp=False, props=None,
              ref_at=None, value_at=None):
        """Put a symbol on the sheet. ref_at and value_at move its texts (offsets on the sheet)."""
        s = self.symbols[name]
        self.used.add(name)
        value = s.name if value is None else value
        c, n = round(math.cos(math.radians(rot))), round(math.sin(math.radians(rot)))

        def turn(px, py):
            return round(x + px * c - py * n, 4), round(y - (px * n + py * c), 4)

        if ref[0] != "#":
            pts = [turn(*p) for p in s.outline()]
            x1, x2 = min(p[0] for p in pts), max(p[0] for p in pts)
            y1, y2 = min(p[1] for p in pts), max(p[1] for p in pts)
            for other, (ox1, oy1, ox2, oy2) in self.boxes.items():
                if x1 < ox2 and ox1 < x2 and y1 < oy2 and oy1 < y2:
                    raise ValueError(f"{ref} is drawn on top of {other}")
            self.boxes[ref] = (x1, y1, x2, y2)

        e = ["symbol", ["lib_id", Q(f"{LIB}:{name}")], ["at", float(x), float(y), rot], ["unit", 1],
             ["exclude_from_sim", "no"], ["in_bom", "yes" if s.in_bom else "no"], ["on_board", "yes"],
             ["dnp", "yes" if dnp else "no"], self._uuid(ref)]
        texts = (("Reference", ref, ref_at, s.ref_at, s.power),
                 ("Value", value, value_at, s.value_at, ref.startswith("#FLG")))
        for key, val, sheet_at, sym_at, hide in texts:
            at = turn(*sym_at) if sheet_at is None else (x + sheet_at[0], y + sheet_at[1])
            e.append(["property", Q(key), Q(val), ["at", *map(float, at), 90 if rot in (90, 270) else 0],
                      ["effects", FONT] + ([["justify", "left"]] if s.left and rot == 0 and not hide else [])
                      + ([["hide", "yes"]] if hide else [])])
        hidden = {"Footprint": footprint, "Datasheet": "", "Description": s.description, **(props or {})}
        for key, val in hidden.items():
            e.append(["property", Q(key), Q(val), ["at", float(x), float(y), 0], ["effects", FONT, ["hide", "yes"]]])
        for num, _name, _typ, px, py, ang, _length in s.pins:
            e.append(["pin", Q(num), self._uuid(ref + num)])
            self.pins.setdefault(ref, {})[num] = (*turn(px, py), (ang + rot + 180) % 360)
        e.append(["instances", ["project", Q(self.project),
                                ["path", Q("/" + self.uuid), ["reference", Q(ref)], ["unit", 1]]]])
        self.items.append(e)
        if ref[0] != "#":
            self.bom.append({"ref": ref, "value": value, "footprint": footprint, "dnp": dnp, **(props or {})})

    def wire(self, a, b):
        self.items.append(["wire", ["pts", ["xy", *map(float, a)], ["xy", *map(float, b)]],
                           ["stroke", ["width", 0], ["type", "default"]], self._uuid("w")])

    def _stub(self, net, ref, num, length):
        x, y, out = self.pins[ref][num]
        if any((ref, num) in members for members in self.nets.values()):
            raise ValueError(f"{ref}.{num} is connected twice")
        self.nets.setdefault(net, []).append((ref, num))
        end = (round(x + length * round(math.cos(math.radians(out))), 4),
               round(y - length * round(math.sin(math.radians(out))), 4))
        if length:
            self.wire((x, y), end)
        self.wires.append((net, (x, y), end))
        return *end, out

    def label(self, net, ref, num, length=5.08):
        x, y, out = self._stub(net, ref, num, length)
        self.items.append(["label", Q(net), ["at", x, y, out],
                           ["effects", FONT, ["justify", "left" if out in (0, 90) else "right", "bottom"]],
                           self._uuid(net)])

    def power(self, net, ref, num, length=2.54, flag=False):
        x, y, out = self._stub(net, ref, num, length)
        up = 270 if net == "GND" else 90
        if out in (90, 270) and out != up:
            raise ValueError(f"{net} on {ref}.{num} would be drawn upside down")
        self._power += 1
        self.place(net, f"#PWR{self._power:03d}", x, y)
        if flag:
            self.place("PWR_FLAG", f"#FLG{self._power:03d}", x, y, rot=180 if up == 90 else 0)

    def nc(self, ref, num):
        x, y, _ = self.pins[ref][num]
        self.unconnected.add((ref, num))
        self.items.append(["no_connect", ["at", x, y], self._uuid("nc")])

    def text(self, s, x, y, size=1.27):
        self.items.append(["text", Q(s), ["exclude_from_sim", "no"], ["at", float(x), float(y), 0],
                           ["effects", ["font", ["size", size, size]], ["justify", "left", "top"]], self._uuid("t")])

    def check_complete(self):
        """Every pin must be on a net or marked as deliberately unconnected."""
        done = {p for members in self.nets.values() for p in members} | self.unconnected
        missing = [f"{r}.{n}" for r, d in self.pins.items() if r[0] != "#" for n in d if (r, n) not in done]
        if missing:
            raise ValueError("pins without a connection: " + ", ".join(missing))

    def check_wires(self):
        """No wire or pin of one net may end on a wire of another net."""
        for net, (ax, ay), (bx, by) in self.wires:
            for other, *ends in self.wires:
                for x, y in ends:
                    if other != net and min(ax, bx) <= x <= max(ax, bx) and min(ay, by) <= y <= max(ay, by):
                        raise ValueError(f"{other} ends on the wire of {net} at ({x}, {y})")

    def schematic(self) -> str:
        self.check_complete()
        self.check_wires()
        symbols = [self.symbols[n].sexpr(True) for n in sorted(self.used)]
        return dump(["kicad_sch", ["version", SCH_VERSION], ["generator", Q(GENERATOR)],
                     ["generator_version", Q(GENERATOR_VERSION)], ["uuid", Q(self.uuid)], ["paper", Q(self.paper)],
                     ["title_block", ["title", Q(self.title)], ["rev", Q("A")], ["company", Q("OpenRing25")],
                      ["comment", 1, Q("SPDX-License-Identifier: CERN-OHL-S-2.0")],
                      ["comment", 2, Q("Generated by hw/kicad/gen/board.py. Do not edit by hand.")]],
                     ["lib_symbols"] + symbols] + self.items + [
                     ["sheet_instances", ["path", Q("/"), ["page", Q("1")]]], ["embedded_fonts", "no"]]) + "\n"

    def library(self) -> str:
        return dump(["kicad_symbol_lib", ["version", LIB_VERSION], ["generator", Q(GENERATOR)],
                     ["generator_version", Q(GENERATOR_VERSION)]]
                    + [self.symbols[n].sexpr(False) for n in sorted(self.used)]) + "\n"


def read_netlist(text: str) -> dict:
    """net name -> {(ref, pin)} from `kicad-cli sch export netlist`. Unconnected pins are left out."""
    nets = {}
    for net in sub(sub(parse(text), "nets")[0], "net"):
        name = sub(net, "name")[0][1].lstrip("/")
        if not name.startswith("unconnected-"):
            nets[name] = {(sub(k, "ref")[0][1], sub(k, "pin")[0][1]) for k in sub(net, "node")}
    return nets

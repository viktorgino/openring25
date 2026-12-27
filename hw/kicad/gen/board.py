# SPDX-License-Identifier: CERN-OHL-S-2.0
"""The OpenRing25 PHY add-on: optical transceiver and Si5351A clock on PMOD2 of an iCESugar.

    python3 hw/kicad/gen/board.py                 write the files in hw/kicad
    python3 hw/kicad/gen/board.py --check         fail if a committed file differs
    python3 hw/kicad/gen/board.py --netlist FILE  compare a netlist exported by kicad-cli
    python3 hw/kicad/gen/board.py --footprints DIR
                                                  compare the pins with KiCad's footprints in DIR

The project file (.kicad_pro) also holds the design rules of the board, which KiCad edits. It is
written only when it is missing, and --check only looks for switched-off or weakened rules in it.
The board itself (.kicad_pcb) comes from layout.py. --check makes sure that its ground plane is whole.

Every run also checks the schematic against hw/pins.pcf. hw/README.md explains the circuit.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import pathlib
import re
import sys

import footprint
from sheet import LIB, Sheet, parse, read_netlist, sub
from symbols import SYMBOLS

OUT = pathlib.Path(__file__).resolve().parent.parent
PCF = OUT.parent / "pins.pcf"
PROJECT = "openring25"

# iCESugar v1.5 schematic: Pmod pin number of PMOD2 -> iCE40UP5K-SG48 pin
ICESUGAR_PMOD2 = {1: 46, 2: 44, 3: 42, 4: 37, 7: 45, 8: 43, 9: 38, 10: 36}
# Net at each of these pins -> name in hw/pins.pcf (None: must not appear there)
PCF_NAMES = {"FOT_RX": "fot_rx", "FOT_STATUS": "fot_rx_status", "I2C_SDA": "i2c_sda", "FOT_TX": "fot_tx",
             "RX_TEST": "rx_test", "I2C_SCL": "i2c_scl", "SPARE": None, "CLK_REF": "clk_ref"}

R0603, C0603 = "Resistor_SMD:R_0603_1608Metric", "Capacitor_SMD:C_0603_1608Metric"
C0805, L0805 = "Capacitor_SMD:C_0805_2012Metric", "Inductor_SMD:L_0805_2012Metric"
SOT23 = "Package_TO_SOT_SMD:SOT-23-5"
# Pads that no symbol pin uses: pin 1 of the 74LVC1G34 is not connected inside
UNUSED_PADS = {"U3": {"1"}, "U4": {"1"}}
# Rules that KiCad itself switches off in a new project. No other rule may be off.
OFF_BY_DEFAULT = {"footprint_filter", "four_way_junction", "simulation_model_issue", "single_global_label",
                  "footprint_filters_mismatch", "footprint_type_mismatch", "missing_courtyard",
                  "npth_inside_courtyard", "pth_inside_courtyard"}
# KiCad's default for which pin types may meet: 0 allowed, 1 warning, 2 error, one group per pin type
PIN_MAP = ("000000100002 020100102222 000000101012 010000112112 000000100002 000000000002 "
           "111110111112 000100100002 021200102222 020100102002 021100102002 222222222222").split()
# Lowest limits in mm that DRC may use. The board house must be able to make them.
LIMITS = {"min_clearance": 0.15, "min_track_width": 0.15, "min_copper_edge_clearance": 0.3, "min_hole_clearance": 0.25,
          "min_hole_to_hole": 0.25, "min_through_hole_diameter": 0.3, "min_via_annular_width": 0.13, "min_via_diameter": 0.5}
RAILS = {"GND", "+3V3", "+3V3_TX", "+3V3_RX", "+3V3_CLK"}
CERAMIC = "Ceramic X5R or X7R, 10 V or more"
FILTER_COIL = "1 uH, 100 mA or more, 0.6 to 1.0 ohm"


def build() -> Sheet:
    s = Sheet(PROJECT, "OpenRing25 PHY add-on for iCESugar PMOD2", SYMBOLS)

    def join(ref, conn, length=5.08, flags=(), rail=2.54):
        for num, net in conn.items():
            if net is None:
                s.nc(ref, num)
            elif net in RAILS:
                s.power(net, ref, num, rail, flag=num in flags)
            else:
                s.label(net, ref, num, length)

    def inline(name, ref, x, y, value, a, b, fp=R0603, **kw):
        """A part drawn in a horizontal signal line, a on the left and b on the right."""
        s.place(name, ref, x, y, value, fp, rot=90, ref_at=(0, -5.08), value_at=(0, -2.54), **kw)
        join(ref, {"1": a, "2": b})

    def shunt(name, ref, x, y, value, a, b="GND", fp=C0603, **kw):
        """A part drawn upright, a on top and b below."""
        s.place(name, ref, x, y, value, fp, **kw)
        join(ref, {"1": a, "2": b}, 2.54)

    # --- Connection to the iCESugar -------------------------------------------------------
    s.text("iCESugar PMOD2", 17.78, 15.24, 2.54)
    s.text("Pin and pad numbers are Pmod pin numbers.\nOther 2x6 header footprints count differently.", 17.78, 21.59)
    s.place("PMOD_MODULE_2X6", "J1", 40.64, 53.34, "iCESugar PMOD2",
            f"{LIB}:{footprint.PMOD}")
    pmod = {1: "FOT_RX", 2: "FOT_STATUS", 3: "I2C_SDA", 4: "FOT_TX", 5: "GND", 6: "+3V3",
            7: "RX_TEST", 8: "I2C_SCL", 9: "SPARE", 10: "CLK_REF", 11: "GND", 12: "+3V3"}
    for n, net in pmod.items():
        num = str(n)
        if net in RAILS:   # GND to the right, supply further out, so that the symbols do not touch
            s.power(net, "J1", num, 5.08 if net == "GND" else 12.7)
        else:
            s.label(net, "J1", num)
    s.place("TESTPOINT", "TP4", 86.36, 63.5, "SPARE (FPGA 38)", "TestPoint:TestPoint_Pad_D1.5mm")
    s.label("SPARE", "TP4", "1", 2.54)

    # --- Supplies -------------------------------------------------------------------------
    s.text("Supplies", 17.78, 99.06, 2.54)
    s.text("Each filtered supply feeds one block only. The resistance of C14, L1, L2 and R13 stops the filters\n"
           "from ringing when the supply is connected.", 17.78, 105.41)
    s.place("C", "C1", 20.32, 127, "10u", C0805, props={"Note": CERAMIC})
    join("C1", {"1": "+3V3", "2": "GND"}, flags=("1", "2"), rail=5.08)
    shunt("C_POL", "C14", 33.02, 127, "100u", "+3V3", fp="Capacitor_Tantalum_SMD:CP_EIA-6032-28_Kemet-C",
          props={"Note": "Tantalum, 10 V or more, ESR 0.1 to 0.6 ohm"})
    y = 119.38
    for x, part, ref, value, fp, rail, caps in (
            (53.34, "L", "L1", "1u", L0805, "+3V3_TX", (("C2", "10u", C0805), ("C3", "100n", C0603))),
            (106.68, "L", "L2", "1u", L0805, "+3V3_RX", (("C4", "10u", C0805), ("C5", "100n", C0603)))):
        s.place(part, ref, x, y, value, fp, rot=90, ref_at=(0, -5.08), value_at=(0, -2.54),
                props={"Note": FILTER_COIL})
        join(ref, {"1": "+3V3", "2": rail}, flags=("2",), rail=5.08)
        for i, (cref, cval, cfp) in enumerate(caps):
            shunt("C", cref, x + 17.78 + 12.7 * i, 127, cval, rail, fp=cfp, props={"Note": CERAMIC})

    # --- Clock ----------------------------------------------------------------------------
    s.text("Clock: Si5351A, I2C address 0x60", 17.78, 149.86, 2.54)
    s.text("CLK0 = 512 fs for the FPGA. CLK1 = 1024 fs for the optional flip-flop U5.\n"
           "Firmware must set the crystal load to 8 pF (U2 register 183, starts at 10 pF). C11 and C12 stay unfitted.", 17.78, 156.21)
    s.place("SI5351A_MSOP10", "U2", 114.3, 200.66, "Si5351A-B-GT", "Package_SO:MSOP-10_3x3mm_P0.5mm",
            props={"MPN": "Si5351A-B-GT"}, ref_at=(-8.89, 12.7), value_at=(11.43, 12.7))
    join("U2", {"2": "XA", "3": "XB", "4": "I2C_SCL", "5": "I2C_SDA", "1": "+3V3_CLK", "7": "+3V3_CLK",
                "8": "GND", "10": "CLK0", "9": "CLK1", "6": "CLK2"})
    s.place("CRYSTAL_4PAD", "Y1", 45.72, 185.42, "25 MHz, 8 pF", "Crystal:Crystal_SMD_3225-4Pin_3.2x2.5mm",
            props={"MPN": "NX3225GA-25.000M-STD-CRG-2"})
    join("Y1", {"1": "XA", "3": "XB", "2": "GND", "4": "GND"})
    shunt("C", "C11", 27.94, 208.28, "DNP", "XA", dnp=True, props={"Note": "Position only"})
    shunt("C", "C12", 45.72, 208.28, "DNP", "XB", dnp=True, props={"Note": "Position only"})
    shunt("R", "R11", 63.5, 208.28, "2.2k", "+3V3_CLK", "I2C_SCL", R0603)
    shunt("R", "R12", 78.74, 208.28, "2.2k", "+3V3_CLK", "I2C_SDA", R0603)
    s.place("R", "R13", 35.56, 233.68, "1R", R0603, rot=90, ref_at=(0, -5.08), value_at=(0, -2.54),
            props={"Note": "Damps the clock supply filter"})
    join("R13", {"1": "+3V3", "2": "CLK_FEED"}, rail=5.08)
    s.place("FERRITE", "FB1", 35.56, 248.92, "600R", "Inductor_SMD:L_0603_1608Metric", rot=90,
            ref_at=(0, -5.08), value_at=(0, -2.54), props={"Note": "Ferrite bead, 600 ohm at 100 MHz, 200 mA or more"})
    join("FB1", {"1": "CLK_FEED", "2": "+3V3_CLK"}, flags=("2",), rail=5.08)
    for i, (cref, cval) in enumerate((("C9", "1u"), ("C10", "100n"), ("C13", "100n"))):
        shunt("C", cref, 58.42 + 15.24 * i, 251.46, cval, "+3V3_CLK",
              props={"Note": CERAMIC + ("" if cref == "C9" else (", at U2 pin 1" if cref == "C10" else ", at U2 pin 7"))})
    inline("R", "R9", 154.94, 195.58, "0R", "CLK0", "CLK_REF", props={"Note": "At U2"})
    inline("R", "R10", 154.94, 210.82, "0R", "CLK1", "CLK_RETIME", dnp=True, props={"Note": "Fit with U5"})
    s.place("TESTPOINT", "TP2", 144.78, 226.06, "CLK1", "TestPoint:TestPoint_Pad_D1.5mm")
    s.label("CLK1", "TP2", "1", 2.54)
    s.place("TESTPOINT", "TP3", 162.56, 226.06, "CLK2", "TestPoint:TestPoint_Pad_D1.5mm")
    s.label("CLK2", "TP3", "1", 2.54)

    # --- Transceiver ----------------------------------------------------------------------
    s.text("Optical transceiver", 299.72, 15.24, 2.54)
    s.text("SH is the metal shield: four posts and two boardlocks.\nDo not reflow this part.", 299.72, 21.59)
    s.place("FOT_TE_2141577", "U1", 347.98, 73.66, "TE 2-2141577-1", f"{LIB}:{footprint.TRANSCEIVER}",
            props={"MPN": "2-2141577-1"},
            ref_at=(-13.97, -15.24), value_at=(-8.89, -17.78))
    join("U1", {"8": "RXD", "7": "STATUS_RAW", "1": "TXD", "4": "TX_GAIN", "5": "+3V3_RX", "3": "+3V3_TX",
                "6": "GND", "2": "GND", "SH": "GND"})
    shunt("R", "R8", 309.88, 106.68, "13.7k 1%", "+3V3_TX", "TX_GAIN", R0603,
          props={"Note": "Sets the light power. Allowed range 13.5k to 33k."})
    s.text("R8 sets the light power. It goes to the filtered\ntransmitter supply. Never below 13.5k.", 325.12, 104.14)

    # --- Receive path ---------------------------------------------------------------------
    s.text("Receive path", 137.16, 15.24, 2.54)
    s.text("U3 keeps the load of the receiver output below 10 pF. Place R1 and U3 next to U1.", 137.16, 21.59)
    inline("R", "R1", 259.08, 43.18, "33R", "RX_IN", "RXD", props={"Note": "At U1"})
    s.place("BUFFER_1G34", "U3", 210.82, 43.18, "SN74LVC1G34DBV", SOT23, props={"MPN": "SN74LVC1G34DBVR"},
            ref_at=(-7.62, -7.62), value_at=(12.7, -7.62))
    join("U3", {"2": "RX_IN", "4": "RX_BUF", "5": "+3V3", "3": "GND"})
    shunt("C", "C6", 236.22, 58.42, "100n", "+3V3", props={"Note": CERAMIC + ", at U3"})
    inline("R", "R2", 162.56, 35.56, "33R", "FOT_RX", "RX_BUF", props={"Note": "At U3"})
    inline("R", "R3", 162.56, 50.8, "100R", "CAP_RX", "RX_BUF", props={"Note": "At U3"})
    inline("R", "R4", 162.56, 66.04, "1k", "FOT_STATUS", "STATUS_RAW", props={"Note": "At U1"})

    # --- Transmit path --------------------------------------------------------------------
    s.text("Transmit path", 137.16, 83.82, 2.54)
    s.text("R5 keeps the light off while the FPGA is not configured or not connected.\n"
           "U5 is an option against jitter. To use it, fit U5, C8, R7 and R10 and remove R6.\n"
           "With U5, a stopped clock can leave the light on: not for use on a ring before that is solved.",
           137.16, 90.17)
    s.place("BUFFER_1G34", "U4", 210.82, 116.84, "SN74LVC1G34DBV", SOT23, props={"MPN": "SN74LVC1G34DBVR"},
            ref_at=(-7.62, -7.62), value_at=(12.7, -7.62))
    join("U4", {"2": "FOT_TX", "4": "TX_BUF", "5": "+3V3", "3": "GND"})
    shunt("R", "R5", 170.18, 121.92, "2.2k", "FOT_TX", fp=R0603, props={"Note": "At U4"})
    shunt("C", "C7", 147.32, 121.92, "100n", "+3V3", props={"Note": CERAMIC + ", at U4"})
    inline("R", "R6", 251.46, 116.84, "33R", "TX_BUF", "TXD", props={"Note": "At U4"})
    s.place("DFF_1G79", "U5", 210.82, 147.32, "SN74LVC1G79DBV (DNP)", SOT23, dnp=True,
            props={"MPN": "SN74LVC1G79DBVR"}, ref_at=(-7.62, -7.62), value_at=(15.24, -7.62))
    join("U5", {"1": "FOT_TX", "2": "CLK_RETIME", "4": "TX_FF", "5": "+3V3", "3": "GND"})
    shunt("C", "C8", 236.22, 162.56, "100n", "+3V3", dnp=True, props={"Note": CERAMIC + ", at U5"})
    inline("R", "R7", 251.46, 147.32, "33R", "TX_FF", "TXD", dnp=True, props={"Note": "Fit with U5, remove R6"})
    s.place("TESTPOINT", "TP1", 281.94, 124.46, "TXD", "TestPoint:TestPoint_Pad_D1.5mm")
    s.label("TXD", "TP1", "1", 2.54)

    # --- Capture header -------------------------------------------------------------------
    s.text("Capture header", 299.72, 139.7, 2.54)
    s.text("For a logic analyser. Works without an FPGA: 3.2 to 3.46 V at pin 6, limit 150 mA.\n"
           "Connect ground and pin 6 first, then switch the supply on.\n"
           "Do not feed pin 6 while the board is plugged into the iCESugar.", 299.72, 146.05)
    s.place("HEADER_1X6", "J2", 335.28, 170.18, "Capture", "Connector_PinHeader_2.54mm:PinHeader_1x06_P2.54mm_Vertical",
            ref_at=(0, -13.97), value_at=(0, -11.43))
    for num, net in {"1": "CAP_RX", "3": "FOT_STATUS", "5": "RX_TEST"}.items():
        s.label(net, "J2", num)
    for num in ("2", "4"):
        s.power("GND", "J2", num, 22.86 if num == "2" else 27.94)
    s.power("+3V3", "J2", "6", 17.78)
    return s


def bom(s: Sheet) -> str:
    rows: dict = {}
    for p in s.bom:
        if p["ref"].startswith("TP"):
            continue
        key = (p["value"], p["footprint"], p.get("MPN", ""), "no" if p["dnp"] else "yes",
               p.get("Note", "").split(", at ")[0] if p["ref"][0] in "CLF" else "")
        rows.setdefault(key, []).append(p["ref"])
    f = io.StringIO()
    w = csv.writer(f, lineterminator="\n")
    w.writerow(["References", "Quantity", "Value", "Footprint", "Part number", "Fitted", "Requirement"])
    for (value, footprint, mpn, fitted, note), refs in rows.items():
        w.writerow([" ".join(refs), len(refs), value, footprint, mpn, fitted, note])
    return f.getvalue()


def files(s: Sheet) -> dict[str, str]:
    table = ('(sym_lib_table\n  (version 7)\n  (lib (name "%s")(type "KiCad")(uri "${KIPRJMOD}/%s.kicad_sym")'
             '(options "")(descr "OpenRing25 parts"))\n)\n' % (LIB, LIB))
    project = {"meta": {"filename": f"{PROJECT}.kicad_pro", "version": 3}}
    out = {f"{PROJECT}.kicad_sch": s.schematic(), f"{LIB}.kicad_sym": s.library(), "sym-lib-table": table,
           f"{PROJECT}.kicad_pro": json.dumps(project, indent=2) + "\n", "bom.csv": bom(s), **footprint.files()}
    licence = "SPDX-License-Identifier: CERN-OHL-S-2.0\n"
    return out | {name + ".license": licence for name in (*out, f"{PROJECT}.kicad_pcb")}   # layout.py writes the board


def check_pcf(s: Sheet, text: str) -> list[str]:
    """Compare PMOD2 in the schematic with the pin constraints."""
    pcf, errors = {}, []
    for line in text.splitlines():
        line = line.split("#")[0].strip()
        if m := re.fullmatch(r"set_io\s+(\w+)\s+(\d+)", line):
            name, pin = m[1], int(m[2])
            if pin in pcf or name in pcf.values():
                errors.append(f"pins.pcf uses a pin or a signal twice: {line}")
            pcf[pin] = name
        elif line and not re.fullmatch(r"set_frequency\s+\w+\s+[\d.]+", line):
            errors.append(f"pins.pcf has a line that this check cannot read: {line}")
    net_of = {num: net for net, members in s.nets.items() for ref, num in members if ref == "J1"}
    for pmod, fpga in ICESUGAR_PMOD2.items():
        net = net_of.get(str(pmod))
        want = PCF_NAMES[net]
        if pcf.get(fpga) != want:
            errors.append(f"Pmod pin {pmod}, FPGA pin {fpga}: schematic has {net}, so pins.pcf needs {want}, "
                          f"but it has {pcf.get(fpga)}")
    return errors


def check_netlist(s: Sheet, text: str) -> list[str]:
    """KiCad's reading of the drawing must equal the connections made in build()."""
    got, want = read_netlist(text), {net: set(members) for net, members in s.nets.items()}
    return [f"net {n}: drawn {sorted(got.get(n, set()))}, intended {sorted(want.get(n, set()))}"
            for n in sorted(got.keys() | want.keys()) if got.get(n) != want.get(n)]


def check_project(text: str, board: bool = False) -> list[str]:
    """No ERC or DRC rule may be switched off or weakened, and no single violation excluded.

    board: the board exists, so its limits must be in the project file.
    """
    project = json.loads(text)
    errors = []
    for part in (project.get("erc", {}), project.get("board", {}).get("design_settings", {})):
        errors += [f"{PROJECT}.kicad_pro switches off the rule {rule}"
                   for rule, level in part.get("rule_severities", {}).items()
                   if level == "ignore" and rule not in OFF_BY_DEFAULT]
        pin_map = part.get("pin_map", [])
        if any(level < int(default) for row, want in zip(pin_map, PIN_MAP) for level, default in zip(row, want)):
            errors.append(f"{PROJECT}.kicad_pro allows pin connections that KiCad reports by default")
        if part.get("erc_exclusions") or part.get("drc_exclusions"):
            errors.append(f"{PROJECT}.kicad_pro excludes single violations")
    rules = project.get("board", {}).get("design_settings", {}).get("rules")
    if rules is None and board:
        errors.append(f"{PROJECT}.kicad_pro has no design rules for the board")
    if rules is not None:
        errors += [f"{PROJECT}.kicad_pro sets {rule} to {rules.get(rule)}, below {limit} mm"
                   for rule, limit in LIMITS.items() if rules.get(rule, 0) < limit]
    return errors


def _area(points: list[tuple[float, float]]) -> float:
    return abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(points, points[1:] + points[:1]))) / 2


def _on(item: list, *names: str) -> bool:
    """KiCad writes one layer as (layer ...) and several as (layers ...)."""
    return any(name in names for kind in ("layer", "layers") for entry in sub(item, kind) for name in entry[1:])


def _points(item: list) -> list[tuple[float, float]]:
    """The corners of a polygon, or the two ends of a line."""
    return [(float(p[1]), float(p[2])) for part in [item, *sub(item, "pts")]
            for kind in ("xy", "start", "end") for p in sub(part, kind)]


def check_board(text: str) -> list[str]:
    """What DRC does not see: it uses the copper areas as saved, and ground stays connected without the plane.

    So In1 may hold one filled ground area of the size of the board and nothing else. Then only pads and
    vias make holes in it.
    """
    pcb = parse(text)
    zones = sub(pcb, "zone")
    errors = [f"the copper area {sub(z, 'name')[0][1] if sub(z, 'name') else '(no name)'} is not filled"
              for z in zones if not sub(z, "keepout") and not sub(z, "filled_polygon")]
    edge = [p for g in pcb if isinstance(g, list) and str(g[0]).startswith("gr_") and _on(g, "Edge.Cuts") for p in _points(g)]
    if not edge:
        return errors + ["the board has no outline"]
    (x1, y1), (x2, y2) = (tuple(pick(p[i] for p in edge) for i in (0, 1)) for pick in (min, max))
    size = (x2 - x1) * (y2 - y1)
    # Everything on In1 except pads, also inside footprints
    items = [i for owner in [pcb, *sub(pcb, "footprint")] for i in owner
             if isinstance(i, list) and i[0] not in ("pad", "layers", "footprint") and _on(i, "In1.Cu", "*.Cu")]
    plane = items[0] if len(items) == 1 and items[0][0] == "zone" else None
    if plane is None or sub(plane, "keepout") or not sub(plane, "net_name") or sub(plane, "net_name")[0][1] != "GND":
        return errors + [f"In1.Cu must hold one ground area and nothing else, but has {[str(i[0]) for i in items]}"]
    outlines = [_area(_points(p)) for p in sub(plane, "polygon")]
    fills = [_area(_points(f)) for f in sub(plane, "filled_polygon") if _on(f, "In1.Cu")]
    if len(outlines) != 1 or outlines[0] < 0.95 * size:
        errors.append("the outline of the ground plane on In1.Cu does not cover the board")
    if len(fills) != 1 or fills[0] < 0.8 * size:
        errors.append(f"the ground plane on In1.Cu is not whole: {len(fills)} filled areas, {sum(fills):.0f} of {size:.0f} mm2")
    return errors


def check_footprints(s: Sheet, kicad: pathlib.Path) -> list[str]:
    """The pins of every symbol must be the pads of its footprint."""
    errors = []
    for part in s.bom:
        lib, name = part["footprint"].split(":")
        path = (OUT if lib == LIB else kicad) / f"{lib}.pretty" / f"{name}.kicad_mod"
        if not path.is_file():
            errors.append(f"{part['ref']}: {path} does not exist")
            continue
        pads = {str(p[1]) for p in sub(parse(path.read_text(encoding="utf-8")), "pad")} - {""}
        pins = set(s.pins[part["ref"]]) | UNUSED_PADS.get(part["ref"], set())
        if pads != pins:
            errors.append(f"{part['ref']}: pins {sorted(pins)}, but {name} has pads {sorted(pads)}")
    return errors


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--netlist", type=pathlib.Path)
    ap.add_argument("--footprints", type=pathlib.Path)
    args = ap.parse_args(argv)
    s = build()
    new = files(s)
    errors = check_pcf(s, PCF.read_text(encoding="utf-8"))
    if args.netlist:
        errors += check_netlist(s, args.netlist.read_text(encoding="utf-8"))
    if args.footprints:
        errors += check_footprints(s, args.footprints)
    if args.check:
        pcb = OUT / f"{PROJECT}.kicad_pcb"
        if pcb.is_file():
            errors += check_board(pcb.read_text(encoding="utf-8"))
        if (OUT / f"{PROJECT}.kicad_dru").is_file():   # its rules could switch off the limits
            errors.append(f"{PROJECT}.kicad_dru must not exist: DRC uses only the rules in the project file")
        for name, text in new.items():
            path = OUT / name
            if name.endswith(".kicad_pro") and path.is_file():
                errors += check_project(path.read_text(encoding="utf-8"), pcb.is_file())
            elif not path.is_file() or path.read_text(encoding="utf-8") != text:
                errors.append(f"{name} is missing or differs. Run board.py and commit the result.")
    if errors:
        print("Hardware check failed:")
        for e in errors:
            print("  - " + e)
        return 1
    if not (args.check or args.netlist or args.footprints):
        for name, text in new.items():
            if name.endswith(".kicad_pro") and (OUT / name).is_file():
                continue
            (OUT / name).parent.mkdir(exist_ok=True)
            (OUT / name).write_text(text, encoding="utf-8", newline="\n")
    print(f"Hardware check passed ({len(s.bom)} parts, {len(s.nets)} nets).")
    return 0


if __name__ == "__main__":
    sys.exit(main())

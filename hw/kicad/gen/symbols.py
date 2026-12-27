# SPDX-License-Identifier: CERN-OHL-S-2.0
"""The symbols of the OpenRing25 project library. All drawn here, none copied from KiCad.

Pin numbers are the pad numbers of the footprint named in board.py.
"""

from __future__ import annotations

from sheet import NOFILL, STROKE, Symbol, box, line, rect


def _two_pin(name, ref, graphics, reach=3.81, length=1.27, **kw):
    pins = [("1", "1", "passive", 0, reach, 270, length), ("2", "2", "passive", 0, -reach, 90, length)]
    return Symbol(name, ref, pins, graphics, (2.54, 1.27), (2.54, -1.27), show_names=False,
                  show_numbers=False, left=True, **kw)


def _rail(name):
    """Supply symbol. Its value is the net name."""
    pins = [("1", name, "power_in", 0, 0, 90, 0)]
    return Symbol(name, "#PWR", pins, [line((0, 0), (0, 1.27)), line((-1.27, 1.27), (1.27, 1.27))],
                  (0, -2.54), (0, 2.794), power=True, show_names=False, show_numbers=False)


# Pmod pin number -> pad of KiCad's PinHeader_2x06_P2.54mm_Horizontal on a plug-in module.
# Pads 1, 3 ... 11 are the row further from the board edge, which bends into the upper row of
# contacts. Pmod pins 1 to 6 are the upper row, and pin 1 is on the left when you look at the
# module's pins, which is pad 11.
PMOD_PAD = {n: 13 - 2 * n if n <= 6 else 2 * (13 - n) for n in range(1, 13)}


def _pmod(names):
    rows = [(str(PMOD_PAD[n]), f"{names[n]}:P{n}", "passive") for n in range(1, 7)] + [None] + \
           [(str(PMOD_PAD[n]), f"{names[n]}:P{n}", "passive") for n in range(7, 13)]
    return box("PMOD_MODULE_2X6", "J", right=rows, width=11.43,
               description="Pmod plug-in module, 2x6 right-angle pins. P1 to P12 are Pmod pin numbers.")


SYMBOLS = [
    _two_pin("R", "R", [rect(-1.016, 2.54, 1.016, -2.54)], description="Resistor"),
    _two_pin("C", "C", [line((-2.032, 0.762), (2.032, 0.762)), line((-2.032, -0.762), (2.032, -0.762)),
                        line((0, 2.54), (0, 0.762)), line((0, -2.54), (0, -0.762))], description="Capacitor"),
    _two_pin("C_POL", "C", [line((-2.032, 0.762), (2.032, 0.762)), line((-2.032, -0.762), (2.032, -0.762)),
                            line((0, 2.54), (0, 0.762)), line((0, -2.54), (0, -0.762)),
                            line((-2.032, 2.032), (-1.016, 2.032)), line((-1.524, 2.54), (-1.524, 1.524))],
             description="Polarised capacitor, pin 1 is plus"),
    _two_pin("L", "L", [["arc", ["start", 0.0, 2.54 - 1.27 * i], ["mid", 0.635, 1.905 - 1.27 * i],
                         ["end", 0.0, 1.27 - 1.27 * i], STROKE, NOFILL] for i in range(4)], description="Inductor"),
    _two_pin("FERRITE", "FB", [rect(-1.016, 2.54, 1.016, -2.54, "outline")], description="Ferrite bead"),
    Symbol("TESTPOINT", "TP", [("1", "1", "passive", 0, 0, 90, 1.27)],
           [["circle", ["center", 0.0, 2.032], ["radius", 0.762], STROKE, NOFILL]], (1.27, 3.302), (1.27, 1.27),
           show_names=False, show_numbers=False, left=True, description="Test point"),
    Symbol("CRYSTAL_4PAD", "Y",
           [("1", "1", "passive", -5.08, 0, 0, 2.54), ("3", "3", "passive", 5.08, 0, 180, 2.54),
            ("2", "GND", "passive", -2.54, -5.08, 90, 2.54), ("4", "GND", "passive", 2.54, -5.08, 90, 2.54)],
           [line((-2.54, 1.524), (-2.54, -1.524)), line((2.54, 1.524), (2.54, -1.524)),
            rect(-1.27, 2.032, 1.27, -2.032), line((-3.81, -2.54), (3.81, -2.54), (3.81, 3.302), (-3.81, 3.302), (-3.81, -2.54))],
           (0, 7.112), (0, 4.826), show_names=False, description="Crystal, pads 2 and 4 are the case"),
    box("SI5351A_MSOP10", "U",
        left=[("2", "XA", "input"), None, ("3", "XB", "input"), None, ("4", "SCL", "input"), ("5", "SDA", "bidirectional")],
        right=[("10", "CLK0", "output"), None, ("9", "CLK1", "output"), None, ("6", "CLK2", "output")],
        top=[("1", "VDD", "power_in"), None, None, None, ("7", "VDDO", "power_in")],
        bottom=[None, None, ("8", "GND", "power_in")], width=15.24,
        description="I2C clock generator, I2C address 0x60"),
    box("BUFFER_1G34", "U", left=[None, ("2", "A", "input"), None], right=[None, ("4", "Y", "output")],
        top=[("5", "VCC", "power_in")], bottom=[("3", "GND", "power_in")], width=6.35,
        description="Single buffer, SOT-23-5. Pin 1 is not connected inside."),
    box("DFF_1G79", "U", left=[("1", "D", "input"), None, ("2", "CLK", "input")], right=[None, ("4", "Q", "output")],
        top=[("5", "VCC", "power_in")], bottom=[("3", "GND", "power_in")], width=6.35,
        description="Single D flip-flop, rising edge, SOT-23-5"),
    box("FOT_TE_2141577", "U",
        left=[("8", "RX DATA", "output"), None, ("7", "RX STATUS", "output"), None, None,
              ("1", "TX DATA", "input"), None, ("4", "TX CONTROL", "passive")],
        top=[("5", "RX VCC", "power_in"), None, None, None, ("3", "TX VCC", "power_in")],
        bottom=[("6", "RX GND", "power_in"), None, ("2", "TX GND", "power_in"), None, ("SH", "SHIELD", "passive")],
        width=15.24, top_at=2.54, description="650 nm optical transceiver with connector, for 1 mm plastic fibre. SH stands for all shield posts and boardlocks."),
    box("HEADER_1X6", "J", left=[(str(n), str(n), "passive") for n in range(1, 7)], width=3.81,
        show_names=False, description="Pin header, 1x6"),
    _pmod({1: "FOT_RX", 2: "STATUS", 3: "SDA", 4: "FOT_TX", 5: "GND", 6: "3V3",
           7: "RX_TEST", 8: "SCL", 9: "SPARE", 10: "CLK_REF", 11: "GND", 12: "3V3"}),
    Symbol("GND", "#PWR", [("1", "GND", "power_in", 0, 0, 270, 0)],
           [line((0, 0), (0, -1.27)), line((-1.27, -1.27), (1.27, -1.27), (0, -2.54), (-1.27, -1.27))],
           (0, -6.35), (0, -3.81), power=True, show_names=False, show_numbers=False),
    Symbol("PWR_FLAG", "#FLG", [("1", "pwr", "power_out", 0, 0, 90, 0)],
           [line((0, 0), (0, 1.27), (-1.016, 1.905), (0, 2.54), (1.016, 1.905), (0, 1.27))],
           (0, 5.08), (0, 3.81), power=True, show_names=False, show_numbers=False),
    _rail("+3V3"), _rail("+3V3_TX"), _rail("+3V3_RX"), _rail("+3V3_CLK"),
]

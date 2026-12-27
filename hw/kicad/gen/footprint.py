# SPDX-License-Identifier: CERN-OHL-S-2.0
"""Footprint of the TE 2-2141577-1 transceiver, from customer drawing C-2141577 revision B2, sheet 2.

The origin is where the drawing has its zero lines: x at the reference peg (datum E), y at shield post G3.
The drawing shows the pins from the solder side with y up. A KiCad footprint shows them from the top side
with y down. The two reversals cancel, so the numbers below are those of the drawing. The plug is at -x.
"""

from __future__ import annotations

import uuid

from sheet import GENERATOR, GENERATOR_VERSION, LIB, NAMESPACE, Q, dump

FP_VERSION = "20241229"
TRANSCEIVER = "TE_2-2141577-1"

PINS = {str(n): (6.07, y) for n, y in enumerate((-9.55, -7.01, -4.47, -1.93, 1.93, 4.47, 7.01, 9.55), 1)}
POSTS = {"G1": (5.2, 12.85), "G2": (8.15, 4.47), "G3": (3.45, 0.0), "G4": (8.15, -7.01)}
BOARDLOCKS = {"B1": (-9.31, 12.85), "B2": (-9.31, -10.85)}
REFERENCE_PEG, SECOND_PEG = (0.0, -7.6), (-11.4, 6.1)

# (copper, hole) diameters. The drawing gives the pins, not the holes, with a position tolerance of
# +/-0.25 mm per axis. The largest pin still fits with 0.2 mm of error in both directions at once.
PIN, POST = (1.7, 1.2), (2.2, 1.7)      # pins 0.25 x 0.5 mm, posts 0.4 x 1 mm
BOARDLOCK = (2.4, 1.8)                  # hole given in note 7
REFERENCE_HOLE, SECOND_HOLE = 2.1, 2.8  # pegs 2 +/-0.05 mm. The second one is rigid, so its hole takes all of the tolerance.

FRONT, BACK, LEFT, RIGHT = -16.4, 8.75, -11.57, 14.1   # outline of the housing and shield
EDGE = FRONT + 0.5                                     # the front stands slightly over the board edge


def transceiver() -> str:
    count = 0

    def uid():
        nonlocal count
        count += 1
        return ["uuid", Q(uuid.uuid5(NAMESPACE, f"{TRANSCEIVER}/{count}"))]

    def effects(size=1.0):
        return ["effects", ["font", ["size", size, size], ["thickness", 0.15]]]

    def prop(key, value, x, y, layer, hide=False):
        return ["property", Q(key), Q(value), ["at", x, y, 0], ["layer", Q(layer)]] + (
            [["hide", "yes"]] if hide else []) + [uid(), effects()]

    def text(value, x, y, layer, size=1.0, angle=0):
        return ["fp_text", "user", Q(value), ["at", x, y, angle], ["layer", Q(layer)], uid(), effects(size)]

    def path(points, layer, width):
        return [["fp_line", ["start", *a], ["end", *b], ["stroke", ["width", width], ["type", "solid"]],
                 ["layer", Q(layer)], uid()] for a, b in zip(points, points[1:])]

    def rect(x1, y1, x2, y2, layer, width):
        return path([(x1, y1), (x2, y1), (x2, y2), (x1, y2), (x1, y1)], layer, width)

    def pad(number, at, sizes, shape="circle"):
        return ["pad", Q(number), "thru_hole", shape, ["at", *at], ["size", sizes[0], sizes[0]], ["drill", sizes[1]],
                ["layers", Q("*.Cu"), Q("*.Mask")], ["remove_unused_layers", "no"], uid()]

    def peg(at, hole):
        return ["pad", Q(""), "np_thru_hole", "circle", ["at", *at], ["size", hole, hole], ["drill", hole],
                ["layers", Q("*.Cu"), Q("*.Mask")], uid()]

    out = ["footprint", Q(TRANSCEIVER), ["version", FP_VERSION], ["generator", Q(GENERATOR)],
           ["generator_version", Q(GENERATOR_VERSION)], ["layer", Q("F.Cu")],
           ["descr", Q("Optical transceiver with fibre connector, from TE customer drawing C-2141577 revision B2")],
           prop("Reference", "REF**", -3.0, LEFT - 2.0, "F.SilkS"),
           prop("Value", TRANSCEIVER, -3.0, RIGHT + 2.0, "F.Fab"),
           prop("Datasheet", "", 0, 0, "F.Fab", hide=True), prop("Description", "", 0, 0, "F.Fab", hide=True),
           ["attr", "through_hole"]]
    out += rect(FRONT, LEFT, BACK, RIGHT, "F.Fab", 0.1)
    # The silkscreen stays clear of the board edge and of the pads, some of which reach past the housing
    out += path([(EDGE + 0.5, -12.3), (9.5, -12.3), (9.5, 14.3), (EDGE + 0.5, 14.3)], "F.SilkS", 0.12)
    out += rect(FRONT - 0.5, -12.6, 9.8, 14.6, "F.CrtYd", 0.05)
    out += path([(EDGE, LEFT - 3.0), (EDGE, RIGHT + 3.0)], "Dwgs.User", 0.1)
    out += [text("Board edge", EDGE - 1.2, 1.27, "Dwgs.User", angle=90), text("1", 10.6, -9.55, "F.SilkS"),
            text("8", 10.6, 9.55, "F.SilkS"), text("TX", 1.0, -4.0, "F.Fab"), text("RX", 1.0, 4.0, "F.Fab"),
            text("${REFERENCE}", -5.0, 0.0, "F.Fab")]
    out += [pad(n, at, PIN, "rect" if n == "1" else "circle") for n, at in PINS.items()]
    out += [pad("SH", at, POST) for at in POSTS.values()] + [pad("SH", at, BOARDLOCK) for at in BOARDLOCKS.values()]
    out += [peg(REFERENCE_PEG, REFERENCE_HOLE), peg(SECOND_PEG, SECOND_HOLE), ["embedded_fonts", "no"]]
    return dump(out) + "\n"


def files() -> dict[str, str]:
    table = ('(fp_lib_table\n  (version 7)\n  (lib (name "%s")(type "KiCad")(uri "${KIPRJMOD}/%s.pretty")'
             '(options "")(descr "OpenRing25 parts"))\n)\n' % (LIB, LIB))
    return {"fp-lib-table": table, f"{LIB}.pretty/{TRANSCEIVER}.kicad_mod": transceiver()}

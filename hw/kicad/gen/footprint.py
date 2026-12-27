# SPDX-License-Identifier: CERN-OHL-S-2.0
"""The footprints of the project library: the optical transceiver and the Pmod header.

The TE 2-2141577-1 transceiver follows customer drawing C-2141577 revision B2, sheet 2. The origin is where the drawing has its zero lines: x at the reference peg (datum E), y at shield post G3.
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


# Right-angle 2x6 pin header of a Pmod module, seen from the top with its pins at -x. Pins 1 to 6 are the
# upper row of contacts, which is the row of pads further from the board edge.
PMOD = "Pmod_2x06_Male_Horizontal"
PMOD_PINS = {str(n): (0.0, 2.54 * n - 8.89) if n <= 6 else (-2.54, 2.54 * n - 24.13) for n in range(1, 13)}
PMOD_PAD = (1.7, 1.0)
PMOD_EDGE = -4.3   # just under the plastic body, which starts 1.5 mm from the outer row


class Footprint:
    """Collects the items of one footprint. All positions in mm, y down."""

    def __init__(self, name, description, ref_at, value_at):
        self.name, self.count = name, 0
        self.items = ["footprint", Q(name), ["version", FP_VERSION], ["generator", Q(GENERATOR)],
                      ["generator_version", Q(GENERATOR_VERSION)], ["layer", Q("F.Cu")], ["descr", Q(description)],
                      self._prop("Reference", "REF**", *ref_at, "F.SilkS"),
                      self._prop("Value", name, *value_at, "F.Fab"),
                      self._prop("Datasheet", "", 0, 0, "F.Fab", hide=True),
                      self._prop("Description", "", 0, 0, "F.Fab", hide=True), ["attr", "through_hole"]]

    def _uid(self):
        self.count += 1
        return ["uuid", Q(uuid.uuid5(NAMESPACE, f"{self.name}/{self.count}"))]

    @staticmethod
    def _effects(size=1.0):
        return ["effects", ["font", ["size", size, size], ["thickness", 0.15]]]

    def _prop(self, key, value, x, y, layer, hide=False):
        return ["property", Q(key), Q(value), ["at", x, y, 0], ["layer", Q(layer)]] + (
            [["hide", "yes"]] if hide else []) + [self._uid(), self._effects()]

    def text(self, value, x, y, layer, angle=0):
        self.items.append(["fp_text", "user", Q(value), ["at", x, y, angle], ["layer", Q(layer)],
                           self._uid(), self._effects()])

    def path(self, points, layer, width):
        for a, b in zip(points, points[1:]):
            self.items.append(["fp_line", ["start", *a], ["end", *b], ["stroke", ["width", width], ["type", "solid"]],
                               ["layer", Q(layer)], self._uid()])

    def rect(self, x1, y1, x2, y2, layer, width):
        self.path([(x1, y1), (x2, y1), (x2, y2), (x1, y2), (x1, y1)], layer, width)

    def pad(self, number, at, sizes):
        self.items.append(["pad", Q(number), "thru_hole", "rect" if number == "1" else "circle", ["at", *at],
                           ["size", sizes[0], sizes[0]], ["drill", sizes[1]], ["layers", Q("*.Cu"), Q("*.Mask")],
                           ["remove_unused_layers", "no"], self._uid()])

    def peg(self, at, hole):
        self.items.append(["pad", Q(""), "np_thru_hole", "circle", ["at", *at], ["size", hole, hole], ["drill", hole],
                           ["layers", Q("*.Cu"), Q("*.Mask")], self._uid()])

    def dump(self) -> str:
        return dump(self.items + [["embedded_fonts", "no"]]) + "\n"


def transceiver() -> str:
    f = Footprint(TRANSCEIVER, "Optical transceiver with fibre connector, from TE customer drawing C-2141577 revision B2",
                  (-3.0, LEFT - 2.0), (-3.0, RIGHT + 2.0))
    f.rect(FRONT, LEFT, BACK, RIGHT, "F.Fab", 0.1)
    # The silkscreen stays clear of the board edge and of the pads, some of which reach past the housing
    f.path([(EDGE + 0.5, -12.3), (9.5, -12.3), (9.5, 14.3), (EDGE + 0.5, 14.3)], "F.SilkS", 0.12)
    f.rect(FRONT - 0.5, -12.6, 9.8, 14.6, "F.CrtYd", 0.05)
    f.path([(EDGE, LEFT - 3.0), (EDGE, RIGHT + 3.0)], "Dwgs.User", 0.1)
    f.text("Board edge", EDGE - 1.2, 1.27, "Dwgs.User", angle=90)
    f.text("1", 10.6, -9.55, "F.SilkS")
    f.text("8", 10.6, 9.55, "F.SilkS")
    f.text("TX", 1.0, -4.0, "F.Fab")
    f.text("RX", 1.0, 4.0, "F.Fab")
    f.text("${REFERENCE}", -5.0, 0.0, "F.Fab")
    for n, at in PINS.items():
        f.pad(n, at, PIN)
    for at in POSTS.values():
        f.pad("SH", at, POST)
    for at in BOARDLOCKS.values():
        f.pad("SH", at, BOARDLOCK)
    f.peg(REFERENCE_PEG, REFERENCE_HOLE)
    f.peg(SECOND_PEG, SECOND_HOLE)
    return f.dump()


def pmod_header() -> str:
    f = Footprint(PMOD, "Right-angle 2x6 pin header of a Pmod module. Pads are numbered as in the Pmod specification.",
                  (0.0, -9.2), (0.0, 9.2))
    f.rect(-6.58, -7.62, -4.04, 7.62, "F.Fab", 0.1)
    for _, y in list(PMOD_PINS.values())[:6]:
        f.rect(-12.58, y - 0.32, -6.58, y + 0.32, "F.Fab", 0.1)
    f.path([(-3.7, -7.62), (1.27, -7.62), (1.27, 7.62), (-3.7, 7.62)], "F.SilkS", 0.12)
    f.rect(-13.1, -8.15, 1.8, 8.15, "F.CrtYd", 0.05)
    f.path([(PMOD_EDGE, -10.0), (PMOD_EDGE, 10.0)], "Dwgs.User", 0.1)
    f.text("${REFERENCE}", -5.3, 0.0, "F.Fab", angle=90)
    for n, at in PMOD_PINS.items():
        f.pad(n, at, PMOD_PAD)
    return f.dump()


def files() -> dict[str, str]:
    table = ('(fp_lib_table\n  (version 7)\n  (lib (name "%s")(type "KiCad")(uri "${KIPRJMOD}/%s.pretty")'
             '(options "")(descr "OpenRing25 parts"))\n)\n' % (LIB, LIB))
    return {"fp-lib-table": table, f"{LIB}.pretty/{TRANSCEIVER}.kicad_mod": transceiver(),
            f"{LIB}.pretty/{PMOD}.kicad_mod": pmod_header()}

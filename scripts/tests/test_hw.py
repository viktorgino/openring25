# SPDX-License-Identifier: MIT
"""Tests for the hardware generator in hw/kicad/gen: its checks must fail on the faults they exist to catch."""

from __future__ import annotations

import json
import math
import pathlib
import sys

import pytest

HW = pathlib.Path(__file__).resolve().parent.parent.parent / "hw"
sys.path.insert(0, str(HW / "kicad" / "gen"))

import board  # noqa: E402
import footprint  # noqa: E402
import sheet  # noqa: E402
import symbols  # noqa: E402

PCF = (HW / "pins.pcf").read_text(encoding="utf-8")


def _net_of(s: sheet.Sheet, ref: str, pin: str) -> str:
    return next(net for net, members in s.nets.items() if (ref, pin) in members)


def _export(nets: dict[str, list[tuple[str, str]]]) -> str:
    """A netlist in the layout that kicad-cli writes."""
    body = "".join(
        f'(net (code "1") (name "/{name}")' + "".join(f'(node (ref "{r}") (pin "{p}"))' for r, p in pins) + ")"
        for name, pins in nets.items()
    )
    return f'(export (version "E") (nets {body}))'


def test_committed_files_are_up_to_date() -> None:
    assert board.main(["--check"]) == 0


def test_output_does_not_change_between_runs() -> None:
    assert board.files(board.build()) == board.files(board.build())


def test_check_reports_an_edited_file(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(board, "OUT", tmp_path)
    assert board.main([]) == 0
    assert board.main(["--check"]) == 0
    path = tmp_path / "openring25.kicad_sch"
    path.write_text(path.read_text(encoding="utf-8").replace("13.7k", "1.37k"), encoding="utf-8")
    assert board.main(["--check"]) == 1


def test_pins_pcf_matches_the_schematic() -> None:
    assert board.check_pcf(board.build(), PCF) == []


def test_swapped_pins_in_pcf_are_reported() -> None:
    swapped = PCF.replace("set_io fot_rx         46", "set_io fot_rx         37").replace(
        "set_io fot_tx         37", "set_io fot_tx         46")
    assert swapped != PCF
    assert len(board.check_pcf(board.build(), swapped)) == 2


def test_no_fpga_pin_is_used_twice_and_pin_35_stays_free() -> None:
    pins = [line.split()[2] for line in PCF.splitlines() if line.startswith("set_io")]
    assert len(pins) == len(set(pins))
    assert "35" not in pins


def test_netlist_check_accepts_the_design_and_reports_a_swap() -> None:
    s = board.build()
    nets = {net: list(members) for net, members in s.nets.items()}
    assert board.check_netlist(s, _export(nets)) == []
    nets["FOT_RX"], nets["FOT_TX"] = nets["FOT_TX"], nets["FOT_RX"]
    assert len(board.check_netlist(s, _export(nets))) == 2


def test_pmod_header_follows_the_pmod_specification() -> None:
    pads = _pads(footprint.pmod_header())
    assert set(pads) == {str(n) for n in range(1, 13)}
    at = {int(n): p[0][:2] for n, p in pads.items()}
    for n in range(1, 7):
        assert at[n + 6] == (at[n][0] - 2.54, at[n][1])   # Pin 7 below pin 1, in the row at the board edge
        assert n == 1 or at[n][1] == pytest.approx(at[n - 1][1] + 2.54)
    # Looking at the pins of the module (from -x towards +x, top side up), pin 1 is on the left. On the top
    # side with y down, that is the smallest y.
    assert at[1][1] == min(y for _, y in at.values())
    s = board.build()
    for pmod, net in ((5, "GND"), (11, "GND"), (6, "+3V3"), (12, "+3V3")):
        assert _net_of(s, "J1", str(pmod)) == net


def test_transceiver_pins_follow_the_te_specification() -> None:
    # TE 114-18997 section 4.1; the gain resistor as in the MOST application note, Fig. 3-1
    s = board.build()
    expected = {"1": "TXD", "2": "GND", "3": "+3V3_TX", "4": "TX_GAIN",
                "5": "+3V3_RX", "6": "GND", "7": "STATUS_RAW", "8": "RXD", "SH": "GND"}
    assert {pin: _net_of(s, "U1", pin) for pin in expected} == expected
    assert {_net_of(s, "R8", "1"), _net_of(s, "R8", "2")} == {"+3V3_TX", "TX_GAIN"}


def _pads(text: str | None = None) -> dict[str, list[tuple[float, float, float, float]]]:
    """Pads of a generated footprint, by default the transceiver: name -> (x, y, copper diameter, hole diameter)."""
    pads: dict[str, list[tuple[float, float, float, float]]] = {}
    for p in sheet.sub(sheet.parse(text or footprint.transceiver()), "pad"):
        x, y = map(float, sheet.sub(p, "at")[0][1:3])
        size, drill = float(sheet.sub(p, "size")[0][1]), float(sheet.sub(p, "drill")[0][1])
        pads.setdefault(str(p[1]), []).append((x, y, size, drill))
    return pads


def test_transceiver_footprint_has_the_dimensions_of_the_drawing() -> None:
    # TE C-2141577 revision B2, sheet 2, section C-C
    pads = _pads()
    pins = [pads[str(n)][0] for n in range(1, 9)]
    pitch = [round(b[1] - a[1], 3) for a, b in zip(pins, pins[1:])]
    assert pitch == [2.54, 2.54, 2.54, 3.86, 2.54, 2.54, 2.54]
    peg, second = pads[""]
    assert {round(p[0] - peg[0], 3) for p in pins} == {6.07}
    assert (round(second[0] - peg[0], 3), round(second[1] - peg[1], 3)) == (-11.4, 13.7)
    shield = sorted((round(x - peg[0], 3), round(y - peg[1] - 7.6, 3)) for x, y, _, _ in pads["SH"])
    assert shield == [(-9.31, -10.85), (-9.31, 12.85), (3.45, 0), (5.2, 12.85), (8.15, -7.01), (8.15, 4.47)]
    # In the drawing, the level of G4 runs through pin 2 and the level of G2 through pin 6
    assert pins[1][1] - peg[1] == pytest.approx(7.6 - 7.01)
    assert pins[5][1] - peg[1] == pytest.approx(7.6 + 4.47)


def test_transceiver_footprint_is_not_mirrored() -> None:
    # TE 114-18997 p. 6: facing the plug opening with the pins down, pin 1 is on the left. So on the
    # top side of the board, walking from pin 1 to pin 8 with the plug on the right-hand side.
    pads = _pads()
    pin1, pin8, plug = pads["1"][0], pads["8"][0], pads[""][1]
    along = (pin8[0] - pin1[0], pin8[1] - pin1[1])
    to_plug = (plug[0] - pin1[0], plug[1] - pin1[1])
    # KiCad's y axis points down, so a positive cross product means "to the right"
    assert along[0] * to_plug[1] - along[1] * to_plug[0] > 0


def test_transceiver_holes_accept_the_position_tolerance_of_the_pins() -> None:
    def largest_offset(width: float, depth: float, hole: float) -> float:
        d = 0.0
        while math.hypot(width / 2 + d, depth / 2 + d) <= hole / 2:
            d += 0.001
        return d

    pads = _pads()
    for n in range(1, 9):
        assert largest_offset(0.30, 0.55, pads[str(n)][0][3]) >= 0.2
    posts = [p for p in pads["SH"] if p[0] > 0]
    assert len(posts) == 4 and all(largest_offset(0.45, 1.05, p[3]) >= 0.2 for p in posts)
    assert [p[3] for p in pads["SH"] if p[0] < 0] == [1.8, 1.8]
    # The pegs are rigid. The first one is the reference, the second may be 0.25 mm off in x and in y.
    assert pads[""][0][3] >= 2.05
    assert pads[""][1][3] >= 2.05 + 2 * math.hypot(0.25, 0.25)
    for members in pads.values():
        for _, _, size, hole in members:
            assert size == hole or size - hole >= 0.5


def test_every_pin_of_the_transceiver_symbol_has_a_pad() -> None:
    s = board.build()
    assert set(_pads()) - {""} == set(s.pins["U1"])
    assert next(p for p in s.bom if p["ref"] == "U1")["footprint"] == f"or25:{footprint.TRANSCEIVER}"


# Pin -> net, from the data sheets of the parts. Written here a second time on purpose: ERC and the
# netlist check cannot see that two signals are swapped.
CONNECTIONS = {
    "U2": {"1": "+3V3_CLK", "2": "XA", "3": "XB", "4": "I2C_SCL", "5": "I2C_SDA",
           "6": "CLK2", "7": "+3V3_CLK", "8": "GND", "9": "CLK1", "10": "CLK0"},
    "U3": {"2": "RX_IN", "3": "GND", "4": "RX_BUF", "5": "+3V3"},
    "U4": {"2": "FOT_TX", "3": "GND", "4": "TX_BUF", "5": "+3V3"},
    "U5": {"1": "FOT_TX", "2": "CLK_RETIME", "3": "GND", "4": "TX_FF", "5": "+3V3"},
    "Y1": {"1": "XA", "2": "GND", "3": "XB", "4": "GND"},
    "C14": {"1": "+3V3", "2": "GND"},
    "J2": {"1": "CAP_RX", "2": "GND", "3": "FOT_STATUS", "4": "GND", "5": "RX_TEST", "6": "+3V3"},
}
TWO_PIN_PARTS = {
    "R1": {"RXD", "RX_IN"}, "R2": {"RX_BUF", "FOT_RX"}, "R3": {"RX_BUF", "CAP_RX"},
    "R4": {"STATUS_RAW", "FOT_STATUS"}, "R5": {"FOT_TX", "GND"}, "R6": {"TX_BUF", "TXD"},
    "R7": {"TX_FF", "TXD"}, "R9": {"CLK0", "CLK_REF"}, "R10": {"CLK1", "CLK_RETIME"},
    "R11": {"+3V3_CLK", "I2C_SCL"}, "R12": {"+3V3_CLK", "I2C_SDA"},
    "L1": {"+3V3", "+3V3_TX"}, "L2": {"+3V3", "+3V3_RX"},
    "R13": {"+3V3", "CLK_FEED"}, "FB1": {"CLK_FEED", "+3V3_CLK"},
    "C1": {"+3V3", "GND"}, "C2": {"+3V3_TX", "GND"}, "C3": {"+3V3_TX", "GND"}, "C4": {"+3V3_RX", "GND"},
    "C5": {"+3V3_RX", "GND"}, "C6": {"+3V3", "GND"}, "C7": {"+3V3", "GND"}, "C8": {"+3V3", "GND"},
    "C9": {"+3V3_CLK", "GND"}, "C10": {"+3V3_CLK", "GND"}, "C13": {"+3V3_CLK", "GND"},
    "C11": {"XA", "GND"}, "C12": {"XB", "GND"},
}


def test_every_part_is_connected_as_its_data_sheet_requires() -> None:
    s = board.build()
    for ref, pins in CONNECTIONS.items():
        assert {pin: _net_of(s, ref, pin) for pin in s.pins[ref]} == pins, ref
    for ref, nets in TWO_PIN_PARTS.items():
        assert {_net_of(s, ref, "1"), _net_of(s, ref, "2")} == nets, ref
    tested = set(CONNECTIONS) | set(TWO_PIN_PARTS) | {"U1", "R8", "J1"}
    assert {p["ref"] for p in s.bom if not p["ref"].startswith("TP")} == tested


def test_only_the_optional_parts_are_unfitted() -> None:
    assert {p["ref"] for p in board.build().bom if p["dnp"]} == {"C8", "C11", "C12", "R7", "R10", "U5"}


def test_gain_resistor_stays_in_the_allowed_range() -> None:
    value = next(p["value"] for p in board.build().bom if p["ref"] == "R8")
    kohm, percent = map(float, value.removesuffix("%").split("k "))
    assert 13.5 <= kohm * (1 - percent / 100) and kohm * (1 + percent / 100) <= 33


def test_pins_outside_pmod2_match_the_icesugar_schematic() -> None:
    lines = [line.split("#")[0].split() for line in PCF.splitlines()]
    pins = {w[1]: int(w[2]) for w in lines if w and w[0] == "set_io"}
    assert {k: v for k, v in pins.items() if v not in board.ICESUGAR_PMOD2.values()} == {
        "hspi_cs_n": 21, "hspi_sck": 20, "hspi_mosi": 19, "hspi_miso": 18, "hspi_irq_n": 47,
        "i2s_lrclk": 34, "i2s_sdout": 31, "i2s_sdin": 27, "i2s_bclk": 25, "i2s_mclk": 26,
        "led_red_n": 40, "led_green_n": 41, "uart_tx": 6, "uart_rx": 4}
    assert {w[1]: w[2] for w in lines if w and w[0] == "set_frequency"} == {"clk_ref": "24.576", "hspi_sck": "25"}


@pytest.mark.parametrize("line", ["  set_io foo 38", "set_io -nowarn foo 38", "set_io fot_rx 12", "set_io foo 21"])
def test_a_further_pin_constraint_is_reported(line: str) -> None:
    assert board.check_pcf(board.build(), PCF + line + "\n") != []


@pytest.mark.parametrize("rule", board.LIMITS)
def test_a_weaker_board_rule_is_reported(rule: str) -> None:
    def check(rules: dict[str, float]) -> list[str]:
        return board.check_project(json.dumps({"board": {"design_settings": {"rules": rules}}}))

    assert check(board.LIMITS) == []
    assert len(check(board.LIMITS | {rule: board.LIMITS[rule] - 0.01})) == 1
    assert len(check({name: limit for name, limit in board.LIMITS.items() if name != rule})) == 1


PCB = (HW / "kicad" / "openring25.kicad_pcb").read_text(encoding="utf-8")


def _change_plane(change) -> str:
    """The board after a change to the ground plane on In1.Cu."""
    pcb = sheet.parse(PCB)
    plane = next(z for z in sheet.sub(pcb, "zone") if sheet.sub(z, "layer")[0][1] == "In1.Cu")
    change(pcb, plane)
    return sheet.dump(pcb)


def test_the_ground_plane_is_whole() -> None:
    assert board.check_board(PCB) == []
    assert board.check_board(_change_plane(lambda pcb, plane: None)) == []


def _box(x1: float, y1: float, x2: float, y2: float) -> list:
    return ["pts", *(["xy", str(x), str(y)] for x, y in ((x1, y1), (x2, y1), (x2, y2), (x1, y2)))]


IN1 = ["layer", sheet.Q("In1.Cu")]
# Board outline on the page: x 95.7 to 155.9, y 80.6 to 107.6
SLOT = ["zone", IN1, ["keepout", ["copperpour", "not_allowed"]], ["polygon", _box(130, 80, 130.6, 106)]]
FOREIGN = {
    "track": ["segment", ["start", "100", "100"], ["end", "110", "100"], IN1],
    "line": ["gr_line", ["start", "130", "82"], ["end", "130", "106"], IN1],
    "text": ["gr_text", sheet.Q("x"), ["at", "110", "95"], IN1],
    "slot": SLOT,
    "slot on all layers": ["zone", ["layers", sheet.Q("*.Cu")], *SLOT[2:]],
    "slot in a footprint": ["footprint", sheet.Q("x"), ["layer", sheet.Q("F.Cu")], SLOT],
}


@pytest.mark.parametrize("item", FOREIGN.values(), ids=FOREIGN)
def test_anything_else_on_the_ground_layer_is_reported(item: list) -> None:
    assert len(board.check_board(_change_plane(lambda pcb, plane: pcb.append(item)))) == 1


def test_a_damaged_ground_plane_is_reported() -> None:
    def fill(plane) -> list:
        return sheet.sub(plane, "filled_polygon")[0]

    def replace(area: list, points: list) -> None:
        area[:] = [x for x in area if x[0] != "pts"] + [points]

    def three_quarters(pcb, plane) -> None:
        replace(fill(plane), _box(96, 81, 141, 107.3))

    def short_outline(pcb, plane) -> None:
        replace(sheet.sub(plane, "polygon")[0], _box(96, 80.9, 151.5, 107.3))

    def other_net(pcb, plane) -> None:
        sheet.sub(plane, "net_name")[0][1] = sheet.Q("+3V3")

    for change in (three_quarters, short_outline, other_net, lambda pcb, plane: plane.append(fill(plane)),
                   lambda pcb, plane: plane.remove(fill(plane)), lambda pcb, plane: pcb.remove(plane)):
        assert board.check_board(_change_plane(change)) != []


def test_valid_ways_to_draw_the_board_are_accepted() -> None:
    def change(pcb, plane) -> None:
        track = next(t for t in sheet.sub(pcb, "segment") if sheet.sub(t, "layer")[0][1] == "F.Cu")
        sheet.sub(track, "layer")[0][:] = ["layers", sheet.Q("F.Cu"), sheet.Q("F.Mask")]
        pcb[:] = [x for x in pcb if not (x[0] == "gr_line" and sheet.sub(x, "layer")[0][1] == "Edge.Cuts")]
        pcb.append(["gr_poly", _box(95.7, 80.6, 155.9, 107.6), ["layer", sheet.Q("Edge.Cuts")]])

    assert board.check_board(_change_plane(change)) == []


def test_a_board_without_outline_is_reported() -> None:
    assert board.check_board("(kicad_pcb)") == ["the board has no outline"]


def test_an_unfilled_copper_area_is_reported() -> None:
    pcb = sheet.parse(PCB)
    zone = next(z for z in sheet.sub(pcb, "zone") if sheet.sub(z, "layer")[0][1] == "F.Cu")
    zone[:] = [x for x in zone if x[0] != "filled_polygon"]
    assert len(board.check_board(sheet.dump(pcb))) == 1


def test_board_rules_cannot_be_bypassed(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(board, "OUT", tmp_path)
    assert board.main([]) == 0
    assert board.main(["--check"]) == 0
    pcb = tmp_path / "openring25.kicad_pcb"
    pcb.write_text(PCB, encoding="utf-8")
    assert board.main(["--check"]) == 1   # the board exists, but the project file has no limits for it
    project = (HW / "kicad" / "openring25.kicad_pro").read_text(encoding="utf-8")
    (tmp_path / "openring25.kicad_pro").write_text(project, encoding="utf-8")
    assert board.main(["--check"]) == 0
    pcb.write_text(_change_plane(lambda parsed, plane: parsed.remove(plane)), encoding="utf-8")
    assert board.main(["--check"]) == 1
    pcb.write_text(PCB, encoding="utf-8")
    assert board.main(["--check"]) == 0
    (tmp_path / "openring25.kicad_dru").write_text("(version 1)")
    assert board.main(["--check"]) == 1


def test_board_settings_survive_the_generator(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(board, "OUT", tmp_path)
    assert board.main([]) == 0
    project = tmp_path / "openring25.kicad_pro"
    settings = '{"board": {"design_settings": {"rules": ' + json.dumps(board.LIMITS) + ', "drc_exclusions": %s,' \
               ' "rule_severities": {"%s": "ignore"}}}}'
    project.write_text(settings % ("[]", "missing_courtyard"))
    assert board.main([]) == 0
    assert "0.15" in project.read_text()
    assert board.main(["--check"]) == 0
    project.write_text(settings % ("[]", "clearance"))
    assert board.main(["--check"]) == 1
    project.write_text(settings % ('["x"]', "missing_courtyard"))
    assert board.main(["--check"]) == 1
    pin_map = [[int(level) for level in row] for row in board.PIN_MAP]
    project.write_text(json.dumps({"erc": {"pin_map": pin_map}}))
    assert board.main(["--check"]) == 0
    pin_map[1][1] = 0  # Two outputs tied together
    project.write_text(json.dumps({"erc": {"pin_map": pin_map}}))
    assert board.main(["--check"]) == 1


def test_check_and_netlist_work_together(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(board, "OUT", tmp_path)
    assert board.main([]) == 0
    netlist = tmp_path / "n.net"
    netlist.write_text(_export(board.build().nets))
    assert board.main(["--check", "--netlist", str(netlist)]) == 0
    (tmp_path / "bom.csv").write_text("edited\n")
    assert board.main(["--check", "--netlist", str(netlist)]) == 1


def test_a_footprint_with_other_pads_is_reported(tmp_path: pathlib.Path) -> None:
    s = board.build()
    for part in s.bom:
        lib, name = part["footprint"].split(":")
        pads = set(s.pins[part["ref"]]) | board.UNUSED_PADS.get(part["ref"], set())
        (tmp_path / f"{lib}.pretty").mkdir(exist_ok=True)
        (tmp_path / f"{lib}.pretty" / f"{name}.kicad_mod").write_text(
            "(footprint x" + "".join(f'(pad "{p}" smd rect)' for p in pads) + ")")
    assert board.check_footprints(s, tmp_path) == []
    (tmp_path / "Package_SO.pretty" / "MSOP-10_3x3mm_P0.5mm.kicad_mod").write_text('(footprint x (pad "1" smd rect))')
    assert [e[:3] for e in board.check_footprints(s, tmp_path)] == ["U2:"]


def test_a_pin_without_a_connection_is_an_error() -> None:
    s = sheet.Sheet("t", "t", symbols.SYMBOLS)
    s.place("R", "R1", 50.8, 50.8, "1k")
    s.label("A", "R1", "1")
    with pytest.raises(ValueError, match=r"R1\.2"):
        s.schematic()


def test_parts_drawn_on_top_of_each_other_are_an_error() -> None:
    s = sheet.Sheet("t", "t", symbols.SYMBOLS)
    s.place("R", "R1", 50.8, 50.8, "1k")
    with pytest.raises(ValueError, match="on top of R1"):
        s.place("C", "C1", 50.8, 55.88, "1u")
    s.place("SI5351A_MSOP10", "U1", 101.6, 50.8)
    with pytest.raises(ValueError, match="on top of U1"):
        s.place("R", "R2", 109.22, 48.26, "1k", rot=90)


def test_a_wire_that_ends_on_another_net_is_an_error() -> None:
    s = sheet.Sheet("t", "t", symbols.SYMBOLS)
    s.place("R", "R1", 50.8, 50.8, "1k", rot=90)
    s.place("TESTPOINT", "TP1", 58.42, 48.26, "T")
    s.label("A", "R1", "1")
    s.label("B", "R1", "2", 7.62)
    s.label("C", "TP1", "1", 2.54)
    with pytest.raises(ValueError, match="ends on the wire of"):
        s.schematic()

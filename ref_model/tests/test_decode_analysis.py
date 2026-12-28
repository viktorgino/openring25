# SPDX-License-Identifier: MIT
"""or25_decode: answers to the open questions, specs/capture_analysis.md sections 4 to 6."""

from __future__ import annotations

import random
import struct
from pathlib import Path

import pytest
from recordings import CLEAN, Line, Ring

from or25_decode import Analysis, Verdict, analyse, find_crc, find_frames
from or25_decode.__main__ import main
from or25_decode.line import UiPiece
from or25_ref import (
    CaptureFilter,
    ControlWireProfile,
    Crc16Params,
    FrameWireProfile,
    Or25ControlBlock,
    Or25FrameLockFsm,
    block_record,
    capture_record,
)

LSB = FrameWireProfile(msb_first=False, parity_covers_bd=False)
ARC = Crc16Params(0x8005, 0x0000, True, True, 0x0000)
REFLECTED = Crc16Params(0x1021, 0xFFFF, True, True, 0xFFFF)
STRANGE = Crc16Params(0x3D65, 0x1234, False, True, 0x0000)


def study_uis(uis: str) -> Analysis:
    return analyse(list(find_frames([UiPiece(0.0, 1 / (44_100 * 1024), uis, True)])))


def study(ring: Ring, *, start: int = 32, frames: int = 640) -> Analysis:
    return study_uis((ring.frames(start, bd=4) if start else "") + ring.frames(frames))


def finding(analysis: Analysis, number: int):
    return next(finding for finding in analysis.findings if finding.question.startswith(f"{number},"))


@pytest.mark.parametrize(
    ("profile", "control"),
    [
        (FrameWireProfile(), ControlWireProfile()),
        (FrameWireProfile(), ControlWireProfile(crc=ARC, crc_first_byte=4)),
        (FrameWireProfile(msb_first=False), ControlWireProfile(crc=ARC, crc_first_byte=4)),
        (FrameWireProfile(parity_covers_bd=False), ControlWireProfile(crc=REFLECTED, crc_first_byte=8)),
        (LSB, ControlWireProfile()),
        (LSB, ControlWireProfile(crc=STRANGE, crc_first_byte=5)),
    ],
)
def test_the_profile_of_an_unknown_ring_is_found(profile: FrameWireProfile, control: ControlWireProfile) -> None:
    analysis = study(Ring(frame_profile=profile, control_profile=control))
    assert [finding(analysis, k).verdict for k in (2, 3, 4)] == [Verdict.SETTLED] * 3
    assert analysis.frame_profile == profile
    assert analysis.control_profile == control
    assert len(analysis.blocks) >= 40 and not any(block.error_mask for block in analysis.blocks)
    assert [bits for _, bits in analysis.boundary_changes] == ([0b0100, 0b1011] if profile.msb_first else [0b0010, 0b1101])


@pytest.mark.parametrize("profile", [FrameWireProfile(), LSB])
def test_without_a_start_the_addresses_tell_the_bit_order(profile: FrameWireProfile) -> None:
    analysis = study(Ring(frame_profile=profile, bd=15), start=0)
    assert finding(analysis, 2).verdict is Verdict.SETTLED
    assert analysis.frame_profile.msb_first == profile.msb_first
    # 1111 says nothing about the parity rule
    assert finding(analysis, 3).verdict is Verdict.OPEN
    assert "start from dark" in finding(analysis, 3).answer


def test_addresses_that_read_the_same_both_ways_settle_no_byte_order() -> None:
    analysis = study(Ring(nodes=(0x0101,), targets=(0x0101,)))
    assert finding(analysis, 2).verdict is Verdict.SETTLED  # the bit order, by the start
    assert finding(analysis, 2).answer.endswith("The byte order is open.")
    without_start = study(Ring(nodes=(0x0101,), targets=(0x0101,), bd=15), start=0)
    assert finding(without_start, 2).verdict is Verdict.OPEN


def test_blocks_begin_at_the_block_preamble() -> None:
    uis = Ring().frames(48)
    content = [block.content for block in study_uis(uis).blocks]
    assert len(content) == 2
    assert [block.content for block in study_uis(uis[1024 * 5 :]).blocks] == content[1:]
    # One other preamble alone can be an error
    assert study_uis(uis[: 1024 * 18]).blocks == []


def test_a_short_recording_settles_nothing_else() -> None:
    analysis = study(Ring(bd=15), start=0, frames=96)
    assert {finding.verdict for finding in analysis.findings} <= {Verdict.OPEN, Verdict.HINT}
    assert analysis.frame_profile == FrameWireProfile() and analysis.control_profile == ControlWireProfile()


def test_contradicting_evidence_settles_nothing() -> None:
    ring = Ring(frame_profile=LSB)
    analysis = study_uis(ring.frames(32, bd=2) + ring.frames(640))  # 2 with the least bit first looks like 4
    assert finding(analysis, 2).verdict is Verdict.OPEN
    assert "do not agree" in finding(analysis, 2).answer


def test_random_blocks_have_no_crc() -> None:
    rng = random.Random(5)
    assert find_crc([rng.randbytes(32) for _ in range(300)]) == []
    assert find_crc([rng.randbytes(32) for _ in range(7)]) == []


def test_the_crc_is_found_among_damaged_blocks() -> None:
    rng = random.Random(6)
    blocks = []
    for k in range(200):
        block = Or25ControlBlock(0x0100, 0x0101, 0, rng.randbytes(17), arbitration=rng.randbytes(4)).pack()
        blocks.append(rng.randbytes(32) if k % 5 == 0 else block)
    result, = find_crc(blocks)
    assert (result.poly, result.first_byte, result.good, result.total) == (0x1021, 0, 160, 200)
    assert result.parameters(True) == ([Crc16Params()], False)


def test_all_first_bytes_that_fit_are_named() -> None:
    analysis = study(Ring(control_profile=ControlWireProfile(crc_first_byte=4), fixed_arbitration=b"\1\2\3\4"))
    answer = finding(analysis, 4)
    assert answer.verdict is Verdict.SETTLED
    assert "one of 0, 1, 2, 3, 4" in answer.answer
    assert analysis.control_profile == ControlWireProfile(crc_first_byte=4)  # the one with a common initial value


def test_swapped_crc_bytes_are_reported() -> None:
    analysis = study(Ring(swap_crc=True))
    lines = "\n".join(finding(analysis, 4).evidence)
    assert "reflected input False, output False, final XOR 0x0000, low byte first" in lines and "cannot use this CRC" in lines
    assert analysis.control_profile == ControlWireProfile()


def test_super_blocks_and_new_preambles_are_shown() -> None:
    analysis = study(Ring(super_block_preamble="11101100"), start=0, frames=64 * 16 * 3)
    assert finding(analysis, 1).verdict is Verdict.HINT
    assert "11101100" in finding(analysis, 1).answer
    assert any("11101100" in line and "1024 (2 times)" in line for line in finding(analysis, 1).evidence)
    assert finding(analysis, 7).answer == "Blocks 0, 1 of 64 never carry a message"
    assert finding(analysis, 7).evidence[-1] == "Other preambles came in blocks 0"
    assert "Wire bit 504: 1 in 3070 of 3070 (100.0 %) frames, 0 changes" in finding(analysis, 8).evidence


# ---- Command line ----


def write_saleae(path: Path, edges: list[float]) -> Path:
    head = struct.pack("<8siiIddQ", b"<SALEAE>", 0, 0, 0, 0.0, 1.0, len(edges))
    path.write_bytes(head + struct.pack(f"<{len(edges)}d", *edges))
    return path


def test_the_program_writes_a_report_and_a_pcap_file(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    ring = Ring(frame_profile=LSB, control_profile=ControlWireProfile(crc=ARC))
    recording = write_saleae(tmp_path / "ring.bin", Line().edges(ring.frames(32, bd=4) + ring.frames(320)))
    assert main([str(recording), "--pcap", str(tmp_path / "ring.pcap")]) == 0
    text = capsys.readouterr().out
    assert "Frame rate 44.1 kHz, +120 ppm" in text
    assert "2, bit and byte order: SETTLED" in text and "0x8005" in text and "msb_first=False" in text

    # The file must hold what the reference model makes of the same ring in the assumed profile
    plain = Ring(control_profile=ControlWireProfile(crc=ARC))
    uis = plain.frames(32, bd=4) + plain.frames(320)
    outputs = Or25FrameLockFsm(k_lock=1).push_uis([0, *map(int, uis)])
    wanted = [capture_record(out, k + 1, CaptureFilter(True, True, True)) for k, out in enumerate(outputs)]
    data = (tmp_path / "ring.pcap").read_bytes()
    assert data[:24] == struct.pack(">IHHIIII", 0xA1B2C3D4, 2, 4, 0, 0, 256, 147)
    frames, blocks, place, last, before = [], [], 24, 0.0, []
    while place < len(data):
        seconds, micros, size, _ = struct.unpack_from(">IIII", data, place)
        assert seconds + micros * 1e-6 >= last
        last = seconds + micros * 1e-6
        _, kind, parts, _, *words = struct.unpack_from(f">4B{size // 4 - 1}I", data, place + 16)
        assert parts == (7 if kind == 1 else 0)
        (frames if kind == 1 else blocks).append(words)
        if kind == 2:
            before.append(len(frames))
        place += 16 + size
    # A block comes after its last frame
    assert all(count - 16 * k in (16, 17) for k, count in enumerate(before))
    # The model starts one frame later
    assert len(frames) == 350
    assert frames[1:] == wanted[: len(frames) - 1]
    assert len(blocks) == 21 and all(words[0] >> 27 == 8 for words in blocks)
    first = b"".join(bytes(out.frame.control_slice) for out in outputs[31:47])
    assert blocks[2] == block_record(first, 0, True, 2)


def test_the_number_of_frames_can_be_limited(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    recording = write_saleae(tmp_path / "ring.bin", CLEAN.edges(Ring().frames(64)))
    assert main([str(recording), "-n", "20"]) == 0
    assert "20 frames, 0 with line code errors" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("edges", "message"),
    [([], "No signal"), ([k / 45_158_400 for k in range(5000)], "no frames")],
)
def test_unusable_recordings_end_with_a_message(
    edges: list[float], message: str, tmp_path: Path, capsys: pytest.CaptureFixture
) -> None:
    assert main([str(write_saleae(tmp_path / "a.bin", edges))]) == 1
    assert message in capsys.readouterr().err
    assert main([str(tmp_path / "missing.bin")]) == 1

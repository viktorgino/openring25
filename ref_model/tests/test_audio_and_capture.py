# SPDX-License-Identifier: MIT
"""Tests for audio slot routing, the frame buffer and the records for the host."""

from __future__ import annotations

import pytest

from or25_ref import (
    CaptureFilter,
    FrameControlStatus,
    FrameLockOutput,
    FrameLockState,
    Or25Frame,
    Or25FrameBuffer,
    PreambleType,
    SlotMap,
    block_record,
    capture_record,
    extract_slots,
    place_slots,
)

PAYLOAD = bytes(range(1, 61))  # the value of each byte is its number in the frame


def test_a_slot_is_filled_from_the_top() -> None:
    assert SlotMap(5, 2).extract(PAYLOAD, 6) == 0x05060000
    assert SlotMap(5, 3).extract(PAYLOAD, 6) == 0x05060700
    assert SlotMap(5, 2, lsb_first=True).extract(PAYLOAD, 6) == 0x06050000
    assert SlotMap(1, 1).extract(PAYLOAD, 6) == 0x01000000


def test_a_slot_outside_the_streaming_part_is_silent() -> None:
    assert SlotMap(23, 2).extract(PAYLOAD, 6) == 0x17180000
    for bad in (SlotMap(24, 2), SlotMap(0, 2), SlotMap(25, 1), SlotMap(63, 4)):
        assert bad.extract(PAYLOAD, 6) == 0
        assert bad.place(0xFFFFFFFF, 6) == {}
    assert SlotMap(1, 2).extract(PAYLOAD, 5) == 0
    assert SlotMap(57, 4).extract(PAYLOAD, 15) == 0x393A3B3C


@pytest.mark.parametrize("lsb_first", [False, True])
@pytest.mark.parametrize("size", [1, 2, 3, 4])
def test_place_is_the_inverse_of_extract(size: int, lsb_first: bool) -> None:
    slot_map = SlotMap(9, size, lsb_first)
    word = 0xA1B2C3D4 & (0xFFFFFFFF << (32 - 8 * size)) & 0xFFFFFFFF
    payload = bytearray(60)
    for number, value in slot_map.place(0xA1B2C3D4, 7).items():
        payload[number - 1] = value
    assert slot_map.extract(bytes(payload), 7) == word
    assert sum(1 for b in payload if b) == size


def test_the_higher_slot_wins_where_two_overlap() -> None:
    placed = place_slots([0x11223344, 0x55667788], [SlotMap(1, 4), SlotMap(3, 2)], 6)
    assert placed == {1: 0x11, 2: 0x22, 3: 0x55, 4: 0x66}


def test_slot_map_rejects_bad_values() -> None:
    for args in ((64, 2), (-1, 2), (1, 0), (1, 5)):
        with pytest.raises(ValueError):
            SlotMap(*args)


def _frame(n: int) -> bytes:
    return bytes([n]) * 60


def test_the_buffer_starts_with_two_frames_and_keeps_the_order() -> None:
    buffer = Or25FrameBuffer()
    buffer.push_frame(_frame(1), 6)
    assert buffer.tick(6) is None
    buffer.push_frame(_frame(2), 6)
    assert buffer.tick(6) == _frame(1)
    buffer.push_frame(_frame(3), 6)
    assert [buffer.tick(6), buffer.tick(6)] == [_frame(2), _frame(3)]
    assert buffer.tick(6) is None and buffer.underflow_count == 1
    buffer.push_frame(_frame(4), 6)
    assert buffer.tick(6) is None  # it fills up again
    assert extract_slots(None, [SlotMap(1)], 6) == [0]
    assert extract_slots(_frame(7), [SlotMap(1)], None) == [0]
    assert extract_slots(_frame(7), [SlotMap(1), SlotMap()], 6) == [0x07070000, 0]


def test_overflow_restarts_the_buffer() -> None:
    buffer = Or25FrameBuffer()
    for n in range(1, 6):
        buffer.push_frame(_frame(n), 6)
    assert buffer.overflow_count == 1
    assert buffer.tick(6) is None
    buffer.push_frame(_frame(6), 6)
    assert buffer.tick(6) == _frame(5)


def test_a_damaged_frame_is_replaced_once() -> None:
    buffer = Or25FrameBuffer()
    for payload in (_frame(1), None, None, _frame(4)):
        buffer.push_frame(payload, 6)
    assert [buffer.tick(6) for _ in range(4)] == [_frame(1), _frame(1), None, _frame(4)]


@pytest.mark.parametrize("bd", [None, 0, 5])
def test_no_valid_boundary_descriptor_empties_the_buffer(bd: int | None) -> None:
    for action in ("push", "tick"):
        buffer = Or25FrameBuffer()
        for n in range(1, 4):
            buffer.push_frame(_frame(n), 6)
        assert buffer.tick(6) == _frame(1)
        if action == "push":
            buffer.push_frame(_frame(9), bd)
        else:
            assert buffer.tick(bd) is None
        assert buffer.tick(6) is None and buffer.underflow_count == 0
    with pytest.raises(ValueError):
        buffer.push_frame(b"short", 6)


def _output(bd: int, **changes: object) -> FrameLockOutput:
    if bd >= 6:
        parts = {"sync_payload": PAYLOAD[: 4 * bd], "async_payload": PAYLOAD[4 * bd :]}
    else:
        parts = {"sync_payload": b"", "async_payload": b"", "unsplit_payload": PAYLOAD}
    frame = Or25Frame(
        preamble=PreambleType.FRAME,
        boundary_descriptor=bd,
        **parts,
        control_slice=b"\xc0\xc1",
        status=FrameControlStatus.from_u7(0x55),
    )
    values = dict(frame=frame, preamble_type=PreambleType.FRAME, preamble_ok=True, bmc_ok=True,
                  parity_ok=True, state=FrameLockState.LOCKED, frame_locked=True)
    return FrameLockOutput(**{**values, **changes})


def test_a_capture_record_holds_the_selected_parts() -> None:
    everything = capture_record(_output(14), 0x1FE, CaptureFilter(True, True, True))
    assert everything[0] == (16 << 27) | (3 << 25) | (2 << 22) | (14 << 16) | (0x55 << 9) | 0xFE
    assert everything[1] == 0xC0C10000
    assert everything[2] == 0x01020304 and everything[16] == 0x393A3B3C
    packet = capture_record(_output(14), 0, CaptureFilter(packet=True))
    assert packet[1:] == [0x393A3B3C] and packet[0] >> 27 == 1
    streaming = capture_record(_output(6), 0, CaptureFilter(streaming=True))
    assert len(streaming) == 7 and streaming[-1] == 0x15161718


def test_capture_of_unsplit_damaged_and_missing_frames() -> None:
    assert len(capture_record(_output(4), 0, CaptureFilter(packet=True))) == 16
    assert len(capture_record(_output(4), 0, CaptureFilter(control=True))) == 2
    damaged = _output(6, frame=None, bmc_ok=False, parity_ok=False, preamble_type=None)
    assert capture_record(damaged, 7, CaptureFilter(True, True, True)) == [7]
    assert capture_record(_output(6), 0, CaptureFilter()) == []
    lost = _output(6, frame=None, frame_locked=False, state=FrameLockState.UNLOCKED)
    assert capture_record(lost, 0, CaptureFilter(True, True, True)) == []


def test_a_block_record() -> None:
    record = block_record(bytes(range(32)), 0x8001, True, 0x401)
    assert record[0] == (8 << 27) | (1 << 26) | (1 << 16) | 0x8001
    assert record[1] == 0x00010203 and record[8] == 0x1C1D1E1F and len(record) == 9

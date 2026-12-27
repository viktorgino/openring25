# SPDX-License-Identifier: Apache-2.0
"""or25_capture against capture_record. specs/gateware.md section 5.6."""

from __future__ import annotations

import random
from collections.abc import Sequence

import cocotb
from or25_channels import RESET, Player, collect_records, match_records
from or25_sim import run
from or25_stim import PORT_TO_MODEL, PRE_FRAME, PRE_NONE, make_frame

from or25_ref import FRAME_BYTES, FRAME_UIS, CaptureFilter, FrameLockOutput, FrameLockState, capture_record

INPUTS = {
    "rst": 1, "run_streaming": 1, "run_packet": 1, "run_control": 1, "byte_valid": 1, "byte_idx": 6,
    "byte_data": 8, "frame_end": 1, "frame_pre": 2, "frame_bmc_ok": 1, "frame_parity_ok": 1,
    "frame_bd": 4, "lost": 1,
}
OUTPUTS = {"rec_valid": 1, "rec_commit": 1, "rec_abort": 1, "rec_data": 32, "rec_header": 32}
RECORD_LIMIT = 500
HOLD = 2  # settings are right so many cycles around byte 0, and wrong at all other times
RELOCK = 700  # cycles without frames after a loss of lock. In reality at least three frames.
FILTERS = [CaptureFilter(bool(n & 4), bool(n & 2), bool(n & 1)) for n in range(8)]


class Frames:
    """Frames as or25_frame_lock delivers them, with the record that belongs to each."""

    def __init__(self, dut, rng: random.Random, length: int) -> None:
        self.player = Player(dut, INPUTS, OUTPUTS)
        self.stimulus = self.player.stimulus(length)
        self.rng = rng
        self.cycle = RESET + 5  # start of the next frame
        self.sequence = 0
        self.events: list[tuple[int, list[list[int]]]] = []

    def _settings(self, cycle: int, selected: CaptureFilter) -> None:
        for offset in range(-HOLD, HOLD + 1):
            self.stimulus.pulse(
                cycle + offset, run_streaming=int(selected.streaming),
                run_packet=int(selected.packet), run_control=int(selected.control),
            )

    def frame(
        self, selected: CaptureFilter, bd: int, *, pre: int = PRE_FRAME, bad_from: int | None = None,
        parity_ok: bool = True, first: int = 0, lost: int | None = None,
    ) -> None:
        """One frame and its frame_end.

        bad_from: byte with a line code error. This byte and all after it have any value.
        first: number of the first byte that is reported. lost: cycle of a loss of lock, relative to
        the start of the frame. It ends the frame if it comes before the last byte.
        """
        rng, start = self.rng, self.cycle
        length = rng.randint(FRAME_UIS - 30, FRAME_UIS + 30)
        data, status = rng.randbytes(62), rng.getrandbits(7)
        # The parity bit is not in the record
        values = bytearray([bd, *data, status << 1 | rng.getrandbits(1)])
        if bad_from is not None:
            values[bad_from:] = rng.randbytes(FRAME_BYTES - bad_from)
            values[0] &= 15
        last = None if lost is None else start + lost
        cycles = [start + (16 * (n + 1) * length) // FRAME_UIS for n in range(FRAME_BYTES)]
        end = cycles[-1]
        for number in range(first, FRAME_BYTES):
            if last is not None and cycles[number] > last:
                break
            if number == 0:
                self._settings(cycles[0], selected)
            self.stimulus.pulse(cycles[number], byte_valid=1, byte_idx=number, byte_data=values[number])
        if last is not None:
            self.stimulus.pulse(last, lost=1)
            self.cycle = max(end, last) + RELOCK
        else:
            self.cycle = end
        if last is not None and end > last:
            return

        good = bad_from is None
        parity_ok = parity_ok and good
        self.stimulus.pulse(
            end, frame_end=1, frame_pre=pre, frame_bmc_ok=int(good), frame_parity_ok=int(parity_ok),
            frame_bd=bd if good else rng.randrange(16),
        )
        received = FrameLockOutput(
            frame=make_frame(pre or PRE_FRAME, bd, data, status) if good else None,
            preamble_type=PORT_TO_MODEL.get(pre),
            preamble_ok=pre != PRE_NONE, bmc_ok=good, parity_ok=parity_ok,
            state=FrameLockState.LOCKED, frame_locked=True,
        )
        record = capture_record(received, self.sequence, selected) if first == 0 else []
        self.events.append((end, [record]))
        self.sequence += 1

    async def check(self) -> int:
        """Play and compare. Return the number of records."""
        for name in ("run_streaming", "run_packet", "run_control"):
            self.stimulus.noise(self.rng, name)
        played = await self.player.play(self.stimulus)
        played.check_idle("rec_valid", "rec_commit", "rec_abort")
        records, _ = collect_records(played)
        match_records(records, self.events, RECORD_LIMIT)
        return len(records)


def shuffled(rng: random.Random, items: Sequence) -> list:
    return rng.sample(items, len(items))


@cocotb.test()
async def all_settings_and_descriptors(dut) -> None:
    """Every part with every descriptor, twice, without gaps, so that the sequence number wraps."""
    rng = random.Random(1)
    cases = shuffled(rng, [(selected, bd) for selected in FILTERS for bd in range(16)] * 2 + [(FILTERS[7], 15)] * 9)
    frames = Frames(dut, rng, (len(cases) + 1) * (FRAME_UIS + 4))
    for selected, bd in cases:
        frames.frame(selected, bd, pre=rng.randrange(4), parity_ok=rng.random() < 0.8)
    assert await frames.check() == sum(selected.active for selected, _ in cases)
    assert frames.sequence > 256


@cocotb.test()
async def line_code_errors(dut) -> None:
    """An error at each byte: only a header, and the frames before and after it are complete."""
    rng = random.Random(2)
    frames = Frames(dut, rng, 175 * FRAME_UIS)
    for bad_from in shuffled(rng, range(FRAME_BYTES)):
        frames.frame(rng.choice(FILTERS), rng.randrange(16), bad_from=bad_from, pre=rng.randrange(4))
        if rng.random() < 0.5:
            frames.frame(FILTERS[7], rng.randrange(16))
    for selected in FILTERS:
        for bad_from in (1, 30, 63):
            frames.frame(selected, rng.randrange(6, 16), bad_from=bad_from)
            frames.frame(rng.choice(FILTERS[1:]), rng.randrange(16))
    await frames.check()


@cocotb.test()
async def lost_at_each_point(dut) -> None:
    """A loss of lock gives up the frame in progress, but not the one that is complete already."""
    rng = random.Random(3)
    # The bytes come about every 16 cycles, so these points lie before, at and after them
    points = [*range(2, 1000, 27), *range(16, 1000, 64), 980, 990, 1000, 1010]
    frames = Frames(dut, rng, len(points) * (3 * FRAME_UIS + 60 + RELOCK))
    for point in shuffled(rng, points):
        frames.frame(rng.choice(FILTERS[1:]), rng.randrange(16))
        frames.frame(rng.choice(FILTERS[1:]), rng.randrange(16), lost=point)
        if rng.random() < 0.3:
            frames.frame(rng.choice(FILTERS), rng.randrange(16))
    await frames.check()


@cocotb.test()
async def lost_just_after_a_frame(dut) -> None:
    """The record of a complete frame comes, also if the lock is lost while it is being written."""
    rng = random.Random(4)
    offsets = [0, 0, 1, 2, 3, 4, 8, 9, 15, 16, 17, 33, 50, 80, 100, 130, 180, 250, 400]
    frames = Frames(dut, rng, 2 * len(offsets) * (2 * FRAME_UIS + RELOCK + 500))
    for offset in offsets * 2:
        selected = rng.choice((FILTERS[7], FILTERS[1], rng.choice(FILTERS[1:])))
        frames.frame(selected, rng.randrange(16))
        end = frames.events[-1][0]
        # Bytes of the next frame may come before the loss
        for number, cycle in enumerate(range(end + 16, end + offset + 1, 16)):
            frames.stimulus.pulse(cycle, byte_valid=1, byte_idx=number, byte_data=rng.randrange(16))
        frames.stimulus.pulse(end + offset, lost=1)
        frames.cycle = end + offset + RELOCK
    assert await frames.check() == len(frames.events)


@cocotb.test()
async def frames_without_a_beginning(dut) -> None:
    """Frames whose first bytes are missing give no record, after a reset and after a loss of lock."""
    rng = random.Random(5)
    for first in (1, 2, 5, 40, 61, 63):
        frames = Frames(dut, rng, 9 * FRAME_UIS)
        frames.frame(FILTERS[7], 9, first=first)
        frames.frame(rng.choice(FILTERS[1:]), rng.randrange(16))
        frames.frame(FILTERS[7], 12, lost=rng.randrange(20, 900))
        frames.frame(FILTERS[7], 9, first=first)
        frames.frame(rng.choice(FILTERS[1:]), rng.randrange(16))
        assert await frames.check() == 2


@cocotb.test()
async def reset_in_the_middle(dut) -> None:
    """A reset in a frame or in a record: no record until the next whole frame, number 0 again."""
    rng = random.Random(6)
    for cut in (-600, -20, 1, 6, 12, 60, 120, 200, 600):
        frames = Frames(dut, rng, 7 * FRAME_UIS)
        frames.frame(FILTERS[7], 10)
        frames.frame(FILTERS[6], 10)
        start = frames.events[-1][0] + cut
        for cycle in range(start, frames.cycle + 1):
            frames.stimulus.pulse(cycle, byte_valid=0, frame_end=0)
        frames.events.clear()
        frames.sequence = 0
        frames.stimulus.hold(start, rst=1)
        frames.stimulus.hold(start + RESET, rst=0)
        frames.cycle = start + RESET
        frames.frame(FILTERS[7], 8, first=20)
        frames.frame(FILTERS[7], 8)
        frames.frame(FILTERS[4], 8)
        for name in ("run_streaming", "run_packet", "run_control"):
            frames.stimulus.noise(rng, name)
        played = await frames.player.play(frames.stimulus)
        played.check_idle("rec_valid", "rec_commit", "rec_abort", first=start, last=start + RESET)
        played.rows = played.rows[start:]
        records, _ = collect_records(played)
        match_records(records, [(cycle - start, allowed) for cycle, allowed in frames.events], RECORD_LIMIT)
        assert len(records) == 2


def test_capture() -> None:
    run("or25_capture_bench", __file__)

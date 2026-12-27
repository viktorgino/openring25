# SPDX-License-Identifier: Apache-2.0
"""or25_block_recorder against block_record. specs/gateware.md section 5.6."""

from __future__ import annotations

import random

import cocotb
from or25_channels import RESET, Player, Timeline, collect_records, match_records
from or25_sim import run

from or25_ref import CONTROL_BLOCK_BYTES, FRAME_UIS, block_record

INPUTS = {
    "rst": 1, "run_en": 1, "wr_valid": 1, "wr_idx": 5, "wr_data": 8,
    "blk_valid": 1, "blk_err_mask": 16, "blk_crc_ok": 1,
}
OUTPUTS = {"rec_valid": 1, "rec_commit": 1, "rec_abort": 1, "rec_data": 32, "rec_header": 32}
RECORD_LIMIT = 500
SETTLE = 2 * FRAME_UIS  # cycles until a change of run_en must have taken effect


class Blocks:
    """Control blocks as or25_block_sync writes them."""

    def __init__(self, dut, rng: random.Random, length: int) -> None:
        self.player = Player(dut, INPUTS, OUTPUTS)
        self.stimulus = self.player.stimulus(length)
        self.rng = rng
        self.enable = Timeline(1)
        self.cycle = RESET  # first cycle after the last blk_valid
        self.events: list[tuple[int, bytes, int, bool]] = []

    def pulse(self, cycle: int, content: bytes) -> None:
        err_mask = self.rng.choice((0, 0x0001, 0x8000, 0xFFFF, self.rng.getrandbits(16)))
        crc_ok = bool(self.rng.getrandbits(1))
        self.stimulus.pulse(cycle, blk_valid=1, blk_err_mask=err_mask, blk_crc_ok=int(crc_ok))
        self.events.append((cycle, content, err_mask, crc_ok))
        self.cycle = cycle + 1

    def block(self, distance: int, style: str) -> None:
        """Write one block and complete it "distance" cycles after the one before.

        style: "early" writes right after the last blk_valid, "late" right before this one, and
        "spread" in all the time between. "again" writes most places more than once.
        """
        rng = self.rng
        order = list(range(CONTROL_BLOCK_BYTES))
        if style == "again":
            order = rng.choices(order, k=60) + rng.sample(order, len(order))
        end = self.cycle - 1 + distance
        free = range(self.cycle, end)
        if style == "early":
            cycles = free[: len(order)]
        elif style == "late":
            cycles = free[-len(order) :]
        else:
            cycles = sorted(rng.sample(free, len(order)))
        content = bytearray(CONTROL_BLOCK_BYTES)
        for cycle, place in zip(cycles, order, strict=True):
            content[place] = rng.randrange(256)
            self.stimulus.pulse(cycle, wr_valid=1, wr_idx=place, wr_data=content[place])
        self.pulse(end, bytes(content))

    async def check(self) -> int:
        """Play and compare. Return the number of records."""
        for cycle, value in self.enable.changes:
            self.stimulus.hold(cycle, run_en=value)
        self.stimulus.noise(self.rng, "wr_idx", "wr_data", "blk_err_mask", "blk_crc_ok")
        played = await self.player.play(self.stimulus)
        played.check_idle("rec_valid", "rec_commit", "rec_abort")
        records, _ = collect_records(played)
        wanted = []
        for sequence, (cycle, content, err_mask, crc_ok) in enumerate(self.events):
            switches = self.enable.within(max(0, cycle - SETTLE), cycle + RECORD_LIMIT)
            record = block_record(content, err_mask, crc_ok, sequence)
            wanted.append((cycle, [record if on else [] for on in switches]))
        match_records(records, wanted, RECORD_LIMIT)
        return len(records)


STYLES = ("early", "late", "spread", "again")


@cocotb.test()
async def records_of_blocks(dut) -> None:
    """Writes for a block come in any order, right after the last block and right before its end."""
    rng = random.Random(1)
    blocks = Blocks(dut, rng, 100 * 1000)
    styles = [style for style in STYLES for _ in range(24)]
    rng.shuffle(styles)
    for style in styles:
        blocks.block(rng.choice((RECORD_LIMIT + 5, rng.randint(RECORD_LIMIT + 5, 1000))), style)
    assert await blocks.check() == len(styles)


@cocotb.test()
async def switched_on_and_off(dut) -> None:
    """A record is complete or missing, also if run_en changes while it is written."""
    rng = random.Random(2)
    count = 160
    blocks = Blocks(dut, rng, count * 620)
    for _ in range(count):
        blocks.block(rng.randint(RECORD_LIMIT + 5, 600), rng.choice(STYLES))
    ends = [event[0] for event in blocks.events]
    # Every 8 blocks, at a different point of a block and of its record
    offsets = [-1, 0, 1, 2, 5, 9, 17, 30, 45, 60, 70, 75, 80, 100, 150, 200, 300, 400]
    rng.shuffle(offsets)
    for n, offset in zip(range(8, count, 8), offsets):
        blocks.enable.set(ends[n] + offset, len(blocks.enable.changes) % 2 ^ 1)
    records = await blocks.check()
    assert count * 0.3 < records < count * 0.7


@cocotb.test()
async def sequence_number(dut) -> None:
    """It has 10 bits and counts blocks that are not recorded too."""
    rng = random.Random(3)
    blocks = Blocks(dut, rng, 40_000)
    blocks.block(600, "spread")
    blocks.enable.set(blocks.cycle + RECORD_LIMIT, 0)
    blocks.cycle += RECORD_LIMIT + SETTLE
    for _ in range(1017):
        blocks.pulse(blocks.cycle + rng.randint(8, 20), bytes(CONTROL_BLOCK_BYTES))
    blocks.enable.set(blocks.cycle + RECORD_LIMIT, 1)
    blocks.cycle += RECORD_LIMIT + SETTLE + 1
    for _ in range(12):
        blocks.block(RECORD_LIMIT + 10, "early")
    assert await blocks.check() == 13
    assert len(blocks.events) == 1030


@cocotb.test()
async def reset_in_the_middle(dut) -> None:
    """A reset stops a record, and the sequence number starts at 0 again."""
    rng = random.Random(4)
    for cut in (1, 10, 40, 70, 75, 90, 300):
        blocks = Blocks(dut, rng, 4000)
        blocks.block(300, "late")
        blocks.block(600, "early")
        start = blocks.cycle + cut
        blocks.stimulus.hold(0, run_en=1)
        blocks.stimulus.hold(start, rst=1)
        blocks.stimulus.hold(start + RESET, rst=0)
        blocks.events.clear()
        blocks.cycle = start + RESET
        blocks.block(520, "early")
        blocks.block(520, "late")
        played = await blocks.player.play(blocks.stimulus)
        played.check_idle("rec_valid", "rec_commit", "rec_abort", first=start, last=start + RESET)
        played.rows = played.rows[start:]
        records, _ = collect_records(played)
        wanted = [
            (cycle - start, [block_record(content, err_mask, crc_ok, n)])
            for n, (cycle, content, err_mask, crc_ok) in enumerate(blocks.events)
        ]
        match_records(records, wanted, RECORD_LIMIT)


def test_block_recorder() -> None:
    run("or25_block_recorder_bench", __file__)

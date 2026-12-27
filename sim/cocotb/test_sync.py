# SPDX-License-Identifier: Apache-2.0
"""or25_sync_bits, or25_sync_pulse, or25_sync_snapshot and or25_sync_word, side by side in
hdl/or25_tb_sync.sv. specs/gateware.md section 6.2."""

from __future__ import annotations

import random

import cocotb
from cocotb.triggers import FallingEdge, RisingEdge, Timer
from cocotb.utils import get_sim_time
from or25_host import CLK_HOST_FAST_PS, CLK_HOST_SLOW_PS, start_clock
from or25_sim import run

CLK_SYS_48K_PS, CLK_SYS_44K1_PS = 20_346, 22_144
RATIOS = (
    (CLK_SYS_48K_PS, CLK_HOST_SLOW_PS),
    (CLK_HOST_SLOW_PS, CLK_SYS_48K_PS),
    (CLK_SYS_44K1_PS, CLK_HOST_FAST_PS),
    (CLK_HOST_FAST_PS, CLK_SYS_44K1_PS),
)
SPACING = 4  # cycles of the slower clock between two pulses
# The contract has no limit for the delay of a pulse. This one is generous.
PULSE_LIMIT = 8  # cycles of the slower clock
SNAPSHOT_AGE_PS = 1_000_000
WORD_MASK = (1 << 24) - 1


def scramble(index: int) -> int:
    """A different value for each index. Values of neighbours differ in many bits, so a mix of
    two of them is hardly ever a value of its own."""
    return index * 0x9E3779 & WORD_MASK


class Bench:
    """Drives both sides and notes what goes in and comes out."""

    def __init__(self, dut, src_ps: int, dst_ps: int, seed: int) -> None:
        self.dut, self.src_ps, self.dst_ps = dut, src_ps, dst_ps
        self.slow_ps = max(src_ps, dst_ps)
        self.rng = random.Random(seed)
        self.pulse_space = SPACING * self.slow_ps // src_ps + 1  # src cycles
        self.index = 0
        self.last_seen: dict[int, int] = {}  # value of src_data: time of the last edge with it
        self.sent: list[tuple[int, int]] = []  # time, word
        self.pulses: list[int] = []
        self.words: list[tuple[int, int]] = []
        self.src_free = 0  # src_rst has been 0 since this time
        self.dst_free = 0
        self.shown = 0

    async def start(self) -> None:
        dut = self.dut
        dut.src_pulse.value = 0
        dut.src_data.value = 0
        dut.src_rst.value = 1
        dut.dst_rst.value = 1
        start_clock(dut.src_clk, self.src_ps)
        await Timer(self.rng.randrange(1, self.src_ps), "ps")
        start_clock(dut.dst_clk, self.dst_ps)
        for clk in (dut.src_clk, dut.dst_clk) * 4:
            await FallingEdge(clk)
        self.sender = cocotb.start_soon(self._send())
        cocotb.start_soon(self._receive())
        dut.src_rst.value = 0
        await FallingEdge(dut.dst_clk)
        dut.dst_rst.value = 0
        self.src_free = self.dst_free = get_sim_time("ps")

    async def _send(self) -> None:
        """A new value in most cycles, sometimes the same one for longer, and pulses."""
        dut, rng = self.dut, self.rng
        wait, hold, value = 0, 0, 0
        begin, middle = RisingEdge(dut.src_clk), FallingEdge(dut.src_clk)
        while True:
            pulse = wait == 0
            wait = self.pulse_space - 1 + rng.choice((0, 0, rng.randrange(20))) if pulse else wait - 1
            dut.src_pulse.value = int(pulse)
            if hold == 0 or pulse:
                self.index += 1
                value = scramble(self.index)
                dut.src_data.value = value
                hold = rng.choice((1, 1, 1, rng.randrange(1, 80)))
            hold -= 1
            await begin
            now = get_sim_time("ps")
            self.last_seen[value] = now
            if pulse and not int(dut.src_rst.value):
                self.sent.append((now, value))
            await middle

    async def _receive(self) -> None:
        dut = self.dut
        middle = FallingEdge(dut.dst_clk)
        order = {scramble(index): index for index in range(1, 40_000)}
        newest = 0
        while True:
            await middle
            now = get_sim_time("ps") - self.dst_ps // 2
            snapshot = int(dut.snapshot.value)
            valid = int(dut.word_valid.value)
            pulse = int(dut.pulse.value)
            if int(dut.dst_rst.value):
                # The reset was set at a falling edge too, so one clock edge has seen it
                if now > self.dst_free:
                    assert not (snapshot or valid or pulse), "outputs in reset"
                continue
            if pulse:
                self.pulses.append(now)
            if valid:
                self.words.append((now, int(dut.word_data.value)))
            if snapshot == 0:
                since = max(self.dst_free, self.src_free)
                assert self.shown == 0 or self.dst_free > self.shown, "a snapshot of 0"
                assert now <= since + SNAPSHOT_AGE_PS or int(dut.src_rst.value), "no snapshot"
                continue
            assert snapshot in self.last_seen, f"{snapshot:#x} was never on src_data"
            assert order[snapshot] >= newest, "snapshots out of order"
            newest = order[snapshot]
            self.shown = now
            if not int(dut.src_rst.value) and now > self.src_free + SNAPSHOT_AGE_PS:
                assert now <= self.last_seen[snapshot] + SNAPSHOT_AGE_PS, "the snapshot is too old"

    async def run(self, src_cycles: int) -> None:
        await Timer(src_cycles * self.src_ps, "ps")

    async def drain(self) -> None:
        """No more pulses, and time for the last one to arrive."""
        self.sender.cancel()
        await FallingEdge(self.dut.src_clk)
        self.dut.src_pulse.value = 0
        await Timer((PULSE_LIMIT + 1) * self.slow_ps, "ps")


@cocotb.test()
async def bits_through_two_registers(dut) -> None:
    """The first test of the file, because sync_bits has no reset and starts as 0."""
    dut.bits_d.value = 0xFF
    await Timer(1, "ns")
    assert int(dut.bits_q.value) == 0
    start_clock(dut.dst_clk, CLK_HOST_FAST_PS)
    rng = random.Random(1)
    history = [0, 0xFF]  # d at each clock edge, the first one is at the start of the clock
    edge = FallingEdge(dut.dst_clk)
    await edge
    for _ in range(600):
        value = rng.getrandbits(8)
        dut.bits_d.value = value
        await Timer(1, "ns")
        assert int(dut.bits_q.value) == history[-2]
        await edge
        history.append(value)
        assert int(dut.bits_q.value) == history[-2]


@cocotb.test()
@cocotb.parametrize(ratio=RATIOS)
async def every_value_arrives_once(dut, ratio: tuple[int, int]) -> None:
    """Pulses and words at the smallest distance, and snapshots of data that never rests."""
    bench = Bench(dut, *ratio, seed=2)
    await bench.start()
    await bench.run(max(8000, 8000 * bench.dst_ps // bench.src_ps))
    await bench.drain()
    sent = bench.sent
    assert len(sent) > 500
    assert len(bench.pulses) == len(bench.words) == len(sent), "pulses lost or added"
    limit = PULSE_LIMIT * bench.slow_ps
    for (time, word), pulse, (word_time, got) in zip(sent, bench.pulses, bench.words):
        assert time < pulse <= time + limit and time < word_time <= time + limit
        assert got == word


@cocotb.test()
@cocotb.parametrize(ratio=RATIOS)
async def resets_give_no_pulse(dut, ratio: tuple[int, int]) -> None:
    """Resets of one side or of both at any time. Only pulses near a reset may be lost."""
    bench = Bench(dut, *ratio, 10)
    # Far enough apart to tell which pulse belongs to which
    bench.pulse_space = (PULSE_LIMIT + 1) * bench.slow_ps // bench.src_ps + 1
    await bench.start()
    rng = bench.rng
    limit = PULSE_LIMIT * bench.slow_ps
    resets: list[tuple[int, int]] = []

    async def reset_once(rst, clk, side: str) -> None:
        await FallingEdge(clk)
        begin = get_sim_time("ps")
        rst.value = 1
        if side == "dst":
            bench.dst_free = begin + bench.dst_ps // 4  # the next falling edge must see 0
        for _ in range(rng.choice((1, 2, 3, 20, 60))):
            await FallingEdge(clk)
        rst.value = 0
        now = get_sim_time("ps")
        setattr(bench, f"{side}_free", now)
        resets.append((begin, now))

    for _ in range(150):
        await Timer(rng.randrange(1, 40 * bench.slow_ps), "ps")
        sides = rng.choice((("src",), ("dst",), ("src", "dst")))
        tasks = [
            cocotb.start_soon(reset_once(getattr(dut, f"{s}_rst"), getattr(dut, f"{s}_clk"), s))
            for s in sides
        ]
        for task in tasks:
            await task
    await bench.drain()

    delivered = 0
    for events in (bench.pulses, [time for time, _ in bench.words]):
        left = list(events)
        for time, _ in bench.sent:
            got = [t for t in left if time < t <= time + limit]
            assert len(got) <= 1, "two pulses for one"
            near_reset = any(b < time + limit and e > time - bench.src_ps for b, e in resets)
            assert got or near_reset, "a pulse was lost without a reset"
            left = [t for t in left if t not in got]
            delivered += len(got)
        assert not left, f"pulses out of nowhere at {left} ps"
    words = {word: time for time, word in bench.sent}
    assert all(word in words and words[word] < time for time, word in bench.words)
    assert delivered > 150


def test_sync() -> None:
    run("or25_tb_sync", __file__)

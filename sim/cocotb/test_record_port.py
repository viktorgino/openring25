# SPDX-License-Identifier: Apache-2.0
"""or25_record_port with 64 words, hdl/or25_tb_record_port.sv. specs/gateware.md section 6.3."""

from __future__ import annotations

import random
from dataclasses import dataclass

import cocotb
from cocotb.triggers import FallingEdge, Timer
from cocotb.utils import get_sim_time
from or25_host import CLK_HOST_FAST_PS, CLK_HOST_SLOW_PS, start_clock
from or25_sim import run

CLOCKS = ((20_346, CLK_HOST_SLOW_PS), (22_144, CLK_HOST_FAST_PS))  # clk_sys, clk_host in ps
DEPTH = 64
USABLE = DEPTH - 4
WORD_PS = 1_000_000  # the host takes at most one word in this time, and waits it after a level
LEVEL_PS = 2_000_000  # after this time without a change the level is exact
NEXT_WORD = 3  # latency from taken to word
WRITE_SPACE = 8  # src cycles between two write strobes
# A pulse for each dropped record needs 4 cycles of the slower clock, which can be 11 cycles of
# src_clk. The contract allows records without a body every 8 cycles, but no module makes them.
COMMIT_SPACE = 14


@dataclass
class Record:
    header: int
    body: list[int]
    arrivals: list[int]  # ps, of each body word and the header
    kept: bool | None = None  # not known before the host has read past it

    def words(self) -> list[int]:
        return [self.header, *self.body]


class Port:
    def __init__(self, dut, src_ps: int, clk_ps: int, seed: int) -> None:
        self.dut, self.src_ps, self.clk_ps = dut, src_ps, clk_ps
        self.rng = random.Random(seed)
        self.records: list[Record] = []  # committed and not yet begun to read
        self.done: list[Record] = []
        self.current: list[int] = []  # words of the record being read
        self.taken: list[int] = []  # ps, of each word taken
        self.exact: list[tuple[int, int]] = []  # time and level when it has to be exact
        self.drops = 0
        self.sequence = 0

    async def start(self) -> None:
        dut = self.dut
        for name in ("rec_valid", "rec_commit", "rec_abort", "rec_data", "rec_header", "taken"):
            getattr(dut, name).value = 0
        dut.src_rst.value = dut.rst.value = 1
        start_clock(dut.src_clk, self.src_ps)
        await Timer(self.rng.randrange(1, self.src_ps), "ps")
        start_clock(dut.clk, self.clk_ps)
        cocotb.start_soon(self._count_drops())
        await self.reset()

    async def reset(self) -> None:
        """Both resets together, set and released in any order within a few cycles."""
        dut, rng = self.dut, self.rng

        async def one(rst, clk) -> None:
            await Timer(rng.randrange(1, 100_000), "ps")
            await FallingEdge(clk)
            rst.value = 1
            await Timer(1_200_000, "ps")
            await FallingEdge(clk)
            rst.value = 0

        sides = [cocotb.start_soon(one(dut.src_rst, dut.src_clk)), cocotb.start_soon(one(dut.rst, dut.clk))]
        await Timer(1_100_000, "ps")
        assert int(dut.word.value) == int(dut.level.value) == int(dut.dropped.value) == 0
        for side in sides:
            await side
        self.records.clear()
        self.current.clear()

    async def _count_drops(self) -> None:
        middle = FallingEdge(self.dut.clk)
        while True:
            await middle
            self.drops += int(self.dut.dropped.value)

    # ---- Ring side ----
    async def strobe(self, name: str, **data: int) -> int:
        """Set a strobe for one cycle. Its data is only there with it. Returns its time."""
        dut = self.dut
        getattr(dut, name).value = 1
        for port, value in data.items():
            getattr(dut, port).value = value
        await FallingEdge(dut.src_clk)
        time = get_sim_time("ps") - self.src_ps // 2
        getattr(dut, name).value = 0
        for port in data:
            getattr(dut, port).value = self.rng.getrandbits(32)
        return time

    async def space(self, cycles: int) -> None:
        """From one falling edge to another, after a strobe of one cycle."""
        await Timer((cycles - 1) * self.src_ps - self.src_ps // 2, "ps")
        await FallingEdge(self.dut.src_clk)

    async def write(self, length: int, *, slowly: bool = False, abort: bool = False) -> None:
        """One record, at the fastest rate or with pauses. An aborted one leaves no trace."""
        rng = self.rng
        body = [rng.getrandbits(32) for _ in range(length)]
        arrivals = []
        await FallingEdge(self.dut.src_clk)
        for word in body:
            arrivals.append(await self.strobe("rec_valid", rec_data=word))
            await self.space(WRITE_SPACE + (rng.randrange(60) if slowly else 0))
        if abort:
            await self.strobe("rec_abort")
            await self.space(WRITE_SPACE)
            return
        self.sequence += 1
        header = self.sequence << 8 | rng.getrandbits(8)
        record = Record(header, body, arrivals)
        arrivals.append(await self.strobe("rec_commit", rec_header=header))
        self.records.append(record)
        await self.space(COMMIT_SPACE)

    # ---- Host side ----
    async def take(self, promised: bool = True) -> None:
        """Look at the word and take it. The next one may be asked for a word time later."""
        dut = self.dut
        await FallingEdge(dut.clk)
        assert int(dut.word.value) == self.next_word(), f"after {len(self.taken)} words"
        dut.taken.value = 1
        await FallingEdge(dut.clk)
        self.taken.append(get_sim_time("ps") - self.clk_ps // 2)
        dut.taken.value = 0
        for _ in range(NEXT_WORD - 1):
            await FallingEdge(dut.clk)
        if promised:
            assert int(dut.word.value) == self.next_word(peek=True), "the next word is late"

    def next_word(self, peek: bool = False) -> int:
        """The word that must be shown. Records are identified by their headers, because a
        record may be missing if there was no room for it."""
        if self.current:
            return self.current[0] if peek else self.current.pop(0)
        shown = int(self.dut.word.value)
        for number, record in enumerate(self.records):
            if record.header == shown:
                if not peek:
                    for lost in self.records[:number]:
                        lost.kept = False
                    record.kept = True
                    self.done += self.records[: number + 1]
                    del self.records[: number + 1]
                    self.current = list(record.body)
                return shown
        raise AssertionError(f"{shown:#x} is not a header")

    async def read(self, most: int) -> int:
        """Read the level and then that many words, at the fastest rate that is allowed."""
        await FallingEdge(self.dut.clk)
        level = int(self.dut.level.value)
        count = min(level, most)
        begin = get_sim_time("ps")
        for n in range(count):
            await Timer(begin + WORD_PS - get_sim_time("ps"), "ps")
            await self.take(promised=n + 1 < count)
            begin = self.taken[-1]
        return count

    async def quiet_level(self) -> int:
        """The level while nothing happens on either side."""
        await Timer(LEVEL_PS, "ps")
        await FallingEdge(self.dut.clk)
        level = int(self.dut.level.value)
        self.exact.append((get_sim_time("ps"), level))
        return level

    async def drain(self) -> None:
        while await self.quiet_level():
            await self.read(DEPTH + 16)
        assert int(self.dut.word.value) == 0 and not self.current
        for record in self.records:
            record.kept = False
        self.done += self.records
        self.records.clear()

    def check_history(self) -> None:
        """Afterwards it is known which records were kept. Now check the levels, and that no
        record was dropped without need."""
        changes = [(t, -1) for t in self.taken]
        changes += [(r.arrivals[-1], len(r.words())) for r in self.done if r.kept]

        def unread(time: int) -> int:
            return sum(n for t, n in changes if t < time)

        for time, level in self.exact:
            assert level == unread(time), f"level {level} at {time} ps, {unread(time)} words are there"
        for record in self.done:
            need = [unread(t) + n + 2 for n, t in enumerate(record.arrivals[:-1])]
            need.append(unread(record.arrivals[-1]) + len(record.words()))
            if record.kept:
                assert len(record.words()) <= DEPTH
            else:
                assert max(need) > USABLE, f"dropped although {max(need)} places are enough"
        assert self.drops == sum(not r.kept for r in self.done), "wrong number of dropped pulses"


@cocotb.test()
@cocotb.parametrize(clocks=CLOCKS)
async def records_and_reads_at_random(dut, clocks: tuple[int, int]) -> None:
    """The host reads while records come, in turns too slowly and fast enough."""
    port = Port(dut, *clocks, seed=1)
    await port.start()
    rng = port.rng
    for round_number in range(9):
        crowded = round_number % 2 == 1

        async def writer() -> None:
            for _ in range(rng.randrange(5, 12)):
                length = rng.choice((0, 1, 2, 16, 8, rng.randrange(40), rng.randrange(40)))
                if crowded and rng.random() < 0.15:
                    length = rng.randrange(DEPTH - 1, DEPTH + 20)
                await port.write(length, slowly=not crowded, abort=rng.random() < 0.15)
                if not crowded:
                    await Timer(rng.randrange(1, 40_000_000), "ps")

        writing = cocotb.start_soon(writer())
        while not writing.done():
            await Timer(rng.randrange(1, 3_000_000), "ps")
            await port.read(rng.choice((1, 3, 17, DEPTH + 16)))
        await port.quiet_level()
        if round_number % 3 == 2:
            await port.drain()
    await port.drain()
    port.check_history()
    dropped = sum(not r.kept for r in port.done)
    assert dropped >= 4 and len(port.done) - dropped >= 30


@cocotb.test()
async def full_to_the_last_place(dut) -> None:
    """A record that needs all usable places fits, one with more than all places does not, and
    the records around a dropped one stay whole."""
    port = Port(dut, *CLOCKS[0], seed=2)
    await port.start()
    for lengths in ((USABLE - 1,), (20, 20, USABLE - 42 - 1), (20, DEPTH, 10), (0,) * 58, (3, DEPTH, DEPTH + 5, 4)):
        for length in lengths:
            await port.write(length)
        assert await port.quiet_level() == sum(n + 1 for n in lengths if n < USABLE), lengths
        await port.drain()
    # An abort in a record that is already too long. It counts as given up, not as dropped.
    drops = port.drops
    await port.write(DEPTH + 5, abort=True)
    await port.write(5)
    assert await port.quiet_level() == 6 and port.drops == drops
    await port.drain()
    port.check_history()


@cocotb.test()
@cocotb.parametrize(clocks=CLOCKS)
async def reads_of_an_empty_port(dut, clocks: tuple[int, int]) -> None:
    port = Port(dut, *clocks, seed=3)
    await port.start()
    for _ in range(10):
        for _ in range(port.rng.randrange(1, 8)):
            await FallingEdge(dut.clk)
            assert int(dut.word.value) == int(dut.level.value) == 0
            dut.taken.value = 1
            await FallingEdge(dut.clk)
            dut.taken.value = 0
        await Timer(WORD_PS, "ps")
        await port.write(port.rng.randrange(6))
        await port.drain()
    port.check_history()
    assert all(r.kept for r in port.done) and len(port.done) == 10


@cocotb.test()
@cocotb.parametrize(clocks=CLOCKS)
async def reset_empties_the_port(dut, clocks: tuple[int, int]) -> None:
    port = Port(dut, *clocks, seed=4)
    await port.start()
    rng = port.rng
    for _ in range(12):
        for _ in range(rng.randrange(1, 4)):
            await port.write(rng.randrange(20))
        await port.read(rng.randrange(8))
        # The reset can also come in the middle of a record
        for _ in range(rng.randrange(6)):
            await port.strobe("rec_valid", rec_data=rng.getrandbits(32))
            await port.space(WRITE_SPACE)
        await port.reset()
        for _ in range(30):
            await FallingEdge(dut.clk)
            assert int(dut.level.value) == int(dut.word.value) == 0, "words from before the reset"
        port.done.clear()
        port.taken.clear()
        port.exact.clear()
        port.drops = 0
        for length in (rng.randrange(20), rng.randrange(20)):
            await port.write(length)
        await port.drain()
        port.check_history()
        assert all(r.kept for r in port.done) and len(port.done) == 2


def test_record_port() -> None:
    run("or25_tb_record_port", __file__)

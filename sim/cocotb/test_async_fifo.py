# SPDX-License-Identifier: Apache-2.0
"""or25_async_fifo between clocks without a fixed relation. specs/gateware.md section 5.7.

Each side has its own bench. Inputs change at the falling edge of the clock of that side, and the
outputs of that side may only change with its rising edge.
"""

from __future__ import annotations

import random
from collections import deque
from collections.abc import Callable

import cocotb
from cocotb.clock import Clock
from cocotb.handle import Immediate
from cocotb.simtime import get_sim_time
from cocotb.triggers import FallingEdge, RisingEdge, Timer
from or25_sim import run

DEPTH = 8  # of the FIFO in or25_async_fifo_bench
WIDTH = 12
SYNC_EDGES = 3  # two registers for the pointer and the output register
LONGEST_WAIT = 12  # cycles of both clocks until a word or a free place must be seen
RESET_OVERLAP = 3  # rising edges of each clock with both resets on

# Periods in ps: equal but drifting, clk_sys and a slow or fast SPI clock, both ways
PERIODS = [(20_000, 20_034), (20_345, 40_000), (40_000, 20_345), (20_345, 151_300), (151_300, 20_345), (22_142, 14_286)]


class FifoBench:
    def __init__(self, dut, rng: random.Random, wr_period: int, rd_period: int) -> None:
        self.dut = dut
        self.rng = rng
        self.periods = wr_period, rd_period
        self.stored: deque[tuple[int, int]] = deque()  # word and the time of its write edge
        self.written = self.read = 0
        self.full = self.empty = 0  # cycles in which a side had to wait
        self.wr_chance = self.rd_chance = 0.5
        self.unsafe = True  # one side is in reset and the other may not know yet
        self.wr_edges: deque[int] = deque(maxlen=100)  # times of the last rising edges
        self.rd_edges: deque[int] = deque(maxlen=100)
        self.first_take: int | None = None  # out of a full FIFO
        self.place_edges: list[int] = []  # edges of wr_clk from there to wr_ready
        self.released = 0  # end of the last reset
        self.tasks: list = []

    async def start(self) -> None:
        dut = self.dut
        for name in ("wr_valid", "wr_data", "rd_ready"):
            getattr(dut, name).value = 0
        dut.wr_rst.value = dut.rd_rst.value = 1
        for clock, period in ((dut.wr_clk, self.periods[0]), (dut.rd_clk, self.periods[1])):
            clock.value = 0
            task = Clock(clock, period, "ps", period_high=period // 2).start(start_high=False)
            self.tasks.append(task)
            await Timer(self.rng.randrange(1000, period), "ps")
        self.tasks += [cocotb.start_soon(self.write_side()), cocotb.start_soon(self.read_side())]
        for clock in (dut.wr_clk, dut.rd_clk):
            for _ in range(RESET_OVERLAP + 1):
                await RisingEdge(clock)
        self.unsafe = False
        await FallingEdge(dut.wr_clk)
        dut.wr_rst.value = 0
        await FallingEdge(dut.rd_clk)
        dut.rd_rst.value = 0
        self.released = get_sim_time("ps")

    def stop(self) -> None:
        for task in self.tasks:
            task.cancel()

    async def write_side(self) -> None:
        dut, rng, half = self.dut, self.rng, self.periods[0] // 2
        resets = waited = 0
        while True:
            await FallingEdge(dut.wr_clk)
            await Timer(1, "ps")  # behind a change of wr_rst at the same edge
            reset = int(dut.wr_rst.value)
            ready = dut.wr_ready.value
            if resets and reset:
                assert ready == 0, "wr_ready in reset"
            resets = resets + 1 if reset else 0
            if ready == 1 and self.first_take is not None:
                self.place_edges.append(sum(time > self.first_take for time in self.wr_edges))
                self.first_take = None
            valid = int(rng.random() < self.wr_chance) if not reset else 0
            word = rng.getrandbits(WIDTH)
            dut.wr_valid.value = valid
            dut.wr_data.value = word
            await RisingEdge(dut.wr_clk)
            self.wr_edges.append(get_sim_time("ps"))
            assert dut.wr_ready.value == ready, "wr_ready changes between two edges of wr_clk"
            if reset or dut.rd_rst.value == 1:  # a reset of the other side may hold wr_ready at 0
                waited = 0
            if reset:
                continue
            if ready == 1:
                waited = 0
                if valid:
                    self.stored.append((word, get_sim_time("ps")))
                    self.written += 1
            elif not self.unsafe:
                self.full += 1
                waited = waited + 1 if len(self.stored) < DEPTH else 0
                assert waited * 2 * half <= LONGEST_WAIT * sum(self.periods), "wr_ready does not come back"

    async def read_side(self) -> None:
        dut, rng, half = self.dut, self.rng, self.periods[1] // 2
        resets = 0
        waiting: int | None = None
        while True:
            await FallingEdge(dut.rd_clk)
            await Timer(1, "ps")
            now = get_sim_time("ps")
            reset = int(dut.rd_rst.value)
            valid = dut.rd_valid.value
            if resets and reset:
                assert valid == 0, "rd_valid in reset"
            resets = resets + 1 if reset else 0
            word = int(dut.rd_data.value) if valid == 1 and not reset and not self.unsafe else None
            if waiting is not None and not reset and not self.unsafe:
                assert valid == 1 and word == waiting, "a word that waits must stay the same"
            waiting = None
            if word is not None:
                assert self.stored, f"got {word:03x} from an empty FIFO"
                assert word == self.stored[0][0], f"got {word:03x}, expected {self.stored[0][0]:03x}"
                edges = sum(time > self.stored[0][1] for time in self.rd_edges)
                assert edges >= SYNC_EDGES, f"a word is seen {edges} edges of rd_clk after its write"
            elif self.stored and not reset and not self.unsafe:
                age = now - max(self.stored[0][1], self.released)
                assert age <= LONGEST_WAIT * sum(self.periods), "a word does not come out"
            ready = int(rng.random() < self.rd_chance)
            dut.rd_ready.value = ready
            await RisingEdge(dut.rd_clk)
            self.rd_edges.append(get_sim_time("ps"))
            assert dut.rd_valid.value == valid, "rd_valid changes between two edges of rd_clk"
            if word is not None:
                assert int(dut.rd_data.value) == word, "rd_data changes between two edges of rd_clk"
                if ready:
                    self.stored.popleft()
                    self.read += 1
                    if self.first_take is None:
                        self.first_take = self.rd_edges[-1]
                else:
                    waiting = word
            elif valid == 0 and not reset:
                self.empty += 1

    async def drain(self) -> None:
        """Stop writing and wait until every word has come out."""
        self.wr_chance, self.rd_chance = 0, 1
        await Timer(LONGEST_WAIT * sum(self.periods) + 2 * DEPTH * self.periods[1], "ps")
        assert not self.stored, f"{len(self.stored)} words never came out"
        assert self.dut.rd_valid.value == 0

    async def until(self, condition: Callable[[], bool], what: str) -> None:
        for _ in range(4000):
            if condition():
                return
            await RisingEdge(self.dut.wr_clk)
        raise AssertionError(f"{what} does not happen")


@cocotb.test()
async def random_traffic(dut) -> None:
    """Both sides with random gaps, one faster than the other, so that it gets full and empty."""
    rng = random.Random(1)
    for periods in PERIODS:
        bench = FifoBench(dut, rng, *periods)
        await bench.start()
        for wr_chance, rd_chance in ((1, 1), (0.5, 0.5), (1, 0.05), (0.05, 1), (0.9, 0.9)):
            bench.wr_chance, bench.rd_chance = wr_chance, rd_chance
            await Timer(150 * max(periods), "ps")
        await bench.drain()
        bench.stop()
        assert bench.written == bench.read > 200, periods
        assert bench.full > 20 and bench.empty > 20, periods


@cocotb.test()
async def depth(dut) -> None:
    """With a reader that waits, at least 2 ** ADDR_BITS words fit, from each place in the memory."""
    rng = random.Random(2)
    for periods in (PERIODS[1], PERIODS[2]):
        bench = FifoBench(dut, rng, *periods)
        await bench.start()
        for _ in range(2 * DEPTH + 1):
            bench.wr_chance, bench.rd_chance = 1, 0
            before = bench.written
            await Timer(2 * DEPTH * periods[0] + LONGEST_WAIT * sum(periods), "ps")
            assert bench.dut.wr_ready.value == 0, "the FIFO never gets full"
            assert bench.written - before >= DEPTH, f"only {bench.written - before} words fit"
            await bench.drain()
            # An odd number of words, so that the next round starts at another place
            bench.wr_chance = 1
            count = bench.written + 1
            await bench.until(lambda: bench.written >= count, "a write")
            await bench.drain()
        bench.stop()


@cocotb.test()
async def pointers_pass_two_registers(dut) -> None:
    """A free place cannot be seen before the third edge of wr_clk. read_side checks the words.

    That is two registers against metastability and the output register. The simulation has no
    metastability, so the delay is all that a test can see of them.
    """
    rng = random.Random(3)
    for periods in PERIODS:
        bench = FifoBench(dut, rng, *periods)
        await bench.start()
        for _ in range(12):
            bench.wr_chance, bench.rd_chance = 1, 0
            await Timer(2 * DEPTH * periods[0] + LONGEST_WAIT * sum(periods) + rng.randrange(max(periods)), "ps")
            assert dut.wr_ready.value == 0
            bench.first_take = None
            bench.place_edges.clear()
            bench.rd_chance = 1
            await Timer(LONGEST_WAIT * sum(periods), "ps")
            edges = bench.place_edges[0]
            assert edges >= SYNC_EDGES, f"a free place is seen {edges} edges of wr_clk after the read"
        await bench.drain()
        bench.stop()


@cocotb.test()
async def resets_at_any_time(dut) -> None:
    """Either side starts, both stay on until the other side has seen them, and end in any order.

    After it the FIFO is empty, and both sides go on soon after the last reset ends. A word that is
    accepted while the read side is still in reset counts.
    """
    rng = random.Random(4)
    for periods in PERIODS[:5]:
        bench = FifoBench(dut, rng, *periods)
        await bench.start()
        for _ in range(14):
            bench.wr_chance = rng.choice((1, 0.5, 0.2))
            bench.rd_chance = rng.choice((1, 0.5, 0.2, 0))
            await Timer(rng.randrange(40 * max(periods)), "ps")
            sides = [(dut.wr_clk, dut.wr_rst), (dut.rd_clk, dut.rd_rst)]
            rng.shuffle(sides)
            for clock, reset in sides:
                await FallingEdge(clock)
                bench.unsafe = True
                reset.value = Immediate(1)
            for clock, _ in sides:
                for _ in range(RESET_OVERLAP):
                    await RisingEdge(clock)
            # Nothing from before the reset may come out
            await Timer(2, "ps")
            bench.stored.clear()
            rng.shuffle(sides)
            bench.unsafe = False
            for clock, reset in sides:
                await FallingEdge(clock)
                reset.value = Immediate(0)
                bench.released = get_sim_time("ps")
                await Timer(rng.choice((0, 0, rng.randrange(20 * max(periods)))) + 1, "ps")
        bench.wr_chance = bench.rd_chance = 0.5
        await Timer(40 * max(periods), "ps")
        await bench.drain()
        bench.stop()
        assert bench.written > 100 and bench.read > 50


def test_async_fifo() -> None:
    run("or25_async_fifo_bench", __file__)

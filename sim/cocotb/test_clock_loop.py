# SPDX-License-Identifier: Apache-2.0
"""or25_clock_loop against Or25ClockLoop. specs/gateware.md section 7.3."""

from __future__ import annotations

import random
import sys

import cocotb
import pytest
from cocotb.task import bridge, resume
from cocotb.triggers import FallingEdge, RisingEdge, Timer, ValueChange
from cocotb.utils import get_sim_time
from or25_host import CLK_HOST_FAST_PS, start_clock
from or25_sim import REPO_ROOT, run

from or25_ref.clock import TRIM_LIMIT, ClockLoopOutput, ClockLoopState, ClockRate, LoopGains, Or25ClockLoop

sys.path.append(str(REPO_ROOT / "ref_model" / "tests"))
from test_clock import Ring  # noqa: E402  (the plant: a ring and the local clock)

CLK_PS = CLK_HOST_FAST_PS
SETTLE = 64  # cycles after an event until the outputs show its result, and between two events
RUN_SETTLE = 1400  # a run_ setting takes effect within 2 frames, at most 1307 cycles of clk
UPDATE = 128

SPECIAL_TRIMS = (0, 60_000, 60_001, -60_000, -60_001, 65_535, -65_536)

FAST, NARROW = LoopGains(7, 10), LoopGains(6, 5)


def signed(value: int, width: int = 17) -> int:
    return value - (1 << width) if value >> (width - 1) else value


LOOP_CLOSED = (ClockLoopState.FAST, ClockLoopState.TRACK)


class LoopBench:
    """The module and the model with the same events."""

    def __init__(self, dut, seed: int) -> None:
        self.dut = dut
        self.rng = random.Random(seed)
        self.edge = FallingEdge(dut.clk)
        self.model = Or25ClockLoop()
        self.locked, self.manual, self.manual_trim = 0, 0, 0
        self.aligns = 0
        self.changes: list[tuple[int, int, int]] = []  # time, trim, state
        self.visited: set[tuple[ClockLoopState, ClockLoopState]] = set()
        self.events = 0
        self.sums = 0  # since the slip count that ended MEASURE

    async def start(
        self, rate: ClockRate = ClockRate.FS_48K, fast: LoopGains = FAST, narrow: LoopGains = NARROW
    ) -> None:
        dut = self.dut
        dut.rst.value = 1
        dut.sum_valid.value = dut.slip_valid.value = 0
        dut.locked.value = dut.run_manual.value = dut.run_manual_trim.value = 0
        self.model = Or25ClockLoop(rate, fast=fast, narrow=narrow)
        self._drive_settings()
        start_clock(dut.clk, CLK_PS)
        cocotb.start_soon(self._count_aligns())
        cocotb.start_soon(self._watch(dut.trim))
        cocotb.start_soon(self._watch(dut.state))
        await self.reset()

    async def reset(self, cycles: int = 2) -> None:
        dut, old = self.dut, self.model
        dut.rst.value = 1
        dut.locked.value = dut.run_manual.value = 0
        self.locked = self.manual = 0
        self.model = Or25ClockLoop(old.rate, fast=old.fast, narrow=old.narrow)
        self.sums = 0
        for _ in range(cycles):
            await self.edge
        assert self.outputs() == (0, ClockLoopState.HOLD) and int(dut.align.value) == 0
        assert int(dut.ready.value) == 0
        dut.rst.value = 0
        await self.edge

    def outputs(self) -> tuple[int, int]:
        return signed(int(self.dut.trim.value)), int(self.dut.state.value)

    def _drive_settings(self) -> None:
        dut, model = self.dut, self.model
        dut.run_rate.value = int(model.rate)
        dut.run_fast_kp.value, dut.run_fast_ki.value = model.fast.kp, model.fast.ki
        dut.run_narrow_kp.value, dut.run_narrow_ki.value = model.narrow.kp, model.narrow.ki

    async def settings(self, rate: ClockRate, fast: LoopGains, narrow: LoopGains) -> None:
        """New run_ settings alone are no event."""
        before = self.outputs()
        self.model.rate, self.model.fast, self.model.narrow = rate, fast, narrow
        self._drive_settings()
        await Timer(RUN_SETTLE * CLK_PS, "ps")
        await self.edge
        assert self.outputs() == before, "a setting changed the outputs"

    async def _count_aligns(self) -> None:
        begin = RisingEdge(self.dut.align)
        while True:
            await begin
            await self.edge
            while int(self.dut.align.value):  # two cycles would be two requests
                self.aligns += 1
                await self.edge

    async def _watch(self, handle) -> None:
        change = ValueChange(handle)
        while True:
            await change
            await Timer(1, "ps")
            if not self.changes or self.changes[-1][0] != get_sim_time("ps"):
                self.changes.append((get_sim_time("ps"), *self.outputs()))

    async def event(self, **changes: int) -> ClockLoopOutput:
        """One step: err_sum and slip as pulses, locked, manual and manual_trim as levels."""
        dut, rng = self.dut, self.rng
        for name in ("locked", "manual", "manual_trim"):
            if name in changes:
                setattr(self, name, changes[name])
        dut.locked.value, dut.run_manual.value = self.locked, self.manual
        dut.run_manual_trim.value = self.manual_trim
        if "err_sum" in changes:
            dut.sum_valid.value, dut.sum.value = 1, changes["err_sum"]
        if "slip" in changes:
            dut.slip_valid.value, dut.slip.value = 1, changes["slip"]
        before, trim, aligns = self.model.state, self.model.trim, self.aligns
        self.changes.clear()
        out = self.model.step(
            locked=bool(self.locked),
            err_sum=changes.get("err_sum"),
            slip=changes.get("slip"),
            manual=bool(self.manual),
            manual_trim=self.manual_trim,
        )
        await self.edge
        # The words are valid only together with their pulses
        dut.sum_valid.value = dut.slip_valid.value = 0
        dut.sum.value, dut.slip.value = rng.randrange(-65536, 65536), rng.randrange(-32768, 32768)
        await Timer((SETTLE - 1) * CLK_PS - CLK_PS // 2, "ps")
        await self.edge
        self.events += 1
        what = f"event {self.events}, {changes} in state {before.name}"
        assert self.outputs() == (out.trim, out.state), f"{what}: got {self.outputs()}, expected {out}"
        assert self.aligns - aligns == out.align, f"{what}: {self.aligns - aligns} align pulses"
        if before not in LOOP_CLOSED or out.state not in LOOP_CLOSED:
            self.sums = 0
        elif "err_sum" in changes:
            self.sums += 1
        assert int(dut.ready.value) == (self.sums >= 2), f"{what}: ready after {self.sums} sums"
        # Each change of the trim is a write to the clock chip, so there must be no other values
        others = {t for _, t, _ in self.changes} - {trim, out.trim}
        assert not others, f"{what}: trim was {others} on the way from {trim} to {out.trim}"
        self.visited.add((before, out.state))
        return out


class Player:
    """Chooses events so that all states and limits are reached."""

    def __init__(self, bench: LoopBench) -> None:
        self.bench = bench
        self.calm = 0

    async def step(self) -> None:
        bench, rng = self.bench, self.bench.rng
        state = bench.model.state
        draw = rng.random()
        if bench.manual:
            if draw < 0.6:
                trim = bench.manual_trim
                while trim == bench.manual_trim:
                    trim = rng.choice((*SPECIAL_TRIMS, rng.randrange(-65_536, 65_536)))
                await bench.event(manual_trim=trim)
            elif draw < 0.8:
                await bench.event(manual=0)
            elif draw < 0.9:
                await bench.event(locked=1 - bench.locked)
            else:
                await bench.event(err_sum=rng.randrange(-65_536, 65_409), slip=rng.randrange(-32_767, 32_768))
            return
        if draw < 0.02 * (1 if bench.locked else 10):
            await bench.event(manual=1)
        elif draw < (0.04 if bench.locked else 0.6):
            await bench.event(locked=1 - bench.locked)
        elif draw < (0.4 if state == ClockLoopState.MEASURE else 0.08):
            slip = rng.choice((0, 1, -1, 32_767, -32_767, rng.randrange(-300, 300), rng.randrange(-9000, 9000)))
            both = {"err_sum": self.sum()} if rng.random() < 0.5 else {}
            await bench.event(slip=slip, **both)
        else:
            await bench.event(err_sum=self.sum())

    def sum(self) -> int:
        """Mostly long runs of small errors, else values around the two limits, 4 and 10 UIs."""
        rng = self.bench.rng
        if self.calm:
            self.calm -= 1
            return rng.randrange(-4 * UPDATE + 1, 4 * UPDATE)
        self.calm = rng.choice((0, 0, 0, 15, 16, 40))
        limit = rng.choice((4, 10)) * UPDATE + rng.randrange(-1, 2)
        largest = rng.choice((4 * UPDATE, 10 * UPDATE, 65_408))
        return rng.choice((limit, -limit, rng.randrange(-largest, largest)))


ALL_STEPS = {
    ("MANUAL", "MANUAL"), ("MANUAL", "MEASURE"), ("MANUAL", "HOLD"),
    ("HOLD", "HOLD"), ("HOLD", "MEASURE"), ("HOLD", "MANUAL"),
    ("MEASURE", "MEASURE"), ("MEASURE", "FAST"), ("MEASURE", "HOLD"), ("MEASURE", "MANUAL"),
    ("FAST", "FAST"), ("FAST", "TRACK"), ("FAST", "MEASURE"), ("FAST", "HOLD"), ("FAST", "MANUAL"),
    ("TRACK", "TRACK"), ("TRACK", "FAST"), ("TRACK", "MEASURE"), ("TRACK", "HOLD"), ("TRACK", "MANUAL"),
}


@cocotb.test()
async def long_random_sequence(dut) -> None:
    """The default gains, events at the smallest distance, every change of state."""
    bench = LoopBench(dut, 1)
    await bench.start()
    player = Player(bench)
    for number in range(9000):
        await player.step()
        if number % 1500 == 1499:
            await bench.reset()
    visited = {(a.name, b.name) for a, b in bench.visited}
    assert visited == ALL_STEPS, f"not reached: {ALL_STEPS - visited}"


@cocotb.test()
async def all_gains_and_both_rates(dut) -> None:
    """Every kp from 0 to 8 and every ki in both loops, changed on the way."""
    bench = LoopBench(dut, 2)
    await bench.start()
    player = Player(bench)
    rng = bench.rng
    for number in range(64):
        fast = LoopGains(number % 9, number % 16)
        narrow = LoopGains((number // 2 + 4) % 9, (number + 7) % 16)
        await bench.settings(ClockRate(rng.randrange(2)), fast, narrow)
        # At least one update of each loop, from any state
        await bench.event(manual=1 - bench.manual)
        if bench.manual:
            await bench.event(manual=0)
        if not bench.locked:
            await bench.event(locked=1)
        await bench.event(slip=rng.randrange(-6000, 6000))
        for _ in range(2 + 16):
            await bench.event(err_sum=rng.randrange(-511, 512))
        assert bench.model.state == ClockLoopState.TRACK
        for _ in range(6):
            await bench.event(err_sum=rng.choice((511, -511, rng.randrange(-511, 512))))
        for _ in range(25):
            await player.step()


@cocotb.test()
async def rate_counts_for_the_next_slip(dut) -> None:
    bench = LoopBench(dut, 3)
    await bench.start(ClockRate.FS_44K1)
    trims = []
    for rate in (ClockRate.FS_48K, ClockRate.FS_44K1, ClockRate.FS_48K):
        await bench.event(locked=1)
        await bench.settings(rate, FAST, NARROW)
        trims.append((await bench.event(slip=4000)).trim)
        await bench.event(manual=1, manual_trim=0)
        await bench.event(manual=0, locked=0)
    assert trims == [33_750, 31_007, 33_750]


@cocotb.test()
async def limits_of_the_trim(dut) -> None:
    """With large gains the integrator and the trim stay at the limit and leave it at once."""
    bench = LoopBench(dut, 4)
    strong = LoopGains(8, 15)
    await bench.start(fast=strong, narrow=strong)
    for sign in (1, -1):
        await bench.event(locked=1)
        assert (await bench.event(slip=sign * 32_767)).trim == sign * TRIM_LIMIT
        for _ in range(2):
            await bench.event(err_sum=0)
        for error in (1279, 1279, 511, 511, 511, -511, -511, 511, -1279, -1279, 3, 0):
            await bench.event(err_sum=sign * error)
        for _ in range(130):
            out = await bench.event(err_sum=-sign * 1279)
        assert out.trim == -sign * TRIM_LIMIT
        assert abs((await bench.event(err_sum=sign * 511)).trim) < TRIM_LIMIT
        await bench.event(locked=0)


@cocotb.test()
async def inputs_that_are_set_at_reset(dut) -> None:
    """The contract does not say whether locked = 1 or run_manual = 1 at the end of a reset is a
    change. Both are allowed, but the next event must make the state right."""
    bench = LoopBench(dut, 5)
    await bench.start()
    for locked, manual in ((1, 0), (0, 1), (1, 1)):
        for trim in (0, 1234, -70_000 & 0x1FFFF):
            trim = signed(trim)
            dut.rst.value = 1
            dut.locked.value, dut.run_manual.value, dut.run_manual_trim.value = locked, manual, trim
            await bench.edge
            await bench.edge
            assert bench.outputs() == (0, ClockLoopState.HOLD)
            dut.rst.value = 0
            await Timer(SETTLE * CLK_PS, "ps")
            await bench.edge
            stepped = Or25ClockLoop(ClockRate.FS_48K)
            stepped.step(locked=bool(locked), manual=bool(manual), manual_trim=trim)
            state = bench.outputs()
            assert state in ((0, ClockLoopState.HOLD), (stepped.trim, stepped.state))
            fresh = Or25ClockLoop(ClockRate.FS_48K)
            bench.model = stepped if state == (stepped.trim, stepped.state) else fresh
            bench.locked, bench.manual, bench.manual_trim = locked, manual, trim
            await bench.event(err_sum=100)
            await bench.event(locked=1 - locked)
            await bench.event(manual=0, locked=1)
            await bench.reset()


class DutLoop:
    """Stands in for the model in Ring, and asks the module instead when there is an event."""

    def __init__(self, bench: LoopBench) -> None:
        self.bench, self.rate = bench, bench.model.rate
        self.last = ClockLoopOutput(0, False, ClockLoopState.HOLD)
        self.locked = False

    def step(self, *, locked: bool, err_sum: int | None, slip: int | None) -> ClockLoopOutput:
        self.last = ClockLoopOutput(self.last.trim, False, self.last.state)
        # The model sees the first lock and a sum in different frames too
        changes = {"locked": int(locked)} if locked != self.locked else {}
        changes |= {} if err_sum is None else {"err_sum": err_sum}
        changes |= {} if slip is None else {"slip": slip}
        self.locked = locked
        if changes:
            self.last = resume(self._event)(changes)
        return self.last

    async def _event(self, changes: dict[str, int]) -> ClockLoopOutput:
        aligns = self.bench.aligns
        await self.bench.event(**changes)
        trim, state = self.bench.outputs()
        return ClockLoopOutput(trim, self.bench.aligns > aligns, ClockLoopState(state))


@cocotb.test()
@cocotb.parametrize(case=((ClockRate.FS_48K, 1100.0), (ClockRate.FS_44K1, -1100.0)))
async def closed_loop(dut, case: tuple[ClockRate, float]) -> None:
    """The module steers the clock of the plant in ref_model/tests/test_clock.py: it settles in
    time, stays within the buffer after a step of the ring, and holds the trim without lock."""
    rate, ppm = case
    bench = LoopBench(dut, 6)
    await bench.start(rate)
    ring = Ring(DutLoop(bench), ppm)

    def experiment() -> None:
        while ring.good < 480 and ring.frame < 5000:
            ring.run(1)
        assert ring.frame / (48_000 if rate else 44_100) < 0.050
        ring.run(8000)
        assert ring.states[-1] == ClockLoopState.TRACK
        assert ring.states.count(ClockLoopState.MEASURE) == 1
        assert ring.applied * ring.ppm_per_count == pytest.approx(ppm, abs=0.5)
        ring.errors.clear()
        ring.ppm += 20.0
        ring.run(10_000)
        assert max(map(abs, ring.errors)) <= 10
        trim = ring.loop.last.trim
        ring.locked = False
        ring.run(1000)
        assert ring.loop.last == ClockLoopOutput(trim, False, ClockLoopState.HOLD)
        ring.locked = True
        ring.run(6000)
        assert ring.states[-1] == ClockLoopState.TRACK
        assert max(map(abs, ring.errors[-1000:])) <= 2

    await bridge(experiment)()


def test_clock_loop() -> None:
    run("or25_clock_loop", __file__)

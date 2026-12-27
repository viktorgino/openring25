# SPDX-License-Identifier: MIT
"""Si5351A registers and the control loop of a TimingSlave."""

from __future__ import annotations

import math
import random
from fractions import Fraction

import pytest

from or25_ref.clock import (
    FEEDBACK_C,
    RATE_PLANS,
    TRIM_LIMIT,
    ClockLoopState,
    ClockRate,
    LoopGains,
    Or25ClockLoop,
    feedback_registers,
    setup_writes,
)

FS = {ClockRate.FS_44K1: 44_100, ClockRate.FS_48K: 48_000}
CRYSTAL = 25_000_000


def _divider(registers: bytes) -> Fraction:
    """Read a divider back, the inverse of the equations in AN619 section 3.2."""
    p3 = (registers[5] >> 4) << 16 | registers[0] << 8 | registers[1]
    p1 = (registers[2] & 3) << 16 | registers[3] << 8 | registers[4]
    p2 = (registers[5] & 15) << 16 | registers[6] << 8 | registers[7]
    assert p2 < p3
    return (Fraction(p1 + 512) + Fraction(p2, p3)) / 128


@pytest.mark.parametrize("rate", ClockRate)
def test_nominal_clock_is_exact(rate: ClockRate) -> None:
    memory = {}
    for first, data in setup_writes(rate):
        memory.update({first + k: value for k, value in enumerate(data)})
    vco = CRYSTAL * _divider(bytes(memory[r] for r in range(26, 34)))
    assert 600e6 <= vco <= 900e6
    assert vco / _divider(bytes(memory[r] for r in range(42, 50))) == 512 * FS[rate]
    assert memory[183] == 0x92 and memory[3] == 0xFE and memory[16] == 0x4F
    assert all(memory[r] == 0x80 for r in range(17, 24))


@pytest.mark.parametrize("rate", ClockRate)
def test_trim_moves_the_divider_by_its_counts(rate: ClockRate) -> None:
    plan = RATE_PLANS[rate]
    rng = random.Random(1)
    trims = [0, 1, -1, TRIM_LIMIT, -TRIM_LIMIT, *(rng.randint(-60_000, 60_000) for _ in range(300))]
    for trim in trims:
        want = plan.a + Fraction(plan.b + trim, FEEDBACK_C)
        assert _divider(feedback_registers(rate, trim)) == want
    for trim in (TRIM_LIMIT + 1, -TRIM_LIMIT - 1):
        with pytest.raises(ValueError):
            feedback_registers(rate, trim)


@pytest.mark.parametrize("rate", ClockRate)
def test_slip_gain(rate: ClockRate) -> None:
    """One slip step is a quarter UI in 1024 frames of 1024 UIs."""
    plan = RATE_PLANS[rate]
    counts = Fraction(1, 4 * 1024 * 1024) * (plan.a * FEEDBACK_C + plan.b)
    assert plan.slip_gain / 1024 == pytest.approx(float(counts), rel=1e-4)


class Ring:
    """A ring and the local clock, frame by frame."""

    def __init__(self, loop: Or25ClockLoop, ppm: float, seed: int = 1, delay: int = 16) -> None:
        plan = RATE_PLANS[loop.rate]
        self.loop, self.ppm, self.delay = loop, ppm, delay
        self.ppm_per_count = 1e6 / (plan.a * FEEDBACK_C + plan.b)
        self.rng = random.Random(seed)
        self.phase = self.rng.uniform(-512, 511)
        self.locked = True
        self.frame = 0
        self.good = 0
        self.applied = 0
        self.writes: list[tuple[int, int]] = []
        self.states: list[ClockLoopState] = []
        self.errors: list[int] = []
        self.align = False
        self._restart()

    def _restart(self) -> None:
        self.total, self.count, self.window, self.slip = 0, 0, -1, 0.0

    def run(self, frames: int, wander=lambda frame: 0.0) -> None:
        """wander: phase of the ring in UIs, added to its constant frequency."""
        for _ in range(frames):
            self.frame += 1
            while self.writes and self.writes[0][0] <= self.frame:
                self.applied = self.writes.pop(0)[1]
            drift = (self.ppm - self.applied * self.ppm_per_count) * 1024e-6
            drift += wander(self.frame) - wander(self.frame - 1)
            self.phase += drift
            err_sum = slip = None
            if self.locked:
                error = round(self.phase + self.rng.uniform(-0.5, 0.5))
                error = (error + 512) % 1024 - 512
                self.errors.append(error)
                self.good = self.good + 1 if abs(error) < 4 else 0
                if self.align:
                    self.phase, self.align = self.phase - error, False
                self.slip += 4 * drift
                self.window += 1
                if self.window == 0:
                    self.slip = 0.0
                elif self.window == 1024:
                    slip, self.window, self.slip = round(self.slip), 0, 0.0
                self.total += error
                self.count += 1
                if self.count == 128:
                    err_sum, self.total, self.count = self.total, 0, 0
            else:
                self._restart()
                self.good = 0
            out = self.loop.step(locked=self.locked, err_sum=err_sum, slip=slip)
            self.align = self.align or out.align
            if out.trim != (self.writes[-1][1] if self.writes else self.applied):
                self.writes.append((self.frame + self.delay, out.trim))
            if not self.states or self.states[-1] != out.state:
                self.states.append(out.state)


@pytest.mark.parametrize("rate", ClockRate)
@pytest.mark.parametrize("ppm", [-1100.0, -30.0, 0.0, 1100.0])
def test_settles_within_the_start_up_limit(rate: ClockRate, ppm: float) -> None:
    ring = Ring(Or25ClockLoop(rate), ppm)
    while ring.good < 480 and ring.frame < FS[rate]:
        ring.run(1)
    assert ring.frame / FS[rate] < 0.050  # the limit is 100 ms, phy_layer.md section 6.4
    ring.errors.clear()
    ring.run(FS[rate] // 2)
    assert ring.states[-1] == ClockLoopState.TRACK
    assert ring.states.count(ClockLoopState.MEASURE) == 1
    assert max(map(abs, ring.errors)) <= 2
    assert ring.applied * ring.ppm_per_count == pytest.approx(ppm, abs=0.5)


@pytest.mark.parametrize("step", [-25.0, 10.0, 25.0])
def test_follows_a_step_of_the_ring_within_the_buffer(step: float) -> None:
    ring = Ring(Or25ClockLoop(ClockRate.FS_48K), 300.0)
    ring.run(24_000)
    ring.errors.clear()
    ring.ppm += step
    ring.run(48_000)
    assert max(map(abs, ring.errors)) <= 10
    assert ring.states.count(ClockLoopState.MEASURE) == 1
    assert ring.states[-1] == ClockLoopState.TRACK
    # The integrator of the narrow loop needs about 1.4 s for the rest
    assert max(map(abs, ring.errors[-10_000:])) <= 2


def test_a_large_step_is_measured_again() -> None:
    ring = Ring(Or25ClockLoop(ClockRate.FS_48K), 0.0)
    ring.run(24_000)
    ring.ppm = 500.0
    ring.run(24_000)
    assert ring.states.count(ClockLoopState.MEASURE) == 2
    assert ring.states[-1] == ClockLoopState.TRACK
    assert max(map(abs, ring.errors[-5000:])) <= 2


def _gain_db(hertz: float) -> float:
    """Transfer from a phase wander of the ring to the local clock."""
    frames = int(48_000 * max(1.0, 4 / hertz))
    ring = Ring(Or25ClockLoop(ClockRate.FS_48K), 0.0)
    omega = 2 * math.pi * hertz / 48_000
    ring.run(8000)
    ring.run(frames, lambda frame: math.sin(omega * frame))
    ring.errors.clear()
    local = 0j
    for _ in range(frames // 2):
        ring.run(1, lambda frame: math.sin(omega * frame))
        angle = omega * ring.frame
        local += (math.sin(angle) - ring.phase) * complex(math.sin(angle), math.cos(angle))
    return 20 * math.log10(abs(local) * 2 / (frames // 2))


def test_jitter_transfer() -> None:
    assert _gain_db(1.0) < 0.1
    assert _gain_db(2.0) < 0.1
    assert -4.0 < _gain_db(20.0) < -2.0
    assert _gain_db(40.0) < -6.0


def test_holds_the_trim_without_lock() -> None:
    ring = Ring(Or25ClockLoop(ClockRate.FS_44K1), 200.0)
    ring.run(20_000)
    trim = ring.loop.trim
    ring.locked = False
    ring.run(5000)
    assert ring.loop.trim == trim and ring.states[-1] == ClockLoopState.HOLD
    ring.locked = True
    ring.run(20_000)
    assert ring.states[-1] == ClockLoopState.TRACK
    assert max(map(abs, ring.errors[-5000:])) <= 2


def test_manual_trim_and_limits() -> None:
    loop = Or25ClockLoop(ClockRate.FS_48K, fast=LoopGains(7, 15), narrow=LoopGains(7, 15))
    assert loop.step(locked=True, manual=True, manual_trim=99_999).trim == TRIM_LIMIT
    assert loop.step(locked=True, manual=True, manual_trim=-5).trim == -5
    assert loop.state == ClockLoopState.MANUAL
    out = loop.step(locked=True)
    assert (out.trim, out.state) == (-5, ClockLoopState.MEASURE)
    out = loop.step(locked=True, slip=-32_767)
    assert (out.trim, out.state, out.align) == (-TRIM_LIMIT, ClockLoopState.FAST, False)
    assert [loop.step(locked=True, err_sum=0).align for _ in range(3)] == [True, False, False]
    for _ in range(100):
        out = loop.step(locked=True, err_sum=-1279)
    assert out.trim == -TRIM_LIMIT

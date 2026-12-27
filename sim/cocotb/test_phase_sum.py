# SPDX-License-Identifier: Apache-2.0
"""or25_phase_sum. specs/gateware.md section 7.2. The sum is err_sum of Or25ClockLoop."""

from __future__ import annotations

import random
from collections.abc import Sequence

import cocotb
from or25_sim import run
from or25_tb import Bench, Trace, compare, measure_latency

from or25_ref.clock import UPDATE_FRAMES

OUTPUTS = ("sum_valid", "sum")
MAX_LATENCY = 2


def expected(inputs: dict[str, Sequence[int]]) -> Trace:
    """phase_err is given as a number from -512 to 511, the sum comes back as 17 bits."""
    rows, total, count, held = [], 0, 0, 0
    for locked, valid, error in zip(inputs["locked"], inputs["phase_valid"], inputs["phase_err"]):
        done = 0
        if not locked:
            total = count = 0
        elif valid:
            total, count = total + error, count + 1
            if count == UPDATE_FRAMES:
                held, done = total & 0x1FFFF, 1
                total = count = 0
        rows.append((done, held))
    return rows


class SumBench(Bench):
    latency = 0

    async def check(self, inputs: dict[str, Sequence[int]], what: str) -> Trace:
        if not self.latency:
            await self.reset()
            ones = 2 * UPDATE_FRAMES
            trace = await self.run({"locked": [1] * ones, "phase_valid": [1] * ones, "phase_err": [1] * ones})
            first = measure_latency(trace, lambda row: row[0] == 1, UPDATE_FRAMES + MAX_LATENCY)
            self.latency = first - UPDATE_FRAMES + 1
            assert 1 <= self.latency <= MAX_LATENCY, f"latency {self.latency}"
        await self.reset()
        trace = await self.run(inputs)
        compare(trace, expected(inputs), self.latency, what)
        return trace


@cocotb.test()
async def registered_outputs(dut) -> None:
    await Bench(dut, OUTPUTS).check_registered({"locked": 1, "phase_valid": 1, "phase_err": 10})


@cocotb.test()
async def largest_sums(dut) -> None:
    """Results in every cycle, at both ends of the range, without lock loss in between."""
    bench = SumBench(dut, OUTPUTS)
    errors = [e for e in (-512, 511, -1, 0, 1, -512) for _ in range(UPDATE_FRAMES)] + [0, 0, 0]
    trace = await bench.check(
        {"locked": [1] * len(errors), "phase_valid": [1] * len(errors), "phase_err": errors}, "constant errors"
    )
    assert (1, -65536 & 0x1FFFF) in trace and (1, 65408) in trace


@cocotb.test()
async def random_results_and_lock_losses(dut) -> None:
    """Also a loss of lock together with the last result of a sum, and one cycle around it."""
    bench = SumBench(dut, OUTPUTS)
    rng = random.Random(3)
    rows: list[tuple[int, int, int]] = []
    for part in range(60):
        density = rng.choice((1.0, 0.7, 0.3))
        results = rng.choice((UPDATE_FRAMES, UPDATE_FRAMES, UPDATE_FRAMES - 1, rng.randrange(1, 300)))
        low, high = rng.choice(((-512, 511), (-512, -400), (400, 511), (-4, 4)))
        count = 0
        while count < results:
            valid = int(rng.random() < density)
            count += valid
            rows.append((1, valid, rng.randint(low, high)))
        # With the last result, right after it, or some time later. Lost for one cycle or longer.
        if part % 3 == 0:
            rows[-1] = (0, 1, rows[-1][2])
        rows += [(1, 0, rng.randint(-512, 511))] * rng.choice((0, 0, 1, 2, 9))
        rows += [(0, rng.getrandbits(1), rng.randint(-512, 511)) for _ in range(rng.choice((0, 1, 1, 5)))]
    rows += [(1, 0, 0)] * 3
    columns = [list(column) for column in zip(*rows)]
    trace = await bench.check(dict(zip(("locked", "phase_valid", "phase_err"), columns)), "random")
    assert sum(row[0] for row in trace) > 20


@cocotb.test()
async def reset_starts_a_new_sum(dut) -> None:
    bench = SumBench(dut, OUTPUTS)
    rng = random.Random(4)
    for length in (1, 50, 127, 129, 200):
        for cycles in (length, 300):  # reset() checks that the outputs go to 0
            errors = [rng.randint(-512, 511) for _ in range(cycles)]
            await bench.check(
                {"locked": [1] * cycles, "phase_valid": [1] * cycles, "phase_err": errors}, f"after {length}"
            )


def test_phase_sum() -> None:
    run("or25_phase_sum", __file__)

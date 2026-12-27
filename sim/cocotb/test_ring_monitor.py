# SPDX-License-Identifier: Apache-2.0
"""or25_ring_monitor against Or25RingMonitor, cycle by cycle. specs/gateware.md section 4.2."""

from __future__ import annotations

import random

import cocotb
from or25_framing import MONITOR_INPUTS, MONITOR_OUTPUTS, RingMonitorModel
from or25_sim import run
from or25_stim import PRE_ALT, PRE_BLOCK, PRE_FRAME, PRE_NONE
from or25_tb import BatchBench, compare, measure_latency

from or25_ref import BD_MIN, LOCK_STABLE_FRAMES

MAX_LATENCY = 2
Row = tuple[int, ...]
IDLE: Row = (0, 0, 0, 0, 0, 0)
LOST: Row = (0, 1, 0, 0, 0, 0)
# Real frames are at least 512 cycles apart. Fewer cycles save time, and a module with a latency
# of 2 cannot need more than this.
GAP = [IDLE] * 3


def frame(bd: int, pre: int = PRE_FRAME, bmc_ok: int = 1, parity_ok: int = 1, lost: int = 0) -> Row:
    """With a line code error, or25_frame_lock never reports a good parity."""
    return (1, lost, pre, bmc_ok, bmc_ok & parity_ok, bd)


class MonitorBench(BatchBench):
    latency = 0

    def __init__(self, dut) -> None:
        super().__init__(dut, MONITOR_INPUTS, MONITOR_OUTPUTS)

    async def check(self, rows: list[Row], what: str, n_stable: int) -> list[tuple]:
        """Reset, play the rows, compare all outputs. Returns the expected outputs."""
        if not self.latency:
            await self.reset(cfg_n_stable=1)
            trace = await self.run([frame(15), IDLE, IDLE, IDLE])
            type(self).latency = measure_latency(trace, lambda row: row[1] == 1, MAX_LATENCY)
        await self.reset(cfg_n_stable=n_stable)
        rows = [*rows, *GAP]
        trace = await self.run(rows)
        model = RingMonitorModel(n_stable)
        expected = [model.step(row) for row in rows]
        compare(trace, expected, self.latency, f"{what}, n_stable={n_stable}")
        return expected


def spaced(events: list[Row]) -> list[Row]:
    return [row for event in events for row in (event, *GAP)]


@cocotb.test()
async def registered_outputs(dut) -> None:
    await MonitorBench(dut).check_registered(MONITOR_INPUTS, cfg_n_stable=1)


@cocotb.test()
async def every_descriptor_and_error(dut) -> None:
    """The held descriptor changes only with a frame that has no error at all."""
    bench = MonitorBench(dut)
    kinds = [
        (pre, bmc_ok, parity_ok)
        for pre in (PRE_NONE, PRE_BLOCK, PRE_FRAME, PRE_ALT)
        for bmc_ok, parity_ok in ((1, 1), (1, 0), (0, 0))
    ]
    for n_stable in (1, 2, 3):
        events = []
        for before in (0, 5, 6, 15):
            for bd in range(16):
                for kind in kinds:
                    events += [frame(before), frame(bd, *kind)]
        expected = await bench.check(spaced(events), "errors", n_stable)
        assert {row[3] for row in expected} == {0, 1}
        # The same as the first frames after a loss, when nothing is held yet
        events = [e for kind in kinds for e in (LOST, frame(9, *kind), frame(3, *kind))]
        events += [e for kind in kinds for e in (LOST, frame(9, *kind), frame(12, *kind))]
        await bench.check(spaced(events), "errors after a loss", n_stable)


@cocotb.test()
async def loss_of_lock(dut) -> None:
    """A loss clears everything, alone, in the cycle of a frame, or right after it."""
    bench = MonitorBench(dut)
    for n_stable in (1, 2, 5):
        rows: list[Row] = []
        for frames in range(8):
            for bd in (4, 12):
                for loss in ([LOST], [frame(bd, lost=1)], [frame(bd), LOST],
                             [frame(bd), IDLE, LOST], [frame(bd, lost=1), IDLE, LOST]):
                    rows += spaced([frame(bd)] * frames) + loss + GAP
        await bench.check(rows, "loss of lock", n_stable)


@cocotb.test()
async def large_counts(dut) -> None:
    """The lock is stable with frame n_stable, not before, and the count stops there."""
    bench = MonitorBench(dut)
    rng = random.Random(1)
    for n_stable in (255, 256, LOCK_STABLE_FRAMES, 12480, 16383):
        # The count goes on with errors and restarts with a loss. A valid descriptor before the
        # count is reached does not close the ring.
        events = [frame(8)] * (n_stable - 1) + [LOST]
        events += [
            frame(rng.randrange(16), rng.randrange(4), *rng.choice(((1, 1), (1, 0), (0, 0))))
            for _ in range(n_stable - 1)
        ]
        first_stable = 4 * len(events)
        events += [frame(9, PRE_NONE), frame(9, parity_ok=0), frame(9), frame(5), frame(9)]
        if n_stable < 1000 or n_stable == 16383:
            # Beyond the largest count, a counter that does not stop would start again at 0
            events += [frame(11)] * 16400
        expected = await bench.check(spaced(events), "large counts", n_stable)
        stable = [row[0] for row in expected]
        assert stable.index(1) == first_stable and all(stable[first_stable:])
        closed = [expected[first_stable + 4 * k][3] for k in range(5)]
        assert closed == [0, 0, 1, 0, 1]


@cocotb.test()
async def random_events(dut) -> None:
    bench = MonitorBench(dut)
    rng = random.Random(2)
    for n_stable in (1, 2, 3, 7, 20, 40):
        rows: list[Row] = []
        for _ in range(3000):
            errors = rng.choice(((1, 1), (1, 1), (1, 1), (1, 0), (0, 0)))
            bd = rng.choice((4, 5, BD_MIN, 7, rng.randrange(16)))
            lost = int(rng.random() < 0.5 / n_stable)
            alone = lost and rng.random() < 0.5
            rows.append(LOST if alone else frame(bd, rng.choice((0, 1, 2, 2, 3)), *errors, lost))
            rows += [IDLE] * rng.randrange(3, 7)
        await bench.check(rows, "random events", n_stable)


@cocotb.test()
async def reset_in_the_middle(dut) -> None:
    bench = MonitorBench(dut)
    for n_stable in (2, 6):
        for frames in range(8):
            for tail in ([], [frame(12)], [LOST], [frame(12), IDLE]):
                await bench.check(spaced([frame(12)] * frames) + tail, "before a reset", n_stable)
                await bench.check(spaced([frame(3)] * 7), "after a reset", n_stable)


def test_ring_monitor() -> None:
    run("or25_ring_monitor_batch", __file__)

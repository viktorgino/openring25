# SPDX-License-Identifier: Apache-2.0
"""or25_pfd against Or25PhaseDetector, cycle by cycle. specs/gateware.md section 2.5."""

from __future__ import annotations

import random
from collections import Counter

import cocotb
from cocotb.triggers import Timer
from or25_sim import run
from or25_tb import CLK_NS, Bench, compare, measure_latency, values

from or25_ref import FRAME_UIS, Or25PhaseDetector

INPUTS = ("locked", "checkpoint", "early", "late", "align")
RESULTS = ("phase_err", "phase_valid", "slip", "slip_valid", "settled")
MAX_LATENCY = 3
IDLE = dict.fromkeys(INPUTS, 0)
Cycle = dict[str, int]


class Model:
    """The model with the outputs of the module: numbers that keep their last value."""

    def __init__(self, settings: dict[str, int]) -> None:
        self.pfd = Or25PhaseDetector(**settings)
        self.phase_err = self.slip = 0
        self.seen: Counter[str] = Counter()

    def step(self, cycle: Cycle) -> tuple[int, ...]:
        pfd = self.pfd
        align_waits, good_frames, window = pfd._align_pending, pfd._good_frames, pfd._window_frames
        out = pfd.step(**{name: bool(value) for name, value in cycle.items()})
        if out.phase_err is not None:
            self.phase_err = out.phase_err
            distance = abs(out.phase_err) - pfd.settle_limit
            self.seen["phase error -512"] += out.phase_err == -512
            self.seen["phase error 511"] += out.phase_err == 511
            self.seen["just inside the limit"] += distance == -1
            self.seen["at the limit"] += distance == 0
            self.seen["align and checkpoint together"] += cycle["align"] and not align_waits
            self.seen["align while waiting"] += cycle["align"] and align_waits
            self.seen["align earlier"] += align_waits
        if out.slip is not None:
            self.slip = out.slip
            self.seen["positive slip"] += out.slip > 0
            self.seen["negative slip"] += out.slip < 0
        self.seen["settled"] += out.settled
        lost = not cycle["locked"]
        self.seen["loss of lock while settled"] += lost and good_frames >= pfd.settle_frames
        self.seen["loss of lock in a window"] += lost and (window or 0) > 0
        self.seen["align without lock"] += lost and cycle["align"]
        self.seen["checkpoint without lock"] += lost and cycle["checkpoint"]
        return (
            self.phase_err & 0x3FF,
            int(out.phase_err is not None),
            self.slip & 0xFFFF,
            int(out.slip is not None),
            int(out.settled),
        )


class PfdBench(Bench):
    def __init__(self, dut) -> None:
        super().__init__(dut, (*RESULTS, "local_cnt"))
        self.latency = 0

    async def setup(self, **settings: int) -> Model:
        """Reset with new settings, and measure the latency once with a checkpoint in cycle 0."""
        names = {f"cfg_{name}": value for name, value in settings.items()}
        await self.reset(**names)
        if not self.latency:
            cycle = IDLE | {"locked": 1, "checkpoint": 1}
            trace = await self.run({name: [value] * 4 for name, value in cycle.items()})
            self.latency = measure_latency(trace, lambda row: row[1] != 0, MAX_LATENCY)
            await self.reset(**names)
        return Model(settings)

    async def check(self, model: Model, cycles: list[Cycle], what: str) -> None:
        """Play from cycle 0 and compare all outputs."""
        trace = await self.run({name: [c[name] for c in cycles] for name in INPUTS})
        expected, counts = [], []
        for cycle in cycles:
            expected.append(model.step(cycle))
            counts.append(model.pfd.local_cnt)
        what = f"{what}, target {model.pfd.target_offset}, limit {model.pfd.settle_limit}"
        # local_cnt has no latency: after edge k it shows the count of cycle k + 1
        wrong = [k for k, (row, count) in enumerate(zip(trace, counts)) if row[-1] != count]
        assert not wrong, f"{what}: local_cnt is wrong first after edge {wrong[0]}"
        compare([row[:-1] for row in trace], expected, self.latency, what)


def random_cycles(
    rng: random.Random, count: int, *, checkpoint: float, lost: float = 0.0, align: float = 0.0,
    early: float = 0.1, late: float = 0.1,
) -> list[Cycle]:
    """Each input is set in a random part of the cycles. lost: chance to lose or find the lock."""
    cycles, locked = [], 1
    for _ in range(count):
        locked ^= rng.random() < lost * (1 if locked else 5)
        cycles.append({
            "locked": locked,
            "checkpoint": int(rng.random() < checkpoint),
            "early": int(rng.random() < early),
            "late": int(rng.random() < late),
            "align": int(rng.random() < align),
        })
    return cycles


@cocotb.test()
async def registered_outputs(dut) -> None:
    await PfdBench(dut).check_registered(
        dict.fromkeys(INPUTS, 1),
        cfg_target_offset=5, cfg_settle_limit=511, cfg_settle_frames=2, cfg_slip_frames=2,
    )


@cocotb.test()
async def real_frames(dut) -> None:
    """One checkpoint per frame, with drift, a loss of lock, and an align as at start-up."""
    bench = PfdBench(dut)
    model = await bench.setup(target_offset=1000, settle_limit=4, settle_frames=3, slip_frames=4)
    cycles = [IDLE] * 100
    for frame in range(24):
        # The ring is faster at first, then it runs at the same rate
        length = FRAME_UIS - 3 if frame < 10 else FRAME_UIS
        part = [IDLE | {"locked": 1} for _ in range(length)]
        part[7]["checkpoint"] = 1
        for k in range(3 * 4 if frame < 10 else 0):
            part[60 * k + 20]["early"] = 1
        part[500]["align"] = int(frame == 11)
        if frame == 19:
            part[600:700] = [IDLE] * 100
        cycles += part
    await bench.check(model, cycles, "real frames")
    assert model.seen["align earlier"] == 1
    assert model.seen["positive slip"] >= 2
    assert model.seen["loss of lock while settled"] == 1
    assert model.pfd._good_frames == 3


@cocotb.test()
async def random_inputs(dut) -> None:
    """All cases of the model, with checkpoints that are far closer than on a ring."""
    bench = PfdBench(dut)
    rng = random.Random(1)
    seen: Counter[str] = Counter()
    settings = [(0, 1, 1, 1), (1023, 511, 1, 2), (512, 256, 3, 1), (1, 511, 7, 5), (511, 2, 1, 3)]
    settings += [
        (rng.randrange(1024), rng.randint(1, 511), rng.randint(1, 9), rng.randint(1, 40))
        for _ in range(7)
    ]
    for target, limit, good, window in settings:
        for checkpoint in (0.02, 0.4):
            model = await bench.setup(
                target_offset=target, settle_limit=limit, settle_frames=good, slip_frames=window
            )
            cycles = random_cycles(
                rng, 2500, checkpoint=checkpoint, lost=0.01, align=0.02,
                early=rng.choice((0.02, 0.5)), late=rng.choice((0.02, 0.5)),
            )
            await bench.check(model, cycles, "random inputs")
            seen += model.seen
    # The two ends of the phase error need the test after this one
    missing = [c for c in model.seen if seen[c] == 0 and not c.startswith("phase error")]
    assert not missing, f"never occurred: {missing}"


@cocotb.test()
async def phase_error_at_every_count(dut) -> None:
    """A checkpoint in every cycle gives all 1024 phase errors and meets both limits."""
    bench = PfdBench(dut)
    cycles = [IDLE | {"locked": 1, "checkpoint": 1}] * (FRAME_UIS + 30)
    for target, limit in ((0, 511), (1023, 1), (300, 77)):
        model = await bench.setup(
            target_offset=target, settle_limit=limit, settle_frames=1, slip_frames=4095
        )
        await bench.check(model, cycles, "every count")
        cases = ("phase error -512", "phase error 511", "just inside the limit", "at the limit")
        for case in cases:
            assert model.seen[case] > 0, case


@cocotb.test()
async def align(dut) -> None:
    """A request waits for the next checkpoint, even through a loss of lock, and acts once."""
    bench = PfdBench(dut)
    rng = random.Random(2)
    for target in (0, 1022, 1023, 77):
        model = await bench.setup(
            target_offset=target, settle_limit=1, settle_frames=2, slip_frames=2
        )
        locked, checkpoint = IDLE | {"locked": 1}, IDLE | {"locked": 1, "checkpoint": 1}
        cycles = [locked] * rng.randint(3, 40) + [checkpoint]
        cycles += [locked] * 9 + [IDLE | {"align": 1}] + [IDLE] * 5 + [IDLE | {"checkpoint": 1}]
        # Lock is back: this checkpoint moves the counter, and one frame later the error is 0
        cycles += [locked] * 20 + [checkpoint] + [locked] * (FRAME_UIS - 1) + [checkpoint]
        cycles += [locked] * (FRAME_UIS - 1) + [checkpoint] + [locked] * 5
        # A second checkpoint after 6 cycles must not align again
        cycles += [checkpoint] + [locked] * 5 + [checkpoint | {"align": 1}] + [locked] * 9
        await bench.check(model, cycles, "align")
        assert model.seen["align and checkpoint together"] == 1
        assert model.seen["settled"] > 0, "the error was not 0 after the align"


@cocotb.test()
async def largest_frame_counts(dut) -> None:
    """settle_frames and slip_frames of 4095 use all 12 bits."""
    bench = PfdBench(dut)
    rng = random.Random(3)
    model = await bench.setup(
        target_offset=9, settle_limit=511, settle_frames=4095, slip_frames=4095
    )
    cycles = []
    for k in range(4250):
        # The two phase errors outside the largest limit would start the count again
        in_range = abs((9 - k + 512) % FRAME_UIS - 512) < 511
        early = rng.getrandbits(1)
        cycles.append(IDLE | {"locked": 1, "checkpoint": int(in_range), "early": early})
    await bench.check(model, cycles, "4095 frames")
    assert model.seen["settled"] > 0
    assert model.seen["positive slip"] == 1


@cocotb.test()
async def local_start_marks_the_first_cycle(dut) -> None:
    """In reset, while counting, and after a jump to any count."""
    bench, rng = PfdBench(dut), random.Random(8)
    for target in (1023, 0, 1022, 700):
        await bench.setup(target_offset=target, settle_limit=4, settle_frames=3, slip_frames=2)
        dut.rst.value = 1
        await bench.edge
        assert int(dut.local_start.value) == 1
        dut.rst.value = 0
        dut.locked.value = 1
        starts = 0
        for _ in range(4000):
            dut.checkpoint.value = dut.align.value = rng.random() < 0.002
            await bench.edge
            assert int(dut.local_start.value) == (int(dut.local_cnt.value) == 0)
            starts += int(dut.local_start.value)
        assert starts > 1


async def hold(bench: PfdBench, model: Model, cycles: int, **inputs: int) -> None:
    """Keep the inputs for many cycles and compare only at the end, to save time."""
    cycle = IDLE | {"locked": 1} | inputs
    for name, value in cycle.items():
        getattr(bench.dut, name).value = value
    bench.dut.rst.value = 0
    # Waiting for the time and then for one edge is much faster than waiting for every edge
    await Timer(cycles * CLK_NS - CLK_NS // 4, "ns")
    await bench.edge
    for _ in range(cycles):
        expected = model.step(cycle)
    # Every call ends with idle cycles, so the latency does not matter here
    got = values(bench.outputs)
    if not any(inputs.values()):
        assert got == (*expected, model.pfd.local_cnt)


async def one_window(bench: PfdBench, steps: list[tuple[str, int]], settings: dict) -> int:
    """Send phase steps of the CDR in one window and return the slip, compared with the model."""
    model = await bench.setup(**settings)
    await hold(bench, model, 1, checkpoint=1)
    for direction, count in steps:
        await hold(bench, model, count, **{direction: 1})
    await hold(bench, model, 1, checkpoint=1)
    await hold(bench, model, 8)
    assert model.seen["positive slip"] + model.seen["negative slip"] == 1
    return model.slip


@cocotb.test()
async def slip_saturates(dut) -> None:
    bench = PfdBench(dut)
    settings = {"target_offset": 0, "settle_limit": 4, "settle_frames": 480, "slip_frames": 1}
    assert await one_window(bench, [("early", 32768)], settings) == 32767
    # -32768 would fit into 16 bits, but the limits are the same on both sides
    assert await one_window(bench, [("late", 32768)], settings) == -32767
    # The sum has more bits than the result. Here its lowest 16 bits are a small number again.
    for direction, limit in (("early", 32767), ("late", -32767)):
        for count in (32769, 65541):
            assert await one_window(bench, [(direction, count)], settings) == limit


@cocotb.test()
async def slip_saturates_at_any_sum(dut) -> None:
    """The longest window can give a sum of more than 4 million, which takes too long to count
    up here. So this test puts the sum into the register slip_sum of the module."""
    bench = PfdBench(dut)
    settings = {"target_offset": 0, "settle_limit": 4, "settle_frames": 480, "slip_frames": 1}
    for bit in range(15, 23):
        for total in (2**bit, 2**bit + 5, -(2**bit), -(2**bit) - 1):
            model = await bench.setup(**settings)
            await hold(bench, model, 1, checkpoint=1)
            await hold(bench, model, 6)
            dut.slip_sum.value = total & 0xFFFFFF
            model.pfd._slip = total
            await hold(bench, model, 3)
            await hold(bench, model, 1, checkpoint=1)
            await hold(bench, model, 8)
            assert model.slip == (32767 if total > 0 else -32767)


@cocotb.test()
async def slip_saturates_only_in_the_result(dut) -> None:
    """The model counts on beyond the limit and cuts the result. So a window that goes over the
    limit and comes back gives the true sum."""
    bench = PfdBench(dut)
    settings = {"target_offset": 0, "settle_limit": 4, "settle_frames": 480, "slip_frames": 1}
    assert await one_window(bench, [("early", 33500), ("late", 2000)], settings) == 31500
    assert await one_window(bench, [("late", 33500), ("early", 2000)], settings) == -31500


def test_pfd() -> None:
    run("or25_pfd", __file__)

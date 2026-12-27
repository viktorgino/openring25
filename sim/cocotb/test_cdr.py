# SPDX-License-Identifier: Apache-2.0
"""or25_cdr against Or25QuadCdr, cycle by cycle. specs/gateware.md section 2.1."""

from __future__ import annotations

import itertools
import random
from collections import Counter

import cocotb
from or25_sim import run
from or25_stim import received_samples
from or25_tb import Bench, compare, measure_latency

from or25_ref import Or25QuadCdr

OUTPUTS = ("ui_n", "ui", "early", "late", "jog")
MAX_LATENCY = 3
Samples = list[tuple[int, int, int, int]]

# Seen in the model, summed over all tests of a run. The last test checks that none is missing.
total: Counter[str] = Counter()


def model_outputs(samples: Samples, n_cdr: int, n_viol: int) -> tuple[list[tuple], Counter[str]]:
    """Expected outputs per cycle, and how often each interesting case occurred."""
    cdr = Or25QuadCdr(n_cdr=n_cdr, n_viol=n_viol)
    rows, seen = [], Counter()
    before = (0, 0, 0)
    for rx_q in samples:
        held, jog_left = cdr.hold_after_skip, cdr._jog_steps_left
        viol, acc = cdr.viol_cnt, cdr.err_acc
        uis = cdr.step_cycle(rx_q)
        now = (cdr.early_step_count, cdr.late_step_count, cdr.jog_count)
        early, late, jog = (int(a != b) for a, b in zip(now, before))
        before = now
        rows.append((len(uis), sum(ui << i for i, ui in enumerate(uis)), early, late, jog))
        seen["early wrap, 2 UIs"] += early and len(uis) == 2
        seen["early step, 1 UI"] += early and len(uis) == 1
        seen["late wrap, 0 UIs"] += late and not uis
        seen["late step, 1 UI"] += late and len(uis) == 1
        seen["jog"] += jog
        seen["jog wrap, 0 UIs"] += jog_left > 0 and not held and not uis
        seen["hold during jog"] += jog_left > 0 and held
        seen["jog with an early step"] += jog and early
        seen["jog with a late step"] += jog and late
        seen["jog on the first of 2 UIs"] += jog and len(uis) == 2 and cdr.viol_cnt == 1
        seen["jog clears a vote sum"] += jog and acc != 0
        seen["violations forgotten"] += viol > 0 and cdr.viol_cnt == 0 and not jog
        seen["quiet input"] += cdr._run_uis == 3 and cdr._cycles_since_edge == 4
    return rows, seen


async def check(
    bench: Bench, samples: Samples, what: str, n_cdr: int = 8, n_viol: int = 16
) -> Counter[str]:
    """Reset, play samples, compare every output in every cycle."""
    await bench.reset(cfg_n_cdr=n_cdr, cfg_n_viol=n_viol)
    trace = await bench.run({"rx_q": [int("".join(map(str, s)), 2) for s in samples]})
    latency = measure_latency(trace, lambda row: row[0] != 0, MAX_LATENCY)
    expected, seen = model_outputs(samples, n_cdr, n_viol)
    total.update(seen)
    compare(trace, expected, latency, f"{what}, n_cdr={n_cdr}, n_viol={n_viol}")
    return seen


def random_runs(rng: random.Random, cycles: int, shortest: int, longest: int) -> Samples:
    """Levels that last a random number of samples. Reaches states that no valid signal does."""
    flat: list[int] = []
    level = rng.getrandbits(1)
    while len(flat) < 4 * cycles:
        flat += [level] * rng.randint(shortest, longest)
        level ^= 1
    return [tuple(flat[4 * k : 4 * k + 4]) for k in range(cycles)]


class Steer:
    """Builds samples from edges, while the model tells the state that they lead to."""

    # Edges before the 4 samples that give no vote in each phase. With SAME the next UI is equal
    # to the last one, with OTHER it is not.
    SAME = {0: (0, 0, 1, 1), 1: (1, 0, 0, 1), 2: (1, 1, 0, 0), 3: (0, 1, 1, 0)}
    OTHER = {0: (0, 0, 0, 1), 3: (0, 0, 1, 0)}

    def __init__(self, n_cdr: int, n_viol: int) -> None:
        self.model = Or25QuadCdr(n_cdr=n_cdr, n_viol=n_viol)
        self.samples: Samples = []
        self.level = 0

    def cycle(self, edges: tuple[int, ...]) -> int:
        """Add one cycle and return its number of UIs."""
        levels = []
        for edge in edges:
            self.level ^= edge
            levels.append(self.level)
        self.samples.append(tuple(levels))
        return len(self.model.step_cycle(tuple(levels)))

    def same(self) -> None:
        self.cycle(self.SAME[self.model.phase])

    def other(self) -> None:
        self.cycle(self.OTHER[self.model.phase])


def violations_and_clean_uis(
    n_cdr: int, n_viol: int, violations: int, clean: int, wrap: tuple[int, int] | None, tail: int
) -> Samples:
    """Violations, clean UIs, a cycle with 2 UIs, tail clean UIs, and violations up to 2 jogs.

    wrap: the length of the run that the first of the 2 UIs continues, and whether the second one
    is equal to it. Without wrap there is no cycle with 2 UIs.
    """
    steer = Steer(n_cdr, n_viol)
    model = steer.model
    run_before, equal = wrap or (0, 0)
    while model.phase == 2:
        steer.cycle((0, 0, 0, 1))
    while model.phase == 1:
        steer.cycle((0, 0, 1, 0))
    if violations:
        while model._run_uis < 2 or model.viol_cnt < violations - 1:
            steer.same()
        steer.other()
    assert (model.phase, model.viol_cnt, model.err_acc) == (0, violations, 0)
    if wrap:
        for _ in range(n_cdr - 1):
            steer.cycle((0, 1, 0, 0))  # early votes, one short of a step
    while model._clean_uis != clean - run_before:
        steer.other()
    for _ in range(run_before):
        steer.same()
    assert (model._clean_uis, model.viol_cnt) == (clean, violations)
    if wrap:
        assert steer.cycle((0, 1, 0, equal)) == 2
    for _ in range(0 if model.jog_count else tail):
        steer.other()
    while model.jog_count < 2:
        steer.same()
    for _ in range(8):
        steer.same()
    return steer.samples


@cocotb.test()
async def registered_outputs(dut) -> None:
    await Bench(dut, OUTPUTS).check_registered({"rx_q": 4}, cfg_n_cdr=4, cfg_n_viol=8)


@cocotb.test()
async def clean_streams(dut) -> None:
    bench = Bench(dut, OUTPUTS)
    rng = random.Random(1)
    for ppm in (-1100, -200, 0, 200, 1100):
        seen = Counter()
        for phase in (0.05, 0.30, 0.55, 0.80):
            samples = received_samples(rng, 4, ppm_offset=ppm, initial_phase_ui=phase)
            seen += await check(bench, samples, f"{ppm} ppm, phase {phase}")
        # More than one step in the direction of the offset, and wraps at the large offsets
        assert ppm <= 0 or seen["early step, 1 UI"] + seen["early wrap, 2 UIs"] > 1
        assert ppm >= 0 or seen["late step, 1 UI"] + seen["late wrap, 0 UIs"] > 1
        assert ppm != 1100 or seen["early wrap, 2 UIs"] > 1
        assert ppm != -1100 or seen["late wrap, 0 UIs"] > 1


@cocotb.test()
async def distortion_and_jitter(dut) -> None:
    """The receiver output limits of phy_layer.md section 2.3, and signals far beyond them."""
    bench = Bench(dut, OUTPUTS)
    rng = random.Random(2)
    seen = Counter()
    for dcd, jitter_pp in ((0.316, 0.084), (-0.15, 0.107), (0.316, 0.0), (0.5, 0.0), (-0.5, 0.5)):
        for n_cdr, n_viol in ((4, 8), (8, 16), (16, 31)):
            for ppm in (0.0, 300.0):
                samples = received_samples(
                    rng, 2, dcd_ui=dcd, jitter_pp=jitter_pp, ppm_offset=ppm,
                    initial_phase_ui=rng.random(),
                )
                what = f"distortion {dcd}, jitter {jitter_pp}, {ppm} ppm"
                seen += await check(bench, samples, what, n_cdr, n_viol)
    assert seen["jog"] > 10
    assert seen["hold during jog"] > 0


@cocotb.test()
async def arbitrary_samples(dut) -> None:
    """The contract holds for any input, not only for valid signals."""
    bench = Bench(dut, OUTPUTS)
    rng = random.Random(3)
    for n_cdr in (4, 8, 16):
        for n_viol in (8, 16, 31):
            samples = [tuple(rng.choices((0, 1), k=4)) for _ in range(1500)]
            await check(bench, samples, "random samples", n_cdr, n_viol)
            for shortest, longest in ((1, 12), (3, 6), (6, 20)):
                samples = random_runs(rng, 1500, shortest, longest)
                await check(bench, samples, f"runs of {shortest}..{longest}", n_cdr, n_viol)
    # Seeds that were searched for a jog on the first of two UIs, which is rare
    for seed in (30, 35, 73):
        seen = await check(bench, random_runs(random.Random(seed), 400, 1, 3), "seed", 4, 8)
        assert seen["jog on the first of 2 UIs"] > 0


@cocotb.test()
async def constant_input(dut) -> None:
    """No light gives no jog. An edge before cycle 0 does not count, so a stream after it does
    not reach the violation limit too early."""
    bench = Bench(dut, OUTPUTS)
    rng = random.Random(4)
    for level in (0, 1):
        for other in (0, 1):
            # The level in reset must not leave an edge behind
            dut.rx_q.value = 15 * other
            seen = await check(bench, [(level,) * 4] * 200, f"constant {level}")
            assert seen["jog"] == 0
            samples = [(level,) * 4] * 6 + random_runs(rng, 300, 9, 12)
            dut.rx_q.value = 15 * other
            seen = await check(bench, samples, f"constant {level}, then long pulses", 8, 31)
            assert seen["jog"] > 0


@cocotb.test()
async def when_violations_are_forgotten(dut) -> None:
    """The limits of both counters of the violation detector, with every kind of 2-UI cycle."""
    bench = Bench(dut, OUTPUTS)
    wraps = [None, *itertools.product((0, 1, 2), (0, 1))]
    lengths = [(clean, 0) for clean in (61, 62, 63)]
    lengths += [(10, tail) for tail in (0, 50, 51, 52, 53, 60, 61, 62, 63, 64)]
    for violations, wrap, (clean, tail) in itertools.product((1, 4, 5, 6, 7), wraps, lengths):
        samples = violations_and_clean_uis(4, 8, violations, clean, wrap, tail)
        what = f"{violations} violations, {clean} clean UIs, 2-UI cycle {wrap}, then {tail}"
        await check(bench, samples, what, 4, 8)


@cocotb.test()
async def reset_in_the_middle(dut) -> None:
    """One cycle of reset clears every kind of state, whenever it comes."""
    bench = Bench(dut, OUTPUTS)
    rng = random.Random(5)
    cases = {
        "during a jog": lambda m: m._jog_steps_left == 2,
        "during the hold of a jog": lambda m: m.hold_after_skip and m._jog_steps_left > 0,
        "during a hold": lambda m: m.hold_after_skip and m._jog_steps_left == 0,
        "in phase 0": lambda m: m.phase == 0 and m.err_acc > 1,
        "in phase 3": lambda m: m.phase == 3 and m.err_acc < -1,
        "before a jog": lambda m: m.viol_cnt == m.n_viol - 1,
        "just before violations are forgotten": lambda m: m._clean_uis > 58 and m.viol_cnt > 0,
    }
    for what, reached in cases.items():
        for _ in range(3):
            model = Or25QuadCdr(n_cdr=4, n_viol=8)
            samples = random_runs(rng, 20000, 3, 9)
            for length, rx_q in enumerate(samples, 1):
                model.step_cycle(rx_q)
                if length > 5 and reached(model):
                    break
            else:
                raise AssertionError(f"stimulus never got to the state {what}")
            await check(bench, samples[:length], f"up to the reset {what}", 4, 8)
            await check(bench, random_runs(rng, 400, 2, 7), f"after a reset {what}", 4, 8)


@cocotb.test()
async def zz_every_case_occurred(dut) -> None:
    """Runs last. Proves that the stimulus reached every case named in model_outputs."""
    missing = [case for case, count in total.items() if count == 0]
    assert total and not missing, f"never occurred: {missing}"
    cocotb.log.info("cases: %s", dict(total))


def test_cdr() -> None:
    run("or25_cdr", __file__)

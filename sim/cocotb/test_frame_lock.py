# SPDX-License-Identifier: Apache-2.0
"""or25_frame_lock against Or25FrameLockFsm, cycle by cycle. specs/gateware.md section 4.1."""

from __future__ import annotations

import random
from collections import Counter
from collections.abc import Iterator, Sequence
from itertools import chain, repeat

import cocotb
from or25_framing import (
    FRAME_LOCK_INPUTS,
    FRAME_LOCK_OUTPUTS,
    FrameLockModel,
    frame_lock_inputs,
)
from or25_sim import run
from or25_stim import (
    MODEL_TO_PORT,
    PRE_ALT,
    PRE_BLOCK,
    PRE_FRAME,
    Stream,
    Ui,
    random_frame,
    random_sizes,
    split,
)
from or25_tb import BatchBench, compare, measure_latency

from or25_ref import FRAME_UIS, PREAMBLE_WAVEFORMS, FrameLockState, FrameWireProfile

MAX_LATENCY = 3
TAIL: list[Ui] = [()] * MAX_LATENCY  # shows the results of the last UIs
PROFILES = [FrameWireProfile(m, p) for m in (True, False) for p in (True, False)]

# Seen in the model, summed over all tests of a run. The last test checks that none is missing.
total: Counter[str] = Counter()


def sizes(first: int = 2, size: int = 2) -> Iterator[int]:
    """With size 2, first 1 or 2 decides which UIs share a cycle."""
    return chain((first,), repeat(size))


class LockBench(BatchBench):
    latency = 0

    def __init__(self, dut) -> None:
        super().__init__(dut, FRAME_LOCK_INPUTS, FRAME_LOCK_OUTPUTS)

    async def setup(self, profile: FrameWireProfile, thresholds: dict[str, int]) -> None:
        defaults = {"k_lock": 3, "k_loss": 3, "los_timeout": 64}
        settings = {f"cfg_{name}": value for name, value in {**defaults, **thresholds}.items()}
        settings["cfg_msb_first"] = int(profile.msb_first)
        settings["cfg_parity_bd"] = int(profile.parity_covers_bd)
        await self.reset(**settings)

    async def check(
        self,
        cycles: Sequence[Ui],
        what: str,
        profile: FrameWireProfile = PROFILES[0],
        **thresholds: int,
    ) -> FrameLockModel:
        """Reset, play the cycles and compare all outputs in every cycle."""
        if not self.latency:
            # The first edge starts the hunt, which shows in state
            await self.setup(profile, {})
            trace = await self.run(frame_lock_inputs([(0, 1), *TAIL]))
            type(self).latency = measure_latency(trace, lambda row: row[0] == 1, MAX_LATENCY)
        await self.setup(profile, thresholds)
        cycles = [*cycles, *TAIL]
        trace = await self.run(frame_lock_inputs(cycles))
        model = FrameLockModel(profile=profile, **thresholds)
        expected = [model.step(uis) for uis in cycles]
        compare(trace, expected, self.latency, f"{what}, {profile}, {thresholds}")
        total.update(model.seen)
        return model


def frames_done(model: FrameLockModel) -> int:
    return sum(result.frame_locked for result in model.results)


@cocotb.test()
async def registered_outputs(dut) -> None:
    # in_n = 3 is not allowed, so only its lowest bit moves
    await LockBench(dut).check_registered(
        {"in_n": 1, "in_ui": 1, "in_pre0": 2},
        cfg_k_lock=1, cfg_k_loss=1, cfg_los_timeout=3, cfg_msb_first=1, cfg_parity_bd=1,
    )


@cocotb.test()
async def good_frames(dut) -> None:
    """Every profile and preamble type, both polarities, and any number of UIs per cycle."""
    bench = LockBench(dut)
    rng = random.Random(1)
    rates = ((1, 0, 0), (0, 1, 0), (0, 0, 1), (1, 2, 1), (1, 40, 1), (3, 1, 0), (1, 0, 1))
    for profile in PROFILES:
        for number, weights in enumerate(rates if profile == PROFILES[0] else rates[2:4]):
            stream = Stream(rng, (number % 2, 1 - number % 2), profile)
            types = [PRE_BLOCK, PRE_FRAME, PRE_ALT] * 2
            rng.shuffle(types)
            for pre_type in types:
                stream.frame(pre_type)
            if weights[1:] == (0, 0):
                weights = (1, 1, 0)
            model = await bench.check(
                split(stream.uis, random_sizes(rng, weights)), "good frames", profile
            )
            assert [MODEL_TO_PORT[r.preamble_type] for r in model.results] == types[3:]
            assert all(r.bmc_ok and r.parity_ok for r in model.results)


@cocotb.test()
async def line_errors(dut) -> None:
    """One wrong data bit, or one missing edge, in every field of the frame."""
    bench = LockBench(dut)
    rng = random.Random(2)
    # Bits: descriptor, first and last payload byte, control bytes, status, parity
    bits = [*range(4, 10), 15, 300, 487, 488, 495, 496, 503, *range(504, 512)]
    bits += [rng.randrange(8, 504) for _ in range(6)]
    for profile in PROFILES:
        for first_ui in (0, 1):  # 0: line code error. 1: the bit is wrong.
            stream = Stream(rng, profile=profile)
            for _ in range(3):
                stream.frame()
            for bit in bits:
                start = stream.frame()
                stream.invert_from(start + 2 * bit + first_ui)
            stream.frame()
            first = rng.choice((1, 2))
            model = await bench.check(
                split(stream.uis, sizes(first)), "line errors", profile
            )
            results = model.results[:-1]
            assert len(results) == len(bits)
            ignored = 0 if profile.parity_covers_bd else 4
            for bit, result in zip(bits, results):
                assert result.preamble_ok
                assert result.bmc_ok == bool(first_ui)
                assert result.parity_ok == (first_ui == 1 and bit < 4 + ignored)


@cocotb.test()
async def frame_counts(dut) -> None:
    """k_lock good preambles after the first one to lock, k_loss bad ones in a row to unlock."""
    bench = LockBench(dut)
    rng = random.Random(3)
    waveforms = {(prev, *waveform) for (_, prev), waveform in PREAMBLE_WAVEFORMS.items()}

    def bad_frame(stream: Stream) -> None:
        start = stream.frame(rng.choice((PRE_BLOCK, PRE_FRAME, PRE_ALT)))
        good = stream.uis[start : start + 8]
        while (stream.uis[start - 1], *stream.uis[start : start + 8]) in waveforms:
            stream.uis[start : start + 8] = good
            stream.uis[start + rng.randrange(8)] ^= 1

    pairs = [(1, 1), (1, 2), (2, 1), (3, 3), (4, 15), (15, 4)]
    for k_lock, k_loss in pairs:
        stream = Stream(rng)
        for good, bad in ((1, 0), (k_lock + 2, k_loss - 1), (1, k_loss - 1), (1, k_loss),
                          (k_lock, 1), (k_lock + 2, k_loss)):
            for _ in range(good):
                stream.frame()
            for _ in range(bad):
                bad_frame(stream)
        stream.frame()
        model = await bench.check(
            split(stream.uis, sizes(rng.choice((1, 2)))), "frame counts",
            k_lock=k_lock, k_loss=k_loss,
        )
        # k_lock frames pass before the lock, and the frame in which it is lost gives no result.
        # The k_lock good frames after the first loss are one too few to lock again.
        done = [result.frame_locked for result in model.results]
        assert done == [True] * (3 * k_loss + 2) + [False] + [True] * (k_loss + 1) + [False], done
        unknown = sum(r.frame_locked and not r.preamble_ok for r in model.results)
        assert unknown == 4 * (k_loss - 1)

    # Bad preambles from before a loss of signal do not count in the next lock
    for before, k_loss in ((1, 2), (2, 3), (1, 3), (14, 15)):
        stream = Stream(rng)
        for _ in range(3):
            stream.frame()
        for _ in range(before):
            bad_frame(stream)
        stream.uis += [stream.uis[-1] ^ 1] * 70
        for _ in range(2):
            stream.frame()
        for _ in range(k_loss - 1):
            bad_frame(stream)
        stream.frame()
        model = await bench.check(
            split(stream.uis, sizes()), "frame counts after a loss of signal",
            k_lock=1, k_loss=k_loss,
        )
        assert [result.frame_locked for result in model.results].count(False) == 1


@cocotb.test()
async def signal_loss(dut) -> None:
    """A run of one UI more than los_timeout ends every state at once, a shorter one does not."""
    bench = LockBench(dut)
    rng = random.Random(4)
    for timeout in (2, 3, 4, 63, 64, 65, 254, 255):
        for length in (timeout, timeout + 1, timeout + 2, timeout + 300):
            for frames in (0, 1, 3):  # the run comes in the hunt, before the lock, in the lock
                stream = Stream(rng, (0, 1))
                for _ in range(frames):
                    stream.frame()
                if frames:
                    del stream.uis[-600:]  # keep the run away from the checkpoint
                stream.uis += [stream.uis[-1] ^ 1] * length
                stream.uis += [stream.uis[-1] ^ 1]
                stream.uis += [0, 0, 1, 1, 0, 1, 0, 0, 1]
                stream.frame()
                first = rng.choice((1, 2))
                model = await bench.check(
                    split(stream.uis, sizes(first)), f"{length} equal UIs after {frames} frames",
                    k_lock=1, los_timeout=timeout,
                )
                before = ("PREAMBLE_HUNT", "TENTATIVE_LOCK", "LOCKED")[(frames + 1) // 2]
                if timeout >= 4:  # otherwise the preambles end the lock as well
                    dark = sum(model.seen[f"{before} to UNLOCKED, UI {slot}"] for slot in (0, 1))
                    assert dark == (length > timeout), model.seen


@cocotb.test()
async def signal_loss_at_each_place(dut) -> None:
    """The run ends at a chosen UI: around the checkpoint, the ends of bytes and of the frame."""
    bench = LockBench(dut)
    rng = random.Random(5)
    around = (-1, 0, 1, 6, 7, 8, 9, 14, 15, 16, 17, 23, 24, 511, 512, 1007, 1008, 1022, 1023)
    # The last case follows directly after the lock. That works only with a los_timeout of 3,
    # because a longer run would also cover the start of the preamble.
    cases = [(2, place) for place in around] + [(1, 8)]
    for timeout in (3, 5, 20):
        for first in (1, 2):
            for frames, place in cases:
                stream = Stream(rng)
                for _ in range(frames):
                    stream.frame()
                start = stream.frame(PRE_BLOCK)
                stream.frame()
                stream.run_until(start + place, timeout + 1)
                del stream.uis[start + place + 20 :]
                model = await bench.check(
                    split(stream.uis, sizes(first)), f"dark at {place}",
                    k_lock=1, los_timeout=timeout,
                )
                lost = model.seen["lost, UI 0"] + model.seen["lost, UI 1"]
                assert lost == (frames == 2 or timeout == 3)


@cocotb.test()
async def false_candidates(dut) -> None:
    """The hunt takes the first preamble that comes, also a wrong one, and starts again when
    nothing follows after 1024 UIs."""
    bench = LockBench(dut)
    rng = random.Random(6)
    for distance in (8, 9, 16, 100, 511, 1016, 1023, 1024, 1025):
        for (_, prev), waveform in PREAMBLE_WAVEFORMS.items():
            if rng.random() < 0.4 and distance not in (8, 1024):
                continue
            stream = Stream(rng, (1 - prev, prev))
            stream.uis += waveform
            stream.uis += ([1 - prev, 1 - prev, prev, prev] * 300)[: distance - 8]
            starts = [stream.frame(rng.choice((PRE_BLOCK, PRE_ALT))) for _ in range(4)]
            assert starts[0] == 2 + distance
            cycles = split(stream.uis, sizes(rng.choice((1, 2))))
            model = await bench.check(cycles, f"candidate {distance} before", k_lock=2)
            assert frames_done(model) >= 1


@cocotb.test()
async def bit_slips(dut) -> None:
    """After a slip, frame lock still reports up to k_loss frames, then finds the new place."""
    bench = LockBench(dut)
    rng = random.Random(7)
    for slip in (-3, -2, -1, 1, 2, 3, 16, 500):
        for place in rng.sample((3, 8, 700, 1022), 2):
            stream = Stream(rng)
            for _ in range(3):
                stream.frame()
            start = stream.frame()
            if slip < 0:
                del stream.uis[start + place : start + place - slip]
            else:
                stream.uis[start + place : start + place] = ([0, 1, 1] * 200)[:slip]
            for _ in range(5):
                stream.frame()
            model = await bench.check(
                split(stream.uis, random_sizes(rng, (1, 4, 20))), f"slip {slip} at {place}",
                k_lock=1, k_loss=2,
            )
            assert [r.frame_locked for r in model.results].count(False) == 1
            assert model.fsm.state == FrameLockState.LOCKED


@cocotb.test()
async def reset_in_the_middle(dut) -> None:
    """Nothing from before a reset may count: not the lock, the counters, nor the last UIs."""
    bench = LockBench(dut)
    rng = random.Random(8)
    for cut in (4, 1000, 1024, 2600, 3072, 3079, 3088, 3500, 4095, 4096, 4097, 4104, 4500):
        stream = Stream(rng)
        for _ in range(6):
            stream.frame()
        rest = stream.uis[cut:]
        await bench.check(split(stream.uis[:cut], sizes()), "before the reset")
        await bench.check(split(rest, sizes(rng.choice((0, 1, 2)))), f"after a reset at {cut}")
    # A count of equal UIs, and the UI before the reset
    for level in (0, 1):
        await bench.check([(0, 1)] + [(1, 1)] * 20, "a long run", los_timeout=64)
        await bench.check([(level,)] * 50 + [(1 - level,)], "a run after it", los_timeout=64)


@cocotb.test()
async def random_streams(dut) -> None:
    """Whole and damaged frames with random settings."""
    bench = LockBench(dut)
    rng = random.Random(9)
    for number in range(20):
        profile = rng.choice(PROFILES)
        timeout = rng.choice((3, 4, 5, 6, 8, 20, 64, 255))
        stream = Stream(rng, rng.choice(((0, 1), (1, 0), (0,), (1, 1, 1))), profile)
        damage = rng.choice((0.1, 0.4, 0.9))
        for _ in range(14):
            start = stream.frame(rng.choice((PRE_BLOCK, PRE_FRAME, PRE_ALT)))
            if rng.random() < damage:
                stream.damage(start, timeout)
        weights = rng.choice(((0, 0, 1), (1, 2, 8), (1, 2, 12), (1, 2, 1)))
        await bench.check(
            split(stream.uis, random_sizes(rng, weights)), f"random stream {number}", profile,
            k_lock=rng.choice((1, 1, 2, 3)), k_loss=rng.choice((1, 2, 3)), los_timeout=timeout,
        )


@cocotb.test()
async def random_uis(dut) -> None:
    """Noise and preambles without frames, with a los_timeout that random UIs reach."""
    bench = LockBench(dut)
    rng = random.Random(10)
    waveforms = [(prev, *waveform) for (_, prev), waveform in PREAMBLE_WAVEFORMS.items()]
    for timeout in (2, 3, 4, 5, 8):
        for k_loss in (1, 2):
            uis = [0]
            while len(uis) < 9000:
                uis += rng.choices((0, 1), k=rng.randrange(20))
                uis += rng.choice(waveforms)
                if rng.random() < 0.2:
                    # The next preamble comes just where the first one says
                    uis += [0, 1] * 507 + [uis[-1]] + [1, 0]
                    uis += rng.choice(waveforms)[1:]
            await bench.check(
                split(uis, random_sizes(rng, (1, 2, 6))), "random UIs",
                k_lock=1, k_loss=k_loss, los_timeout=timeout,
            )


@cocotb.test()
async def nothing_left_out(dut) -> None:
    """Must run last: what the tests above have seen, at the first and at the second UI."""
    single = [
        "checkpoint", "confirmed", "byte", "frame_end", "lost",
        "UNLOCKED to PREAMBLE_HUNT", "PREAMBLE_HUNT to TENTATIVE_LOCK",
        "TENTATIVE_LOCK to PREAMBLE_HUNT", "TENTATIVE_LOCK to LOCKED",
        "LOCKED to PREAMBLE_HUNT", "PREAMBLE_HUNT to UNLOCKED", "TENTATIVE_LOCK to UNLOCKED",
        "LOCKED to UNLOCKED",
    ]
    pairs = [
        "frame_end, then lost", "byte, then lost", "checkpoint, then lost",
        "lost, then UNLOCKED to PREAMBLE_HUNT",
        "TENTATIVE_LOCK to LOCKED, then LOCKED to UNLOCKED",
        "UNLOCKED to PREAMBLE_HUNT, then PREAMBLE_HUNT to TENTATIVE_LOCK",
    ]
    wanted = [f"{name}, UI {slot}" for name in single for slot in (0, 1)] + pairs
    missing = [name for name in wanted if not total[name]]
    assert not missing, f"never seen: {missing}"


def test_frame_lock() -> None:
    run("or25_frame_lock_batch", __file__)

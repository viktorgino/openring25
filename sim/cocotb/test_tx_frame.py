# SPDX-License-Identifier: Apache-2.0
"""or25_tx_frame against Or25Frame.encode_uis. specs/gateware.md section 2.4."""

from __future__ import annotations

import random
from collections.abc import Sequence
from dataclasses import dataclass

import cocotb
from or25_sim import run
from or25_stim import PRE_ALT, PRE_BLOCK, PRE_FRAME, PRE_NONE, make_frame
from or25_tb import Bench, Trace, values

from or25_ref import (
    FRAME_UIS,
    PREAMBLE_WAVEFORMS,
    FrameWireProfile,
    Or25FrameLockFsm,
    PreambleType,
)

OUTPUTS = ("tx_ui", "byte_req", "byte_idx")
MAX_LATENCY = 4
REQUESTS = 62


def to_byte(uis: Sequence[int]) -> int:
    return int("".join(map(str, uis)), 2)


MODEL_WAVEFORMS = tuple(
    to_byte(PREAMBLE_WAVEFORMS[ptype, 0])
    for ptype in (PreambleType.BLOCK, PreambleType.FRAME, PreambleType.ALT)
)


@dataclass(frozen=True)
class Job:
    """What the module samples in a cycle with ui_cnt = 0, and the bytes it then gets."""

    en: int
    pre_type: int
    bd: int
    status: int
    data: bytes

    def sent_type(self) -> int:
        return PRE_FRAME if self.pre_type == PRE_NONE else self.pre_type

    def encode(
        self, prev_ui: int, profile: FrameWireProfile, waveforms: tuple[int, int, int]
    ) -> list[int]:
        if not self.en:
            return [0] * FRAME_UIS
        frame = make_frame(self.sent_type(), self.bd, self.data, self.status)
        if waveforms == MODEL_WAVEFORMS:
            return frame.encode_uis(prev_ui, profile=profile)[0]
        # The model has one fixed table. Data does not depend on the preamble, only on its end.
        byte = waveforms[self.sent_type() - 1] ^ (0xFF * prev_ui)
        preamble = [int(ui) for ui in f"{byte:08b}"]
        return preamble + frame.encode_uis(preamble[-1], profile=profile)[0][8:]


def random_job(rng: random.Random, en: int = 1, **fixed) -> Job:
    job = {
        "pre_type": rng.randrange(4),
        "bd": rng.randrange(16),
        "status": rng.getrandbits(7),
        "data": rng.randbytes(REQUESTS),
    }
    return Job(en=en, **{**job, **fixed})


class FrameBench(Bench):
    def __init__(self, dut) -> None:
        super().__init__(dut, OUTPUTS)
        self.rng = random.Random(0)
        self.latency = 0
        self.request_times: list[int] = []

    async def setup(
        self,
        profile: FrameWireProfile = FrameWireProfile(),
        waveforms: tuple[int, int, int] = MODEL_WAVEFORMS,
    ) -> None:
        """Measure the latency with the model's waveforms, which start with light after dark."""
        self.profile, self.waveforms = profile, waveforms
        if not self.latency:
            await self.configure(MODEL_WAVEFORMS)
            trace = await self.play(list(range(16)), [random_job(self.rng)])
            lit = next((k for k, row in enumerate(trace) if row[0]), None)
            assert lit is not None, "no light at all"
            assert lit + 1 <= MAX_LATENCY, f"latency {lit + 1} is above the limit"
            self.latency = lit + 1
        await self.configure(waveforms)

    async def configure(self, waveforms: tuple[int, int, int]) -> None:
        await self.reset(
            cfg_pre_block=waveforms[0],
            cfg_pre_frame=waveforms[1],
            cfg_pre_alt=waveforms[2],
            cfg_msb_first=int(self.profile.msb_first),
            cfg_parity_bd=int(self.profile.parity_covers_bd),
        )

    async def play(self, counts: list[int], jobs: list[Job]) -> Trace:
        """Play one ui_cnt per cycle, with one job for every 0 in it.

        All sampled inputs are inverted right before and right after the cycle that samples
        them. byte_data is wrong right before and right after the cycle that samples it.
        """
        starts = [k for k, count in enumerate(counts) if count == 0]
        assert len(starts) == len(jobs)
        sampled = {}
        for k, job in zip(starts, jobs):
            sampled |= {k - 1: (job, 1), k + 1: (job, 1)}
        sampled |= {k: (job, 0) for k, job in zip(starts, jobs)}
        noise = [(random_job(self.rng, self.rng.getrandbits(1)), 0) for _ in range(20)]

        dut, rng = self.dut, self.rng
        dut.rst.value = 0
        job = None
        # byte_data for the last edge, the coming edge and the one after it, None if not used
        done = due = following = None
        trace = []
        for k, count in enumerate(counts):
            dut.ui_cnt.value = count
            change = sampled.get(k) or (rng.choice(noise) if count % 64 == 33 else None)
            if change:
                self._drive(*change)
                if count == 0:
                    job = change[0]
            if due is not None:
                dut.byte_data.value = due
            elif done is not None or following is not None:
                wrong = [byte for byte in range(256) if byte not in (done, following)]
                dut.byte_data.value = rng.choice(wrong)
            await self.edge
            row = values(self.outputs)
            trace.append(row)
            done, due, following = due, following, None
            if row[1]:
                assert 1 <= row[2] <= REQUESTS, f"request for byte {row[2]}"
                assert job is not None, "request before the first frame"
                following = job.data[row[2] - 1]
            else:
                assert row[2] == 0, "byte_idx must be 0 without a request"
        return trace

    def _drive(self, job: Job, invert: int) -> None:
        for name, value, mask in (
            ("en", job.en, 1),
            ("pre_type", job.pre_type, 3),
            ("bd", job.bd, 15),
            ("status", job.status, 127),
        ):
            getattr(self.dut, name).value = value ^ (mask * invert)

    async def check(self, counts: list[int], jobs: list[Job], what: str) -> Trace:
        """Play, then check every frame that no jump cut short, and the darkness between them."""
        trace = await self.play(counts, jobs)
        delay = self.latency - 1
        light = [row[0] for row in trace]
        starts = [k for k, count in enumerate(counts) if count == 0]
        checked = 0
        assert not any(light[: starts[0] + delay]), f"{what}: light before the first ui_cnt = 0"
        level = 0  # last UI before the frame, None after a frame that was cut short
        end = starts[0]
        for start, job in zip(starts, jobs):
            if start != end:
                level = None
            if counts[start : start + FRAME_UIS] != list(range(FRAME_UIS)):
                continue
            end = start + FRAME_UIS
            after_jump = level is None
            if after_jump:
                level = light[start + delay - 1]
            expected = job.encode(level, self.profile, self.waveforms)
            got = light[start + delay : end + delay]
            expected = expected[: len(got)]
            wrong = [ui for ui, (a, b) in enumerate(zip(got, expected)) if a != b]
            assert not wrong, f"{what}: frame at cycle {start}, {job}: first wrong UI {wrong[0]}"
            requests = [(k, trace[k][2]) for k in range(start, end) if trace[k][1]]
            if after_jump:
                # Requests of the frame that was cut short may still come out
                while requests and requests[0][1] != 1 and requests[0][0] < start + MAX_LATENCY:
                    requests.pop(0)
            self._check_requests([(k - start, byte) for k, byte in requests], job, what)
            level = expected[-1]
            checked += 1
        assert checked, "no complete frame to check"
        return trace

    def _check_requests(self, requests: list[tuple[int, int]], job: Job, what: str) -> None:
        assert [byte for _, byte in requests] == list(range(1, job.en * REQUESTS + 1)), what
        times = [ui_cnt for ui_cnt, _ in requests]
        early = [byte for ui_cnt, byte in requests if ui_cnt < 16 * byte - 16]
        assert not early, f"{what}: bytes {early} asked for too early"
        if times:
            self.request_times = self.request_times or times
            assert times == self.request_times, f"{what}: request times differ between frames"


def frames(count: int) -> list[int]:
    return list(range(FRAME_UIS)) * count


# Without this many cycles after the last frame, its last UIs would not be seen
TAIL = [1, 2, 3]


@cocotb.test()
async def registered_outputs(dut) -> None:
    await Bench(dut, OUTPUTS).check_registered(
        {"en": 1, "ui_cnt": 2, "pre_type": 2, "bd": 4, "status": 7, "byte_data": 8},
        cfg_pre_block=0xE8, cfg_pre_frame=0xE2, cfg_pre_alt=0xE4, cfg_msb_first=1, cfg_parity_bd=1,
    )


@cocotb.test()
async def wire_profiles(dut) -> None:
    """All profiles and preamble types, without gaps, and read back by the model's receiver."""
    bench = FrameBench(dut)
    rng = random.Random(1)
    for msb_first in (True, False):
        for parity_covers_bd in (True, False):
            profile = FrameWireProfile(msb_first, parity_covers_bd)
            await bench.setup(profile)
            # A descriptor with an odd number of ones shows the parity coverage. If parity does
            # not cover it, it also turns the level around. Three of these in each group of four
            # send each preamble once after a 0 and once after a 1.
            jobs = [
                random_job(rng, pre_type=t, bd=bd)
                for descriptors in ((4, 4, 4, 6), (7, 7, 7, 9))
                for t, bd in enumerate(descriptors)
            ]
            jobs += [
                random_job(rng, data=bytes(REQUESTS), status=0),
                random_job(rng, data=bytes([255]) * REQUESTS, status=0x7F),
                random_job(rng, status=0x01),
            ]
            trace = await bench.check(frames(len(jobs)) + TAIL, jobs, str(profile))
            light = [row[0] for row in trace][bench.latency - 1 :]
            levels = {
                (job.sent_type(), light[FRAME_UIS * n - 1]) for n, job in enumerate(jobs) if n
            }
            if not parity_covers_bd:
                assert len(levels) == 6, "a preamble was not sent after both levels"
            # Frame lock needs a UI in front of the first preamble and three frames to lock
            received = Or25FrameLockFsm(profile=profile).push_uis([0] + light)
            assert all(r.preamble_ok and r.bmc_ok and r.parity_ok for r in received)
            assert [r.frame for r in received] == [
                make_frame(j.sent_type(), j.bd, j.data, j.status) for j in jobs[3:]
            ]


@cocotb.test()
async def other_waveforms(dut) -> None:
    """The preamble waveforms are settings. These end at both levels, unlike the model's."""
    bench = FrameBench(dut)
    rng = random.Random(2)
    for waveforms in ((0xE5, 0x9A, 0x33), (0x17, 0x01, 0xC0)):
        await bench.setup(waveforms=waveforms)
        jobs = [random_job(rng, pre_type=t) for t in (PRE_BLOCK, PRE_ALT, PRE_FRAME, PRE_NONE)]
        await bench.check(frames(4) + TAIL, jobs, f"waveforms {waveforms}")


@cocotb.test()
async def switching_on_and_off(dut) -> None:
    """en counts only at ui_cnt = 0: a frame is sent as a whole or not at all."""
    bench = FrameBench(dut)
    rng = random.Random(3)
    # Parity that leaves out an odd descriptor makes frames end at level 1 before dark ones
    await bench.setup(FrameWireProfile(parity_covers_bd=False))
    jobs = [random_job(rng, en, bd=4) for en in (0, 1, 0, 0, 1, 1, 0, 1)]
    trace = await bench.check(frames(len(jobs)) + TAIL, jobs, "switching")
    assert trace[2 * FRAME_UIS + bench.latency - 2][0] == 1


@cocotb.test()
async def jumps(dut) -> None:
    """The first frame that starts after a jump of ui_cnt is correct again."""
    bench = FrameBench(dut)
    rng = random.Random(4)
    await bench.setup()
    # From, to: in the preamble, the descriptor, the bytes, the last byte, forward, back, stop
    cases = [(3, 900), (12, 11), (500, 500), (333, 1001), (700, 21), (1010, 990), (1022, 1022)]
    cases += [(rng.randrange(1, 1023), rng.randrange(1, 1023)) for _ in range(5)]
    counts = []
    for source, target in cases:
        counts += [*range(source + 1), *range(target, FRAME_UIS), *range(FRAME_UIS)]
    jobs = [random_job(rng) for count in counts if count == 0]
    await bench.check(counts + TAIL, jobs, "jumps")


@cocotb.test()
async def jumps_to_zero(dut) -> None:
    """A jump can also land on 0. Then the frame that starts there is correct."""
    bench = FrameBench(dut)
    rng = random.Random(5)
    await bench.setup()
    counts = []
    for source in (0, 1, 2, 5, 8, 15, 16, 497, 498, 1016, 1021, 1022):
        counts += [*range(source + 1), *range(FRAME_UIS)]
    jobs = [random_job(rng) for count in counts if count == 0]
    await bench.check(counts + TAIL, jobs, "jumps to 0")


@cocotb.test()
async def jump_into_a_dark_frame(dut) -> None:
    """The frame before a jump leaves no light in the dark frame after it."""
    bench = FrameBench(dut)
    rng = random.Random(7)
    await bench.setup()
    counts, jobs = [], []
    for source in (*range(16), 497, 498, 1016, 1021, 1022):
        counts += [*range(source + 1), *range(FRAME_UIS)]
        jobs += [random_job(rng, en=1), random_job(rng, en=0)]
    await bench.check(counts + TAIL, jobs, "jumps into dark frames")


@cocotb.test()
async def reset_in_the_middle(dut) -> None:
    """Reset ends a frame at once. The next one starts at ui_cnt = 0, not before."""
    bench = FrameBench(dut)
    rng = random.Random(6)
    await bench.setup()
    for cut in (*range(3, 36), 600, 1020):
        await bench.play(list(range(cut)), [random_job(rng)])
        await bench.configure(MODEL_WAVEFORMS)
        counts = [*range(FRAME_UIS - 40, FRAME_UIS), *range(FRAME_UIS)]
        await bench.check(counts + TAIL, [random_job(rng)], f"reset before cycle {cut}")


def test_tx_frame() -> None:
    run("or25_tb_tx_frame", __file__)

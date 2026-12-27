# SPDX-License-Identifier: Apache-2.0
"""The receive path and the forwarding as a chain of modules, from samples with a clock offset to
control blocks and to the forwarded frames. Compared with the same chain of model objects."""

from __future__ import annotations

import random
from collections.abc import Callable

import cocotb
from or25_framing import (
    BLOCK_LIMIT,
    BLOCK_OUTPUTS,
    FRAME_LOCK_OUTPUTS,
    MONITOR_OUTPUTS,
    BlockSyncChecker,
    FrameLockModel,
    RingMonitorModel,
)
from or25_sim import run
from or25_stim import PRE_ALT, PRE_BLOCK, PRE_FRAME, Stream, make_frame
from or25_tb import BatchBench, Fields, Trace, compare

from or25_ref import (
    CONTROL_BLOCK_FRAMES,
    FRAME_UIS,
    FrameWireProfile,
    Or25ControlBlock,
    Or25Frame,
    Or25FrameLockFsm,
    Or25QuadCdr,
    synthesize_quad_oversampled_stream,
)

INPUTS = Fields(rx_q=4, align=1, en=1)
OUTPUTS = Fields(**FRAME_LOCK_OUTPUTS, **MONITOR_OUTPUTS, **BLOCK_OUTPUTS, tx_ui=1, forwarding=1)
N_LOCK, N_MONITOR = len(FRAME_LOCK_OUTPUTS), len(MONITOR_OUTPUTS)
LOCK_LATENCY = 3 + 4 + 3  # limits of or25_cdr, or25_preamble and or25_frame_lock
MONITOR_LATENCY = 2
LAG = 15  # UIs, the middle of what or25_forward allows
N_STABLE = 20
FIELD = {name: number for number, name in enumerate(OUTPUTS)}


def control_blocks(
    rng: random.Random, blocks: int, profile: FrameWireProfile,
    damage: Callable[[Stream, int, int], None] | None = None,
) -> tuple[Stream, list[Or25Frame], list[bytes]]:
    """Frames with control messages. damage gets the stream, the start and number of a frame."""
    stream = Stream(rng, (0, 1), profile)
    frames, contents = [], []
    for block in range(blocks):
        content = Or25ControlBlock(
            target_addr=rng.getrandbits(16), source_addr=rng.getrandbits(16),
            msg_type=rng.randrange(256), data=rng.randbytes(17),
        ).pack()
        contents.append(content)
        for k in range(CONTROL_BLOCK_FRAMES):
            pre = PRE_FRAME if k else PRE_ALT if block % 4 == 3 else PRE_BLOCK
            data = rng.randbytes(60) + content[2 * k : 2 * k + 2]
            frame = make_frame(pre, rng.choice((4, 6, 12, 15)), data, rng.getrandbits(7))
            start = stream.frame(frame=frame)
            if damage:
                damage(stream, start, len(frames))
            frames.append(frame)
    stream.uis += [0, 1] * 8
    return stream, frames, contents


class ChainBench(BatchBench):
    def __init__(self, dut) -> None:
        super().__init__(dut, INPUTS, OUTPUTS)

    async def play(
        self, rng: random.Random, uis: list[int], profile: FrameWireProfile, *,
        jitter_pp: float = 0.0, align: int = 0, **signal: float,
    ) -> Trace:
        """Play the samples of these UIs and compare the whole receive path."""
        jitter = [rng.uniform(-0.5, 0.5) * jitter_pp for _ in uis]
        samples = synthesize_quad_oversampled_stream(uis, jitter_ui=jitter, **signal)
        # Long enough for a loss of signal and its results
        samples += [samples[-1][3:] * 4] * (4 * BLOCK_LIMIT)
        await self.reset(
            cfg_msb_first=int(profile.msb_first), cfg_parity_bd=int(profile.parity_covers_bd),
            cfg_n_stable=N_STABLE, cfg_target_offset=(7 - LAG) % FRAME_UIS,
        )
        trace = await self.run([
            (int("".join(map(str, rx_q)), 2), int(cycle == align), 1)
            for cycle, rx_q in enumerate(samples)
        ])

        what = f"{profile}, {signal}"
        cdr, lock = Or25QuadCdr(), FrameLockModel(profile=profile)
        expected = [lock.step(tuple(cdr.step_cycle(rx_q))) for rx_q in samples]
        got = [row[:N_LOCK] for row in trace]
        latency = self._latency(got, expected, FIELD["state"], LOCK_LATENCY)
        compare(got, expected, latency, f"frame lock, {what}")

        # From here on, the inputs are what frame lock shows, one cycle later
        idle = (0,) * N_LOCK
        shown = ([idle] * latency + expected)[: len(trace)]
        columns = [FIELD[name] for name in (
            "frame_end", "lost", "frame_pre", "frame_bmc_ok", "frame_parity_ok", "frame_bd"
        )]
        monitor = RingMonitorModel(N_STABLE)
        expected = [monitor.step(tuple(row[c] for c in columns)) for row in shown]
        got = [row[N_LOCK : N_LOCK + N_MONITOR] for row in trace]
        latency = self._latency(got, expected, 1, MONITOR_LATENCY)
        compare(got, expected, latency, f"ring monitor, {what}")
        self.ring_closed = [row[3] for row in expected]

        columns = [FIELD[name] for name in (
            "byte_valid", "byte_idx", "byte_data", "frame_end", "lost", "frame_pre",
            "frame_bmc_ok", "frame_parity_ok",
        )]
        self.blocks = BlockSyncChecker()
        self.blocks.check(
            [tuple(row[c] or 0 for c in columns) for row in shown],
            [row[N_LOCK + N_MONITOR : -2] for row in trace],
            f"block sync, {what}",
        )
        self.lock = lock
        return trace

    @staticmethod
    def _latency(got: Trace, expected: list[tuple], column: int, limit: int) -> int:
        """From the first cycle in which one output is not 0."""
        first = [next(k for k, row in enumerate(rows) if row[column]) for rows in (got, expected)]
        latency = first[0] - first[1] + 1
        assert 1 <= latency <= limit, f"latency {latency}, limit {limit}"
        return latency


@cocotb.test()
async def receive_path(dut) -> None:
    """The largest clock offsets, jitter, unequal edges, errors in frames and a dark time."""
    bench = ChainBench(dut)
    rng = random.Random(1)

    def damage(stream: Stream, start: int, number: int) -> None:
        if number in (20, 28):
            stream.invert_from(start + rng.randrange(20, FRAME_UIS, 2))
        elif number in (24, 45):
            stream.invert_from(start + rng.randrange(21, FRAME_UIS, 2))
        elif number == 50:
            stream.uis += [stream.uis[-1]] * rng.randrange(100, 3000)
        elif number == 26:
            stream.uis[start + 2] ^= 1

    for number, (ppm, msb_first, parity_bd) in enumerate(
        ((1100.0, True, True), (-1100.0, False, False))
    ):
        profile = FrameWireProfile(msb_first, parity_bd)
        stream, _, contents = control_blocks(rng, 4, profile, damage)
        await bench.play(
            rng, stream.uis, profile, ppm_offset=ppm, initial_phase_ui=0.2 * number,
            dcd_ui=0.1, jitter_pp=0.1,
        )
        # Lock comes with frame 3, so block 0 is lost. The dark time after frame 50 cuts block 3.
        blocks = [content for content, _, _ in bench.blocks.blocks]
        assert len(blocks) == 2 and blocks[1] == contents[2]
        assert any(bench.ring_closed)
        assert [r.frame_locked for r in bench.lock.results].count(False) == 2


@cocotb.test()
async def forwarding(dut) -> None:
    """After an alignment, all frames leave the chain again, with their errors. The clock offset
    moves the lag by several UIs in both directions."""
    bench = ChainBench(dut)
    rng = random.Random(2)
    parity_errors, code_errors = {18, 27}, {22}

    def damage(stream: Stream, start: int, number: int) -> None:
        if number in parity_errors | code_errors:
            stream.invert_from(start + 600 + (number in parity_errors))

    for ppm, align in ((200.0, 0), (-200.0, 7200)):
        profile = FrameWireProfile(msb_first=ppm > 0, parity_covers_bd=ppm < 0)
        stream, frames, _ = control_blocks(rng, 2, profile, damage)
        trace = await bench.play(rng, stream.uis, profile, align=align, ppm_offset=ppm)
        results = Or25FrameLockFsm(profile=profile).push_uis([row[-2] for row in trace])
        # Before the alignment there are filler frames, and a jump of the counter
        first = next(k for k, r in enumerate(results) if r.parity_ok)
        number = frames.index(results[first].frame)
        assert number <= 12, f"the first forwarded frame is number {number}"
        rest = results[first:]
        assert len(rest) >= len(frames) - number - 1, "a frame is missing"
        for k, result in zip(range(number, len(frames)), rest):
            assert result.preamble_ok and result.bmc_ok, f"frame {k}"
            if k in parity_errors | code_errors:
                assert not result.parity_ok, f"the error of frame {k} is hidden"
            else:
                assert result.parity_ok and result.frame == frames[k], f"frame {k}"
        assert trace[-4 * BLOCK_LIMIT - FRAME_UIS][-1] == 1


def test_chain() -> None:
    run("or25_chain_batch", __file__)

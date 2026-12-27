# SPDX-License-Identifier: Apache-2.0
"""Expected outputs of the modules in rtl/framing, made by the reference model.

specs/gateware.md section 4. test_chain.py uses the same functions as the module tests.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

import or25_sim  # noqa: F401  (puts or25_ref on the path)
from or25_stim import (
    MODEL_TO_PORT,
    PORT_TO_MODEL,
    PRE_FRAME,
    PRE_NONE,
    Ui,
    make_frame,
    pack,
)
from or25_tb import Fields, Trace

from or25_ref import (
    ASSUMED_FRAME_PROFILE,
    ASSUMED_WIRE_PROFILE,
    CONTROL_BLOCK_BYTES,
    PREAMBLE_WAVEFORMS,
    ControlWireProfile,
    FrameLockOutput,
    FrameLockState,
    FrameWireProfile,
    Or25BlockSyncFsm,
    Or25Frame,
    Or25FrameLockFsm,
    Or25RingMonitor,
)

FRAME_LOCK_INPUTS = Fields(in_n=2, in_ui=2, in_pre0=2, in_pre1=2)
FRAME_LOCK_OUTPUTS = Fields(
    state=2, locked=1, checkpoint=1, lost=1, pos_n=2, pos_ui=2, pos_cnt=10,
    byte_valid=1, byte_idx=6, byte_data=8,
    frame_end=1, frame_pre=2, frame_bmc_ok=1, frame_parity_ok=1, frame_bd=4,
)
MONITOR_INPUTS = Fields(
    frame_end=1, lost=1, frame_pre=2, frame_bmc_ok=1, frame_parity_ok=1, frame_bd=4
)
MONITOR_OUTPUTS = Fields(lock_stable=1, bd_valid=1, bd=4, ring_closed=1)
BLOCK_INPUTS = Fields(
    byte_valid=1, byte_idx=6, byte_data=8, frame_end=1, lost=1, frame_pre=2, frame_bmc_ok=1,
    frame_parity_ok=1,
)
BLOCK_OUTPUTS = Fields(
    block_locked=1, frame_index=4, wr_valid=1, wr_idx=5, wr_data=8, blk_valid=1,
    blk_err_mask=16, blk_crc_ok=1, align_err=1, block_err=1, start_miss=1,
)
BLOCK_LIMIT = 64  # cycles after frame_end in which its results come

# 9 UIs, the first on top, to the type on the ports. The first one is the UI before the preamble.
PREAMBLES = {
    int(f"{prev}{''.join(map(str, waveform))}", 2): MODEL_TO_PORT[ptype]
    for (ptype, prev), waveform in PREAMBLE_WAVEFORMS.items()
}


def preamble_types(cycles: Iterable[Ui]) -> list[tuple[int, int]]:
    """out_pre0 and out_pre1 of or25_preamble for each cycle."""
    window, seen = 0, 0
    rows = []
    for uis in cycles:
        types = [PRE_NONE, PRE_NONE]
        for i, ui in enumerate(uis):
            window = (window << 1 | ui) & 0x1FF
            seen += 1
            if seen >= 9:
                types[i] = PREAMBLES.get(window, PRE_NONE)
        rows.append((types[0], types[1]))
    return rows


def frame_lock_inputs(cycles: Sequence[Ui]) -> list[tuple[int, ...]]:
    types = preamble_types(cycles)
    return [(len(uis), pack(uis), *pre) for uis, pre in zip(cycles, types)]


class FrameLockModel:
    """The outputs of or25_frame_lock for each cycle, from Or25FrameLockFsm.

    results holds what the model returned, seen counts the interesting cases. An output that
    may have any value is None.
    """

    def __init__(
        self, *, profile: FrameWireProfile = ASSUMED_FRAME_PROFILE, **thresholds: int
    ) -> None:
        self.fsm = Or25FrameLockFsm(profile=profile, **thresholds)
        self.profile = profile
        self.results: list[FrameLockOutput] = []
        self.seen: Counter[str] = Counter()
        self._bytes: list[int | None] = []  # of the frame that is coming in

    def step(self, uis: Ui) -> tuple:
        fsm = self.fsm
        checkpoint = lost = 0
        positions: list[tuple[int, int]] = []
        byte: tuple = (0, 0, 0)
        frame: tuple = (0, 0, 0, 0, 0)
        events = []
        for slot, ui in enumerate(uis):
            before, matched_at = fsm.state, fsm.ui_cnt
            result = fsm.push_ui(ui)
            if fsm.frame_locked:
                positions.append((fsm.ui_cnt, ui))
                if fsm.ui_cnt == 7:
                    checkpoint = 1
                    events.append((slot, "checkpoint"))
                if fsm.ui_cnt % 16 == 15:
                    byte = (1, fsm.ui_cnt // 16, self._byte())
                    events.append((slot, "byte"))
            if result is not None:
                self.results.append(result)
                if result.frame_locked:
                    frame = self._frame_end(result)
                    events.append((slot, "frame_end"))
                else:
                    lost = 1
                    events.append((slot, "lost"))
            if fsm.state != before:
                events.append((slot, f"{before.name} to {fsm.state.name}"))
            elif before == FrameLockState.TENTATIVE_LOCK and matched_at == 6:
                events.append((slot, "confirmed"))
        self._count(events)
        return (
            int(fsm.state), int(fsm.frame_locked), checkpoint, lost,
            len(positions), pack(tuple(ui for _, ui in positions)),
            positions[0][0] if positions else 0,
            *byte, *frame,
        )

    def _byte(self) -> int | None:
        """The byte that ends now, or None after a line code error. The model decodes only
        whole frames, so _frame_end compares this with its result."""
        number = self.fsm.ui_cnt // 16
        uis = self.fsm._cur_frame_uis
        if number == 0:
            self._bytes = []
        first = max(8, 16 * number)
        starts = range(first, 16 * number + 16, 2)
        broken = None in self._bytes or any(uis[i] == uis[i - 1] for i in starts)
        value = None
        if not broken:
            wire = int("".join(str(uis[i] ^ uis[i + 1]) for i in starts), 2)
            order = self.profile.order
            value = {
                0: lambda: order(wire, 4),
                63: lambda: order(wire >> 1, 7) << 1 | wire & 1,
            }.get(number, lambda: order(wire, 8))()
        self._bytes.append(value)
        return value

    def _frame_end(self, result: FrameLockOutput) -> tuple:
        ptype = MODEL_TO_PORT[result.preamble_type] if result.preamble_ok else PRE_NONE
        content = result.frame
        assert result.bmc_ok == (None not in self._bytes) == (content is not None)
        if content is None:
            return (1, ptype, 0, 0, None)
        assert bytes(self._bytes[1:63]) == content.shared_payload + content.control_slice
        assert (self._bytes[0], self._bytes[63] >> 1) == (
            content.boundary_descriptor, content.status.to_u7()
        )
        return (1, ptype, 1, int(result.parity_ok), content.boundary_descriptor)

    def _count(self, events: list[tuple[int, str]]) -> None:
        self.seen.update(f"{name}, UI {slot}" for slot, name in events)
        first = [name for slot, name in events if slot == 0]
        second = [name for slot, name in events if slot == 1]
        self.seen.update(f"{a}, then {b}" for a in first for b in second)


def lock_result(pre: int, frame: Or25Frame | None, parity_ok: int) -> FrameLockOutput:
    """Result of frame lock for a completed frame. frame is None after a line code error."""
    return FrameLockOutput(
        frame=frame,
        preamble_type=PORT_TO_MODEL.get(pre),
        preamble_ok=pre != PRE_NONE,
        bmc_ok=frame is not None,
        parity_ok=bool(parity_ok),
        state=FrameLockState.LOCKED,
        frame_locked=True,
    )


LOSS = FrameLockOutput(None, None, False, False, False, FrameLockState.UNLOCKED, False)


class RingMonitorModel:
    """The outputs of or25_ring_monitor for each cycle, from Or25RingMonitor."""

    def __init__(self, n_stable: int) -> None:
        self.monitor = Or25RingMonitor(n_stable)

    def step(self, row: tuple) -> tuple[int, ...]:
        """row: the inputs of a cycle, in the order of MONITOR_INPUTS."""
        frame_end, lost, pre, bmc_ok, parity_ok, bd = row
        if frame_end:
            frame = make_frame(PRE_FRAME, bd, bytes(62), 0) if bmc_ok else None
            self.monitor.step(lock_result(pre, frame, parity_ok))
        if lost:
            self.monitor.step(LOSS)
        held = self.monitor.boundary_descriptor
        return (
            int(self.monitor.lock_stable), int(held is not None), held or 0,
            int(self.monitor.ring_closed),
        )


@dataclass(frozen=True)
class Block:
    """A control block as reported to the host. Bytes that may have any value are None."""

    content: list[int | None]
    crc_ok: bool | None
    err_mask: int


class BlockSyncChecker:
    """Checks a trace of or25_block_sync against Or25BlockSyncFsm.

    The contract leaves the times open within BLOCK_LIMIT cycles, so this rebuilds the blocks
    from the writes and counts the pulses instead of comparing cycle by cycle.
    """

    def __init__(self, k_miss: int = 3, profile: ControlWireProfile = ASSUMED_WIRE_PROFILE) -> None:
        self.fsm = Or25BlockSyncFsm(k_miss=k_miss, profile=profile)
        self.blocks: list[tuple[bytes, bool | None, int]] = []  # content, crc_ok, error mask
        self.seen: Counter[str] = Counter()
        self._memory: list[int | None] = [None] * CONTROL_BLOCK_BYTES
        self._bytes = [0, 0]  # bytes 61 and 62 of the frame that is coming in
        self._undefined: set[int] = set()  # frames of the block with a line code error
        self._block: tuple | None = None  # expected and not yet delivered
        self._pulses = [0, 0, 0]
        self._frame_due = self._state_due = -1  # last cycle in which results may come

    def check(self, inputs: Sequence[tuple], trace: Trace, what: str) -> None:
        """inputs: rows in the order of BLOCK_INPUTS. trace: rows in that of BLOCK_OUTPUTS."""
        assert len(inputs) == len(trace)
        fsm = self.fsm
        settled = (0, 0)
        allowed = [{0}, {0}]  # values of block_locked and frame_index while they may change
        for cycle, (row, out) in enumerate(zip(inputs, trace)):
            where = f"{what}: cycle {cycle}"
            byte_valid, byte_idx, byte_data, frame_end, lost, pre, bmc_ok, parity_ok = row
            if byte_valid and byte_idx in (61, 62):
                self._bytes[byte_idx - 61] = byte_data
            if frame_end or lost:
                if cycle > self._state_due:
                    allowed = [{settled[0]}, {settled[1]}]
                if frame_end:
                    assert cycle > self._frame_due, "frames too close together"
                    self._frame(pre, bmc_ok, parity_ok)
                    self._frame_due = cycle + BLOCK_LIMIT
                    allowed[0].add(int(fsm.block_locked))
                    allowed[1].add(fsm.frame_index)
                if lost:
                    self.seen[f"lost in {fsm.state.name}"] += 1
                    fsm.step(False, None, bytes(2))
                    allowed[0].add(0)
                    allowed[1].add(0)
                self._state_due = cycle + BLOCK_LIMIT
                settled = (int(fsm.block_locked), fsm.frame_index)

            if cycle > self._state_due:
                assert out[:2] == settled, f"{where}: state {out[:2]}, expected {settled}"
            else:
                assert out[0] in allowed[0] and out[1] in allowed[1], (
                    f"{where}: state {out[:2]}, allowed {allowed}"
                )
            _, _, wr_valid, wr_idx, wr_data, blk_valid, mask, crc_ok, *pulses = out
            if blk_valid:
                assert not wr_valid, f"{where}: a write together with blk_valid"
                self._check_block(mask, crc_ok, where)
            if wr_valid:
                self._memory[wr_idx] = wr_data
            if any(pulses):
                self._pulses = [due - pulse for due, pulse in zip(self._pulses, pulses)]
                assert min(self._pulses) >= 0, f"{where}: unexpected pulse {pulses}"
            if cycle == self._frame_due:
                assert self._block is None, f"{where}: no blk_valid in time"
                assert not any(self._pulses), f"{where}: missing pulses {self._pulses}"
        assert len(trace) > max(self._frame_due, self._state_due) + 1, "trace too short"

    def _frame(self, pre: int, bmc_ok: int, parity_ok: int) -> None:
        fsm = self.fsm
        before = (fsm.align_err_count, fsm.block_err_count, fsm.start_miss_count)
        # frame_index is 0 while unlocked as well
        place = "start" if fsm.frame_index == 15 else "inside"
        misses = fsm._consecutive_misses
        name = f"{fsm.state.name}, {place}, {pre}"
        result = fsm.step(
            True, PORT_TO_MODEL.get(pre), bytes(self._bytes), frame_err=not (bmc_ok and parity_ok)
        )
        self.seen[name] += 1
        if place == "start" and pre == PRE_NONE and misses:
            self.seen["another miss, " + ("kept" if fsm.block_locked else "given up")] += 1
        after = (fsm.align_err_count, fsm.block_err_count, fsm.start_miss_count)
        self._pulses = [b - a for a, b in zip(before, after)]
        if fsm.frame_index != 0 and not bmc_ok:
            self._undefined.add(fsm.frame_index)
        if result is not None:
            block, crc_ok = result
            content = block.pack()
            crc_defined = not any(frame <= 13 for frame in self._undefined)
            self._block = (
                [None if i // 2 in self._undefined else byte for i, byte in enumerate(content)],
                crc_ok if crc_defined else None,
                fsm.last_block_frame_err_mask,
            )
            self.blocks.append((content, self._block[1], self._block[2]))
            self.seen[f"block, crc_ok {self._block[1]}"] += 1
        if fsm.frame_index == 0:
            self._undefined = set() if bmc_ok else {0}

    def push(self, out: FrameLockOutput) -> Block | None:
        """Take the result for a completed frame and return the block that it completes."""
        self._bytes = list(out.frame.control_slice) if out.frame else [0, 0]
        pre = MODEL_TO_PORT[out.preamble_type] if out.preamble_ok else PRE_NONE
        self._frame(pre, int(out.bmc_ok), int(out.parity_ok))
        block, self._block = self._block, None
        return Block(*block) if block else None

    def _check_block(self, mask: int, crc_ok: int, where: str) -> None:
        assert self._block is not None, f"{where}: unexpected blk_valid"
        content, expected_ok, expected_mask = self._block
        self._block = None
        wrong = [
            i for i, (got, want) in enumerate(zip(self._memory, content))
            if want is not None and got != want
        ]
        assert not wrong, f"{where}: bytes {wrong} of the block: {self._memory}, not {content}"
        assert mask == expected_mask, f"{where}: mask {mask:04x}, expected {expected_mask:04x}"
        if expected_ok is not None:
            assert crc_ok == expected_ok, f"{where}: crc_ok {crc_ok}, expected {expected_ok}"


class Reception:
    """What the whole receive path reports for a list of UIs, without the times.

    frames: the results for completed frames. runs: the same, one list for each lock. blocks: the
    control blocks. counters: with the names of PinHost.counters.
    """

    def __init__(
        self, uis: Iterable[int], *, profile: FrameWireProfile = ASSUMED_FRAME_PROFILE,
        control: ControlWireProfile = ASSUMED_WIRE_PROFILE, k_miss: int = 3, **thresholds: int,
    ) -> None:
        self.frames: list[FrameLockOutput] = []
        self.runs: list[list[FrameLockOutput]] = [[]]
        self.blocks: list[Block] = []
        self.counters: Counter[str] = Counter()
        lock = Or25FrameLockFsm(profile=profile, **thresholds)
        sync = BlockSyncChecker(k_miss, control)
        for out in filter(None, map(lock.push_ui, uis)):
            block_locked = sync.fsm.block_locked
            if out.frame_locked:
                self.frames.append(out)
                self.runs[-1].append(out)
                self.counters["FRAME_ERRORS.low"] += not out.bmc_ok
                self.counters["FRAME_ERRORS.high"] += out.bmc_ok and not out.parity_ok
                block = sync.push(out)
                if block:
                    self.blocks.append(block)
                    self.counters["BLOCK_COUNT.low"] += 1
                    self.counters["BLOCK_COUNT.high"] += block.crc_ok is False
            else:
                self.runs.append([])
                self.counters["LOCK_COUNT.low"] += 1
                sync.fsm.step(False, None, bytes(2))
            self.counters["LOCK_COUNT.high"] += block_locked and not sync.fsm.block_locked
        self.runs = [run for run in self.runs if run]

# SPDX-License-Identifier: MIT
"""End-to-end CDR, jitter/DCD/ppm impairment, Frame Lock FSM, and PI loop tests."""

from __future__ import annotations

from dataclasses import replace
import math
import random
import pytest

from or25_ref import (
    BlockSyncState,
    FrameControlStatus,
    FrameLockOutput,
    FrameLockState,
    Or25BlockSyncFsm,
    Or25ControlBlock,
    Or25DigitalPiLoop,
    Or25Frame,
    Or25FrameLockFsm,
    Or25QuadCdr,
    PreambleType,
    synthesize_quad_oversampled_stream,
)

VECTOR_C_RX_HEX = (
    "00 00 00 00 01 01 01 00 00 22 00 10 02 08 10 20 "
    "00 0C DE AD BE EF 00 00 00 00 99 36 00 01 00 00"
)
VECTOR_D_RX_HEX = (
    "00 00 00 00 03 C8 01 00 00 02 01 A0 0C 01 01 00 "
    "00 00 00 00 00 00 00 00 00 00 41 47 00 01 00 00"
)


def _build_3block_stream(seed: int = 25) -> tuple[list[Or25Frame], list[int], Or25ControlBlock, Or25ControlBlock]:
    """Construct 48 frames (3 x 16-frame control blocks = 49,152 UIs) with Vectors C & D."""
    rng = random.Random(seed)
    blk0 = Or25ControlBlock(
        target_addr=0x0000,
        source_addr=0x0000,
        msg_type=0x00,
        data=bytes(17),
    )
    blk1, _ = Or25ControlBlock.unpack(bytes.fromhex(VECTOR_C_RX_HEX))
    blk2, _ = Or25ControlBlock.unpack(bytes.fromhex(VECTOR_D_RX_HEX))

    frames: list[Or25Frame] = []
    all_uis: list[int] = []
    prev_ui = 0
    for block in (blk0, blk1, blk2):
        for k, sl in enumerate(block.to_control_slices()):
            bd = 10
            frame = Or25Frame(
                preamble=PreambleType.BLOCK if k == 0 else PreambleType.FRAME,
                boundary_descriptor=bd,
                sync_payload=rng.randbytes(4 * bd),
                async_payload=rng.randbytes(4 * (15 - bd)),
                control_slice=sl,
                status=FrameControlStatus(ring_lock=True, net_active=True),
            )
            frames.append(frame)
            f_uis, prev_ui = frame.encode_uis(prev_ui=prev_ui)
            all_uis.extend(f_uis)

    # Append 2 trailing guard frames so oversampled stream covers Frame 47 completion even at -1100 ppm
    for k in range(2):
        guard = Or25Frame(
            preamble=PreambleType.BLOCK if k == 0 else PreambleType.FRAME,
            boundary_descriptor=10,
            sync_payload=bytes(40),
            async_payload=bytes(20),
            control_slice=b"\x00\x00",
        )
        g_uis, prev_ui = guard.encode_uis(prev_ui=prev_ui)
        all_uis.extend(g_uis)

    return frames, all_uis, blk1, blk2


@pytest.mark.parametrize("initial_phase_ui", [0.05, 0.30, 0.55, 0.80])
def test_cdr_zero_ppm_across_all_initial_sampling_phases(initial_phase_ui: float) -> None:
    frames, tx_uis, blk1, blk2 = _build_3block_stream()
    rx_q_stream = synthesize_quad_oversampled_stream(
        tx_uis, ppm_offset=0.0, initial_phase_ui=initial_phase_ui
    )

    cdr = Or25QuadCdr(n_cdr=8)
    flock = Or25FrameLockFsm(k_lock=3, k_loss=3)
    bsync = Or25BlockSyncFsm()

    recovered_uis = cdr.process_stream(rx_q_stream)
    outputs = flock.push_uis(recovered_uis)
    assert len(outputs) >= 45
    assert all(o.preamble_ok and o.bmc_ok and o.parity_ok for o in outputs)

    emitted_blocks: list[Or25ControlBlock] = []
    for out in outputs:
        res = bsync.step(
            frame_locked=out.frame_locked,
            preamble=out.preamble_type,
            control_slice=out.frame.control_slice if out.frame else b"\x00\x00",
            frame_err=not (out.bmc_ok and out.parity_ok),
        )
        if res is not None:
            blk, crc_ok = res
            assert crc_ok is True
            emitted_blocks.append(blk)

    assert emitted_blocks[:2] == [blk1, blk2]
    # Verify decoded frames 16..47 match TX frames bit-for-bit
    decoded_frames = [o.frame for o in outputs if o.frame is not None]
    for target_frame in frames[16:48]:
        assert target_frame in decoded_frames


# A ring may be off by 1000 ppm (specs/phy_layer.md section 3), the local reference by 100 ppm
@pytest.mark.parametrize("ppm_offset", [200.0, -200.0, 1100.0, -1100.0])
def test_cdr_tracks_frequency_offset_with_wraparound(ppm_offset: float) -> None:
    frames, tx_uis, blk1, blk2 = _build_3block_stream(seed=42)
    rx_q_stream = synthesize_quad_oversampled_stream(
        tx_uis, ppm_offset=ppm_offset, initial_phase_ui=0.18
    )

    cdr = Or25QuadCdr(n_cdr=8)
    ui_counts_seen: set[int] = set()
    recovered_uis: list[int] = []
    for rx_q in rx_q_stream:
        uis = cdr.step_cycle(rx_q)
        ui_counts_seen.add(len(uis))
        recovered_uis.extend(uis)

    if ppm_offset > 0:
        assert cdr.early_step_count > 0
        assert 2 in ui_counts_seen  # Exercised early wrap 0 -> 3 (2 UIs in 1 cycle)
    else:
        assert cdr.late_step_count > 0
        assert 0 in ui_counts_seen  # Exercised late wrap 3 -> 0 (0 UIs in 1 cycle)

    flock = Or25FrameLockFsm(k_lock=3, k_loss=3)
    bsync = Or25BlockSyncFsm()
    outputs = flock.push_uis(recovered_uis)
    assert all(o.preamble_ok and o.bmc_ok and o.parity_ok for o in outputs)

    emitted_blocks: list[Or25ControlBlock] = []
    for out in outputs:
        assert out.frame is not None
        res = bsync.step(out.frame_locked, out.preamble_type, out.frame.control_slice)
        if res is not None:
            blk, crc_ok = res
            assert crc_ok is True
            emitted_blocks.append(blk)

    assert emitted_blocks[:2] == [blk1, blk2]
    decoded_frames = [o.frame for o in outputs]
    for tf in frames[16:48]:
        assert tf in decoded_frames


@pytest.mark.parametrize("dcd_ui", [0.15, -0.15])
def test_cdr_tolerates_duty_cycle_distortion_and_combined_jitter(dcd_ui: float) -> None:
    _, tx_uis, blk1, blk2 = _build_3block_stream(seed=99)
    rng = random.Random(99)
    # Combined sinusoidal + random jitter bounded to +-0.14 UI alongside DCD and +-150 ppm offset
    jitter = [
        0.08 * math.sin(2.0 * math.pi * i / 37.0) + rng.uniform(-0.06, 0.06)
        for i in range(len(tx_uis) + 1)
    ]
    ppm = 150.0 if dcd_ui > 0 else -150.0
    rx_q_stream = synthesize_quad_oversampled_stream(
        tx_uis,
        ppm_offset=ppm,
        initial_phase_ui=0.22,
        dcd_ui=dcd_ui,
        jitter_ui=jitter,
    )

    cdr = Or25QuadCdr(n_cdr=8)
    flock = Or25FrameLockFsm(k_lock=3, k_loss=3)
    bsync = Or25BlockSyncFsm()

    outputs = flock.push_uis(cdr.process_stream(rx_q_stream))
    assert all(o.preamble_ok and o.bmc_ok and o.parity_ok for o in outputs)

    emitted_blocks = []
    for out in outputs:
        assert out.frame is not None
        res = bsync.step(out.frame_locked, out.preamble_type, out.frame.control_slice)
        if res is not None:
            blk, crc_ok = res
            assert crc_ok is True
            emitted_blocks.append(blk)

    assert emitted_blocks[:2] == [blk1, blk2]


# Average distortion and total edge jitter in UI, at the receiver output limits in
# specs/phy_layer.md section 2.3: 1 UI high pulses stay between 0.743 and 1.40 UI
SP4_LIMIT_SIGNALS = [(0.316, 0.0), (0.316, 0.084), (-0.15, 0.0), (-0.15, 0.107)]


def _short_stream(payload: str, num_frames: int = 9) -> list[int]:
    rng = random.Random(7)
    uis: list[int] = []
    prev_ui = 0
    for k in range(num_frames):
        data = {"zeros": bytes(60), "ones": b"\xff" * 60, "random": rng.randbytes(60)}[payload]
        frame = Or25Frame(
            preamble=PreambleType.BLOCK if k == 0 else PreambleType.FRAME,
            boundary_descriptor=10,
            sync_payload=data[:40],
            async_payload=data[40:],
            control_slice=data[:2],
        )
        f_uis, prev_ui = frame.encode_uis(prev_ui=prev_ui)
        uis += f_uis
    return uis


@pytest.mark.parametrize("payload", ["random", "zeros", "ones"])
@pytest.mark.parametrize(("dcd_ui", "jitter_pp"), SP4_LIMIT_SIGNALS)
@pytest.mark.parametrize("ppm_offset", [0.0, 1.0])
def test_cdr_locks_from_every_starting_phase_at_the_receiver_limits(
    payload: str, dcd_ui: float, jitter_pp: float, ppm_offset: float
) -> None:
    uis = _short_stream(payload)
    rng = random.Random(11)
    jitter = [rng.uniform(-0.5, 0.5) * jitter_pp for _ in range(len(uis) + 1)]
    for sixteenth in range(16):
        cdr = Or25QuadCdr()
        flock = Or25FrameLockFsm()
        outs = flock.push_uis(
            cdr.process_stream(
                synthesize_quad_oversampled_stream(
                    uis,
                    ppm_offset=ppm_offset,
                    initial_phase_ui=sixteenth / 16,
                    dcd_ui=dcd_ui,
                    jitter_ui=jitter,
                )
            )
        )
        # At most two frames are lost before lock starts, then K_lock = 3 more
        assert len(outs) >= 3, f"no lock from phase {sixteenth}/16"
        assert all(o.preamble_ok and o.bmc_ok and o.parity_ok for o in outs)
        assert cdr.jog_count <= 1


def test_ring_start_up_is_received_from_the_first_locked_frame() -> None:
    """The boundary descriptor is 0x04 until the ring closes, then valid."""
    rng = random.Random(4)
    uis = [0]  # The line is dark before the ring starts
    prev_ui = 0
    blocks = [Or25ControlBlock(0x0101, 0x0100, 0, rng.randbytes(17)) for _ in range(4)]
    frames = []
    for k in range(64):
        closed = k >= 40
        payload = rng.randbytes(60)
        frames.append(
            Or25Frame(
                preamble=PreambleType.BLOCK if k % 16 == 0 else PreambleType.FRAME,
                boundary_descriptor=10 if closed else 4,
                sync_payload=payload[:40] if closed else b"",
                async_payload=payload[40:] if closed else b"",
                control_slice=blocks[k // 16].to_control_slices()[k % 16],
                unsplit_payload=b"" if closed else payload,
            )
        )
        f_uis, prev_ui = frames[-1].encode_uis(prev_ui=prev_ui)
        uis += f_uis

    outs = Or25FrameLockFsm().push_uis(uis)
    assert len(outs) == 61  # Three frames confirm the lock
    assert all(o.preamble_ok and o.bmc_ok and o.parity_ok for o in outs)
    assert [o.frame for o in outs] == frames[3:]

    bsync = Or25BlockSyncFsm()
    results = [
        bsync.step(o.frame_locked, o.preamble_type, o.frame.control_slice) for o in outs
    ]
    # Block 0 began before the lock. Blocks 1 and 2 arrive while the ring is not closed.
    assert [r for r in results if r is not None] == [(b, True) for b in blocks[1:]]


@pytest.mark.parametrize(("sent", "read"), [(4, 6), (4, 12), (8, 0), (9, 1), (12, 4)])
def test_bit_error_in_the_boundary_descriptor_is_reported_and_keeps_lock(
    sent: int, read: int
) -> None:
    payload = bytes(60)
    split = 4 * sent if sent >= 6 else 0
    frame = Or25Frame(
        preamble=PreambleType.FRAME,
        boundary_descriptor=sent,
        sync_payload=payload[:split],
        async_payload=payload[split:] if split else b"",
        control_slice=b"\x12\x34",
        unsplit_payload=b"" if split else payload,
    )
    uis = [0]
    for k in range(8):
        f_uis, _ = frame.encode_uis(prev_ui=0)
        if k == 5:
            # One wrong data bit: every level after the middle of that bit is inverted
            bit = 4 + (3 - (sent ^ read).bit_length() + 1)
            f_uis = [u ^ (i > 2 * bit) for i, u in enumerate(f_uis)]
        uis += f_uis if uis[-1] == 0 else [1 - u for u in f_uis]

    outs = Or25FrameLockFsm().push_uis(uis)
    assert len(outs) == 5
    assert all(o.frame_locked and o.preamble_ok and o.bmc_ok for o in outs)
    assert [o.parity_ok for o in outs] == [True, True, False, True, True]
    assert [o.frame.boundary_descriptor for o in outs] == [sent, sent, read, sent, sent]


@pytest.mark.parametrize("prev_ui", [0, 1])
def test_super_block_with_an_unknown_preamble_is_received_intact(prev_ui: int) -> None:
    """A block that starts with any preamble we do not know loses no data."""
    rng = random.Random(64)
    # Legal start edge and level, runs of at most 3 UI, but not one of ours
    unknown = (1, 1, 1, 0, 0, 1, 1, 0)
    blocks = [Or25ControlBlock(0x0101, 0x0100, 0, rng.randbytes(17)) for _ in range(5)]
    uis = [1 - prev_ui, prev_ui]
    frames: list[Or25Frame] = []
    level = prev_ui
    for k in range(80):
        payload = rng.randbytes(60)
        frame = Or25Frame(
            preamble=PreambleType.BLOCK if k % 16 == 0 else PreambleType.FRAME,
            boundary_descriptor=10,
            sync_payload=payload[:40],
            async_payload=payload[40:],
            control_slice=blocks[k // 16].to_control_slices()[k % 16],
        )
        f_uis, level = frame.encode_uis(prev_ui=level)
        if k == 48:
            f_uis[:8] = [u ^ prev_ui for u in unknown]
            frame = replace(frame, preamble=None)
        uis += f_uis
        frames.append(frame)

    outs = Or25FrameLockFsm().push_uis(uis)
    assert [o.frame for o in outs] == frames[3:]
    assert all(o.frame_locked and o.bmc_ok and o.parity_ok for o in outs)
    assert [k for k, o in enumerate(outs, start=3) if not o.preamble_ok] == [48]

    bsync = Or25BlockSyncFsm()
    results = []
    for o in outs:
        assert o.frame is not None
        res = bsync.step(
            o.frame_locked,
            o.preamble_type,
            o.frame.control_slice,
            frame_err=not (o.bmc_ok and o.parity_ok),
        )
        if res is not None:
            assert bsync.last_block_frame_err_mask == 0
            results.append(res)
    assert results == [(b, True) for b in blocks[1:]]
    assert bsync.start_miss_count == 1


@pytest.mark.parametrize("error", ["parity", "line code"])
def test_errors_after_an_unknown_preamble_are_still_reported(error: str) -> None:
    _, frames = _numbered_block_stream(1)
    fsm = Or25FrameLockFsm()
    for uis in frames[:5]:
        fsm.push_uis(uis)
    bad = [frames[5][0], frames[5][1] ^ 1, *frames[5][2:]]
    if error == "parity":  # One wrong data bit inverts every later level
        bad = bad[:101] + [u ^ 1 for u in bad[101:]]
    else:
        bad[100] = bad[99]
    [out] = fsm.push_uis(bad)
    assert out.frame_locked is True and out.preamble_ok is False
    assert out.parity_ok is False
    assert out.bmc_ok is (error == "parity")
    assert (out.frame is None) is (error == "line code")


@pytest.mark.parametrize("index", [0, 5])
def test_line_code_error_keeps_the_preamble_type(index: int) -> None:
    """Block sync needs the type of frame 0 even if the frame has a line code error."""
    _, frames = _numbered_block_stream(2)
    fsm = Or25FrameLockFsm()
    for uis in frames[: 16 + index]:
        fsm.push_uis(uis)
    bad = list(frames[16 + index])
    bad[100] = bad[99]
    [out] = fsm.push_uis(bad)
    assert out.preamble_type is (PreambleType.BLOCK if index == 0 else PreambleType.FRAME)
    assert out.preamble_ok is True and out.frame_locked is True
    assert (out.frame, out.bmc_ok, out.parity_ok) == (None, False, False)


def test_bit_slip_gives_at_most_k_loss_wrong_frames() -> None:
    """One extra bit moves everything after it. The first wrong frame has a good preamble."""
    rng = random.Random(3)
    uis = [0]
    prev_ui = 0
    frames: list[Or25Frame] = []
    slip_at = 0
    for k in range(12):
        payload = rng.randbytes(60)
        frames.append(
            Or25Frame(PreambleType.FRAME, 8, payload[:32], payload[32:], bytes([k, 0x5A]))
        )
        f_uis, prev_ui = frames[-1].encode_uis(prev_ui=prev_ui)
        if k == 5:
            slip_at = len(uis) + 500
        uis += f_uis
    level = uis[slip_at - 1]
    uis[slip_at:slip_at] = [1 - level, level]

    fsm = Or25FrameLockFsm(k_loss=3)
    outs = fsm.push_uis(uis)
    lost = next(n for n, o in enumerate(outs) if not o.frame_locked)
    assert [o.frame for o in outs[: lost - 3]] == frames[3:5]
    wrong = outs[lost - 3 : lost]
    assert [o.preamble_ok for o in wrong] == [True, False, False]
    assert all(o.frame not in frames for o in wrong)
    assert fsm.frame_locked is True  # Locked again on the moved position


def test_cdr_wrong_phase_detector_ignores_valid_data_and_loss_of_signal() -> None:
    for payload in ("random", "zeros", "ones"):
        uis = _short_stream(payload)
        for ppm in (-1100.0, 0.0, 1100.0):
            cdr = Or25QuadCdr(n_viol=8)
            cdr.process_stream(
                synthesize_quad_oversampled_stream(uis, ppm_offset=ppm, initial_phase_ui=0.1)
            )
            assert cdr.jog_count == 0
            # The light goes out: no edges, so nothing may move the sampling phase
            phase = cdr.phase
            for _ in range(500):
                cdr.step_cycle((0, 0, 0, 0))
            assert cdr.jog_count == 0
            assert cdr.phase == phase


def test_frame_lock_fsm_midframe_lock_false_candidate_flywheel_and_los() -> None:
    rng = random.Random(25)
    per_frame_uis: list[list[int]] = []
    prev_ui = 0
    for idx in range(12):
        f = Or25Frame(
            preamble=PreambleType.BLOCK if idx % 4 == 0 else PreambleType.FRAME,
            boundary_descriptor=8,
            sync_payload=rng.randbytes(32),
            async_payload=rng.randbytes(28),
            control_slice=bytes([idx, idx ^ 0xFF]),
        )
        u, prev_ui = f.encode_uis(prev_ui=prev_ui)
        per_frame_uis.append(u)

    fsm = Or25FrameLockFsm(k_lock=3, k_loss=3, los_timeout=64)
    assert fsm.state == FrameLockState.UNLOCKED

    # 1. Start mid-frame inside Frame 0 (offset 337 UIs): should enter PREAMBLE_HUNT, then TENTATIVE_LOCK at Frame 1
    fsm.push_uis(per_frame_uis[0][337:])
    assert fsm.state == FrameLockState.PREAMBLE_HUNT

    fsm.push_uis(per_frame_uis[1][:8])
    assert fsm.state == FrameLockState.TENTATIVE_LOCK
    assert fsm.lock_cnt == 0
    assert fsm.frame_locked is False

    # 2. Corrupt Frame 2's preamble during TENTATIVE_LOCK -> immediately drops back to PREAMBLE_HUNT
    fsm.push_uis(per_frame_uis[1][8:])
    corrupted_f2 = list(per_frame_uis[2])
    corrupted_f2[1] ^= 1
    fsm.push_uis(corrupted_f2[:8])
    assert fsm.state == FrameLockState.PREAMBLE_HUNT
    assert fsm.frame_locked is False

    # 3. Clean Frames 3, 4, 5, 6 acquire TENTATIVE_LOCK at Frame 3 and confirm K_lock=3 at Frame 6
    fsm.push_uis(corrupted_f2[8:])
    assert fsm.push_uis(per_frame_uis[3]) == []
    assert fsm.state == FrameLockState.TENTATIVE_LOCK
    assert fsm.push_uis(per_frame_uis[4]) == []
    assert fsm.lock_cnt == 1
    assert fsm.push_uis(per_frame_uis[5]) == []
    assert fsm.lock_cnt == 2
    out_f6 = fsm.push_uis(per_frame_uis[6])
    assert fsm.state == FrameLockState.LOCKED
    assert fsm.frame_locked is True
    assert len(out_f6) == 1
    assert out_f6[0].preamble_ok is True and out_f6[0].parity_ok is True

    # 4. Corrupt 2 consecutive preambles (Frames 7 & 8) -> flywheel stays LOCKED (loss_cnt=1, 2)
    for idx in (7, 8):
        bad = list(per_frame_uis[idx])
        bad[0] ^= 1
        out_bad = fsm.push_uis(bad)
        assert fsm.state == FrameLockState.LOCKED
        assert fsm.frame_locked is True
        assert len(out_bad) == 1
        assert out_bad[0].preamble_ok is False
        assert out_bad[0].preamble_type is None
        # The rest of the frame is intact and is decoded as usual
        assert out_bad[0].bmc_ok is True and out_bad[0].parity_ok is True
        assert out_bad[0].frame is not None and out_bad[0].frame.preamble is None
        assert out_bad[0].frame.control_slice == bytes([idx, idx ^ 0xFF])

    # Valid Frame 9 resets loss_cnt back to 0!
    out_f9 = fsm.push_uis(per_frame_uis[9])
    assert fsm.state == FrameLockState.LOCKED
    assert fsm.loss_cnt == 0
    assert len(out_f9) == 1 and out_f9[0].preamble_ok is True

    # 5. Corrupt 3 consecutive preambles (K_loss = 3) -> unlocks to PREAMBLE_HUNT
    for step_num in range(1, 4):
        bad = list(per_frame_uis[10])
        bad[1] ^= 1
        fsm.push_uis(bad)
        if step_num < 3:
            assert fsm.state == FrameLockState.LOCKED
        else:
            assert fsm.state == FrameLockState.PREAMBLE_HUNT
            assert fsm.frame_locked is False

    # 6. Flatline 70 identical UIs triggers LOS watchdog -> UNLOCKED, and pll_locked=False keeps UNLOCKED
    fsm.push_uis([0] * 70)
    assert fsm.signal_lost is True
    assert fsm.state == FrameLockState.UNLOCKED

    fsm.push_uis(per_frame_uis[0][:32], pll_locked=False)
    assert fsm.state == FrameLockState.UNLOCKED


def _numbered_block_stream(num_blocks: int) -> tuple[list[Or25ControlBlock], list[list[int]]]:
    """Build consecutive control blocks with distinct data, as one UI list per frame."""
    blocks: list[Or25ControlBlock] = []
    per_frame: list[list[int]] = []
    prev_ui = 0
    for n in range(num_blocks):
        built = Or25ControlBlock(
            target_addr=0x0101, source_addr=0x0100, msg_type=0x00, data=bytes([n + 1] * 17)
        )
        slices = built.to_control_slices()
        blocks.append(Or25ControlBlock.unpack(b"".join(slices))[0])
        for k, sl in enumerate(slices):
            frame = Or25Frame(
                preamble=PreambleType.BLOCK if k == 0 else PreambleType.FRAME,
                boundary_descriptor=10,
                sync_payload=bytes([n + 1] * 40),
                async_payload=bytes([k] * 20),
                control_slice=sl,
            )
            uis, prev_ui = frame.encode_uis(prev_ui=prev_ui)
            per_frame.append(uis)
    return blocks, per_frame


def _push_outage(
    fsm: Or25FrameLockFsm, cause: str, frames: list[list[int]]
) -> list[FrameLockOutput]:
    """Replace the given frames with an outage of the given cause."""
    outs: list[FrameLockOutput] = []
    for uis in frames:
        if cause == "pll":
            outs += fsm.push_uis(uis, pll_locked=False)
        elif cause == "los":
            outs += fsm.push_uis([0] * len(uis))
        else:  # "preamble": every preamble is damaged, the rest of the frame is intact
            outs += fsm.push_uis([uis[0], uis[1] ^ 1, *uis[2:]])
    return outs


LOSS_CAUSES = [
    ("pll", FrameLockState.UNLOCKED),
    ("los", FrameLockState.UNLOCKED),
    ("preamble", FrameLockState.PREAMBLE_HUNT),
]


@pytest.mark.parametrize(("cause", "new_state"), LOSS_CAUSES)
def test_each_loss_of_lock_is_reported_exactly_once(
    cause: str, new_state: FrameLockState
) -> None:
    _, frames = _numbered_block_stream(1)
    fsm = Or25FrameLockFsm(k_lock=3, k_loss=3, los_timeout=64)

    # Nothing is reported before the first lock, even without a PLL or a signal
    assert _push_outage(fsm, "pll", frames[:1]) == []
    assert _push_outage(fsm, "los", frames[:1]) == []

    locked = [o for uis in frames[:6] for o in fsm.push_uis(uis)]
    assert fsm.frame_locked is True
    assert locked and all(o.frame_locked for o in locked)

    outs = _push_outage(fsm, cause, frames[6:12])
    lost = [o for o in outs if not o.frame_locked]
    assert lost == [
        FrameLockOutput(
            frame=None,
            preamble_type=None,
            preamble_ok=False,
            bmc_ok=False,
            parity_ok=False,
            state=new_state,
            frame_locked=False,
        )
    ]
    assert outs[-1] == lost[0]
    # Only the preamble cause has flywheel frames before the loss
    assert len(outs) == (3 if cause == "preamble" else 1)


@pytest.mark.parametrize("cause", [c for c, _ in LOSS_CAUSES])
def test_loss_of_lock_is_reported_on_the_specified_ui(cause: str) -> None:
    _, frames = _numbered_block_stream(1)
    fsm = Or25FrameLockFsm(k_lock=3, k_loss=3, los_timeout=64)
    for uis in frames[:6]:
        fsm.push_uis(uis)
    last_ui = frames[5][-1]
    # The watchdog counts from the last edge, which may lie before the final UI
    steady_before = 0 if frames[5][-2] != last_ui else 1
    assert frames[5][-3] != frames[5][-2] or not steady_before
    loss_ui = {"pll": 1, "los": 64 - steady_before, "preamble": 2 * 1024 + 8}[cause]
    outage: list[int] = []
    for uis in frames[6:9]:
        outage += [last_ui] * len(uis) if cause == "los" else [uis[0], uis[1] ^ 1, *uis[2:]]

    for n, ui in enumerate(outage, start=1):
        out = fsm.push_ui(ui, pll_locked=cause != "pll")
        if out is not None and not out.frame_locked:
            assert n == loss_ui
            return
    pytest.fail("loss of lock was not reported")


@pytest.mark.parametrize("cause", [c for c, _ in LOSS_CAUSES])
@pytest.mark.parametrize(("cut_at", "outage_frames"), [(35, 9), (40, 12), (46, 8)])
def test_frames_around_an_outage_are_never_joined_into_one_block(
    cause: str, cut_at: int, outage_frames: int
) -> None:
    """Send six blocks, cut inside a block and restore the signal in a later one."""
    blocks, frames = _numbered_block_stream(6)
    flock = Or25FrameLockFsm()
    bsync = Or25BlockSyncFsm()
    emitted: list[tuple[Or25ControlBlock, bool, int]] = []

    def feed(outs: list[FrameLockOutput]) -> None:
        for out in outs:
            res = bsync.step(
                out.frame_locked,
                out.preamble_type,
                out.frame.control_slice if out.frame else b"\x00\x00",
                frame_err=not (out.bmc_ok and out.parity_ok),
            )
            if res is not None:
                emitted.append((*res, bsync.last_block_frame_err_mask))

    for uis in frames[:cut_at]:
        feed(flock.push_uis(uis))
    assert bsync.block_locked is True

    feed(_push_outage(flock, cause, frames[cut_at : cut_at + outage_frames]))
    assert flock.frame_locked is False
    assert bsync.block_locked is False
    assert bsync.state == BlockSyncState.BLOCK_UNLOCKED

    for uis in frames[cut_at + outage_frames :]:
        feed(flock.push_uis(uis))
    assert bsync.state != BlockSyncState.BLOCK_UNLOCKED

    # A block without damaged frames must be one that was sent, never a splice
    for block, crc_ok, err_mask in emitted:
        if err_mask == 0:
            assert crc_ok is True
            assert block in blocks
    assert blocks[1] in [b for b, _, _ in emitted]


def test_digital_pi_loop_response_clamping_and_holdover() -> None:
    pi = Or25DigitalPiLoop(
        kp=100.0,
        ki=25.0,
        u_mid=32768,
        u_min=0,
        u_max=65535,
        i_min=-10000.0,
        i_max=10000.0,
    )
    assert pi.update(0.0, locked=True) == 32768

    # Positive step error grows integrator monotonically
    u1 = pi.update(4.0, locked=True)  # I=100, P=400 -> 32768 + 500 = 33268
    u2 = pi.update(4.0, locked=True)  # I=200, P=400 -> 32768 + 600 = 33368
    assert u1 == 33268
    assert u2 == 33368

    # Holdover (locked=False) freezes integrator despite huge transient phase error
    saved_i = pi.integrator
    u_hold = pi.update(500.0, locked=False)
    assert pi.integrator == saved_i
    assert u_hold == round(32768 + saved_i)

    # Anti-windup clamping at upper and lower bounds
    for _ in range(1000):
        u_hi = pi.update(500.0, locked=True)
    assert pi.integrator == 10000.0
    assert u_hi == 65535

    for _ in range(1000):
        u_lo = pi.update(-500.0, locked=True)
    assert pi.integrator == -10000.0
    assert u_lo == 0

    pi.reset()
    assert pi.integrator == 0.0
    assert pi.update(0.0, locked=True) == 32768


def test_cdr_framelock_and_pi_defensive_branches() -> None:
    assert synthesize_quad_oversampled_stream([]) == []

    with pytest.raises(ValueError):
        Or25QuadCdr(n_cdr=0)
    with pytest.raises(ValueError):
        Or25QuadCdr(initial_phase=4)
    with pytest.raises(ValueError):
        Or25QuadCdr(n_viol=7)
    with pytest.raises(ValueError):
        Or25FrameLockFsm(k_lock=0)
    with pytest.raises(ValueError):
        Or25DigitalPiLoop(kp=1.0, ki=1.0, u_min=100, u_max=50)

    cdr = Or25QuadCdr(n_cdr=4, initial_phase=1)
    cdr.step_cycle((0, 1, 1, 0))
    cdr.reset()
    assert cdr.phase == 1 and cdr.err_acc == 0

    # Verify locked frame with internal BMC coding violation returns bmc_ok=False without unlocking
    flock = Or25FrameLockFsm(k_lock=1, k_loss=3)
    prev_ui = 0
    stream: list[int] = [1, 0]  # Initial transition into trailing prev_ui=0 before Frame 0
    for _ in range(2):
        f = Or25Frame(
            preamble=PreambleType.BLOCK,
            boundary_descriptor=6,
            sync_payload=bytes(24),
            async_payload=bytes(36),
            control_slice=b"\x00\x00",
        )
        u, prev_ui = f.encode_uis(prev_ui=prev_ui)
        stream.extend(u)
    # Inject BMC violation inside the 3rd frame body (after valid preamble)
    f3 = Or25Frame(
        preamble=PreambleType.FRAME,
        boundary_descriptor=6,
        sync_payload=bytes(24),
        async_payload=bytes(36),
        control_slice=b"\x00\x00",
    )
    u3, _ = f3.encode_uis(prev_ui=prev_ui)
    u3[40] = u3[39]  # Violate BMC start-of-bit transition
    stream.extend(u3)

    outs = flock.push_uis(stream)
    assert len(outs) == 2
    assert outs[0].bmc_ok is True
    assert outs[1].preamble_ok is True
    assert outs[1].bmc_ok is False
    assert outs[1].frame is None
    assert flock.frame_locked is True


# SPDX-License-Identifier: MIT
"""Tests for the configurable frame details and the phase detector."""

from __future__ import annotations

import pytest

from or25_ref import (
    FrameControlStatus,
    FrameLockState,
    FrameWireProfile,
    Or25BmcViolationError,
    Or25Frame,
    Or25FrameLockFsm,
    Or25PhaseDetector,
    Or25PreambleError,
    Or25QuadCdr,
    PreambleType,
    bmc_decode_uis,
    slip_to_ppm,
    synthesize_quad_oversampled_stream,
    wrap_phase,
)

FRAME = Or25Frame(
    preamble=PreambleType.FRAME,
    boundary_descriptor=7,
    sync_payload=bytes(range(1, 29)),
    async_payload=bytes(range(0x80, 0xA0)),
    control_slice=b"\x12\x34",
    status=FrameControlStatus(ring_lock=True, rx_err_flag=True),
)
PROFILES = [FrameWireProfile(m, p) for m in (True, False) for p in (True, False)]


@pytest.mark.parametrize("profile", PROFILES)
@pytest.mark.parametrize("prev_ui", [0, 1])
def test_every_wire_profile_round_trips(profile: FrameWireProfile, prev_ui: int) -> None:
    uis, _ = FRAME.encode_uis(prev_ui, profile=profile)
    frame, parity_ok, _ = Or25Frame.decode_uis(uis, prev_ui, profile=profile)
    assert frame == FRAME and parity_ok


def _wire_bits(profile: FrameWireProfile) -> list[int]:
    uis, _ = FRAME.encode_uis(0, profile=profile)
    return [0, 0, 0, 0, *bmc_decode_uis(uis[8:], uis[7])[0]]


def test_bit_order_moves_the_bits_inside_each_field_only() -> None:
    msb = _wire_bits(FrameWireProfile(msb_first=True))
    lsb = _wire_bits(FrameWireProfile(msb_first=False))
    assert msb[4:8] == [0, 1, 1, 1] and lsb[4:8] == [1, 1, 1, 0]
    fields = [(4, 8), *((8 * k, 8 * k + 8) for k in range(1, 63)), (504, 511), (511, 512)]
    for start, end in fields:
        assert lsb[start:end] == msb[start:end][::-1]
    assert msb != lsb


def test_parity_coverage_changes_only_the_parity_bit() -> None:
    covered = _wire_bits(FrameWireProfile(parity_covers_bd=True))
    uncovered = _wire_bits(FrameWireProfile(parity_covers_bd=False))
    assert covered[:511] == uncovered[:511]
    assert covered[511] != uncovered[511]  # 0111 has an odd number of ones
    assert sum(covered[4:]) % 2 == 0 and sum(uncovered[8:]) % 2 == 0


def test_the_wrong_parity_coverage_is_seen_on_start_up_frames() -> None:
    uis, _ = FRAME.encode_uis(0, profile=FrameWireProfile(parity_covers_bd=False))
    assert Or25Frame.decode_uis(uis, 0, verify_parity=False)[1] is False


def test_unknown_preamble_cannot_be_encoded_and_line_code_errors_are_found() -> None:
    uis, _ = FRAME.encode_uis(0)
    unknown, _, _ = Or25Frame.decode_uis([1, 1, 1, 0, 1, 1, 0, 0, *uis[8:]], 0, require_preamble=False)
    with pytest.raises(Or25PreambleError):
        unknown.encode_uis()
    uis[100] = uis[99]
    uis[101] = uis[99]
    uis[102] = uis[99]
    with pytest.raises(Or25BmcViolationError):
        Or25Frame.decode_uis(uis, 0)


def test_frame_lock_uses_the_profile() -> None:
    profile = FrameWireProfile(msb_first=False, parity_covers_bd=False)
    uis: list[int] = [0]
    for _ in range(6):
        more, _ = FRAME.encode_uis(uis[-1], profile=profile)
        uis += more
    out = Or25FrameLockFsm(profile=profile).push_uis(uis)
    assert out and all(o.state == FrameLockState.LOCKED and o.frame == FRAME and o.parity_ok for o in out)


# --- Phase detector -----------------------------------------------------------------


def _checkpoints(pfd: Or25PhaseDetector, times: list[int], **kw: bool) -> list:
    """Run up to the last time and return the outputs at the checkpoints."""
    out = [pfd.step(checkpoint=t in set(times), **kw) for t in range(max(times) + 1)]
    return [out[t] for t in times]


def test_wrap_phase() -> None:
    assert [wrap_phase(v) for v in (0, 511, 512, 513, 1023, 1024, -512, -513)] == [
        0, 511, -512, -511, -1, 0, -512, 511]


def test_phase_error_is_positive_when_the_ring_is_faster() -> None:
    fast = _checkpoints(Or25PhaseDetector(target_offset=100), [100 + 1023 * k for k in range(5)])
    assert [o.phase_err for o in fast] == [0, 1, 2, 3, 4]
    slow = _checkpoints(Or25PhaseDetector(target_offset=100), [100 + 1025 * k for k in range(5)])
    assert [o.phase_err for o in slow] == [0, -1, -2, -3, -4]


def test_align_removes_the_phase_error_at_the_next_checkpoint() -> None:
    pfd = Or25PhaseDetector(target_offset=16)
    pfd.step(align=True)
    out = [pfd.step(checkpoint=t % 1024 == 300) for t in range(3000)]
    errors = [o.phase_err for o in out if o.phase_err is not None]
    assert errors == [16 - 301, 0, 0]
    assert out[301].local_cnt == 17


def test_align_waits_for_lock() -> None:
    pfd = Or25PhaseDetector()
    pfd.step(align=True, locked=False, checkpoint=True)
    assert [pfd.step(checkpoint=c).local_cnt for c in (False, True, False)] == [1, 2, 1]


def test_settled_needs_consecutive_small_errors() -> None:
    pfd = Or25PhaseDetector(settle_limit=4, settle_frames=3)
    times = [1024 * k + e for k, e in enumerate((3, 1021 - 1024 + 1024 * 0 + 6, 0, 4, 0, 1, 2, 3))]
    out = _checkpoints(pfd, times)
    assert [o.phase_err for o in out] == [-3, -3, 0, -4, 0, -1, -2, -3]
    assert [o.settled for o in out] == [False, False, True, False, False, False, True, True]
    assert pfd.step(locked=False).settled is False
    assert pfd.step().settled is False


def test_slip_is_counted_between_checkpoints_and_cleared_by_loss_of_lock() -> None:
    pfd = Or25PhaseDetector(slip_frames=2)
    for _ in range(5):
        pfd.step(early=True)  # before the first checkpoint: not part of a window
    assert pfd.step(checkpoint=True, early=True).slip is None
    pfd.step(early=True)
    pfd.step(late=True)
    assert pfd.step(checkpoint=True, early=True).slip is None
    assert pfd.step(checkpoint=True, early=True).slip == 2
    pfd.step(checkpoint=True, late=True)
    assert pfd.step(checkpoint=True, late=True).slip == -2
    pfd.step(locked=False)
    pfd.step(checkpoint=True)
    pfd.step(checkpoint=True, late=True)
    assert pfd.step(checkpoint=True).slip == -1


def test_slip_saturates() -> None:
    pfd = Or25PhaseDetector(slip_frames=1)
    pfd.step(checkpoint=True)
    for _ in range(40000):
        pfd.step(late=True)
    assert pfd.step(checkpoint=True).slip == -32767


@pytest.mark.parametrize("ppm", [-1100.0, -200.0, 0.0, 350.0, 1100.0])
def test_slip_measures_the_frequency_offset_of_a_real_stream(ppm: float) -> None:
    """The whole receive path: samples, CDR, frame lock, phase detector."""
    frames, uis = 26, [0]
    for _ in range(frames + 4):
        more, _ = FRAME.encode_uis(uis[-1])
        uis += more
    cdr, fsm = Or25QuadCdr(), Or25FrameLockFsm()
    pfd = Or25PhaseDetector(slip_frames=20)
    slips, errors = [], []
    for quad in synthesize_quad_oversampled_stream(uis, ppm_offset=ppm):
        early, late = cdr.early_step_count, cdr.late_step_count
        checkpoint = False
        for ui in cdr.step_cycle(quad):
            fsm.push_ui(ui)
            checkpoint |= fsm.frame_locked and fsm.ui_cnt == 7
        out = pfd.step(
            locked=fsm.frame_locked,
            checkpoint=checkpoint,
            early=cdr.early_step_count > early,
            late=cdr.late_step_count > late,
        )
        if out.slip is not None:
            slips.append(slip_to_ppm(out.slip, 20))
        if out.phase_err is not None:
            errors.append(out.phase_err)
    assert slips and abs(slips[0] - ppm) < 30
    drift = wrap_phase(errors[20] - errors[0])
    assert abs(drift - ppm * 1e-6 * 20 * 1024) <= 1.5


@pytest.mark.parametrize("bad", [
    {"target_offset": 1024}, {"target_offset": -1}, {"settle_limit": 0}, {"settle_frames": 0}, {"slip_frames": 0}])
def test_phase_detector_rejects_bad_parameters(bad: dict[str, int]) -> None:
    with pytest.raises(ValueError):
        Or25PhaseDetector(**bad)

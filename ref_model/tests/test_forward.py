# SPDX-License-Identifier: MIT
"""Tests for the regeneration of frames by an active slave."""

from __future__ import annotations

import random

import pytest

from or25_ref import (
    FrameControlStatus,
    FrameLockState,
    FrameWireProfile,
    Or25Frame,
    Or25FrameError,
    Or25FrameLockFsm,
    PreambleType,
    filler_frame,
    forward_frame,
)

PROFILES = [FrameWireProfile(m, p) for m in (True, False) for p in (True, False)]


def _frame(rng: random.Random, preamble: PreambleType = PreambleType.FRAME) -> Or25Frame:
    bd = rng.randrange(6, 16)
    return Or25Frame(
        preamble=preamble,
        boundary_descriptor=bd,
        sync_payload=rng.randbytes(4 * bd),
        async_payload=rng.randbytes(60 - 4 * bd),
        control_slice=rng.randbytes(2),
        status=FrameControlStatus.from_u7(rng.randrange(128)),
    )


@pytest.mark.parametrize("profile", PROFILES)
@pytest.mark.parametrize("prev_rx", [0, 1])
@pytest.mark.parametrize("prev_tx", [0, 1])
def test_a_good_frame_passes_unchanged(profile: FrameWireProfile, prev_rx: int, prev_tx: int) -> None:
    rng = random.Random(1)
    for preamble in PreambleType:
        frame = _frame(rng, preamble)
        uis, _ = frame.encode_uis(prev_rx, profile=profile)
        sent, last = forward_frame(uis, prev_rx, prev_tx, profile=profile)
        assert (sent, last) == frame.encode_uis(prev_tx, profile=profile)


def test_an_unknown_preamble_keeps_its_waveform() -> None:
    uis, _ = _frame(random.Random(2)).encode_uis(0)
    uis[:8] = [1, 1, 1, 0, 1, 1, 0, 0]
    assert forward_frame(uis, 0, 0)[0] == uis
    assert forward_frame(uis, 0, 1)[0] == [1 - ui for ui in uis]


@pytest.mark.parametrize("profile", PROFILES)
def test_inserted_bits_replace_received_bits(profile: FrameWireProfile) -> None:
    rng = random.Random(3)
    frame = _frame(rng)
    uis, _ = frame.encode_uis(0, profile=profile)
    inserts = {n: (rng.randrange(256), rng.randrange(256)) for n in (1, 17, 60, 61, 62)}
    sent, _ = forward_frame(uis, 0, 0, inserts=inserts, profile=profile)
    got, parity_ok, _ = Or25Frame.decode_uis(sent, 0, profile=profile)
    before = frame.shared_payload + frame.control_slice
    after = got.shared_payload + got.control_slice
    for number in range(1, 63):
        mask, data = inserts.get(number, (0, 0))
        assert after[number - 1] == before[number - 1] & ~mask & 0xFF | data & mask
    assert parity_ok
    assert (got.boundary_descriptor, got.status) == (frame.boundary_descriptor, frame.status)


@pytest.mark.parametrize("profile", PROFILES)
@pytest.mark.parametrize("inserts", [{}, {5: (0xFF, 0x01)}, {5: (0xFF, 0x03)}])
def test_errors_stay_visible(profile: FrameWireProfile, inserts: dict[int, tuple[int, int]]) -> None:
    uis, _ = _frame(random.Random(4)).encode_uis(0, profile=profile)
    parity_error = [*uis[:601], *[1 - ui for ui in uis[601:]]]  # bit 300 flips, code stays valid
    line_error = [*uis[:600], *[1 - ui for ui in uis[600:]]]  # no edge before bit 300
    assert not Or25Frame.decode_uis(parity_error, 0, verify_parity=False, profile=profile)[1]
    for bad in (parity_error, line_error):
        sent, _ = forward_frame(bad, 0, 1, inserts=inserts, profile=profile)
        assert not Or25Frame.decode_uis(sent, 1, verify_parity=False, profile=profile)[1]


@pytest.mark.parametrize("profile", PROFILES)
def test_a_receiver_stays_locked_on_filler_frames_but_rejects_them(profile: FrameWireProfile) -> None:
    uis = [0]
    for _ in range(6):
        uis += filler_frame(uis[-1])[0]
    out = Or25FrameLockFsm(profile=profile).push_uis(uis)
    assert len(out) >= 2
    for o in out:
        assert o.state == FrameLockState.LOCKED and o.preamble_ok and o.bmc_ok and not o.parity_ok


def test_bad_arguments() -> None:
    with pytest.raises(Or25FrameError):
        forward_frame([0] * 1000, 0, 0)
    for number in (0, 63):
        with pytest.raises(Or25FrameError):
            forward_frame([0] * 1024, 0, 0, inserts={number: (1, 1)})

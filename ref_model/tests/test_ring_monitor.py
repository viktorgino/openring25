# SPDX-License-Identifier: MIT
"""Ring-closed decision of a receiver, specs/phy_layer.md section 6.4."""

from __future__ import annotations

from dataclasses import replace

import pytest

from or25_ref import (
    LOCK_STABLE_FRAMES,
    FrameLockOutput,
    FrameLockState,
    Or25Frame,
    Or25FrameLockFsm,
    Or25RingMonitor,
    PreambleType,
)


def _frame(bd: int, preamble: PreambleType = PreambleType.FRAME) -> Or25Frame:
    split = 4 * bd if bd >= 6 else 0
    return Or25Frame(
        preamble=preamble,
        boundary_descriptor=bd,
        sync_payload=bytes(split),
        async_payload=bytes(60 - split) if split else b"",
        control_slice=b"\x00\x00",
        unsplit_payload=b"" if split else bytes(60),
    )


def _good(bd: int) -> FrameLockOutput:
    return FrameLockOutput(
        frame=_frame(bd),
        preamble_type=PreambleType.FRAME,
        preamble_ok=True,
        bmc_ok=True,
        parity_ok=True,
        state=FrameLockState.LOCKED,
        frame_locked=True,
    )


def _bad(kind: str, bd: int) -> FrameLockOutput:
    """A frame with one error. Its boundary descriptor must not be used."""
    if kind == "preamble":
        return replace(
            _good(bd),
            frame=replace(_frame(bd), preamble=None),
            preamble_type=None,
            preamble_ok=False,
        )
    if kind == "line code":
        return replace(_good(bd), frame=None, bmc_ok=False, parity_ok=False)
    return replace(_good(bd), parity_ok=False)


LOSS = FrameLockOutput(
    frame=None,
    preamble_type=None,
    preamble_ok=False,
    bmc_ok=False,
    parity_ok=False,
    state=FrameLockState.UNLOCKED,
    frame_locked=False,
)


def _state(mon: Or25RingMonitor) -> tuple[bool, int | None, bool]:
    return mon.lock_stable, mon.boundary_descriptor, mon.ring_closed


def test_default_count_is_inside_the_published_time_at_both_frame_rates() -> None:
    assert Or25RingMonitor().n_stable == LOCK_STABLE_FRAMES == 4096
    for fs in (44_100, 48_000):
        assert 0.075 <= LOCK_STABLE_FRAMES / fs <= 0.115


def test_ring_closes_only_with_stable_lock_and_a_valid_boundary_descriptor() -> None:
    # The boundary descriptor is valid first, the lock becomes stable later
    mon = Or25RingMonitor()
    for _ in range(4095):
        assert mon.step(_good(10)) is False
    assert _state(mon) == (False, 10, False)
    assert mon.step(_good(10)) is True
    assert _state(mon) == (True, 10, True)

    # The lock is stable first, as at every ring start-up
    mon = Or25RingMonitor(n_stable=5)
    for _ in range(50):
        assert mon.step(_good(4)) is False
    assert _state(mon) == (True, 4, False)
    assert mon.step(_good(6)) is True


@pytest.mark.parametrize("bd", range(16))
def test_every_boundary_descriptor_value(bd: int) -> None:
    mon = Or25RingMonitor(n_stable=1)
    assert mon.step(_good(bd)) is (bd >= 6)
    assert mon.boundary_descriptor == bd


@pytest.mark.parametrize("kind", ["preamble", "line code", "parity"])
def test_only_good_frames_change_the_decision(kind: str) -> None:
    mon = Or25RingMonitor(n_stable=3)
    for _ in range(2):
        mon.step(_good(8))

    # A damaged frame counts for the lock, but the ring closes with the next good one
    assert mon.step(_bad(kind, 8)) is False
    assert _state(mon) == (True, 8, False)
    assert mon.step(_good(8)) is True

    # Damaged frames neither open the ring nor change the held value
    for _ in range(10):
        assert mon.step(_bad(kind, 4)) is True
    assert _state(mon) == (True, 8, True)

    # One good frame opens it at once
    assert mon.step(_good(4)) is False
    for _ in range(10):
        assert mon.step(_bad(kind, 8)) is False
    assert _state(mon) == (True, 4, False)
    assert mon.step(_good(8)) is True


def test_nothing_is_known_before_the_first_good_frame() -> None:
    mon = Or25RingMonitor(n_stable=2)
    for _ in range(4):
        mon.step(_bad("parity", 8))
    assert _state(mon) == (True, None, False)


def test_loss_of_lock_clears_the_state_and_restarts_the_count() -> None:
    mon = Or25RingMonitor(n_stable=4)
    for _ in range(4):
        mon.step(_good(8))
    assert mon.ring_closed is True

    assert mon.step(LOSS) is False
    assert _state(mon) == (False, None, False)
    # Also when the count was not complete yet
    for _ in range(3):
        mon.step(_good(8))
    mon.step(LOSS)
    for _ in range(3):
        assert mon.step(_good(8)) is False
    assert mon.step(_good(8)) is True

    mon.reset()
    assert _state(mon) == (False, None, False)


def test_invalid_count_is_rejected() -> None:
    with pytest.raises(ValueError):
        Or25RingMonitor(n_stable=0)


def test_ring_start_and_unlock_from_the_line_signal() -> None:
    """Boundary descriptor 4 first, then 8. Every 16th preamble is one we do not know."""
    fsm = Or25FrameLockFsm()
    mon = Or25RingMonitor(n_stable=20)
    prev_ui = 0
    closed: list[bool] = []

    def send(bd: int, count: int) -> None:
        nonlocal prev_ui
        for k in range(count):
            uis, prev_ui = _frame(bd).encode_uis(prev_ui=prev_ui)
            if k % 16 == 8:
                uis[4] ^= 1
            for out in fsm.push_uis(uis):
                closed.append(mon.step(out))

    fsm.push_uis([0])  # The line is dark before the ring starts
    send(4, 40)
    # Three frames confirm the lock. Unknown preambles do not restart the count.
    assert len(closed) == 37 and not any(closed)
    assert mon.lock_stable is True
    send(8, 16)
    assert closed[37:] == [True] * 16
    for out in fsm.push_uis([prev_ui] * 100):  # The light goes out
        closed.append(mon.step(out))
    assert closed[53:] == [False]
    assert _state(mon) == (False, None, False)

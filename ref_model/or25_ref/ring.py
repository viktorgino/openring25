# SPDX-License-Identifier: MIT
"""Ring-closed decision of a receiver, specs/phy_layer.md section 6.4."""

from __future__ import annotations

from .cdr import FrameLockOutput
from .frame import BD_MIN

LOCK_STABLE_FRAMES: int = 4096  # 92.9 ms at 44.1 kHz, 85.3 ms at 48 kHz


class Or25RingMonitor:
    """Decide from the frame lock results whether the lock is stable and the ring closed.

    boundary_descriptor holds the value of the last good frame, or None if there was none
    since the last loss of lock. A frame is good if its preamble, line code and parity are.
    """

    def __init__(self, n_stable: int = LOCK_STABLE_FRAMES) -> None:
        if n_stable < 1:
            raise ValueError("n_stable must be at least 1")
        self.n_stable: int = n_stable
        self.reset()

    def reset(self) -> None:
        """Forget everything, as after a loss of lock."""
        self.locked_frames: int = 0
        self.boundary_descriptor: int | None = None
        self.ring_closed: bool = False

    @property
    def lock_stable(self) -> bool:
        """True after n_stable frames in a row without a loss of frame lock."""
        return self.locked_frames >= self.n_stable

    def step(self, out: FrameLockOutput) -> bool:
        """Advance by one frame lock result and return ring_closed."""
        if not out.frame_locked:
            self.reset()
            return False
        self.locked_frames = min(self.locked_frames + 1, self.n_stable)
        if out.frame is not None and out.preamble_ok and out.bmc_ok and out.parity_ok:
            self.boundary_descriptor = out.frame.boundary_descriptor
            self.ring_closed = self.lock_stable and self.boundary_descriptor >= BD_MIN
        return self.ring_closed

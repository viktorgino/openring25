# SPDX-License-Identifier: MIT
"""Digital phase and frequency detector of a TimingSlave, specs/clocking_cdr.md section 5.1."""

from __future__ import annotations

from dataclasses import dataclass

from .frame import FRAME_UIS

SLIP_LIMIT: int = 32767  # 16-bit signed result that saturates


def wrap_phase(value: int) -> int:
    """Wrap a UI count to -512..511."""
    return (value + FRAME_UIS // 2) % FRAME_UIS - FRAME_UIS // 2


@dataclass(frozen=True)
class PhaseDetectorOutput:
    """Result of one clk_sys cycle. phase_err and slip are None in cycles without a new value."""

    local_cnt: int
    phase_err: int | None
    slip: int | None
    settled: bool


class Or25PhaseDetector:
    """Compare the received frames with a local frame counter, once per received frame.

    A positive result means that the ring is ahead or faster, so the local clock must speed up.
    """

    def __init__(
        self,
        *,
        target_offset: int = 0,
        settle_limit: int = 4,
        settle_frames: int = 480,
        slip_frames: int = 1024,
    ) -> None:
        if not 0 <= target_offset < FRAME_UIS:
            raise ValueError("target_offset must be a position in the frame, 0 to 1023")
        if settle_limit < 1 or settle_frames < 1 or slip_frames < 1:
            raise ValueError("Limits and frame counts must be at least 1")
        self.target_offset: int = target_offset
        self.settle_limit: int = settle_limit
        self.settle_frames: int = settle_frames
        self.slip_frames: int = slip_frames
        self.local_cnt: int = 0
        self._align_pending: bool = False
        self._clear()

    def _clear(self) -> None:
        self._good_frames: int = 0
        self._window_frames: int | None = None  # None: the first checkpoint opens the window
        self._slip: int = 0

    def step(
        self,
        *,
        locked: bool = True,
        checkpoint: bool = False,
        early: bool = False,
        late: bool = False,
        align: bool = False,
    ) -> PhaseDetectorOutput:
        """Advance by one clk_sys cycle.

        checkpoint: frame lock reached position 7 of a frame. early, late: phase steps of
        the CDR, without the two late steps of its wrong-phase detector. align: at the next
        checkpoint, move the local counter so that the phase error becomes 0.
        """
        now = self.local_cnt
        self.local_cnt = (now + 1) % FRAME_UIS
        self._align_pending = self._align_pending or align
        if not locked:
            self._clear()
            return PhaseDetectorOutput(now, None, None, False)

        self._slip += int(early) - int(late)
        phase_err = slip = None
        if checkpoint:
            phase_err = wrap_phase(self.target_offset - now)
            in_range = abs(phase_err) < self.settle_limit
            self._good_frames = min(self._good_frames + 1, self.settle_frames) if in_range else 0
            if self._align_pending:
                self._align_pending = False
                self.local_cnt = (self.target_offset + 1) % FRAME_UIS
            if self._window_frames is None:
                self._window_frames, self._slip = 0, 0
            else:
                self._window_frames += 1
                if self._window_frames == self.slip_frames:
                    slip = max(-SLIP_LIMIT, min(SLIP_LIMIT, self._slip))
                    self._window_frames, self._slip = 0, 0
        return PhaseDetectorOutput(now, phase_err, slip, self._good_frames >= self.settle_frames)


def slip_to_ppm(slip: int, slip_frames: int) -> float:
    """Frequency offset of the ring from the local clock, from the slip of one window."""
    return slip * 0.25 / (slip_frames * FRAME_UIS) * 1e6

# SPDX-License-Identifier: MIT
"""Set-up of the Si5351A and the control loop of a TimingSlave, specs/clocking_cdr.md section 5.3.

All arithmetic uses integers as in the gateware. The control value is called trim: a number
of counts of b in the feedback divider a + b / c, positive for a faster clock.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum

SI5351_ADDRESS: int = 0x60
FEEDBACK_C: int = 1_000_000
TRIM_LIMIT: int = 60_000  # about 1700 ppm at 48 kHz and 1845 ppm at 44.1 kHz
UPDATE_FRAMES: int = 128
SLIP_WINDOW_FRAMES: int = 1024


class ClockRate(IntEnum):
    """Nominal frame rate."""

    FS_44K1 = 0
    FS_48K = 1


@dataclass(frozen=True)
class RatePlan:
    """Feedback divider a + b / c, and counts of trim per slip step times 1024."""

    a: int
    b: int
    slip_gain: int


RATE_PLANS: dict[ClockRate, RatePlan] = {
    ClockRate.FS_44K1: RatePlan(a=32, b=514_048, slip_gain=7938),
    ClockRate.FS_48K: RatePlan(a=35, b=389_440, slip_gain=8640),
}


def _divider_registers(p1: int, p2: int, p3: int) -> bytes:
    """Return the 8 registers of a divider, for example 26 to 33 or 42 to 49."""
    return bytes(
        [
            (p3 >> 8) & 0xFF,
            p3 & 0xFF,
            (p1 >> 16) & 0x03,
            (p1 >> 8) & 0xFF,
            p1 & 0xFF,
            ((p3 >> 16) & 0x0F) << 4 | ((p2 >> 16) & 0x0F),
            (p2 >> 8) & 0xFF,
            p2 & 0xFF,
        ]
    )


def feedback_registers(rate: ClockRate, trim: int = 0) -> bytes:
    """Return registers 26 to 33 (feedback divider of PLL A) for a rate and a trim."""
    if abs(trim) > TRIM_LIMIT:
        raise ValueError(f"trim must be within +/-{TRIM_LIMIT}")
    plan = RATE_PLANS[rate]
    whole, p2 = divmod(128 * (plan.b + trim), FEEDBACK_C)
    return _divider_registers(128 * plan.a + whole - 512, p2, FEEDBACK_C)


def setup_writes(rate: ClockRate, trim: int = 0) -> list[tuple[int, bytes]]:
    """Return the writes that start CLK0 with 512 fs: (first register, data) each.

    Before them, register 0 must be read until its bit 7 is 0.
    """
    return [
        (3, b"\xff"),  # all outputs off
        (16, b"\x80" * 8),  # all output drivers off
        (15, b"\x00"),  # both PLLs from the crystal
        (183, b"\x92"),  # crystal load 8 pF
        (149, b"\x00"),  # no spread spectrum
        (26, feedback_registers(rate, trim)),
        (42, _divider_registers(128 * 36 - 512, 0, 1)),  # output divider 36
        (16, b"\x4f"),  # CLK0: PLL A, integer divider, 8 mA
        (177, b"\xac"),  # reset both PLLs
        (3, b"\xfe"),  # CLK0 on
    ]


class ClockLoopState(IntEnum):
    """What the control loop does."""

    MANUAL = 0  # trim comes from the host
    HOLD = 1  # no frame lock, trim stays
    MEASURE = 2  # waiting for the slip count
    FAST = 3  # wide loop after a frequency step
    TRACK = 4  # narrow loop


@dataclass(frozen=True)
class LoopGains:
    """Kp = 2**kp counts per UI, Ki = 2**(ki - 8) counts per UI and update."""

    kp: int
    ki: int


@dataclass(frozen=True)
class ClockLoopOutput:
    """Result of one step. align is a request to or25_pfd, for this step only."""

    trim: int
    align: bool
    state: ClockLoopState


class Or25ClockLoop:
    """Steer the trim so that the local clock follows the ring.

    The loop first measures the frequency offset by the slip count, corrects it in one step,
    aligns the phase, and then controls the phase, at first with a wide and then with a
    narrow loop.
    """

    def __init__(
        self,
        rate: ClockRate = ClockRate.FS_44K1,
        *,
        fast: LoopGains = LoopGains(kp=7, ki=10),
        narrow: LoopGains = LoopGains(kp=6, ki=5),
        fast_updates: int = 16,
        fast_limit: int = 4,
        reacquire_limit: int = 10,
    ) -> None:
        self.rate: ClockRate = rate
        self.fast: LoopGains = fast
        self.narrow: LoopGains = narrow
        self.fast_updates: int = fast_updates
        self.fast_limit: int = fast_limit
        self.reacquire_limit: int = reacquire_limit
        self.state: ClockLoopState = ClockLoopState.HOLD
        self.trim: int = 0
        self._integrator: int = 0  # counts * 2**15
        self._skip_slips: int = 0
        self._skip_updates: int = 0
        self._updates_left: int = 0

    @staticmethod
    def _clamp(value: int, scale: int = 1) -> int:
        limit = TRIM_LIMIT * scale
        return max(-limit, min(limit, value))

    def _set(self, trim: int) -> None:
        self.trim = self._clamp(trim)
        self._integrator = self.trim << 15

    def step(
        self,
        *,
        locked: bool,
        err_sum: int | None = None,
        slip: int | None = None,
        manual: bool = False,
        manual_trim: int = 0,
    ) -> ClockLoopOutput:
        """Take one event.

        err_sum: sum of phase_err over UPDATE_FRAMES frames, all of them after the last loss
        of lock. slip: result of or25_pfd with a window of SLIP_WINDOW_FRAMES.
        """
        align = False
        if manual:
            self.state = ClockLoopState.MANUAL
            self._set(manual_trim)
        elif not locked:
            self.state = ClockLoopState.HOLD
        elif self.state in (ClockLoopState.MANUAL, ClockLoopState.HOLD):
            # The first window after the lock is complete, so its slip count can be used
            self.state = ClockLoopState.MEASURE
            self._skip_slips = 0
            self._integrator = self.trim << 15
        elif self.state == ClockLoopState.MEASURE:
            if slip is not None:
                if self._skip_slips:
                    self._skip_slips -= 1
                else:
                    self._set(self.trim + ((slip * RATE_PLANS[self.rate].slip_gain) >> 10))
                    self.state = ClockLoopState.FAST
                    self._updates_left = self.fast_updates
                    self._skip_updates = 2
        elif err_sum is not None:
            if self._skip_updates:
                # Align once the new trim is in effect. The sum after that is the second one
                # to skip, because some of its frames are from before the alignment.
                align = self._skip_updates == 2
                self._skip_updates -= 1
            elif abs(err_sum) >= self.reacquire_limit * UPDATE_FRAMES:
                self.state = ClockLoopState.MEASURE
                self._skip_slips = 1  # the running window began before the trim was frozen
            else:
                if abs(err_sum) >= self.fast_limit * UPDATE_FRAMES:
                    self.state = ClockLoopState.FAST
                    self._updates_left = self.fast_updates
                gains = self.fast if self.state == ClockLoopState.FAST else self.narrow
                self._integrator = self._clamp(
                    self._integrator + (err_sum << gains.ki), 1 << 15
                )
                self.trim = self._clamp(
                    (self._integrator + (err_sum << (gains.kp + 8))) >> 15
                )
                if self.state == ClockLoopState.FAST:
                    self._updates_left -= 1
                    if self._updates_left == 0:
                        self.state = ClockLoopState.TRACK
        return ClockLoopOutput(self.trim, align, self.state)

# SPDX-License-Identifier: MIT
"""4x Oversampling Digital CDR, Frame Lock FSM, and Timing Slave PI Loop."""

from __future__ import annotations

from collections import deque
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import IntEnum
import math

from .bmc import Or25CodingError, PreambleType, match_preamble
from .frame import ASSUMED_FRAME_PROFILE, FRAME_UIS, FrameWireProfile, Or25Frame, Or25FrameError


class FrameLockState(IntEnum):
    """OpenRing25 physical-layer Frame Lock FSM states."""

    UNLOCKED = 0
    PREAMBLE_HUNT = 1
    TENTATIVE_LOCK = 2
    LOCKED = 3


@dataclass(frozen=True)
class FrameLockOutput:
    """Per-frame output emitted at 1024-UI frame boundaries while LOCKED.

    frame is None only after a line code error or on loss of lock. An unrecognized preamble
    does not affect it: the frame is decoded as usual, with preamble_type=None.
    """

    frame: Or25Frame | None
    preamble_type: PreambleType | None
    preamble_ok: bool
    bmc_ok: bool
    parity_ok: bool
    state: FrameLockState
    frame_locked: bool


def synthesize_quad_oversampled_stream(
    uis: Sequence[int],
    *,
    ppm_offset: float = 0.0,
    initial_phase_ui: float = 0.125,
    dcd_ui: float = 0.0,
    jitter_ui: Sequence[float] | None = None,
) -> list[tuple[int, int, int, int]]:
    """Synthesize 4x-per-UI DDR oversampled rx_q[3:0] vectors with ppm offset, DCD, and jitter."""
    n_uis = len(uis)
    if n_uis == 0:
        return []

    rate_ratio = 1.0 + (ppm_offset * 1e-6)

    def _edge_time(boundary_k: int) -> float:
        dcd_shift = -0.5 * dcd_ui if uis[boundary_k] == 1 else 0.5 * dcd_ui
        jit = (
            jitter_ui[boundary_k]
            if (jitter_ui is not None and boundary_k < len(jitter_ui))
            else 0.0
        )
        shift = max(-0.48, min(0.48, dcd_shift + jit))
        return float(boundary_k) + shift

    def _sample_at(t_ui: float) -> int:
        if t_ui <= 0.0:
            return uis[0]
        k = int(math.floor(t_ui))
        if k >= n_uis:
            return uis[-1]
        frac = t_ui - k
        if frac < 0.5:
            if k >= 1 and uis[k] != uis[k - 1] and t_ui < _edge_time(k):
                return uis[k - 1]
            return uis[k]
        if k + 1 < n_uis and uis[k + 1] != uis[k] and t_ui >= _edge_time(k + 1):
            return uis[k + 1]
        return uis[k]

    out: list[tuple[int, int, int, int]] = []
    cycle = 0
    while True:
        t3 = initial_phase_ui + (cycle + 0.75) * rate_ratio
        if t3 >= n_uis:
            break
        s0 = _sample_at(initial_phase_ui + cycle * rate_ratio)
        s1 = _sample_at(initial_phase_ui + (cycle + 0.25) * rate_ratio)
        s2 = _sample_at(initial_phase_ui + (cycle + 0.50) * rate_ratio)
        s3 = _sample_at(t3)
        out.append((s0, s1, s2, s3))
        cycle += 1
    return out


# Wrong-phase detector (specs/clocking_cdr.md section 3.1, item 4)
_VIOL_RUN_UIS = 3
_VIOL_EDGE_WINDOW_CYCLES = 4
_VIOL_CLEAR_UIS = 64
_JOG_LATE_STEPS = 2


class Or25QuadCdr:
    """4x-per-UI digital oversampling Clock and Data Recovery engine."""

    def __init__(self, n_cdr: int = 8, initial_phase: int = 2, n_viol: int = 16) -> None:
        if n_cdr < 1 or not (0 <= initial_phase <= 3) or not (8 <= n_viol <= 31):
            raise ValueError("Invalid Or25QuadCdr parameters")
        self.n_cdr: int = n_cdr
        self.n_viol: int = n_viol
        self._init_phase: int = initial_phase
        self.phase: int = initial_phase
        self.err_acc: int = 0
        self.hold_after_skip: bool = False
        self.early_step_count: int = 0
        self.late_step_count: int = 0
        self.jog_count: int = 0
        self._prev_s3: int | None = None
        self._clear_wrong_phase_detector()

    def reset(self) -> None:
        """Reset phase pointer, integrating filter, and counters."""
        self.phase = self._init_phase
        self.err_acc = 0
        self.hold_after_skip = False
        self.early_step_count = 0
        self.late_step_count = 0
        self.jog_count = 0
        self._prev_s3 = None
        self._clear_wrong_phase_detector()

    def _clear_wrong_phase_detector(self) -> None:
        self.viol_cnt: int = 0
        self._clean_uis: int = 0
        self._last_ui: int | None = None
        self._run_uis: int = 0
        self._cycles_since_edge: int = _VIOL_EDGE_WINDOW_CYCLES
        self._jog_steps_left: int = 0

    def _check_recovered_ui(self, ui: int) -> None:
        """Count over-long runs and request a half-UI jog when they keep coming."""
        self._run_uis = min(self._run_uis + 1, _VIOL_RUN_UIS) if ui == self._last_ui else 1
        self._last_ui = ui
        if (
            self._run_uis < _VIOL_RUN_UIS
            or self._cycles_since_edge >= _VIOL_EDGE_WINDOW_CYCLES
        ):
            self._clean_uis += 1
            if self._clean_uis >= _VIOL_CLEAR_UIS:
                self._clean_uis = 0
                self.viol_cnt = 0
            return
        self._clean_uis = 0
        self.viol_cnt += 1
        if self.viol_cnt >= self.n_viol:
            self.viol_cnt = 0
            self.err_acc = 0
            self._jog_steps_left = _JOG_LATE_STEPS
            self.jog_count += 1

    def step_cycle(self, rx_q: tuple[int, int, int, int]) -> list[int]:
        """Process one clk_sys 4-sample vector and emit 0, 1, or 2 recovered UIs."""
        s0, s1, s2, s3 = rx_q
        s_prev3 = s0 if self._prev_s3 is None else self._prev_s3
        edges = (s_prev3 ^ s0, s0 ^ s1, s1 ^ s2, s2 ^ s3)

        # Sample decision strobe is s[p].
        # Edge slot p       is immediately before s[p] (-0.125 UI) -> LATE  (+1)
        # Edge slot (p + 1) is immediately after  s[p] (+0.125 UI) -> EARLY (-1)
        # Edge slots (p - 1) and (p - 2) lie >= 0.375 UI from s[p] -> deadband (0)
        p = self.phase
        vote = int(edges[p]) - int(edges[(p + 1) & 3])

        if self.hold_after_skip:
            step = 4
            self.hold_after_skip = False
        elif self._jog_steps_left:
            step = 5
            self._jog_steps_left -= 1
        else:
            acc_next = self.err_acc + vote
            if acc_next <= -self.n_cdr:
                step = 3
                self.err_acc = 0
                self.early_step_count += 1
            elif acc_next >= self.n_cdr:
                step = 5
                self.err_acc = 0
                self.late_step_count += 1
            else:
                step = 4
                self.err_acc = acc_next

        samples = (s0, s1, s2, s3)
        p = self.phase
        if step == 4:
            emitted = [samples[p]]
        elif step == 3:
            if p in (1, 2, 3):
                self.phase = p - 1
                emitted = [samples[self.phase]]
            else:
                self.phase = 3
                emitted = [s_prev3, s3]
        else:  # step == 5
            if p in (0, 1, 2):
                self.phase = p + 1
                emitted = [samples[self.phase]]
            else:
                self.phase = 0
                self.hold_after_skip = True
                emitted = []

        self._prev_s3 = s3
        self._cycles_since_edge = (
            0 if any(edges) else min(self._cycles_since_edge + 1, _VIOL_EDGE_WINDOW_CYCLES)
        )
        for ui in emitted:
            self._check_recovered_ui(ui)
        return emitted

    def process_stream(
        self, rx_stream: Iterable[tuple[int, int, int, int]]
    ) -> list[int]:
        """Process a stream of 4-sample vectors into recovered UIs."""
        out: list[int] = []
        for rx_q in rx_stream:
            out.extend(self.step_cycle(rx_q))
        return out


class Or25FrameLockFsm:
    """1024-UI frame synchronization state machine with flywheel and LOS watchdog."""

    def __init__(
        self,
        k_lock: int = 3,
        k_loss: int = 3,
        los_timeout: int = 64,
        profile: FrameWireProfile = ASSUMED_FRAME_PROFILE,
    ) -> None:
        if k_lock < 1 or k_loss < 1 or los_timeout < 2:
            raise ValueError("Invalid Or25FrameLockFsm thresholds")
        self.k_lock: int = k_lock
        self.k_loss: int = k_loss
        self.los_timeout: int = los_timeout
        self.profile: FrameWireProfile = profile
        self.state: FrameLockState = FrameLockState.UNLOCKED
        self.frame_locked: bool = False
        self.ui_cnt: int = 0
        self.lock_cnt: int = 0
        self.loss_cnt: int = 0
        self.no_edge_cnt: int = 0
        self.signal_lost: bool = False
        self._last_ui: int | None = None
        self._hist: deque[int] = deque(maxlen=9)
        self._cur_frame_uis: list[int] = []
        self._cur_prev_ui: int = 0
        self._cur_preamble_type: PreambleType | None = None
        self._cur_preamble_ok: bool = False

    def reset(self) -> None:
        """Reset Frame Lock FSM to UNLOCKED."""
        self.state = FrameLockState.UNLOCKED
        self.frame_locked = False
        self.ui_cnt = 0
        self.lock_cnt = 0
        self.loss_cnt = 0
        self.no_edge_cnt = 0
        self.signal_lost = False
        self._last_ui = None
        self._hist.clear()
        self._cur_frame_uis.clear()
        self._cur_preamble_type = None
        self._cur_preamble_ok = False

    def _start_locked_frame_capture(
        self,
        prev_ui: int,
        cand_8: list[int],
        ptype: PreambleType | None,
        preamble_ok: bool,
    ) -> None:
        self._cur_prev_ui = prev_ui
        self._cur_frame_uis = list(cand_8)
        self._cur_preamble_type = ptype
        self._cur_preamble_ok = preamble_ok

    def _loss_output(self) -> FrameLockOutput:
        """Build the single result reported on leaving LOCKED."""
        return FrameLockOutput(
            frame=None,
            preamble_type=None,
            preamble_ok=False,
            bmc_ok=False,
            parity_ok=False,
            state=self.state,
            frame_locked=False,
        )

    def push_ui(
        self, ui: int, *, pll_locked: bool = True
    ) -> FrameLockOutput | None:
        """Push one recovered UI.

        Emits one FrameLockOutput per completed LOCKED frame, and exactly one with
        frame_locked=False on leaving LOCKED. Pass that one on to block sync so it drops
        its partial block.
        """
        was_locked = self.frame_locked
        if not pll_locked:
            self.reset()
            return self._loss_output() if was_locked else None

        if self._last_ui is not None:
            if ui != self._last_ui:
                self.no_edge_cnt = 0
                self.signal_lost = False
                if self.state == FrameLockState.UNLOCKED:
                    self.state = FrameLockState.PREAMBLE_HUNT
            else:
                self.no_edge_cnt += 1
                if self.no_edge_cnt >= self.los_timeout:
                    self.signal_lost = True
                    self.state = FrameLockState.UNLOCKED
                    self.frame_locked = False
                    self.lock_cnt = 0
                    self.loss_cnt = 0
                    self._cur_frame_uis.clear()
                    self._last_ui = ui
                    self._hist.append(ui)
                    return self._loss_output() if was_locked else None

        self._last_ui = ui
        self._hist.append(ui)

        if self.state == FrameLockState.UNLOCKED:
            return None

        matched_pre: PreambleType | None = None
        hist_list = list(self._hist)
        if len(hist_list) == 9:
            matched_pre = match_preamble(hist_list[1:], prev_ui=hist_list[0])

        if self.state == FrameLockState.PREAMBLE_HUNT:
            if matched_pre is not None:
                self.state = FrameLockState.TENTATIVE_LOCK
                self.ui_cnt = 7
                self.lock_cnt = 0
                self.loss_cnt = 0
            return None

        # Advance modulo-1024 UI counter in TENTATIVE_LOCK or LOCKED
        self.ui_cnt = (self.ui_cnt + 1) & 0x3FF

        if self.state == FrameLockState.TENTATIVE_LOCK:
            if self.ui_cnt == 7:
                if matched_pre is None:
                    self.state = FrameLockState.PREAMBLE_HUNT
                    self.lock_cnt = 0
                elif self.lock_cnt + 1 >= self.k_lock:
                    self.lock_cnt += 1
                    self.loss_cnt = 0
                    self.state = FrameLockState.LOCKED
                    self.frame_locked = True
                    self._start_locked_frame_capture(
                        hist_list[0], hist_list[1:], matched_pre, True
                    )
                else:
                    self.lock_cnt += 1
            return None

        # self.state == FrameLockState.LOCKED
        if self.ui_cnt == 7:
            if matched_pre is not None:
                self.loss_cnt = 0
                self._start_locked_frame_capture(
                    hist_list[0], hist_list[1:], matched_pre, True
                )
            else:
                self.loss_cnt += 1
                if self.loss_cnt >= self.k_loss:
                    self.state = FrameLockState.PREAMBLE_HUNT
                    self.frame_locked = False
                    self.loss_cnt = 0
                    self.lock_cnt = 0
                    self._cur_frame_uis.clear()
                    return self._loss_output()
                self._start_locked_frame_capture(
                    hist_list[0], hist_list[1:], None, False
                )
            return None

        if self.ui_cnt >= 8:
            self._cur_frame_uis.append(ui)
            if self.ui_cnt == FRAME_UIS - 1 and len(self._cur_frame_uis) == FRAME_UIS:
                try:
                    decoded, parity_ok, _ = Or25Frame.decode_uis(
                        self._cur_frame_uis,
                        prev_ui=self._cur_prev_ui,
                        verify_parity=False,
                        require_preamble=False,
                        profile=self.profile,
                    )
                    return FrameLockOutput(
                        frame=decoded,
                        preamble_type=self._cur_preamble_type,
                        preamble_ok=self._cur_preamble_ok,
                        bmc_ok=True,
                        parity_ok=parity_ok,
                        state=self.state,
                        frame_locked=self.frame_locked,
                    )
                except (Or25CodingError, Or25FrameError):
                    return FrameLockOutput(
                        frame=None,
                        preamble_type=self._cur_preamble_type,
                        preamble_ok=self._cur_preamble_ok,
                        bmc_ok=False,
                        parity_ok=False,
                        state=self.state,
                        frame_locked=self.frame_locked,
                    )
        return None

    def push_uis(
        self, uis: Iterable[int], *, pll_locked: bool = True
    ) -> list[FrameLockOutput]:
        """Push a sequence of recovered UIs and return all completed frame outputs."""
        outputs: list[FrameLockOutput] = []
        for ui in uis:
            res = self.push_ui(ui, pll_locked=pll_locked)
            if res is not None:
                outputs.append(res)
        return outputs


class Or25DigitalPiLoop:
    """Discrete-time Proportional-Integral loop filter for Timing Slave VCXO / Si5351A."""

    def __init__(
        self,
        kp: float,
        ki: float,
        u_mid: int = 32768,
        u_min: int = 0,
        u_max: int = 65535,
        i_min: float = -32768.0,
        i_max: float = 32767.0,
    ) -> None:
        if u_min > u_max or i_min > i_max:
            raise ValueError("Invalid PI clamp bounds")
        self.kp: float = kp
        self.ki: float = ki
        self.u_mid: int = u_mid
        self.u_min: int = u_min
        self.u_max: int = u_max
        self.i_min: float = i_min
        self.i_max: float = i_max
        self.integrator: float = 0.0
        self.last_output: int = u_mid

    def reset(self) -> None:
        """Reset integrator and output to midpoint."""
        self.integrator = 0.0
        self.last_output = self.u_mid

    def update(self, phase_err_ui: float, *, locked: bool = True) -> int:
        """Update PI controller for one frame period and return clamped actuator word."""
        if not locked:
            raw = self.u_mid + self.integrator
            self.last_output = max(self.u_min, min(self.u_max, int(round(raw))))
            return self.last_output

        self.integrator = max(
            self.i_min, min(self.i_max, self.integrator + self.ki * phase_err_ui)
        )
        raw = self.u_mid + (self.kp * phase_err_ui) + self.integrator
        self.last_output = max(self.u_min, min(self.u_max, int(round(raw))))
        return self.last_output

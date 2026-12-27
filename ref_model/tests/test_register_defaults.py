# SPDX-License-Identifier: MIT
"""The reset values of the host registers are the defaults of the reference model."""

from __future__ import annotations

import pathlib
import re

import pytest

from or25_ref.bmc import PreambleType, encode_preamble
from or25_ref.cdr import FrameLockState, Or25FrameLockFsm, Or25QuadCdr
from or25_ref.clock import Or25ClockLoop
from or25_ref.control import ControlWireProfile, Or25BlockSyncFsm
from or25_ref.frame import FrameWireProfile
from or25_ref.pfd import Or25PhaseDetector
from or25_ref.ring import LOCK_STABLE_FRAMES

HEADER = pathlib.Path(__file__).parents[2] / "sw" / "include" / "openring25" / "regs.h"
RESET = {
    name: int(value, 0)
    for name, value in re.findall(
        r"^#define OR25_REGS__(\w+)_reset (\w+)$", HEADER.read_text(encoding="utf-8"), re.MULTILINE
    )
}


def _preamble(kind: PreambleType) -> int:
    return int("".join(str(ui) for ui in encode_preamble(kind, 0)[0]), 2)


CRC = ControlWireProfile().crc
EXPECTED = {
    "LINE_PREAMBLE__BLOCK": _preamble(PreambleType.BLOCK),
    "LINE_PREAMBLE__FRAME": _preamble(PreambleType.FRAME),
    "LINE_PREAMBLE__ALT": _preamble(PreambleType.ALT),
    "LINE_FORMAT__MSB_FIRST": int(FrameWireProfile().msb_first),
    "LINE_FORMAT__PARITY_BD": int(FrameWireProfile().parity_covers_bd),
    "CDR_LIMITS__N_CDR": Or25QuadCdr().n_cdr,
    "CDR_LIMITS__N_VIOL": Or25QuadCdr().n_viol,
    "LOCK_LIMITS__K_LOCK": Or25FrameLockFsm().k_lock,
    "LOCK_LIMITS__K_LOSS": Or25FrameLockFsm().k_loss,
    "LOCK_LIMITS__K_MISS": Or25BlockSyncFsm().k_miss,
    "LOCK_LIMITS__LOS_TIMEOUT": Or25FrameLockFsm().los_timeout,
    "STABLE_LIMIT__N_STABLE": LOCK_STABLE_FRAMES,
    "CRC_POLY__POLY": CRC.poly,
    "CRC_POLY__INIT": CRC.init,
    "CRC_FORMAT__XOROUT": CRC.xorout,
    "CRC_FORMAT__REFIN": int(CRC.refin),
    "CRC_FORMAT__REFOUT": int(CRC.refout),
    "CRC_FORMAT__FIRST": ControlWireProfile().crc_first_byte,
    "CRC_FORMAT__LAST": ControlWireProfile().crc_last_byte,
    "PHASE_LIMITS__TARGET_OFFSET": (7 - 16) % 1024,  # nominal lag of or25_forward
    "PHASE_LIMITS__SETTLE_LIMIT": Or25PhaseDetector().settle_limit,
    "SETTLE_FRAMES__SETTLE_FRAMES": Or25PhaseDetector().settle_frames,
    "CLOCK_CTRL__RATE": int(Or25ClockLoop().rate),
    "CLOCK_CTRL__TRACK": 0,
    "CLOCK_CTRL__FAST_KP": Or25ClockLoop().fast.kp,
    "CLOCK_CTRL__FAST_KI": Or25ClockLoop().fast.ki,
    "CLOCK_CTRL__NARROW_KP": Or25ClockLoop().narrow.kp,
    "CLOCK_CTRL__NARROW_KI": Or25ClockLoop().narrow.ki,
}


@pytest.mark.parametrize("name", EXPECTED)
def test_reset_value(name: str) -> None:
    assert RESET[name] == EXPECTED[name]


def test_every_line_setting_is_compared() -> None:
    groups = {name.split("__")[0] for name in EXPECTED}
    assert {name for name in RESET if name.split("__")[0] in groups} == set(EXPECTED)


def test_nothing_starts_by_itself() -> None:
    for name in (
        "CORE_CTRL__RUN",
        "CORE_CTRL__ROLE",
        "CORE_CTRL__WAKE",
        "AUDIO_CTRL__TX_ENABLE",
        "IRQ_ENABLE__EVENTS",
    ):
        assert RESET[name] == 0


def test_frame_state_codes() -> None:
    names = ["unlocked", "hunt", "tentative_lock", "locked"]
    text = (HEADER.parents[3] / "rdl" / "or25_regs.rdl").read_text(encoding="utf-8")
    codes = {
        name: int(code)
        for name, code in re.findall(r"^\s+(\w+)\s+= (\d) \{", text, re.MULTILINE)
        if name in names
    }
    assert codes == dict(zip(names, range(4)))
    assert [state.value for state in FrameLockState] == list(range(4))

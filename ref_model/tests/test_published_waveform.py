# SPDX-License-Identifier: MIT
"""Compare the model with a published oscilloscope picture of a MOST25 ring.

Source: OCT25 (see specs/SOURCES.md) Fig. 3-2, p. 55. The scope triggers on the end of a
3 UI low pulse and overlays many frames. Each character below is the level of one UI, read
from the picture. "|" marks the trigger. The timing master sends (Tx) and receives (Rx).
"""

from __future__ import annotations

import pytest

from or25_ref import FrameControlStatus, Or25Frame, PreambleType

COMMON_TX = "00111000|10101010101100110011001100"
COMMON_RX = "0110011001100110011001011001100110010111000|10101010101100110011001100"
# Drawn less often. Only the part next to the trigger can be separated from the common trace.
RARE_TX = "11101000|10101010110011001100110011"


def _frame_uis(preamble: PreambleType, status: int) -> list[int]:
    """The test signal: boundary 15 and zero data. Control bits are zero in most frames."""
    frame = Or25Frame(
        preamble=preamble,
        boundary_descriptor=15,
        sync_payload=bytes(60),
        async_payload=b"",
        control_slice=b"\x00\x00",
        status=FrameControlStatus.from_u7(status),
    )
    uis, last_ui = frame.encode_uis(prev_ui=0)
    assert last_ui == 0
    return uis


@pytest.mark.parametrize(
    ("picture", "preamble", "status", "trigger_ui"),
    [
        (COMMON_TX, PreambleType.FRAME, 0x00, 6),
        # One bit, wire bit 504, is set after a trip round the ring
        (COMMON_RX, PreambleType.FRAME, 0x40, 6),
        (RARE_TX, PreambleType.BLOCK, 0x00, 8),
    ],
)
def test_model_reproduces_the_published_waveform(
    picture: str, preamble: PreambleType, status: int, trigger_ui: int
) -> None:
    before, after = picture.split("|")
    stream = _frame_uis(PreambleType.FRAME, status) + _frame_uis(preamble, status)
    trigger = 1024 + trigger_ui
    model = "".join(map(str, stream[trigger - len(before) : trigger + len(after)]))
    assert model == before + after


def test_alt_preamble_would_not_trigger_the_scope() -> None:
    """The picture says nothing about ALT, because ALT has no 3 UI low pulse."""
    uis = _frame_uis(PreambleType.ALT, 0)
    assert "000" not in "".join(map(str, uis))
    for seen in (PreambleType.FRAME, PreambleType.BLOCK):
        assert "000" in "".join(map(str, _frame_uis(seen, 0)))

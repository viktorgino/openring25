# SPDX-License-Identifier: MIT
"""Regeneration of a frame by an active slave, specs/phy_layer.md section 6.2."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from .bmc import PreambleType, bmc_encode_bits, encode_preamble
from .frame import ASSUMED_FRAME_PROFILE, FRAME_BITS, FRAME_UIS, FrameWireProfile, Or25FrameError

LAST_INSERT_BYTE: int = 62


def _byte_bits(value: int, profile: FrameWireProfile) -> list[int]:
    return [(profile.order(value, 8) >> shift) & 1 for shift in range(7, -1, -1)]


def filler_frame(prev_tx: int) -> tuple[list[int], int]:
    """Frame sent while nothing is received: all bits 0 and a wrong parity bit.

    It keeps the clocks of the next nodes running. No receiver uses its content.
    """
    preamble, last = encode_preamble(PreambleType.FRAME, prev_tx)
    tail, last = bmc_encode_bits([0] * (FRAME_BITS - 5) + [1], last)
    return [*preamble, *tail], last


def forward_frame(
    uis: Sequence[int],
    prev_rx: int,
    prev_tx: int,
    *,
    inserts: Mapping[int, tuple[int, int]] | None = None,
    profile: FrameWireProfile = ASSUMED_FRAME_PROFILE,
) -> tuple[list[int], int]:
    """Return (sent UIs, last UI) for one received frame of 1024 UIs.

    prev_rx, prev_tx: the UI before the frame at the input and at the output.
    inserts: byte number 1..62 -> (mask, data). Bits set in mask are replaced by data.
    The parity bit fits the content that is sent, unless the received frame had a line code or
    parity error. Then it is wrong on purpose, so that the next nodes see the error too.
    """
    if len(uis) != FRAME_UIS:
        raise Or25FrameError(f"A frame has {FRAME_UIS} UIs, got {len(uis)}")
    inserts = inserts or {}
    if any(not 1 <= number <= LAST_INSERT_BYTE for number in inserts):
        raise Or25FrameError(f"Only bytes 1 to {LAST_INSERT_BYTE} can be changed")

    # A preamble goes through as it came, known or not, but fits the level at the output
    preamble = [ui ^ prev_rx ^ prev_tx for ui in uis[:8]]

    bits = [uis[2 * i] ^ uis[2 * i + 1] for i in range(4, FRAME_BITS)]
    code_error = any(uis[2 * i] == uis[2 * i - 1] for i in range(4, FRAME_BITS))
    first_covered = 0 if profile.parity_covers_bd else 4
    parity_error = sum(bits[first_covered:]) % 2 == 1

    for number, (mask, data) in inserts.items():
        start = 8 * number - 4
        for i, (m, d) in enumerate(zip(_byte_bits(mask, profile), _byte_bits(data, profile))):
            if m:
                bits[start + i] = d
    bits[-1] = sum(bits[first_covered:-1]) % 2 ^ int(code_error or parity_error)

    tail, last = bmc_encode_bits(bits, preamble[-1])
    return [*preamble, *tail], last

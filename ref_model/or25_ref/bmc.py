# SPDX-License-Identifier: MIT
"""Biphase-Mark Coding (BMC) and 8-UI Preamble Violation codec for OpenRing25."""

from __future__ import annotations

from collections.abc import Sequence
from enum import IntEnum


class Or25CodingError(ValueError):
    """Base exception for OpenRing25 physical-layer coding violations."""


class Or25BmcViolationError(Or25CodingError):
    """Raised on invalid BMC UI run lengths, odd UI length, or missing start edge."""


class Or25PreambleError(Or25CodingError):
    """Raised on unrecognized preamble type or invalid 8-UI preamble waveform."""


class PreambleType(IntEnum):
    """Canonical 4-bit logical nibbles representing 8-UI OpenRing25 preambles."""

    BLOCK = 0xB
    FRAME = 0xD
    ALT = 0xE


PREAMBLE_WAVEFORMS: dict[tuple[PreambleType, int], tuple[int, ...]] = {
    (PreambleType.BLOCK, 0): (1, 1, 1, 0, 1, 0, 0, 0),
    (PreambleType.BLOCK, 1): (0, 0, 0, 1, 0, 1, 1, 1),
    (PreambleType.FRAME, 0): (1, 1, 1, 0, 0, 0, 1, 0),
    (PreambleType.FRAME, 1): (0, 0, 0, 1, 1, 1, 0, 1),
    (PreambleType.ALT, 0): (1, 1, 1, 0, 0, 1, 0, 0),
    (PreambleType.ALT, 1): (0, 0, 0, 1, 1, 0, 1, 1),
}

_WAVEFORM_TO_PREAMBLE: dict[tuple[tuple[int, ...], int], PreambleType] = {
    (waveform, prev): ptype
    for (ptype, prev), waveform in PREAMBLE_WAVEFORMS.items()
}


def _validate_binary(val: int, label: str) -> None:
    if isinstance(val, bool) or val not in (0, 1):
        raise ValueError(f"{label} must be 0 or 1, got {val!r}")


def encode_preamble(
    preamble: PreambleType, prev_ui: int
) -> tuple[tuple[int, ...], int]:
    """Return the 8-UI preamble waveform and trailing UI polarity for prev_ui."""
    _validate_binary(prev_ui, "prev_ui")
    try:
        ptype = PreambleType(preamble)
    except ValueError as exc:
        raise Or25PreambleError(
            f"Unrecognized OpenRing25 preamble nibble: {preamble!r}"
        ) from exc
    waveform = PREAMBLE_WAVEFORMS[(ptype, prev_ui)]
    return waveform, waveform[7]


def match_preamble(uis_8: Sequence[int], prev_ui: int) -> PreambleType | None:
    """Match an 8-UI sequence and preceding trailing UI against valid preambles."""
    _validate_binary(prev_ui, "prev_ui")
    if len(uis_8) != 8:
        raise ValueError(f"Preamble window must contain 8 UIs, got {len(uis_8)}")
    for ui in uis_8:
        _validate_binary(ui, "preamble UI")
    return _WAVEFORM_TO_PREAMBLE.get((tuple(uis_8), prev_ui))


def bmc_encode_bits(bits: Sequence[int], prev_ui: int) -> tuple[list[int], int]:
    """Encode logical bits (0/1) into 2-UI-per-bit Biphase-Mark Coding."""
    _validate_binary(prev_ui, "prev_ui")
    uis: list[int] = []
    p = prev_ui
    for bit in bits:
        _validate_binary(bit, "bit")
        ui0 = 1 - p
        ui1 = ui0 ^ bit
        uis.append(ui0)
        uis.append(ui1)
        p = ui1
    return uis, p


def bmc_encode_bytes(
    data: bytes | bytearray, prev_ui: int
) -> tuple[list[int], int]:
    """Serialize bytes MSB-first and BMC-encode into UIs."""
    bits: list[int] = []
    for byte_val in data:
        for shift in range(7, -1, -1):
            bits.append((byte_val >> shift) & 1)
    return bmc_encode_bits(bits, prev_ui)


def bmc_decode_uis(uis: Sequence[int], prev_ui: int) -> tuple[list[int], int]:
    """Decode an aligned BMC UI stream into logical bits and final trailing UI."""
    _validate_binary(prev_ui, "prev_ui")
    for ui in uis:
        _validate_binary(ui, "UI")
    if len(uis) % 2 != 0:
        raise Or25BmcViolationError(
            f"BMC UI stream length must be even, got {len(uis)}"
        )

    bits: list[int] = []
    p = prev_ui
    for idx in range(0, len(uis), 2):
        ui0 = uis[idx]
        ui1 = uis[idx + 1]
        if ui0 == p:
            raise Or25BmcViolationError(
                f"BMC start-of-bit transition violation at UI index {idx} (prev_ui={p}, ui0={ui0})"
            )
        bits.append(ui0 ^ ui1)
        p = ui1
    return bits, p


def bmc_decode_bytes(uis: Sequence[int], prev_ui: int) -> tuple[bytes, int]:
    """Decode a multiple-of-16 BMC UI stream into MSB-first bytes."""
    _validate_binary(prev_ui, "prev_ui")
    if len(uis) % 16 != 0:
        raise Or25BmcViolationError(
            f"BMC byte decoding requires a multiple of 16 UIs, got {len(uis)}"
        )
    bits, end_prev = bmc_decode_uis(uis, prev_ui)
    out = bytearray()
    for offset in range(0, len(bits), 8):
        byte_val = 0
        for bit in bits[offset : offset + 8]:
            byte_val = (byte_val << 1) | bit
        out.append(byte_val)
    return bytes(out), end_prev

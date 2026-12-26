# SPDX-License-Identifier: MIT
"""512-bit (64-byte / 1024-UI) OpenRing25 frame model, status flags, and parity."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from .bmc import (
    Or25PreambleError,
    PreambleType,
    bmc_decode_bytes,
    bmc_decode_uis,
    bmc_encode_bits,
    bmc_encode_bytes,
    encode_preamble,
    match_preamble,
)

FRAME_BYTES: int = 64
FRAME_BITS: int = 512
FRAME_UIS: int = 1024
SHARED_PAYLOAD_BYTES: int = 60
SHARED_PAYLOAD_QUADLETS: int = 15
CONTROL_SLICE_BYTES: int = 2
BD_MIN: int = 6
BD_MAX: int = 15


class Or25FrameError(ValueError):
    """Base exception for OpenRing25 frame structure or boundary errors."""


class Or25ParityError(Or25FrameError):
    """Raised when verify_parity=True and frame even parity fails."""


@dataclass(frozen=True)
class FrameControlStatus:
    """7-bit frame_control_status field located at Byte 63 bits [7:1]."""

    ring_lock: bool = False
    net_active: bool = False
    bd_change_pending: bool = False
    ctrl_arb_active: bool = False
    async_active: bool = False
    rx_err_flag: bool = False
    admin_flag: bool = False

    def to_u7(self) -> int:
        """Pack status flags into a 7-bit unsigned integer (0x00..0x7F)."""
        return (
            (int(bool(self.ring_lock)) << 6)
            | (int(bool(self.net_active)) << 5)
            | (int(bool(self.bd_change_pending)) << 4)
            | (int(bool(self.ctrl_arb_active)) << 3)
            | (int(bool(self.async_active)) << 2)
            | (int(bool(self.rx_err_flag)) << 1)
            | int(bool(self.admin_flag))
        )

    @classmethod
    def from_u7(cls, val: int) -> FrameControlStatus:
        """Unpack a 7-bit unsigned integer (0x00..0x7F) into status flags."""
        if isinstance(val, bool) or not (0 <= val <= 0x7F):
            raise ValueError(
                f"frame_control_status must be in [0x00, 0x7F], got {val!r}"
            )
        return cls(
            ring_lock=bool((val >> 6) & 1),
            net_active=bool((val >> 5) & 1),
            bd_change_pending=bool((val >> 4) & 1),
            ctrl_arb_active=bool((val >> 3) & 1),
            async_active=bool((val >> 2) & 1),
            rx_err_flag=bool((val >> 1) & 1),
            admin_flag=bool(val & 1),
        )


def compute_frame_parity(
    boundary_descriptor: int,
    shared_payload_60: bytes,
    control_slice_2: bytes,
    status_7bit: int,
) -> int:
    """Compute even parity over all 507 non-preamble data/status bits (wire_bits 4..510)."""
    if isinstance(boundary_descriptor, bool) or not (
        BD_MIN <= boundary_descriptor <= BD_MAX
    ):
        raise Or25FrameError(
            f"boundary_descriptor must be in [{BD_MIN}, {BD_MAX}], got {boundary_descriptor!r}"
        )
    if (
        len(shared_payload_60) != SHARED_PAYLOAD_BYTES
        or len(control_slice_2) != CONTROL_SLICE_BYTES
    ):
        raise Or25FrameError(
            f"Expected 60B shared_payload and 2B control_slice, got "
            f"({len(shared_payload_60)}, {len(control_slice_2)})"
        )
    if isinstance(status_7bit, bool) or not (0 <= status_7bit <= 0x7F):
        raise ValueError(f"status_7bit must be in [0x00, 0x7F], got {status_7bit!r}")

    parity = boundary_descriptor.bit_count() & 1
    for byte_val in shared_payload_60:
        parity ^= byte_val.bit_count() & 1
    for byte_val in control_slice_2:
        parity ^= byte_val.bit_count() & 1
    parity ^= status_7bit.bit_count() & 1
    return parity


@dataclass(frozen=True)
class Or25Frame:
    """Complete 64-byte / 1024-UI OpenRing25 physical and link frame."""

    preamble: PreambleType
    boundary_descriptor: int
    sync_payload: bytes
    async_payload: bytes
    control_slice: bytes
    status: FrameControlStatus = field(default_factory=FrameControlStatus)

    def __post_init__(self) -> None:
        try:
            ptype = PreambleType(self.preamble)
        except ValueError as exc:
            raise Or25PreambleError(
                f"Invalid frame preamble: {self.preamble!r}"
            ) from exc
        object.__setattr__(self, "preamble", ptype)

        if isinstance(self.boundary_descriptor, bool) or not (
            BD_MIN <= self.boundary_descriptor <= BD_MAX
        ):
            raise Or25FrameError(
                f"boundary_descriptor must be in [{BD_MIN}, {BD_MAX}], got {self.boundary_descriptor!r}"
            )

        expected_sync = 4 * self.boundary_descriptor
        expected_async = 4 * (SHARED_PAYLOAD_QUADLETS - self.boundary_descriptor)
        if (
            len(self.sync_payload) != expected_sync
            or len(self.async_payload) != expected_async
        ):
            raise Or25FrameError(
                f"Payload lengths ({len(self.sync_payload)}B sync, {len(self.async_payload)}B async) "
                f"do not match BD={self.boundary_descriptor} ({expected_sync}B sync, {expected_async}B async)"
            )

        if len(self.control_slice) != CONTROL_SLICE_BYTES:
            raise Or25FrameError(
                f"control_slice must be {CONTROL_SLICE_BYTES} bytes, got {len(self.control_slice)}"
            )

    @property
    def shared_payload(self) -> bytes:
        """Concatenated 60-byte shared payload (sync_payload + async_payload)."""
        return bytes(self.sync_payload) + bytes(self.async_payload)

    @property
    def frame_parity(self) -> int:
        """Computed even parity bit placed at Byte 63 bit [0] (wire_bit 511)."""
        return compute_frame_parity(
            self.boundary_descriptor,
            self.shared_payload,
            self.control_slice,
            self.status.to_u7(),
        )

    def to_logical_bytes(self) -> bytes:
        """Pack frame into its 64-byte logical representation."""
        b0 = ((int(self.preamble) & 0x0F) << 4) | (self.boundary_descriptor & 0x0F)
        b63 = (self.status.to_u7() << 1) | self.frame_parity
        return (
            bytes([b0])
            + self.shared_payload
            + bytes(self.control_slice)
            + bytes([b63])
        )

    @classmethod
    def from_logical_bytes(
        cls, raw_64: bytes, *, verify_parity: bool = True
    ) -> Or25Frame:
        """Unpack a 64-byte logical frame representation."""
        if len(raw_64) != FRAME_BYTES:
            raise Or25FrameError(
                f"Logical frame must be {FRAME_BYTES} bytes, got {len(raw_64)}"
            )
        pre_nibble = (raw_64[0] >> 4) & 0x0F
        try:
            ptype = PreambleType(pre_nibble)
        except ValueError as exc:
            raise Or25PreambleError(
                f"Invalid logical preamble nibble: 0x{pre_nibble:X}"
            ) from exc

        bd = raw_64[0] & 0x0F
        if not (BD_MIN <= bd <= BD_MAX):
            raise Or25FrameError(
                f"Invalid boundary_descriptor={bd} outside [{BD_MIN}, {BD_MAX}]"
            )

        shared = bytes(raw_64[1:61])
        ctrl = bytes(raw_64[61:63])
        status_u7 = (raw_64[63] >> 1) & 0x7F
        rx_parity = raw_64[63] & 1
        expected_parity = compute_frame_parity(bd, shared, ctrl, status_u7)
        if verify_parity and rx_parity != expected_parity:
            raise Or25ParityError(
                f"Logical frame parity error: expected {expected_parity}, got {rx_parity}"
            )

        sync_len = 4 * bd
        return cls(
            preamble=ptype,
            boundary_descriptor=bd,
            sync_payload=shared[:sync_len],
            async_payload=shared[sync_len:],
            control_slice=ctrl,
            status=FrameControlStatus.from_u7(status_u7),
        )

    def encode_uis(self, prev_ui: int = 0) -> tuple[list[int], int]:
        """Encode frame into 1024 physical UIs (8-UI preamble + 1016 BMC UIs)."""
        raw_64 = self.to_logical_bytes()
        pre_wf, p = encode_preamble(self.preamble, prev_ui=prev_ui)
        bd_bits = [(self.boundary_descriptor >> shift) & 1 for shift in range(3, -1, -1)]
        bd_uis, p = bmc_encode_bits(bd_bits, prev_ui=p)
        tail_uis, p = bmc_encode_bytes(raw_64[1:], prev_ui=p)
        return list(pre_wf) + bd_uis + tail_uis, p

    @classmethod
    def decode_uis(
        cls,
        uis_1024: Sequence[int],
        prev_ui: int,
        *,
        verify_parity: bool = True,
    ) -> tuple[Or25Frame, bool, int]:
        """Decode a 1024-UI physical frame into (Or25Frame, parity_ok, end_prev_ui)."""
        if len(uis_1024) != FRAME_UIS:
            raise Or25FrameError(
                f"Physical frame must contain {FRAME_UIS} UIs, got {len(uis_1024)}"
            )
        ptype = match_preamble(uis_1024[:8], prev_ui=prev_ui)
        if ptype is None:
            raise Or25PreambleError("Corrupted or unrecognized 8-UI preamble waveform")

        bd_bits, p = bmc_decode_uis(uis_1024[8:16], prev_ui=uis_1024[7])
        bd = (bd_bits[0] << 3) | (bd_bits[1] << 2) | (bd_bits[2] << 1) | bd_bits[3]
        if not (BD_MIN <= bd <= BD_MAX):
            raise Or25FrameError(
                f"Decoded boundary_descriptor={bd} outside [{BD_MIN}, {BD_MAX}]"
            )

        tail_bytes, end_prev = bmc_decode_bytes(uis_1024[16:1024], prev_ui=p)
        shared = tail_bytes[:60]
        ctrl = tail_bytes[60:62]
        b63 = tail_bytes[62]
        status_u7 = (b63 >> 1) & 0x7F
        rx_parity = b63 & 1
        expected_parity = compute_frame_parity(bd, shared, ctrl, status_u7)
        parity_ok = rx_parity == expected_parity
        if verify_parity and not parity_ok:
            raise Or25ParityError(
                f"Physical frame parity error: expected {expected_parity}, got {rx_parity}"
            )

        sync_len = 4 * bd
        frame = cls(
            preamble=ptype,
            boundary_descriptor=bd,
            sync_payload=shared[:sync_len],
            async_payload=shared[sync_len:],
            control_slice=ctrl,
            status=FrameControlStatus.from_u7(status_u7),
        )
        return frame, parity_ok, end_prev

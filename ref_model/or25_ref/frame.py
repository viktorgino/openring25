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
BD_STARTUP: int = 4  # Sent until the ring is closed, phy_layer.md section 6.4


class Or25FrameError(ValueError):
    """Base exception for OpenRing25 frame structure or boundary errors."""


class Or25ParityError(Or25FrameError):
    """Raised when verify_parity=True and frame even parity fails."""


def _check_boundary_descriptor(bd: int) -> None:
    """Reject values that do not fit the 4-bit field. BD 0..5 is legal: the ring is open."""
    if isinstance(bd, bool) or not (0 <= bd <= BD_MAX):
        raise Or25FrameError(f"boundary_descriptor must be in [0, {BD_MAX}], got {bd!r}")


def _split_payload(bd: int, shared: bytes) -> dict[str, bytes]:
    """Divide Bytes 1..60 into the payload fields of Or25Frame."""
    if bd < BD_MIN:
        return {"sync_payload": b"", "async_payload": b"", "unsplit_payload": shared}
    return {"sync_payload": shared[: 4 * bd], "async_payload": shared[4 * bd :]}


def _reverse_bits(value: int, width: int) -> int:
    return int(f"{value:0{width}b}"[::-1], 2)


@dataclass(frozen=True)
class FrameWireProfile:
    """Frame details that no public source settles, specs/SOURCES.md section 3. ASSUMED.

    msb_first: order of the bits inside the boundary descriptor, each byte and the status
    field. The parity bit is the last bit of the frame in both orders.
    parity_covers_bd: whether the parity bit covers the boundary descriptor.
    """

    msb_first: bool = True
    parity_covers_bd: bool = True

    def order(self, value: int, width: int) -> int:
        """Convert a field between its value and the bits as sent, first bit on top."""
        return value if self.msb_first else _reverse_bits(value, width)


ASSUMED_FRAME_PROFILE: FrameWireProfile = FrameWireProfile()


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
    *,
    covers_bd: bool = True,
) -> int:
    """Compute even parity over wire bits 4..510, or 8..510 if covers_bd is False."""
    _check_boundary_descriptor(boundary_descriptor)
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

    parity = boundary_descriptor.bit_count() & 1 if covers_bd else 0
    for byte_val in shared_payload_60:
        parity ^= byte_val.bit_count() & 1
    for byte_val in control_slice_2:
        parity ^= byte_val.bit_count() & 1
    parity ^= status_7bit.bit_count() & 1
    return parity


@dataclass(frozen=True)
class Or25Frame:
    """Complete 64-byte / 1024-UI OpenRing25 physical and link frame.

    With a boundary descriptor of 0..5 the ring is not closed and Bytes 1..60 have no
    division: they are in unsplit_payload, and sync_payload and async_payload are empty.

    preamble is None in a received frame whose preamble was not recognized. Such a frame
    cannot be encoded again, because its waveform is not kept.
    """

    preamble: PreambleType | None
    boundary_descriptor: int
    sync_payload: bytes
    async_payload: bytes
    control_slice: bytes
    status: FrameControlStatus = field(default_factory=FrameControlStatus)
    unsplit_payload: bytes = b""

    def __post_init__(self) -> None:
        if self.preamble is not None:
            try:
                ptype = PreambleType(self.preamble)
            except ValueError as exc:
                raise Or25PreambleError(
                    f"Invalid frame preamble: {self.preamble!r}"
                ) from exc
            object.__setattr__(self, "preamble", ptype)

        _check_boundary_descriptor(self.boundary_descriptor)
        lengths = (len(self.sync_payload), len(self.async_payload), len(self.unsplit_payload))
        if self.boundary_valid:
            sync_len = 4 * self.boundary_descriptor
            expected = (sync_len, SHARED_PAYLOAD_BYTES - sync_len, 0)
        else:
            expected = (0, 0, SHARED_PAYLOAD_BYTES)
        if lengths != expected:
            raise Or25FrameError(
                f"Payload lengths {lengths} (sync, async, unsplit) do not match "
                f"BD={self.boundary_descriptor}, expected {expected}"
            )

        if len(self.control_slice) != CONTROL_SLICE_BYTES:
            raise Or25FrameError(
                f"control_slice must be {CONTROL_SLICE_BYTES} bytes, got {len(self.control_slice)}"
            )

    @property
    def boundary_valid(self) -> bool:
        """True if the boundary descriptor of this one frame is valid.

        This alone does not mean that the ring is closed. That also needs a stable lock and
        a frame without errors, see phy_layer.md section 6.4.
        """
        return self.boundary_descriptor >= BD_MIN

    @property
    def shared_payload(self) -> bytes:
        """The 60 payload bytes (Bytes 1..60), whether divided or not."""
        return bytes(self.sync_payload) + bytes(self.async_payload) + bytes(self.unsplit_payload)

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
        if self.preamble is None:
            raise Or25PreambleError("Cannot encode a frame with an unrecognized preamble")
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
        shared = bytes(raw_64[1:61])
        ctrl = bytes(raw_64[61:63])
        status_u7 = (raw_64[63] >> 1) & 0x7F
        rx_parity = raw_64[63] & 1
        expected_parity = compute_frame_parity(bd, shared, ctrl, status_u7)
        if verify_parity and rx_parity != expected_parity:
            raise Or25ParityError(
                f"Logical frame parity error: expected {expected_parity}, got {rx_parity}"
            )

        return cls(
            preamble=ptype,
            boundary_descriptor=bd,
            **_split_payload(bd, shared),
            control_slice=ctrl,
            status=FrameControlStatus.from_u7(status_u7),
        )

    def encode_uis(
        self, prev_ui: int = 0, *, profile: FrameWireProfile = ASSUMED_FRAME_PROFILE
    ) -> tuple[list[int], int]:
        """Encode frame into 1024 physical UIs (8-UI preamble + 1016 BMC UIs)."""
        if self.preamble is None:
            raise Or25PreambleError("Cannot encode a frame with an unrecognized preamble")
        status = self.status.to_u7()
        parity = compute_frame_parity(
            self.boundary_descriptor,
            self.shared_payload,
            self.control_slice,
            status,
            covers_bd=profile.parity_covers_bd,
        )
        bd = profile.order(self.boundary_descriptor, 4)
        tail = bytes(profile.order(b, 8) for b in self.shared_payload + self.control_slice)
        tail += bytes([(profile.order(status, 7) << 1) | parity])
        pre_wf, p = encode_preamble(self.preamble, prev_ui=prev_ui)
        bd_bits = [(bd >> shift) & 1 for shift in range(3, -1, -1)]
        bd_uis, p = bmc_encode_bits(bd_bits, prev_ui=p)
        tail_uis, p = bmc_encode_bytes(tail, prev_ui=p)
        return list(pre_wf) + bd_uis + tail_uis, p

    @classmethod
    def decode_uis(
        cls,
        uis_1024: Sequence[int],
        prev_ui: int,
        *,
        verify_parity: bool = True,
        require_preamble: bool = True,
        profile: FrameWireProfile = ASSUMED_FRAME_PROFILE,
    ) -> tuple[Or25Frame, bool, int]:
        """Decode a 1024-UI physical frame into (Or25Frame, parity_ok, end_prev_ui).

        With require_preamble=False, an unrecognized preamble gives a frame with
        preamble=None instead of an error.
        """
        if len(uis_1024) != FRAME_UIS:
            raise Or25FrameError(
                f"Physical frame must contain {FRAME_UIS} UIs, got {len(uis_1024)}"
            )
        ptype = match_preamble(uis_1024[:8], prev_ui=prev_ui)
        if ptype is None and require_preamble:
            raise Or25PreambleError("Corrupted or unrecognized 8-UI preamble waveform")

        bd_bits, p = bmc_decode_uis(uis_1024[8:16], prev_ui=uis_1024[7])
        bd = profile.order((bd_bits[0] << 3) | (bd_bits[1] << 2) | (bd_bits[2] << 1) | bd_bits[3], 4)

        tail_bytes, end_prev = bmc_decode_bytes(uis_1024[16:1024], prev_ui=p)
        shared = bytes(profile.order(b, 8) for b in tail_bytes[:60])
        ctrl = bytes(profile.order(b, 8) for b in tail_bytes[60:62])
        b63 = tail_bytes[62]
        status_u7 = profile.order((b63 >> 1) & 0x7F, 7)
        rx_parity = b63 & 1
        expected_parity = compute_frame_parity(
            bd, shared, ctrl, status_u7, covers_bd=profile.parity_covers_bd
        )
        parity_ok = rx_parity == expected_parity
        if verify_parity and not parity_ok:
            raise Or25ParityError(
                f"Physical frame parity error: expected {expected_parity}, got {rx_parity}"
            )

        frame = cls(
            preamble=ptype,
            boundary_descriptor=bd,
            **_split_payload(bd, shared),
            control_slice=ctrl,
            status=FrameControlStatus.from_u7(status_u7),
        )
        return frame, parity_ok, end_prev

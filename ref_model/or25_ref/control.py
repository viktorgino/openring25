# SPDX-License-Identifier: MIT
"""MOST25-layout 32-byte control block, addressing, acknowledgement and block sync.

The field layout, message types and address map follow published sources. The CRC
algorithm, acknowledgement bits and byte order are assumptions, so they are kept in
ControlWireProfile or marked as such. See specs/control_channel.md and specs/SOURCES.md.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from enum import Enum, IntEnum, IntFlag

from .bmc import PreambleType

CONTROL_BLOCK_BYTES: int = 32
CONTROL_BLOCK_FRAMES: int = 16
CONTROL_ARBITRATION_BYTES: int = 4
CONTROL_DATA_BYTES: int = 17
CONTROL_RESERVED_BYTES: int = 2

# Byte ranges inside the block, end-exclusive.
ARBITRATION_SLICE: slice = slice(0, 4)
TARGET_ADDR_SLICE: slice = slice(4, 6)
SOURCE_ADDR_SLICE: slice = slice(6, 8)
MSG_TYPE_OFFSET: int = 8
DATA_SLICE: slice = slice(9, 26)
CRC_SLICE: slice = slice(26, 28)
ACK_SLICE: slice = slice(28, 30)
RESERVED_SLICE: slice = slice(30, 32)

# Frames that carry everything up to and including the CRC (block bytes 0..27).
CRC_PROTECTED_FRAME_MASK: int = 0x3FFF

BLOCKING_BROADCAST_ADDR: int = 0x03C8
UNBLOCKING_BROADCAST_ADDR: int = 0x03FF
DYNAMIC_LOGICAL_ADDR_BASE: int = 0x0100
NODE_POSITION_ADDR_BASE: int = 0x0400
UNINITIALIZED_ADDR: int = 0xFFFF
MAX_NODES: int = 64


class Or25ControlError(ValueError):
    """Base exception for OpenRing25 control channel errors."""


class Or25CrcError(Or25ControlError):
    """Raised when verify_crc=True and the control block CRC check fails."""


class ControlMsgType(IntEnum):
    """Published control message types (block byte 8)."""

    NORMAL = 0x00
    REMOTE_READ = 0x01
    REMOTE_WRITE = 0x02
    RESOURCE_ALLOCATE = 0x03
    RESOURCE_DEALLOCATE = 0x04
    REMOTE_GET_SOURCE = 0x05


class AddressClass(Enum):
    """Published use of each 16-bit address range."""

    INTERNAL = "internal"
    STATIC = "static"
    DYNAMIC_LOGICAL = "dynamic_logical"
    LOGICAL = "logical"
    GROUP = "group"
    BLOCKING_BROADCAST = "blocking_broadcast"
    UNBLOCKING_BROADCAST = "unblocking_broadcast"
    NODE_POSITION = "node_position"
    DEBUG = "debug"
    INITIAL = "initial"
    RESERVED = "reserved"
    UNINITIALIZED = "uninitialized"


ADDRESS_MAP: tuple[tuple[int, int, AddressClass], ...] = (
    (0x0000, 0x000F, AddressClass.INTERNAL),
    (0x0010, 0x00FF, AddressClass.STATIC),
    (0x0100, 0x013F, AddressClass.DYNAMIC_LOGICAL),
    (0x0140, 0x02FF, AddressClass.LOGICAL),
    (0x0300, 0x03C7, AddressClass.GROUP),
    (0x03C8, 0x03C8, AddressClass.BLOCKING_BROADCAST),
    (0x03C9, 0x03FE, AddressClass.GROUP),
    (0x03FF, 0x03FF, AddressClass.UNBLOCKING_BROADCAST),
    (0x0400, 0x043F, AddressClass.NODE_POSITION),
    (0x0440, 0x04FF, AddressClass.RESERVED),
    (0x0500, 0x0FEF, AddressClass.LOGICAL),
    (0x0FF0, 0x0FF0, AddressClass.DEBUG),
    (0x0FF1, 0x0FFD, AddressClass.RESERVED),
    (0x0FFE, 0x0FFF, AddressClass.INITIAL),
    (0x1000, 0xFFFE, AddressClass.RESERVED),
    (0xFFFF, 0xFFFF, AddressClass.UNINITIALIZED),
)


def _check_uint(val: int, max_val: int, label: str) -> None:
    if isinstance(val, bool) or not (0 <= val <= max_val):
        raise Or25ControlError(f"{label} must be in [0, 0x{max_val:X}], got {val!r}")


def classify_address(addr: int) -> AddressClass:
    """Return the published use of a 16-bit address."""
    _check_uint(addr, 0xFFFF, "address")
    return next(cls for low, high, cls in ADDRESS_MAP if low <= addr <= high)


@dataclass(frozen=True)
class NodeAddresses:
    """Addresses that one node listens to, besides the two broadcast addresses."""

    logical: int = UNINITIALIZED_ADDR
    group: int | None = None
    position: int | None = None

    def __post_init__(self) -> None:
        if classify_address(self.logical) not in (
            AddressClass.STATIC,
            AddressClass.DYNAMIC_LOGICAL,
            AddressClass.LOGICAL,
            AddressClass.UNINITIALIZED,
        ):
            raise Or25ControlError(f"Not a logical address: 0x{self.logical:04X}")
        if (
            self.group is not None
            and classify_address(self.group) is not AddressClass.GROUP
        ):
            raise Or25ControlError(f"Not a group address: 0x{self.group:04X}")
        if self.position is not None:
            _check_uint(self.position, MAX_NODES - 1, "node position")

    @property
    def position_addr(self) -> int | None:
        """Node position address (0x0400 + position), or None before it is known."""
        return None if self.position is None else NODE_POSITION_ADDR_BASE + self.position

    def is_own_address(self, addr: int) -> bool:
        """True if addr is this node's initialized logical or node position address."""
        return addr != UNINITIALIZED_ADDR and addr in (self.logical, self.position_addr)

    def accepts(self, target_addr: int) -> bool:
        """True if this node is a receiver of a message sent to target_addr."""
        _check_uint(target_addr, 0xFFFF, "target_addr")
        return (
            target_addr in (BLOCKING_BROADCAST_ADDR, UNBLOCKING_BROADCAST_ADDR)
            or target_addr == self.group
            or self.is_own_address(target_addr)
        )


@dataclass(frozen=True)
class Crc16Params:
    """Parameters of a 16-bit CRC."""

    poly: int = 0x1021
    init: int = 0xFFFF
    refin: bool = False
    refout: bool = False
    xorout: int = 0x0000

    def __post_init__(self) -> None:
        for label in ("poly", "init", "xorout"):
            _check_uint(getattr(self, label), 0xFFFF, f"CRC {label}")

    def compute(self, data: bytes | bytearray) -> int:
        """Compute the CRC over data."""
        crc = self.init
        for byte_val in data:
            if self.refin:
                byte_val = int(f"{byte_val:08b}"[::-1], 2)
            crc ^= byte_val << 8
            for _ in range(8):
                crc = ((crc << 1) ^ (self.poly if crc & 0x8000 else 0)) & 0xFFFF
        if self.refout:
            crc = int(f"{crc:016b}"[::-1], 2)
        return crc ^ self.xorout


CRC16_CCITT_FALSE: Crc16Params = Crc16Params()


def crc16_ccitt_false(data: bytes | bytearray) -> int:
    """Compute CRC-16/CCITT-FALSE (poly=0x1021, init=0xFFFF, no reflection, xorout=0)."""
    return CRC16_CCITT_FALSE.compute(data)


class AckState(IntFlag):
    """Published receiver states. The values are not wire bits, see ControlWireProfile."""

    NONE = 0
    RECEIVED = 1
    BUFFER_BLOCKED = 2
    CRC_ERROR = 4


class DeliveryResult(Enum):
    """How a sender reads the returned acknowledgement."""

    NO_RECEIVER = "no_receiver"
    DELIVERED = "delivered"
    FAILED = "failed"


@dataclass(frozen=True)
class ControlWireProfile:
    """Wire details that no public source gives. All defaults are ASSUMED."""

    crc: Crc16Params = CRC16_CCITT_FALSE
    crc_first_byte: int = 0
    crc_last_byte: int = 25
    ack_received_mask: int = 0x0001
    ack_buffer_blocked_mask: int = 0x0002
    ack_crc_error_mask: int = 0x0004

    def __post_init__(self) -> None:
        if not (0 <= self.crc_first_byte <= self.crc_last_byte < CRC_SLICE.start):
            raise Or25ControlError("CRC must cover a byte range inside block bytes 0..25")
        used = 0
        for _, mask in self._ack_masks():
            _check_uint(mask, 0xFFFF, "acknowledgement mask")
            if mask == 0 or mask & used:
                raise Or25ControlError("Acknowledgement masks must be non-zero and disjoint")
            used |= mask

    def _ack_masks(self) -> tuple[tuple[AckState, int], ...]:
        return (
            (AckState.RECEIVED, self.ack_received_mask),
            (AckState.BUFFER_BLOCKED, self.ack_buffer_blocked_mask),
            (AckState.CRC_ERROR, self.ack_crc_error_mask),
        )

    def compute_crc(self, block: bytes | bytearray) -> int:
        """Compute the CRC of a block, given at least its first 26 bytes."""
        return self.crc.compute(block[self.crc_first_byte : self.crc_last_byte + 1])

    def encode_ack(self, state: AckState) -> int:
        """Convert receiver states to the 16-bit acknowledgement field."""
        value = 0
        for flag, mask in self._ack_masks():
            if flag in state:
                value |= mask
        return value

    def decode_ack(self, value: int) -> AckState:
        """Convert the 16-bit acknowledgement field to receiver states."""
        state = AckState.NONE
        for flag, mask in self._ack_masks():
            if value & mask == mask:
                state |= flag
        return state


ASSUMED_WIRE_PROFILE: ControlWireProfile = ControlWireProfile()


def delivery_result(state: AckState) -> DeliveryResult:
    """Interpret the accumulated receiver states from the sender's side."""
    if state & (AckState.BUFFER_BLOCKED | AckState.CRC_ERROR):
        return DeliveryResult.FAILED
    if AckState.RECEIVED in state:
        return DeliveryResult.DELIVERED
    return DeliveryResult.NO_RECEIVER


@dataclass(frozen=True)
class Or25ControlBlock:
    """32-byte control block assembled across 16 consecutive frames."""

    target_addr: int
    source_addr: int
    msg_type: int
    data: bytes
    arbitration: bytes = bytes(CONTROL_ARBITRATION_BYTES)
    ack: int = 0
    reserved: bytes = bytes(CONTROL_RESERVED_BYTES)
    crc_override: int | None = None
    profile: ControlWireProfile = field(default=ASSUMED_WIRE_PROFILE, repr=False)

    def __post_init__(self) -> None:
        _check_uint(self.target_addr, 0xFFFF, "target_addr")
        _check_uint(self.source_addr, 0xFFFF, "source_addr")
        _check_uint(self.msg_type, 0xFF, "msg_type")
        _check_uint(self.ack, 0xFFFF, "ack")
        if self.crc_override is not None:
            _check_uint(self.crc_override, 0xFFFF, "crc_override")
        for label, size in (
            ("arbitration", CONTROL_ARBITRATION_BYTES),
            ("data", CONTROL_DATA_BYTES),
            ("reserved", CONTROL_RESERVED_BYTES),
        ):
            if len(getattr(self, label)) != size:
                raise Or25ControlError(
                    f"{label} must be {size} bytes, got {len(getattr(self, label))}"
                )

    def _bytes_before_crc(self) -> bytes:
        return (
            bytes(self.arbitration)
            + self.target_addr.to_bytes(2, "big")
            + self.source_addr.to_bytes(2, "big")
            + bytes([self.msg_type])
            + bytes(self.data)
        )

    @property
    def computed_crc(self) -> int:
        """CRC computed from the block content with the block's wire profile."""
        return self.profile.compute_crc(self._bytes_before_crc())

    @property
    def crc(self) -> int:
        """CRC on the wire (crc_override if set, else computed_crc)."""
        return self.computed_crc if self.crc_override is None else self.crc_override

    @property
    def crc_valid(self) -> bool:
        """True if the CRC on the wire matches the block content."""
        return self.crc == self.computed_crc

    @property
    def ack_state(self) -> AckState:
        """Receiver states decoded from the acknowledgement field."""
        return self.profile.decode_ack(self.ack)

    def pack(self) -> bytes:
        """Serialize the block into 32 bytes."""
        return (
            self._bytes_before_crc()
            + self.crc.to_bytes(2, "big")
            + self.ack.to_bytes(2, "big")
            + bytes(self.reserved)
        )

    @classmethod
    def unpack(
        cls,
        raw_32: bytes,
        *,
        verify_crc: bool = True,
        profile: ControlWireProfile = ASSUMED_WIRE_PROFILE,
    ) -> tuple[Or25ControlBlock, bool]:
        """Deserialize 32 bytes into (Or25ControlBlock, crc_ok)."""
        if len(raw_32) != CONTROL_BLOCK_BYTES:
            raise Or25ControlError(
                f"Control block must be {CONTROL_BLOCK_BYTES} bytes, got {len(raw_32)}"
            )
        expected_crc = profile.compute_crc(raw_32)
        rx_crc = int.from_bytes(raw_32[CRC_SLICE], "big")
        crc_ok = rx_crc == expected_crc
        if verify_crc and not crc_ok:
            raise Or25CrcError(
                f"Control block CRC mismatch: expected 0x{expected_crc:04X}, got 0x{rx_crc:04X}"
            )
        block = cls(
            arbitration=bytes(raw_32[ARBITRATION_SLICE]),
            target_addr=int.from_bytes(raw_32[TARGET_ADDR_SLICE], "big"),
            source_addr=int.from_bytes(raw_32[SOURCE_ADDR_SLICE], "big"),
            msg_type=raw_32[MSG_TYPE_OFFSET],
            data=bytes(raw_32[DATA_SLICE]),
            ack=int.from_bytes(raw_32[ACK_SLICE], "big"),
            reserved=bytes(raw_32[RESERVED_SLICE]),
            crc_override=None if crc_ok else rx_crc,
            profile=profile,
        )
        return block, crc_ok

    def to_control_slices(self) -> list[bytes]:
        """Split the block into sixteen 2-byte frame slices."""
        raw = self.pack()
        return [raw[2 * k : 2 * k + 2] for k in range(CONTROL_BLOCK_FRAMES)]

    @classmethod
    def from_control_slices(
        cls,
        slices: Sequence[bytes],
        *,
        verify_crc: bool = True,
        profile: ControlWireProfile = ASSUMED_WIRE_PROFILE,
    ) -> tuple[Or25ControlBlock, bool]:
        """Assemble sixteen 2-byte frame slices into (Or25ControlBlock, crc_ok)."""
        if len(slices) != CONTROL_BLOCK_FRAMES or any(len(s) != 2 for s in slices):
            raise Or25ControlError("Control block requires sixteen 2-byte slices")
        return cls.unpack(b"".join(slices), verify_crc=verify_crc, profile=profile)

    def receive_at(
        self,
        node: NodeAddresses,
        *,
        frame_err_mask: int = 0,
        buffer_blocked: bool = False,
    ) -> tuple[Or25ControlBlock, AckState]:
        """Return (block to forward, states set by this node) as the block passes a node.

        Only the acknowledgement changes, and bits set by earlier nodes are kept.
        """
        if not node.accepts(self.target_addr) or node.is_own_address(self.source_addr):
            return self, AckState.NONE
        if not self.crc_valid or frame_err_mask & CRC_PROTECTED_FRAME_MASK:
            state = AckState.CRC_ERROR
        elif buffer_blocked:
            state = AckState.BUFFER_BLOCKED
        else:
            state = AckState.RECEIVED
        return replace(self, ack=self.ack | self.profile.encode_ack(state)), state


class BlockSyncState(IntEnum):
    """16-frame Control Block synchronization FSM states."""

    BLOCK_UNLOCKED = 0
    BLOCK_SYNCING = 1
    BLOCK_LOCKED = 2


class Or25BlockSyncFsm:
    """16-frame control block synchronization and assembly state machine.

    While locked, a block start may carry ALT (for example a super block preamble), or
    an unrecognized preamble for up to k_miss - 1 consecutive blocks, without losing lock.
    """

    def __init__(
        self,
        *,
        k_miss: int = 3,
        profile: ControlWireProfile = ASSUMED_WIRE_PROFILE,
    ) -> None:
        if k_miss < 1:
            raise ValueError("k_miss must be at least 1")
        self.k_miss: int = k_miss
        self.profile: ControlWireProfile = profile
        self.state: BlockSyncState = BlockSyncState.BLOCK_UNLOCKED
        self.block_locked: bool = False
        self.frame_index: int = 0
        self.align_err_count: int = 0
        self.block_err_count: int = 0
        self.start_miss_count: int = 0
        self.last_block_frame_err_mask: int = 0
        self._buf: bytearray = bytearray(CONTROL_BLOCK_BYTES)
        self._cur_err_mask: int = 0
        self._consecutive_misses: int = 0

    def reset(self) -> None:
        """Reset FSM to BLOCK_UNLOCKED and clear partial buffers."""
        self.state = BlockSyncState.BLOCK_UNLOCKED
        self.block_locked = False
        self.frame_index = 0
        self._buf = bytearray(CONTROL_BLOCK_BYTES)
        self._cur_err_mask = 0
        self._consecutive_misses = 0

    def _emit(self) -> tuple[Or25ControlBlock, bool]:
        self.last_block_frame_err_mask = self._cur_err_mask
        return Or25ControlBlock.unpack(
            bytes(self._buf), verify_crc=False, profile=self.profile
        )

    def _anchor_frame_0(self, control_slice: bytes, frame_err: bool) -> None:
        self.frame_index = 0
        self._buf[0:2] = control_slice
        self._cur_err_mask = 1 if frame_err else 0

    def step(
        self,
        frame_locked: bool,
        preamble: PreambleType | None,
        control_slice: bytes,
        *,
        frame_err: bool = False,
    ) -> tuple[Or25ControlBlock, bool] | None:
        """Advance FSM by one frame; return (Or25ControlBlock, crc_ok) on block completion.

        frame_err reports a parity or line code error. An unrecognized preamble alone is
        not such an error, because the control bytes may still be intact.
        """
        if len(control_slice) != 2:
            raise Or25ControlError(
                f"control_slice must be 2 bytes, got {len(control_slice)}"
            )

        if not frame_locked:
            self.reset()
            return None

        if self.state == BlockSyncState.BLOCK_UNLOCKED:
            if preamble == PreambleType.BLOCK:
                self.state = BlockSyncState.BLOCK_SYNCING
                self.block_locked = False
                self._anchor_frame_0(control_slice, frame_err)
            return None

        expected_idx = (self.frame_index + 1) & 0xF

        if self.state == BlockSyncState.BLOCK_SYNCING:
            if expected_idx != 0:
                if preamble == PreambleType.BLOCK:
                    self.align_err_count += 1
                    self._anchor_frame_0(control_slice, frame_err)
                else:
                    self.frame_index = expected_idx
                    self._buf[2 * expected_idx : 2 * expected_idx + 2] = control_slice
                    if frame_err:
                        self._cur_err_mask |= 1 << expected_idx
                return None

            # expected_idx == 0 (verifying 16-frame block periodicity)
            if preamble in (PreambleType.BLOCK, PreambleType.ALT):
                completed = self._emit()
                self.state = BlockSyncState.BLOCK_LOCKED
                self.block_locked = True
                self._anchor_frame_0(control_slice, frame_err)
                return completed

            self.align_err_count += 1
            self.reset()
            return None

        # self.state == BlockSyncState.BLOCK_LOCKED
        if expected_idx == 0:
            if preamble is None:
                self.start_miss_count += 1
                self._consecutive_misses += 1
            else:
                self._consecutive_misses = 0
            if preamble == PreambleType.FRAME or self._consecutive_misses >= self.k_miss:
                self.block_err_count += 1
                self.reset()
            else:
                self._anchor_frame_0(control_slice, frame_err)
            return None

        # expected_idx in 1..15 while BLOCK_LOCKED
        if preamble == PreambleType.BLOCK:
            self.block_err_count += 1
            self.state = BlockSyncState.BLOCK_SYNCING
            self.block_locked = False
            self._consecutive_misses = 0
            self._anchor_frame_0(control_slice, frame_err)
            return None

        self.frame_index = expected_idx
        self._buf[2 * expected_idx : 2 * expected_idx + 2] = control_slice
        if frame_err:
            self._cur_err_mask |= 1 << expected_idx

        if expected_idx == 15:
            return self._emit()
        return None

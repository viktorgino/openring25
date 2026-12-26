# SPDX-License-Identifier: MIT
"""32-byte Control Block, CRC-16/CCITT-FALSE, in-flight status, and Block Sync FSM."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import IntEnum

from .bmc import PreambleType

BROADCAST_ADDR: int = 0xFFFF
CONTROL_BLOCK_BYTES: int = 32
CONTROL_PAYLOAD_BYTES: int = 22
CONTROL_BLOCK_FRAMES: int = 16


class Or25ControlError(ValueError):
    """Base exception for OpenRing25 control channel errors."""


class Or25CrcError(Or25ControlError):
    """Raised when verify_crc=True and Control Block CRC-16 check fails."""


class ControlMsgType(IntEnum):
    """4-bit control message category carried in msg_type_flags[7:4]."""

    IDLE = 0x0
    CMD_SET = 0x1
    CMD_GET = 0x2
    STATUS_REPORT = 0x3
    EVENT_NOTIFY = 0x4
    FRAG_START = 0x5
    FRAG_CONT = 0x6
    FRAG_END = 0x7
    RING_ADMIN = 0x8


class ControlResultCode(IntEnum):
    """4-bit recipient result code carried in tx_rx_status byte 31[7:4]."""

    NO_TARGET = 0x0
    OK_ACK = 0x1
    ERR_CRC = 0x2
    ERR_BUSY = 0x3
    ERR_REJECT = 0x4
    BCAST_PARTIAL = 0xF


class BlockSyncState(IntEnum):
    """16-frame Control Block synchronization FSM states."""

    BLOCK_UNLOCKED = 0
    BLOCK_SYNCING = 1
    BLOCK_LOCKED = 2


def crc16_ccitt_false(data: bytes | bytearray) -> int:
    """Compute CRC-16/CCITT-FALSE (poly=0x1021, init=0xFFFF, no reflection, xorout=0)."""
    crc = 0xFFFF
    for byte_val in data:
        crc ^= byte_val << 8
        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) ^ 0x1021) & 0xFFFF
            else:
                crc = (crc << 1) & 0xFFFF
    return crc


def verify_crc16_residue(block_first_30_bytes: bytes | bytearray) -> bool:
    """Verify that CRC-16/CCITT-FALSE across bytes 0..29 equals residue 0x0000."""
    if len(block_first_30_bytes) != 30:
        raise ValueError(
            f"CRC-16 residue verification requires 30 bytes (0..29), got {len(block_first_30_bytes)}"
        )
    return crc16_ccitt_false(block_first_30_bytes) == 0x0000


@dataclass(frozen=True)
class TxRxStatus:
    """2-byte in-flight recipient delivery status at Control Block bytes 30..31."""

    addr_match: bool = False
    crc_err: bool = False
    ack: bool = False
    nak_busy: bool = False
    nak_reject: bool = False
    phy_err_seen: bool = False
    reserved_bits: int = 0
    result_code: int = 0
    rx_acc_count: int = 0

    def __post_init__(self) -> None:
        if not (0 <= self.reserved_bits <= 0x3):
            raise ValueError(f"reserved_bits out of [0, 3]: {self.reserved_bits!r}")
        if not (0 <= self.result_code <= 0xF):
            raise ValueError(f"result_code out of [0, 15]: {self.result_code!r}")
        if not (0 <= self.rx_acc_count <= 0xF):
            raise ValueError(f"rx_acc_count out of [0, 15]: {self.rx_acc_count!r}")

    def to_u16(self) -> int:
        """Pack status into a big-endian 16-bit integer."""
        b30 = (
            (int(bool(self.addr_match)) << 7)
            | (int(bool(self.crc_err)) << 6)
            | (int(bool(self.ack)) << 5)
            | (int(bool(self.nak_busy)) << 4)
            | (int(bool(self.nak_reject)) << 3)
            | (int(bool(self.phy_err_seen)) << 2)
            | (self.reserved_bits & 0x3)
        )
        b31 = ((self.result_code & 0xF) << 4) | (self.rx_acc_count & 0xF)
        return (b30 << 8) | b31

    @classmethod
    def from_u16(cls, val: int) -> TxRxStatus:
        """Unpack a big-endian 16-bit integer into TxRxStatus fields."""
        if isinstance(val, bool) or not (0 <= val <= 0xFFFF):
            raise ValueError(f"tx_rx_status must be in [0x0000, 0xFFFF], got {val!r}")
        b30 = (val >> 8) & 0xFF
        b31 = val & 0xFF
        return cls(
            addr_match=bool((b30 >> 7) & 1),
            crc_err=bool((b30 >> 6) & 1),
            ack=bool((b30 >> 5) & 1),
            nak_busy=bool((b30 >> 4) & 1),
            nak_reject=bool((b30 >> 3) & 1),
            phy_err_seen=bool((b30 >> 2) & 1),
            reserved_bits=b30 & 0x3,
            result_code=(b31 >> 4) & 0xF,
            rx_acc_count=b31 & 0xF,
        )

    def with_recipient_update(
        self,
        *,
        local_addr: int,
        target_addr: int,
        crc_valid: bool,
        phy_err: bool = False,
        rx_busy: bool = False,
        msg_supported: bool = True,
    ) -> TxRxStatus:
        """Apply in-flight recipient status accumulation on Frame 15."""
        is_bcast = target_addr == BROADCAST_ADDR
        if not is_bcast and target_addr != local_addr:
            return self

        new_crc_err = self.crc_err
        new_ack = self.ack
        new_nak_busy = self.nak_busy
        new_nak_reject = self.nak_reject
        new_phy_err = self.phy_err_seen or phy_err
        node_acked = False

        if not crc_valid:
            new_crc_err = True
            local_res = int(ControlResultCode.ERR_CRC)
        elif phy_err:
            local_res = int(ControlResultCode.ERR_CRC)
        elif not msg_supported:
            new_nak_reject = True
            local_res = int(ControlResultCode.ERR_REJECT)
        elif rx_busy:
            new_nak_busy = True
            local_res = int(ControlResultCode.ERR_BUSY)
        else:
            new_ack = True
            node_acked = True
            local_res = int(ControlResultCode.OK_ACK)

        new_count = min(15, self.rx_acc_count + (1 if node_acked else 0))

        if self.result_code == int(ControlResultCode.NO_TARGET):
            new_res = local_res
        elif is_bcast and (
            (new_ack and (new_crc_err or new_nak_busy or new_nak_reject))
            or self.result_code != local_res
        ):
            new_res = int(ControlResultCode.BCAST_PARTIAL)
        else:
            new_res = local_res

        return TxRxStatus(
            addr_match=True,
            crc_err=new_crc_err,
            ack=new_ack,
            nak_busy=new_nak_busy,
            nak_reject=new_nak_reject,
            phy_err_seen=new_phy_err,
            reserved_bits=self.reserved_bits,
            result_code=new_res,
            rx_acc_count=new_count,
        )


@dataclass(frozen=True)
class Or25ControlBlock:
    """32-byte OpenRing25 Control Block assembled across 16 consecutive frames."""

    arbitration_prio: int
    msg_type_flags: int
    target_addr: int
    source_addr: int
    payload: bytes
    tx_rx_status: TxRxStatus = field(default_factory=TxRxStatus)
    crc16_override: int | None = None

    def __post_init__(self) -> None:
        if not (0 <= self.arbitration_prio <= 0xFF) or not (
            0 <= self.msg_type_flags <= 0xFF
        ):
            raise Or25ControlError("Control Block 8-bit header fields out of range")
        if not (0 <= self.target_addr <= 0xFFFF) or not (
            0 <= self.source_addr <= 0xFFFF
        ):
            raise Or25ControlError("Control Block 16-bit address fields out of range")
        if len(self.payload) != CONTROL_PAYLOAD_BYTES:
            raise Or25ControlError(
                f"Control Block payload must be {CONTROL_PAYLOAD_BYTES} bytes, got {len(self.payload)}"
            )
        if self.crc16_override is not None and not (0 <= self.crc16_override <= 0xFFFF):
            raise Or25ControlError("crc16_override out of 16-bit range")

    def _protected_28_bytes(self) -> bytes:
        return (
            bytes([self.arbitration_prio, self.msg_type_flags])
            + self.target_addr.to_bytes(2, "big")
            + self.source_addr.to_bytes(2, "big")
            + bytes(self.payload)
        )

    @property
    def computed_crc16(self) -> int:
        """CRC-16/CCITT-FALSE computed over bytes 0..27."""
        return crc16_ccitt_false(self._protected_28_bytes())

    @property
    def crc16(self) -> int:
        """Effective wire CRC-16 (crc16_override if set, else computed_crc16)."""
        return (
            self.crc16_override
            if self.crc16_override is not None
            else self.computed_crc16
        )

    @property
    def crc_valid(self) -> bool:
        """True if effective wire CRC-16 matches computed CRC-16 over bytes 0..27."""
        return self.crc16 == self.computed_crc16

    def pack(self) -> bytes:
        """Serialize Control Block into 32 big-endian bytes."""
        return (
            self._protected_28_bytes()
            + self.crc16.to_bytes(2, "big")
            + self.tx_rx_status.to_u16().to_bytes(2, "big")
        )

    @classmethod
    def unpack(
        cls, raw_32: bytes, *, verify_crc: bool = True
    ) -> tuple[Or25ControlBlock, bool]:
        """Deserialize 32 bytes into (Or25ControlBlock, crc_ok)."""
        if len(raw_32) != CONTROL_BLOCK_BYTES:
            raise Or25ControlError(
                f"Control Block must be {CONTROL_BLOCK_BYTES} bytes, got {len(raw_32)}"
            )
        expected_crc = crc16_ccitt_false(raw_32[:28])
        rx_crc = int.from_bytes(raw_32[28:30], "big")
        crc_ok = rx_crc == expected_crc
        if verify_crc and not crc_ok:
            raise Or25CrcError(
                f"Control Block CRC-16 mismatch: expected 0x{expected_crc:04X}, got 0x{rx_crc:04X}"
            )
        blk = cls(
            arbitration_prio=raw_32[0],
            msg_type_flags=raw_32[1],
            target_addr=int.from_bytes(raw_32[2:4], "big"),
            source_addr=int.from_bytes(raw_32[4:6], "big"),
            payload=bytes(raw_32[6:28]),
            tx_rx_status=TxRxStatus.from_u16(int.from_bytes(raw_32[30:32], "big")),
            crc16_override=None if crc_ok else rx_crc,
        )
        return blk, crc_ok

    def to_control_slices(self) -> list[bytes]:
        """Split 32-byte Control Block into sixteen 2-byte frame slices."""
        raw = self.pack()
        return [raw[2 * k : 2 * k + 2] for k in range(CONTROL_BLOCK_FRAMES)]

    @classmethod
    def from_control_slices(
        cls, slices: Sequence[bytes], *, verify_crc: bool = True
    ) -> tuple[Or25ControlBlock, bool]:
        """Assemble sixteen 2-byte frame slices into (Or25ControlBlock, crc_ok)."""
        if len(slices) != CONTROL_BLOCK_FRAMES or any(len(s) != 2 for s in slices):
            raise Or25ControlError("Control Block requires sixteen 2-byte slices")
        return cls.unpack(b"".join(slices), verify_crc=verify_crc)


class Or25BlockSyncFsm:
    """16-frame Control Block synchronization and assembly state machine."""

    def __init__(self) -> None:
        self.state: BlockSyncState = BlockSyncState.BLOCK_UNLOCKED
        self.block_locked: bool = False
        self.frame_index: int = 0
        self.align_err_count: int = 0
        self.block_err_count: int = 0
        self.last_block_frame_err_mask: int = 0
        self._buf: bytearray = bytearray(CONTROL_BLOCK_BYTES)
        self._cur_err_mask: int = 0

    def reset(self) -> None:
        """Reset FSM to BLOCK_UNLOCKED and clear partial buffers."""
        self.state = BlockSyncState.BLOCK_UNLOCKED
        self.block_locked = False
        self.frame_index = 0
        self._buf = bytearray(CONTROL_BLOCK_BYTES)
        self._cur_err_mask = 0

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
        """Advance FSM by one frame; return (Or25ControlBlock, crc_ok) on block completion."""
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
            if preamble == PreambleType.BLOCK:
                blk, crc_ok = Or25ControlBlock.unpack(
                    bytes(self._buf), verify_crc=False
                )
                self.last_block_frame_err_mask = self._cur_err_mask
                self.state = BlockSyncState.BLOCK_LOCKED
                self.block_locked = True
                self._anchor_frame_0(control_slice, frame_err)
                return blk, crc_ok

            self.align_err_count += 1
            self.reset()
            return None

        # self.state == BlockSyncState.BLOCK_LOCKED
        if expected_idx == 0:
            if preamble == PreambleType.BLOCK:
                self._anchor_frame_0(control_slice, frame_err)
            else:
                self.block_err_count += 1
                self.reset()
            return None

        # expected_idx in 1..15 while BLOCK_LOCKED
        if preamble == PreambleType.BLOCK:
            self.block_err_count += 1
            self.state = BlockSyncState.BLOCK_SYNCING
            self.block_locked = False
            self._anchor_frame_0(control_slice, frame_err)
            return None

        self.frame_index = expected_idx
        self._buf[2 * expected_idx : 2 * expected_idx + 2] = control_slice
        if frame_err:
            self._cur_err_mask |= 1 << expected_idx

        if expected_idx == 15:
            blk, crc_ok = Or25ControlBlock.unpack(bytes(self._buf), verify_crc=False)
            self.last_block_frame_err_mask = self._cur_err_mask
            return blk, crc_ok
        return None

# SPDX-License-Identifier: MIT
"""Unit tests for OpenRing25 32-byte Control Block, CRC-16/CCITT-FALSE, and Block Sync FSM."""

from __future__ import annotations

import pytest

from or25_ref import (
    BROADCAST_ADDR,
    BlockSyncState,
    ControlMsgType,
    ControlResultCode,
    Or25BlockSyncFsm,
    Or25ControlBlock,
    Or25ControlError,
    Or25CrcError,
    PreambleType,
    TxRxStatus,
    crc16_ccitt_false,
    verify_crc16_residue,
)

VECTOR_C_TX_HEX = (
    "C1 19 01 02 01 00 10 20 00 0C DE AD BE EF "
    "00 00 00 00 00 00 00 00 00 00 00 00 00 00 "
    "C3 98 00 00"
)
VECTOR_C_RX_HEX = (
    "C1 19 01 02 01 00 10 20 00 0C DE AD BE EF "
    "00 00 00 00 00 00 00 00 00 00 00 00 00 00 "
    "C3 98 A0 11"
)
VECTOR_D_RX_HEX = (
    "F0 8C FF FF 00 01 01 0A BB 80 00 04 00 00 "
    "00 00 00 00 00 00 00 00 00 00 00 00 00 00 "
    "9E 24 A0 13"
)


def test_crc16_ccitt_false_worked_spec_vectors_and_single_bit_detection() -> None:
    # Vector A: standard ASCII check "123456789" -> 0x29B1
    assert crc16_ccitt_false(b"123456789") == 0x29B1
    assert crc16_ccitt_false(b"123456789\x29\xB1") == 0x0000

    # Vector B: 28 zero bytes -> 0xAC9F
    assert crc16_ccitt_false(bytes(28)) == 0xAC9F
    assert verify_crc16_residue(bytes(28) + b"\xAC\x9F") is True

    # Vector C: Unicast CMD_SET -> 0xC398
    vec_c = bytes.fromhex(VECTOR_C_TX_HEX)
    assert crc16_ccitt_false(vec_c[:28]) == 0xC398
    assert verify_crc16_residue(vec_c[:30]) is True

    # Vector D: Broadcast RING_ADMIN -> 0x9E24
    vec_d = bytes.fromhex(VECTOR_D_RX_HEX)
    assert crc16_ccitt_false(vec_d[:28]) == 0x9E24
    assert verify_crc16_residue(vec_d[:30]) is True

    # Every single-bit flip across all 240 bits of bytes 0..29 must fail residue check
    for byte_idx in range(30):
        for bit_idx in range(8):
            mutated = bytearray(vec_c[:30])
            mutated[byte_idx] ^= 1 << bit_idx
            assert verify_crc16_residue(mutated) is False

    with pytest.raises(ValueError):
        verify_crc16_residue(bytes(29))


def test_tx_rx_status_packing_and_in_flight_recipient_updates() -> None:
    st0 = TxRxStatus()
    assert st0.to_u16() == 0x0000
    assert TxRxStatus.from_u16(0x0000) == st0

    # Non-matching unicast node leaves status untouched
    st_pass = st0.with_recipient_update(
        local_addr=0x0199, target_addr=0x0102, crc_valid=True
    )
    assert st_pass == st0

    # Vector C matching unicast ACK -> 0xA011
    st_uni_ack = st0.with_recipient_update(
        local_addr=0x0102, target_addr=0x0102, crc_valid=True
    )
    assert st_uni_ack.to_u16() == 0xA011
    assert TxRxStatus.from_u16(0xA011) == st_uni_ack

    # Vector D broadcast across 3 slaves -> 0xA013
    st_bcast = st0
    for addr in (0x0010, 0x0011, 0x0012):
        st_bcast = st_bcast.with_recipient_update(
            local_addr=addr, target_addr=BROADCAST_ADDR, crc_valid=True
        )
    assert st_bcast.to_u16() == 0xA013

    # Saturating 4-bit rx_acc_count at 15
    for addr in range(0x0020, 0x0035):
        st_bcast = st_bcast.with_recipient_update(
            local_addr=addr, target_addr=BROADCAST_ADDR, crc_valid=True
        )
    assert st_bcast.rx_acc_count == 15
    assert st_bcast.to_u16() == 0xA01F

    # Error & NAK responses
    st_crc_err = st0.with_recipient_update(
        local_addr=0x0102, target_addr=0x0102, crc_valid=False
    )
    assert st_crc_err.addr_match is True
    assert st_crc_err.crc_err is True
    assert st_crc_err.ack is False
    assert st_crc_err.result_code == int(ControlResultCode.ERR_CRC)
    assert st_crc_err.rx_acc_count == 0

    st_busy = st0.with_recipient_update(
        local_addr=0x0102, target_addr=0x0102, crc_valid=True, rx_busy=True
    )
    assert st_busy.nak_busy is True
    assert st_busy.ack is False
    assert st_busy.result_code == int(ControlResultCode.ERR_BUSY)

    st_reject = st0.with_recipient_update(
        local_addr=0x0102, target_addr=0x0102, crc_valid=True, msg_supported=False
    )
    assert st_reject.nak_reject is True
    assert st_reject.ack is False
    assert st_reject.result_code == int(ControlResultCode.ERR_REJECT)

    st_phy = st0.with_recipient_update(
        local_addr=0x0102, target_addr=0x0102, crc_valid=True, phy_err=True
    )
    assert st_phy.phy_err_seen is True
    assert st_phy.ack is False

    # Broadcast mixed ACK + BUSY -> BCAST_PARTIAL (0xF)
    st_mixed = st0.with_recipient_update(
        local_addr=0x0010, target_addr=BROADCAST_ADDR, crc_valid=True
    ).with_recipient_update(
        local_addr=0x0011, target_addr=BROADCAST_ADDR, crc_valid=True, rx_busy=True
    )
    assert st_mixed.ack is True
    assert st_mixed.nak_busy is True
    assert st_mixed.result_code == int(ControlResultCode.BCAST_PARTIAL)
    assert st_mixed.rx_acc_count == 1


def test_control_block_pack_unpack_slices_and_crc_faults() -> None:
    blk_c, crc_ok = Or25ControlBlock.unpack(bytes.fromhex(VECTOR_C_RX_HEX))
    assert crc_ok is True
    assert blk_c.arbitration_prio == 0xC1
    assert (blk_c.msg_type_flags >> 4) == int(ControlMsgType.CMD_SET)
    assert blk_c.target_addr == 0x0102
    assert blk_c.source_addr == 0x0100
    assert blk_c.crc16 == 0xC398
    assert blk_c.crc_valid is True
    assert blk_c.tx_rx_status.to_u16() == 0xA011
    assert blk_c.pack() == bytes.fromhex(VECTOR_C_RX_HEX)

    slices = blk_c.to_control_slices()
    assert len(slices) == 16
    assert all(len(s) == 2 for s in slices)
    assert Or25ControlBlock.from_control_slices(slices) == (blk_c, True)

    # Corrupted CRC handling
    bad_blk = Or25ControlBlock(
        arbitration_prio=blk_c.arbitration_prio,
        msg_type_flags=blk_c.msg_type_flags,
        target_addr=blk_c.target_addr,
        source_addr=blk_c.source_addr,
        payload=blk_c.payload,
        tx_rx_status=blk_c.tx_rx_status,
        crc16_override=0xDEAD,
    )
    assert bad_blk.crc_valid is False
    bad_raw = bad_blk.pack()
    with pytest.raises(Or25CrcError):
        Or25ControlBlock.unpack(bad_raw, verify_crc=True)
    recovered_bad, ok = Or25ControlBlock.unpack(bad_raw, verify_crc=False)
    assert ok is False
    assert recovered_bad.crc16 == 0xDEAD

    # Validation checks
    with pytest.raises(Or25ControlError):
        Or25ControlBlock(
            arbitration_prio=0x80,
            msg_type_flags=0x10,
            target_addr=0x0001,
            source_addr=0x0002,
            payload=bytes(21),  # Must be 22 bytes
        )
    with pytest.raises(Or25ControlError):
        Or25ControlBlock.unpack(bytes(31))
    with pytest.raises(Or25ControlError):
        Or25ControlBlock.from_control_slices([b"\x00\x00"] * 15)


def test_block_sync_fsm_acquisition_continuous_blocks_and_fault_recovery() -> None:
    fsm = Or25BlockSyncFsm()
    assert fsm.state == BlockSyncState.BLOCK_UNLOCKED
    assert fsm.block_locked is False

    blk1, _ = Or25ControlBlock.unpack(bytes.fromhex(VECTOR_C_RX_HEX))
    blk2, _ = Or25ControlBlock.unpack(bytes.fromhex(VECTOR_D_RX_HEX))
    slices1 = blk1.to_control_slices()
    slices2 = blk2.to_control_slices()

    # Mid-block startup: trailing FRAME preambles before first BLOCK (0xB) are ignored
    for _ in range(5):
        out = fsm.step(frame_locked=True, preamble=PreambleType.FRAME, control_slice=b"\xFF\xFF")
        assert out is None
        assert fsm.state == BlockSyncState.BLOCK_UNLOCKED

    # Feed Block 1 (Frame 0 = BLOCK, Frames 1..14 = FRAME, Frame 15 = ALT)
    for k, sl in enumerate(slices1):
        pre = (
            PreambleType.BLOCK
            if k == 0
            else (PreambleType.ALT if k == 15 else PreambleType.FRAME)
        )
        out = fsm.step(frame_locked=True, preamble=pre, control_slice=sl)
        assert out is None
        assert fsm.state == BlockSyncState.BLOCK_SYNCING
        assert fsm.frame_index == k

    # Frame 0 of Block 2 (0xB) confirms 16-frame cadence -> emits Block 1 & enters BLOCK_LOCKED
    out_blk1 = fsm.step(
        frame_locked=True, preamble=PreambleType.BLOCK, control_slice=slices2[0]
    )
    assert out_blk1 == (blk1, True)
    assert fsm.state == BlockSyncState.BLOCK_LOCKED
    assert fsm.block_locked is True
    assert fsm.frame_index == 0

    # Frames 1..14 of Block 2 (inject frame_err on frame 7 to test flywheel err mask)
    for k in range(1, 15):
        out = fsm.step(
            frame_locked=True,
            preamble=PreambleType.FRAME,
            control_slice=slices2[k],
            frame_err=(k == 7),
        )
        assert out is None
        assert fsm.state == BlockSyncState.BLOCK_LOCKED

    # Frame 15 of Block 2 immediately emits Block 2 while in BLOCK_LOCKED
    out_blk2 = fsm.step(
        frame_locked=True, preamble=PreambleType.FRAME, control_slice=slices2[15]
    )
    assert out_blk2 == (blk2, True)
    assert fsm.last_block_frame_err_mask == (1 << 7)

    # Unexpected premature 0xB at expected frame_index == 3 drops to BLOCK_SYNCING & increments block_err_count
    assert fsm.step(frame_locked=True, preamble=PreambleType.BLOCK, control_slice=b"\x00\x00") is None
    assert fsm.step(frame_locked=True, preamble=PreambleType.FRAME, control_slice=b"\x00\x00") is None
    assert fsm.step(frame_locked=True, preamble=PreambleType.FRAME, control_slice=b"\x00\x00") is None
    assert fsm.step(frame_locked=True, preamble=PreambleType.BLOCK, control_slice=slices1[0]) is None
    assert fsm.state == BlockSyncState.BLOCK_SYNCING
    assert fsm.block_locked is False
    assert fsm.block_err_count == 1
    assert fsm.frame_index == 0

    # Missing 0xB after 15 frames in BLOCK_SYNCING drops to BLOCK_UNLOCKED
    for k in range(1, 16):
        fsm.step(frame_locked=True, preamble=PreambleType.FRAME, control_slice=slices1[k])
    assert fsm.step(frame_locked=True, preamble=PreambleType.FRAME, control_slice=b"\x00\x00") is None
    assert fsm.state == BlockSyncState.BLOCK_UNLOCKED
    assert fsm.align_err_count == 1

    # PHY frame_locked=False immediately forces BLOCK_UNLOCKED from any state
    fsm.step(frame_locked=True, preamble=PreambleType.BLOCK, control_slice=b"\x00\x00")
    assert fsm.state == BlockSyncState.BLOCK_SYNCING
    fsm.step(frame_locked=False, preamble=None, control_slice=b"\x00\x00")
    assert fsm.state == BlockSyncState.BLOCK_UNLOCKED


def test_control_defensive_validation_and_resync_branches() -> None:
    with pytest.raises(ValueError):
        TxRxStatus(reserved_bits=4)
    with pytest.raises(ValueError):
        TxRxStatus(result_code=16)
    with pytest.raises(ValueError):
        TxRxStatus(rx_acc_count=16)
    with pytest.raises(ValueError):
        TxRxStatus.from_u16(0x1_0000)

    with pytest.raises(Or25ControlError):
        Or25ControlBlock(0x100, 0, 0, 0, bytes(22))
    with pytest.raises(Or25ControlError):
        Or25ControlBlock(0, 0, 0x1_0000, 0, bytes(22))
    with pytest.raises(Or25ControlError):
        Or25ControlBlock(0, 0, 0, 0, bytes(22), crc16_override=0x1_0000)

    fsm = Or25BlockSyncFsm()
    with pytest.raises(Or25ControlError):
        fsm.step(frame_locked=True, preamble=PreambleType.BLOCK, control_slice=b"\x00")

    # Premature 0xB during BLOCK_SYNCING re-anchors frame_index = 0
    fsm.step(frame_locked=True, preamble=PreambleType.BLOCK, control_slice=b"\x01\x02")
    fsm.step(
        frame_locked=True,
        preamble=PreambleType.FRAME,
        control_slice=b"\x03\x04",
        frame_err=True,
    )
    fsm.step(frame_locked=True, preamble=PreambleType.BLOCK, control_slice=b"\x05\x06")
    assert fsm.state == BlockSyncState.BLOCK_SYNCING
    assert fsm.frame_index == 0
    assert fsm.align_err_count == 1

    # Complete sync into BLOCK_LOCKED, then miss 0xB at expected_idx == 0
    for _ in range(15):
        fsm.step(frame_locked=True, preamble=PreambleType.FRAME, control_slice=b"\x00\x00")
    fsm.step(frame_locked=True, preamble=PreambleType.BLOCK, control_slice=b"\x00\x00")
    assert fsm.state == BlockSyncState.BLOCK_LOCKED
    for _ in range(15):
        fsm.step(frame_locked=True, preamble=PreambleType.FRAME, control_slice=b"\x00\x00")
    fsm.step(frame_locked=True, preamble=PreambleType.FRAME, control_slice=b"\x00\x00")
    assert fsm.state == BlockSyncState.BLOCK_UNLOCKED
    assert fsm.block_err_count == 1


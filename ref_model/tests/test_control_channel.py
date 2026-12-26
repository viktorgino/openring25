# SPDX-License-Identifier: MIT
"""Tests for the 32-byte control block, addressing, acknowledgement, CRC, and block sync."""

from __future__ import annotations

from itertools import product
import random

import pytest

from or25_ref import (
    ADDRESS_MAP,
    ASSUMED_WIRE_PROFILE,
    BLOCKING_BROADCAST_ADDR,
    CONTROL_BLOCK_BYTES,
    CONTROL_DATA_BYTES,
    UNBLOCKING_BROADCAST_ADDR,
    UNINITIALIZED_ADDR,
    AckState,
    AddressClass,
    BlockSyncState,
    ControlMsgType,
    ControlWireProfile,
    Crc16Params,
    DeliveryResult,
    NodeAddresses,
    Or25BlockSyncFsm,
    Or25ControlBlock,
    Or25ControlError,
    Or25CrcError,
    PreambleType,
    classify_address,
    crc16_ccitt_false,
    delivery_result,
    load_frame_format_spec,
)

VECTOR_C_TX_HEX = (
    "00 00 00 00 01 01 01 00 00 22 00 10 02 08 10 20 "
    "00 0C DE AD BE EF 00 00 00 00 99 36 00 00 00 00"
)
VECTOR_C_RX_HEX = (
    "00 00 00 00 01 01 01 00 00 22 00 10 02 08 10 20 "
    "00 0C DE AD BE EF 00 00 00 00 99 36 00 01 00 00"
)
VECTOR_D_RX_HEX = (
    "00 00 00 00 03 C8 01 00 00 02 01 A0 0C 01 01 00 "
    "00 00 00 00 00 00 00 00 00 00 41 47 00 01 00 00"
)

BLOCK, FRAME, ALT = PreambleType.BLOCK, PreambleType.FRAME, PreambleType.ALT


def _block(target: int = 0x0101, source: int = 0x0100, **kwargs) -> Or25ControlBlock:
    fields = {"msg_type": 0, "data": bytes(range(CONTROL_DATA_BYTES))} | kwargs
    return Or25ControlBlock(target_addr=target, source_addr=source, **fields)


def _node(pos: int, **kwargs) -> NodeAddresses:
    return NodeAddresses(logical=0x0100 + pos, position=pos, **kwargs)


def _feed(fsm: Or25BlockSyncFsm, block: Or25ControlBlock, start=BLOCK, errs=()) -> list:
    """Feed one block; frames in errs arrive with frame_err=True. Return all emissions."""
    out = []
    for k, sl in enumerate(block.to_control_slices()):
        res = fsm.step(True, start if k == 0 else FRAME, sl, frame_err=k in errs)
        if res is not None:
            out.append(res)
    return out


def _locked_fsm(**kwargs) -> Or25BlockSyncFsm:
    """Return an FSM in BLOCK_LOCKED at the end of a block (frame_index 15)."""
    fsm = Or25BlockSyncFsm(**kwargs)
    _feed(fsm, _block())
    _feed(fsm, _block())
    assert fsm.state == BlockSyncState.BLOCK_LOCKED and fsm.frame_index == 15
    return fsm


# --- Layout -------------------------------------------------------------------------


def test_every_field_sits_at_its_published_byte_position() -> None:
    raw = bytes(range(0x40, 0x40 + CONTROL_BLOCK_BYTES))
    blk, crc_ok = Or25ControlBlock.unpack(raw, verify_crc=False)
    assert crc_ok is False
    assert blk.arbitration == raw[0:4]
    assert blk.target_addr == 0x4445
    assert blk.source_addr == 0x4647
    assert blk.msg_type == raw[8]
    assert blk.data == raw[9:26] and len(blk.data) == 17
    assert blk.crc == 0x5A5B
    assert blk.ack == 0x5C5D
    assert blk.reserved == raw[30:32]
    assert blk.pack() == raw


def test_worked_vectors_c_and_d() -> None:
    sent, crc_ok = Or25ControlBlock.unpack(bytes.fromhex(VECTOR_C_TX_HEX))
    assert crc_ok and sent.crc_valid
    assert (sent.target_addr, sent.source_addr) == (0x0101, 0x0100)
    assert sent.msg_type == ControlMsgType.NORMAL
    received, state = sent.receive_at(_node(1))
    assert state is AckState.RECEIVED
    assert received.pack() == bytes.fromhex(VECTOR_C_RX_HEX)

    bcast = _block(BLOCKING_BROADCAST_ADDR, data=bytes.fromhex("0201A00C0101") + bytes(11))
    for pos in (1, 2, 3):
        bcast, _ = bcast.receive_at(_node(pos))
    assert bcast.pack() == bytes.fromhex(VECTOR_D_RX_HEX)


def test_slices_roundtrip_and_crc_faults() -> None:
    blk = _block()
    slices = blk.to_control_slices()
    assert len(slices) == 16
    assert Or25ControlBlock.from_control_slices(slices) == (blk, True)

    bad = _block(crc_override=blk.crc ^ 0x8000)
    assert bad.crc_valid is False
    with pytest.raises(Or25CrcError):
        Or25ControlBlock.unpack(bad.pack())
    assert Or25ControlBlock.unpack(bad.pack(), verify_crc=False) == (bad, False)
    with pytest.raises(Or25CrcError):
        Or25ControlBlock.from_control_slices(bad.to_control_slices())
    assert Or25ControlBlock.from_control_slices(bad.to_control_slices(), verify_crc=False) == (bad, False)


def test_crc_detects_every_single_bit_error_and_ignores_ack_and_reserved() -> None:
    raw = _block().pack()
    for bit in range(CONTROL_BLOCK_BYTES * 8):
        mutated = bytearray(raw)
        mutated[bit // 8] ^= 0x80 >> (bit % 8)
        _, crc_ok = Or25ControlBlock.unpack(bytes(mutated), verify_crc=False)
        assert crc_ok is (bit // 8 >= 28)


def test_block_validation() -> None:
    for kwargs in (
        {"data": bytes(16)},
        {"arbitration": bytes(3)},
        {"reserved": bytes(1)},
        {"msg_type": 0x100},
        {"target": 0x1_0000},
        {"source": -1},
        {"ack": 0x1_0000},
        {"crc_override": 0x1_0000},
    ):
        with pytest.raises(Or25ControlError):
            _block(**kwargs)
    with pytest.raises(Or25ControlError):
        Or25ControlBlock.unpack(bytes(31))
    with pytest.raises(Or25ControlError):
        Or25ControlBlock.from_control_slices([b"\x00\x00"] * 15)


# --- CRC parameters and wire profile ------------------------------------------------


def test_crc_check_values() -> None:
    check = b"123456789"
    assert crc16_ccitt_false(check) == 0x29B1
    assert crc16_ccitt_false(bytes(26)) == 0x304E
    # Published check values of two other CRC-16 variants exercise reflection and xorout.
    assert Crc16Params(0x8005, 0x0000, True, True, 0x0000).compute(check) == 0xBB3D
    assert Crc16Params(0x1021, 0xFFFF, True, True, 0xFFFF).compute(check) == 0x906E


@pytest.mark.parametrize("field", ["poly", "init", "xorout"])
@pytest.mark.parametrize("value", [-1, 0x1_0000])
def test_crc_parameters_are_range_checked(field: str, value: int) -> None:
    with pytest.raises(Or25ControlError):
        Crc16Params(**{field: value})


def test_custom_wire_profile_changes_crc_span_and_ack_bits() -> None:
    profile = ControlWireProfile(
        crc=Crc16Params(poly=0x8005, init=0),
        crc_first_byte=4,
        crc_last_byte=20,
        ack_received_mask=0x8000,
        ack_buffer_blocked_mask=0x0030,
        ack_crc_error_mask=0x0001,
    )
    a = _block(profile=profile)
    b = _block(profile=profile, arbitration=b"\x01\x02\x03\x04")
    assert a.crc == b.crc == Crc16Params(poly=0x8005, init=0).compute(a.pack()[4:21])
    assert Or25ControlBlock.unpack(b.pack(), profile=profile) == (b, True)
    assert Or25ControlBlock.from_control_slices(b.to_control_slices(), profile=profile) == (b, True)
    assert Or25ControlBlock.unpack(b.pack(), verify_crc=False)[1] is False
    assert b.receive_at(_node(1))[0].ack == 0x8000
    assert profile.decode_ack(0x0010) == AckState.NONE  # Only part of a two-bit mask
    assert profile.decode_ack(0x0031) == AckState.BUFFER_BLOCKED | AckState.CRC_ERROR

    fsm = _locked_fsm(profile=profile)
    assert _feed(fsm, b) == [(b, True)]

    for kwargs in (
        {"crc_first_byte": -1},
        {"crc_first_byte": 9, "crc_last_byte": 8},
        {"crc_last_byte": 26},
        {"ack_received_mask": 0},
        {"ack_received_mask": 0x0006},
        {"ack_crc_error_mask": 0x1_0000},
    ):
        with pytest.raises(Or25ControlError):
            ControlWireProfile(**kwargs)


# --- Addressing ---------------------------------------------------------------------


def test_address_map_is_complete_and_ordered() -> None:
    expected_low = 0
    for low, high, _ in ADDRESS_MAP:
        assert low == expected_low and high >= low
        expected_low = high + 1
    assert expected_low == 0x1_0000
    with pytest.raises(Or25ControlError):
        classify_address(0x1_0000)


def test_node_accepts_exactly_its_own_group_and_broadcast_addresses() -> None:
    node = NodeAddresses(logical=0x0142, group=0x0322, position=5)
    accepted = {addr for addr in range(0x1_0000) if node.accepts(addr)}
    assert accepted == {0x0142, 0x0322, 0x0405, 0x03C8, 0x03FF}

    # Before initialization only broadcasts match, and 0xFFFF never does.
    fresh = NodeAddresses()
    assert fresh.logical == UNINITIALIZED_ADDR
    assert {a for a in range(0x1_0000) if fresh.accepts(a)} == {0x03C8, 0x03FF}


def test_node_address_validation() -> None:
    for kwargs in (
        {"logical": 0x0000},
        {"logical": 0x0300},
        {"logical": 0x0400},
        {"logical": 0x0FF0},
        {"group": 0x03C8},
        {"group": 0x03FF},
        {"group": 0x0101},
        {"position": 64},
    ):
        with pytest.raises(Or25ControlError):
            NodeAddresses(**kwargs)
    assert NodeAddresses(position=63).position_addr == 0x043F


# --- Acknowledgement ----------------------------------------------------------------


def test_receiver_state_priority_and_untouched_cases() -> None:
    blk = _block()
    bad = _block(crc_override=blk.crc ^ 1)
    node = _node(1)
    assert blk.receive_at(node)[1] is AckState.RECEIVED
    assert blk.receive_at(node, buffer_blocked=True)[1] is AckState.BUFFER_BLOCKED
    assert bad.receive_at(node)[1] is AckState.CRC_ERROR
    assert bad.receive_at(node, buffer_blocked=True)[1] is AckState.CRC_ERROR
    for frame in range(16):
        # Frames 14 and 15 carry only the acknowledgement and reserved bytes.
        expected = AckState.CRC_ERROR if frame <= 13 else AckState.RECEIVED
        assert blk.receive_at(node, frame_err_mask=1 << frame)[1] is expected

    # Not addressed, same low byte only, own message, and an all-zero block.
    for block, listener in (
        (blk, _node(2)),
        (_block(target=0x0201), node),
        (_block(BLOCKING_BROADCAST_ADDR, source=0x0101), node),
        (_block(BLOCKING_BROADCAST_ADDR, source=0x0401), node),
        (Or25ControlBlock.unpack(bytes(32), verify_crc=False)[0], node),
        (_block(UNINITIALIZED_ADDR), NodeAddresses()),
    ):
        assert block.receive_at(listener) == (block, AckState.NONE)


def test_uninitialized_receiver_acknowledges_broadcast_from_uninitialized_sender() -> None:
    blk = _block(UNBLOCKING_BROADCAST_ADDR, source=UNINITIALIZED_ADDR)
    assert blk.receive_at(NodeAddresses())[1] is AckState.RECEIVED


@pytest.mark.parametrize("target", [BLOCKING_BROADCAST_ADDR, UNBLOCKING_BROADCAST_ADDR, 0x0322])
def test_multiple_receivers_accumulate_and_never_reset(target: int) -> None:
    outcomes = {
        AckState.RECEIVED: {},
        AckState.BUFFER_BLOCKED: {"buffer_blocked": True},
        AckState.CRC_ERROR: {"frame_err_mask": 1},
    }
    for combo in product(outcomes, repeat=3):
        blk = _block(target, ack=0x4000, reserved=b"\xA5\x5A", arbitration=b"\x01\x02\x03\x04")
        fwd = blk
        for pos, state in enumerate(combo, start=1):
            before = fwd.ack
            fwd, got = fwd.receive_at(_node(pos, group=0x0322), **outcomes[state])
            assert got is state
            assert fwd.ack & before == before
        assert fwd.ack_state == combo[0] | combo[1] | combo[2]
        assert fwd.ack & 0x4000  # Unknown bits pass through
        # Nothing but the acknowledgement changes.
        assert fwd.pack()[:28] == blk.pack()[:28] and fwd.pack()[30:] == blk.pack()[30:]
        expected = (
            DeliveryResult.DELIVERED
            if set(combo) == {AckState.RECEIVED}
            else DeliveryResult.FAILED
        )
        assert delivery_result(fwd.ack_state) is expected


def test_unanswered_message_has_no_receiver() -> None:
    assert delivery_result(_block().ack_state) is DeliveryResult.NO_RECEIVER


# --- Block synchronization ----------------------------------------------------------


def test_block_sync_acquisition_and_continuous_blocks() -> None:
    fsm = Or25BlockSyncFsm()
    blk1, _ = Or25ControlBlock.unpack(bytes.fromhex(VECTOR_C_RX_HEX))
    blk2, _ = Or25ControlBlock.unpack(bytes.fromhex(VECTOR_D_RX_HEX))

    # Everything before the first BLOCK preamble is ignored.
    for pre in (FRAME, ALT, None):
        assert fsm.step(True, pre, b"\xFF\xFF") is None
        assert fsm.state == BlockSyncState.BLOCK_UNLOCKED

    for k, sl in enumerate(blk1.to_control_slices()):
        pre = BLOCK if k == 0 else (ALT if k == 15 else FRAME)
        assert fsm.step(True, pre, sl) is None
        assert (fsm.state, fsm.frame_index) == (BlockSyncState.BLOCK_SYNCING, k)

    slices2 = blk2.to_control_slices()
    assert fsm.step(True, BLOCK, slices2[0]) == (blk1, True)
    assert fsm.block_locked is True and fsm.frame_index == 0
    for k in range(1, 15):
        assert fsm.step(True, FRAME, slices2[k]) is None
    assert fsm.step(True, FRAME, slices2[15]) == (blk2, True)
    assert (fsm.align_err_count, fsm.block_err_count, fsm.start_miss_count) == (0, 0, 0)


@pytest.mark.parametrize("err_frame", range(16))
def test_frame_error_mask_is_exact_and_does_not_leak_into_the_next_block(err_frame: int) -> None:
    # Emission on the SYNCING -> LOCKED path
    fsm = Or25BlockSyncFsm()
    _feed(fsm, _block(), errs=(err_frame,))
    fsm.step(True, BLOCK, b"\x00\x00")
    assert fsm.last_block_frame_err_mask == 1 << err_frame

    # Emission while LOCKED
    fsm = _locked_fsm()
    assert len(_feed(fsm, _block(), errs=(err_frame,))) == 1
    assert fsm.last_block_frame_err_mask == 1 << err_frame
    _feed(fsm, _block())
    assert fsm.last_block_frame_err_mask == 0


@pytest.mark.parametrize("missing", range(1, 16))
def test_unrecognized_preamble_inside_a_block_is_not_a_data_error(missing: int) -> None:
    fsm = _locked_fsm()
    out = [
        fsm.step(True, None if k == missing else (BLOCK if k == 0 else FRAME), sl)
        for k, sl in enumerate(_block().to_control_slices())
    ]
    assert out[15] == (_block(), True)
    assert fsm.last_block_frame_err_mask == 0
    assert fsm.block_locked is True


def test_super_block_start_keeps_lock_for_known_and_unknown_preambles() -> None:
    for start, misses in ((ALT, 0), (None, 3)):
        fsm = _locked_fsm()
        for idx in range(3 * 64):
            special = idx % 64 == 0
            [(blk, crc_ok)] = _feed(fsm, _block(), start=start if special else BLOCK)
            # An intact block is acknowledged normally, whatever preamble it starts with.
            mask = fsm.last_block_frame_err_mask
            assert crc_ok and mask == 0
            assert blk.receive_at(_node(1), frame_err_mask=mask)[1] is AckState.RECEIVED
        assert fsm.block_locked is True
        assert (fsm.block_err_count, fsm.start_miss_count) == (0, misses)

    # ALT also confirms the block period while acquiring.
    fsm = Or25BlockSyncFsm()
    _feed(fsm, _block())
    assert fsm.step(True, ALT, b"\x00\x00") == (_block(), True)


@pytest.mark.parametrize("k_miss", [1, 3])
def test_consecutive_missing_block_starts_drop_lock(k_miss: int) -> None:
    fsm = _locked_fsm(k_miss=k_miss)
    for _ in range(k_miss - 1):
        _feed(fsm, _block(), start=None)
    assert fsm.block_locked is True

    # A good start clears the miss counter, so the full allowance is available again.
    _feed(fsm, _block())
    for _ in range(k_miss - 1):
        _feed(fsm, _block(), start=None)
    assert fsm.block_locked is True
    fsm.step(True, None, b"\x00\x00")
    assert fsm.state == BlockSyncState.BLOCK_UNLOCKED and fsm.block_locked is False
    assert fsm.block_err_count == 1
    assert fsm.start_miss_count == 2 * k_miss - 1


def test_miss_counter_default_and_reset_conditions() -> None:
    def miss(fsm: Or25BlockSyncFsm, count: int) -> bool:
        for _ in range(count):
            _feed(fsm, _block(), start=None)
        return fsm.block_locked

    # The default allowance is two misses in a row.
    assert miss(_locked_fsm(), 2) is True
    assert miss(_locked_fsm(), 3) is False

    # ALT clears the counter like BLOCK does.
    fsm = _locked_fsm()
    miss(fsm, 2)
    _feed(fsm, _block(), start=ALT)
    assert miss(fsm, 2) is True

    # So does losing lock, through frame lock or through an early BLOCK.
    for early_block in (False, True):
        fsm = _locked_fsm()
        miss(fsm, 2)
        if early_block:
            _feed(fsm, _block(), start=BLOCK)
            fsm.step(True, BLOCK, b"\x00\x00")
        else:
            fsm.step(False, None, b"\x00\x00")
        _feed(fsm, _block())
        _feed(fsm, _block())
        assert fsm.block_locked is True
        assert miss(fsm, 2) is True

    # An early BLOCK directly after misses must clear the counter by itself.
    fsm = _locked_fsm()
    miss(fsm, 1)
    fsm.step(True, None, b"\x00\x00")
    fsm.step(True, BLOCK, _block().to_control_slices()[0])
    for sl in _block().to_control_slices()[1:]:
        fsm.step(True, FRAME, sl)
    fsm.step(True, ALT, b"\x00\x00")
    for sl in _block().to_control_slices()[1:]:
        fsm.step(True, FRAME, sl)
    assert fsm.block_locked is True and miss(fsm, 2) is True


@pytest.mark.parametrize("position", range(1, 16))
def test_alt_preamble_inside_a_locked_block_is_stored(position: int) -> None:
    fsm = _locked_fsm()
    out = [
        fsm.step(True, BLOCK if k == 0 else (ALT if k == position else FRAME), sl)
        for k, sl in enumerate(_block().to_control_slices())
    ]
    assert out == [None] * 15 + [(_block(), True)]


def test_wrong_alignment_drops_lock() -> None:
    # A FRAME preamble at a block start is a definite misalignment.
    fsm = _locked_fsm()
    fsm.step(True, FRAME, b"\x00\x00")
    assert fsm.state == BlockSyncState.BLOCK_UNLOCKED and fsm.block_err_count == 1

    # An early BLOCK re-anchors, and the next complete block is emitted intact.
    fsm = _locked_fsm()
    for pre in (BLOCK, FRAME, FRAME):
        fsm.step(True, pre, b"\xEE\xEE")
    assert _feed(fsm, _block()) == []
    assert fsm.state == BlockSyncState.BLOCK_SYNCING and fsm.block_locked is False
    assert fsm.block_err_count == 1
    assert fsm.step(True, BLOCK, b"\x00\x00") == (_block(), True)

    # The same while still acquiring counts as an alignment error.
    fsm = Or25BlockSyncFsm()
    fsm.step(True, BLOCK, b"\x01\x02")
    fsm.step(True, FRAME, b"\x03\x04", frame_err=True)
    fsm.step(True, BLOCK, b"\x05\x06")
    assert (fsm.state, fsm.frame_index) == (BlockSyncState.BLOCK_SYNCING, 0)
    assert fsm.align_err_count == 1

    for pre in (FRAME, None):
        fsm = Or25BlockSyncFsm()
        _feed(fsm, _block())
        assert fsm.step(True, pre, b"\x00\x00") is None
        assert fsm.state == BlockSyncState.BLOCK_UNLOCKED and fsm.align_err_count == 1


def test_loss_of_frame_lock_clears_state_and_never_splices_blocks() -> None:
    rng = random.Random(25)
    for cut in range(16):
        fsm = _locked_fsm()
        old = _block(data=rng.randbytes(17)).to_control_slices()
        for k in range(cut):
            fsm.step(True, BLOCK if k == 0 else FRAME, old[k])
        assert fsm.step(False, None, b"\x00\x00") is None
        assert fsm.state == BlockSyncState.BLOCK_UNLOCKED
        assert fsm.block_locked is False and fsm.frame_index == 0

        new = _block(data=rng.randbytes(17))
        for k in range(cut, 16):  # Tail of a block after re-lock
            assert fsm.step(True, FRAME, b"\xAA\xAA") is None
        assert _feed(fsm, new) == []
        assert fsm.step(True, BLOCK, b"\x00\x00") == (new, True)


def test_block_sync_argument_validation() -> None:
    with pytest.raises(ValueError):
        Or25BlockSyncFsm(k_miss=0)
    with pytest.raises(Or25ControlError):
        Or25BlockSyncFsm().step(True, BLOCK, b"\x00")


# --- Model against YAML -------------------------------------------------------------


def test_control_model_matches_yaml() -> None:
    spec = load_frame_format_spec()["control_block"]

    # Mark one field at a time with 0xFF bytes and see where it lands on the wire.
    base = {"target_addr": 0, "source_addr": 0, "msg_type": 0, "data": bytes(17)}
    base |= {"arbitration": bytes(4), "ack": 0, "reserved": bytes(2), "crc_override": 0}
    names = []
    for entry in spec["fields"]:
        name = "crc_override" if entry["name"] == "crc" else entry["name"]
        low, high = entry["byte_range"]
        size = high - low + 1
        is_bytes = isinstance(base[name], bytes)
        value = b"\xFF" * size if is_bytes else (1 << (8 * size)) - 1
        raw = Or25ControlBlock(**(base | {name: value})).pack()
        assert [i for i, byte in enumerate(raw) if byte] == list(range(low, high + 1))
        names.append(name)
    assert sorted(names) == sorted(base)

    assert spec["message_types"] == {m.name: m.value for m in ControlMsgType}
    assert [(*e["range"], AddressClass(e["use"])) for e in spec["address_map"]] == list(ADDRESS_MAP)

    wire = spec["assumed_wire_profile"]
    first, last = wire["crc_covered_byte_range"]
    assert ASSUMED_WIRE_PROFILE == ControlWireProfile(
        crc=Crc16Params(
            wire["crc_poly"],
            wire["crc_init"],
            wire["crc_refin"],
            wire["crc_refout"],
            wire["crc_xorout"],
        ),
        crc_first_byte=first,
        crc_last_byte=last,
        ack_received_mask=wire["ack_received_mask"],
        ack_buffer_blocked_mask=wire["ack_buffer_blocked_mask"],
        ack_crc_error_mask=wire["ack_crc_error_mask"],
    )

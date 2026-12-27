# SPDX-License-Identifier: MIT
"""Unit tests for the 64-byte / 512-bit / 1024-UI OpenRing25 frame codec and parity."""

from __future__ import annotations

import random
import pytest

from or25_ref import (
    BD_MAX,
    BD_MIN,
    BD_STARTUP,
    FrameControlStatus,
    Or25BmcViolationError,
    Or25Frame,
    Or25FrameError,
    Or25ParityError,
    Or25PreambleError,
    PreambleType,
    bmc_encode_bits,
    compute_frame_parity,
    encode_preamble,
    load_frame_format_spec,
)


def test_worked_frame_0_vector_matches_frame_format_yaml() -> None:
    spec = load_frame_format_spec()
    tv = spec["test_vectors"]["worked_frame_0"]

    status = FrameControlStatus.from_u7(tv["frame_control_status_7bit"])
    assert status == FrameControlStatus(
        ring_lock=True,
        net_active=True,
        bd_change_pending=False,
        ctrl_arb_active=True,
        async_active=False,
        rx_err_flag=False,
        admin_flag=False,
    )

    frame = Or25Frame(
        preamble=PreambleType.BLOCK,
        boundary_descriptor=tv["boundary_descriptor"],
        sync_payload=bytes.fromhex(tv["sync_bytes_hex"]),
        async_payload=bytes.fromhex(tv["async_bytes_hex"]),
        control_slice=bytes.fromhex(tv["control_slice_hex"]),
        status=status,
    )

    assert frame.frame_parity == tv["computed_frame_parity"]
    logical = frame.to_logical_bytes()
    assert len(logical) == 64
    assert logical[0] == tv["logical_byte_0"]  # 0xBA
    assert logical[63] == tv["byte_63"]  # 0xD1
    assert Or25Frame.from_logical_bytes(logical) == frame

    for prev_ui in (0, 1):
        sub_tv = tv[f"after_prev_ui_{prev_ui}"]
        uis, end_prev = frame.encode_uis(prev_ui=prev_ui)
        assert len(uis) == 1024
        assert sum(uis) == sub_tv["ones_count"] == 512
        assert 1024 - sum(uis) == sub_tv["zeros_count"] == 512
        assert end_prev == sub_tv["ending_prev_ui"] == prev_ui
        assert "".join(map(str, uis[:24])) == sub_tv["first_24_uis"]
        assert "".join(map(str, uis[-16:])) == sub_tv["last_16_uis"]

        decoded_frame, parity_ok, dec_prev = Or25Frame.decode_uis(
            uis, prev_ui=prev_ui, verify_parity=True
        )
        assert decoded_frame == frame
        assert parity_ok is True
        assert dec_prev == prev_ui


def test_all_valid_boundary_descriptors_6_through_15() -> None:
    rng = random.Random(25)
    for bd in range(BD_MIN, BD_MAX + 1):
        sync_len = 4 * bd
        async_len = 4 * (15 - bd)
        assert 24 <= sync_len <= 60
        assert 0 <= async_len <= 36
        assert sync_len + async_len == 60

        frame = Or25Frame(
            preamble=PreambleType.FRAME if bd % 2 == 0 else PreambleType.ALT,
            boundary_descriptor=bd,
            sync_payload=rng.randbytes(sync_len),
            async_payload=rng.randbytes(async_len),
            control_slice=rng.randbytes(2),
            status=FrameControlStatus.from_u7(rng.randrange(0, 128)),
        )
        assert len(frame.shared_payload) == 60
        raw_64 = frame.to_logical_bytes()
        assert Or25Frame.from_logical_bytes(raw_64) == frame

        for prev_ui in (0, 1):
            uis, end_prev = frame.encode_uis(prev_ui=prev_ui)
            assert len(uis) == 1024
            assert sum(uis) == 512
            assert end_prev == prev_ui
            dec_frame, parity_ok, dec_end = Or25Frame.decode_uis(uis, prev_ui=prev_ui)
            assert dec_frame == frame
            assert parity_ok is True
            assert dec_end == prev_ui


def _unsplit_frame(bd: int, rng: random.Random, **kwargs) -> Or25Frame:
    return Or25Frame(
        preamble=PreambleType.FRAME,
        boundary_descriptor=bd,
        sync_payload=b"",
        async_payload=b"",
        control_slice=rng.randbytes(2),
        status=FrameControlStatus.from_u7(rng.randrange(0, 128)),
        unsplit_payload=rng.randbytes(60),
        **kwargs,
    )


def test_boundary_constants_match_yaml() -> None:
    bd_spec = load_frame_format_spec()["boundary_descriptor"]
    assert (bd_spec["valid_min"], bd_spec["valid_max"]) == (BD_MIN, BD_MAX)
    assert bd_spec["startup_value"] == BD_STARTUP == 4
    assert bd_spec["invalid_reserved_range"] == [0, BD_MIN - 1]
    assert bd_spec["receiver_accepted_range"] == [0, BD_MAX]


@pytest.mark.parametrize("bd", range(BD_MIN))
def test_frames_of_a_ring_that_is_not_closed_are_received_without_a_split(bd: int) -> None:
    frame = _unsplit_frame(bd, random.Random(bd))
    assert not frame.boundary_valid
    assert frame.sync_payload == frame.async_payload == b""
    assert frame.shared_payload == frame.unsplit_payload
    raw_64 = frame.to_logical_bytes()
    assert len(raw_64) == 64
    assert raw_64[1:61] == frame.unsplit_payload
    assert Or25Frame.from_logical_bytes(raw_64) == frame

    for prev_ui in (0, 1):
        uis, end_prev = frame.encode_uis(prev_ui=prev_ui)
        assert sum(uis) == 512
        assert end_prev == prev_ui
        assert Or25Frame.decode_uis(uis, prev_ui=prev_ui) == (frame, True, prev_ui)

    # A single wrong bit is still a parity error, not a frame error
    corrupted = bytearray(raw_64)
    corrupted[30] ^= 0x10
    with pytest.raises(Or25ParityError):
        Or25Frame.from_logical_bytes(bytes(corrupted))


def test_startup_boundary_descriptor_on_the_wire() -> None:
    uis, _ = _unsplit_frame(BD_STARTUP, random.Random(4)).encode_uis(prev_ui=0)
    # Wire bits 4 to 7, sent MSB first (ASSUMED). LSB first would give 0, 0, 1, 0.
    assert [uis[2 * i] ^ uis[2 * i + 1] for i in range(4, 8)] == [0, 1, 0, 0]


def test_frame_control_status_bitfield_roundtrips_and_bounds() -> None:
    for val in range(128):
        st = FrameControlStatus.from_u7(val)
        assert st.to_u7() == val

    assert FrameControlStatus(ring_lock=True).to_u7() == 0x40
    assert FrameControlStatus(net_active=True).to_u7() == 0x20
    assert FrameControlStatus(bd_change_pending=True).to_u7() == 0x10
    assert FrameControlStatus(ctrl_arb_active=True).to_u7() == 0x08
    assert FrameControlStatus(async_active=True).to_u7() == 0x04
    assert FrameControlStatus(rx_err_flag=True).to_u7() == 0x02
    assert FrameControlStatus(admin_flag=True).to_u7() == 0x01

    with pytest.raises(ValueError):
        FrameControlStatus.from_u7(-1)
    with pytest.raises(ValueError):
        FrameControlStatus.from_u7(0x80)


def test_frame_validation_rejects_invalid_bd_and_lengths() -> None:
    for bad_bd in (-1, 16, True):
        for payload in ({"sync_payload": bytes(60)}, {"unsplit_payload": bytes(60)}):
            with pytest.raises(Or25FrameError):
                Or25Frame(
                    preamble=PreambleType.BLOCK,
                    boundary_descriptor=bad_bd,
                    control_slice=b"\x00\x00",
                    **{"sync_payload": b"", "async_payload": b""} | payload,
                )

    # BD 0 to 5 define no split, so a split payload is an error, and the other way round
    for bd, sync, async_, unsplit in [
        (0, 0, 60, 0),
        (1, 4, 56, 0),
        (5, 20, 40, 0),
        (4, 0, 0, 59),
        (4, 0, 0, 0),
        (4, 0, 1, 60),
        (6, 0, 0, 60),
        (6, 24, 36, 60),
    ]:
        with pytest.raises(Or25FrameError):
            Or25Frame(
                PreambleType.BLOCK, bd, bytes(sync), bytes(async_), b"\x00\x00",
                unsplit_payload=bytes(unsplit),
            )

    # Mismatched sync/async lengths for BD=8 (expects 32B sync, 28B async)
    with pytest.raises(Or25FrameError):
        Or25Frame(
            preamble=PreambleType.FRAME,
            boundary_descriptor=8,
            sync_payload=bytes(28),
            async_payload=bytes(32),
            control_slice=b"\x00\x00",
        )

    # Wrong control_slice length
    with pytest.raises(Or25FrameError):
        Or25Frame(
            preamble=PreambleType.FRAME,
            boundary_descriptor=8,
            sync_payload=bytes(32),
            async_payload=bytes(28),
            control_slice=b"\x00",
        )

    # Invalid logical byte buffer lengths and preamble nibbles
    with pytest.raises(Or25FrameError):
        Or25Frame.from_logical_bytes(bytes(63))
    with pytest.raises(Or25PreambleError):
        Or25Frame.from_logical_bytes(bytes([0x98]) + bytes(63), verify_parity=False)

    with pytest.raises(Or25FrameError):
        compute_frame_parity(16, bytes(60), bytes(2), 0)
    with pytest.raises(Or25FrameError):
        compute_frame_parity(8, bytes(59), bytes(2), 0)
    with pytest.raises(ValueError):
        compute_frame_parity(8, bytes(60), bytes(2), 0x80)
    with pytest.raises(Or25PreambleError):
        Or25Frame(0x9, 8, bytes(32), bytes(28), b"\x00\x00")  # type: ignore[arg-type]
    with pytest.raises(Or25FrameError):
        Or25Frame.decode_uis([0] * 100, prev_ui=0)


def test_logical_and_wire_bit_error_injection_detection() -> None:
    rng = random.Random(25)
    frame = Or25Frame(
        preamble=PreambleType.FRAME,
        boundary_descriptor=9,
        sync_payload=rng.randbytes(36),
        async_payload=rng.randbytes(24),
        control_slice=b"\x5A\xA5",
        status=FrameControlStatus(ring_lock=True, net_active=True, async_active=True),
    )
    raw_64 = bytearray(frame.to_logical_bytes())

    # 1. Single-bit logical flips across BD, payload, control, status, and parity bit
    for byte_idx, bit_idx in [(0, 0), (0, 3), (1, 7), (35, 3), (61, 4), (63, 7), (63, 0)]:
        corrupted = bytearray(raw_64)
        corrupted[byte_idx] ^= 1 << bit_idx
        with pytest.raises(Or25ParityError):
            Or25Frame.from_logical_bytes(bytes(corrupted), verify_parity=True)
        # With verify_parity=False, unpacking succeeds for diagnostics
        unpacked = Or25Frame.from_logical_bytes(bytes(corrupted), verify_parity=False)
        assert isinstance(unpacked, Or25Frame)

    # 2. Wire single-UI corruption inside preamble (UI[0..7]) -> Or25PreambleError
    uis, _ = frame.encode_uis(prev_ui=0)
    bad_pre_uis = list(uis)
    bad_pre_uis[2] ^= 1
    with pytest.raises(Or25PreambleError):
        Or25Frame.decode_uis(bad_pre_uis, prev_ui=0)

    # 3. Wire single-UI corruption inside payload BMC bit boundary -> Or25BmcViolationError
    bad_bmc_uis = list(uis)
    bad_bmc_uis[200] ^= 1
    with pytest.raises(Or25BmcViolationError):
        Or25Frame.decode_uis(bad_bmc_uis, prev_ui=0)

    # 4. Valid-BMC single-bit data flip on wire (valid BMC runs, wrong even parity)
    wire_bits_4_511: list[int] = [(raw_64[0] >> (3 - i)) & 1 for i in range(4)]
    for b in raw_64[1:]:
        wire_bits_4_511.extend([(b >> (7 - i)) & 1 for i in range(8)])
    assert len(wire_bits_4_511) == 508
    wire_bits_4_511[100] ^= 1  # Flip 1 payload bit without updating parity bit 507
    pre_wf, p = encode_preamble(frame.preamble, prev_ui=0)
    bmc_wf, _ = bmc_encode_bits(wire_bits_4_511, prev_ui=p)
    parity_corrupted_uis = list(pre_wf) + bmc_wf

    with pytest.raises(Or25ParityError):
        Or25Frame.decode_uis(parity_corrupted_uis, prev_ui=0, verify_parity=True)

    dec_bad, parity_ok, _ = Or25Frame.decode_uis(
        parity_corrupted_uis, prev_ui=0, verify_parity=False
    )
    assert parity_ok is False
    assert dec_bad.boundary_descriptor == frame.boundary_descriptor


def test_frame_with_an_unknown_preamble_can_be_decoded_but_not_encoded() -> None:
    sent = Or25Frame(
        preamble=PreambleType.FRAME,
        boundary_descriptor=9,
        sync_payload=bytes(range(36)),
        async_payload=bytes(range(24)),
        control_slice=b"\xA5\x5A",
    )
    uis, _ = sent.encode_uis(prev_ui=0)
    uis[1] ^= 1

    with pytest.raises(Or25PreambleError):
        Or25Frame.decode_uis(uis, prev_ui=0)
    frame, parity_ok, end_ui = Or25Frame.decode_uis(uis, prev_ui=0, require_preamble=False)
    assert frame.preamble is None and parity_ok is True and end_ui == uis[-1]
    assert frame.shared_payload == sent.shared_payload
    assert frame.control_slice == sent.control_slice
    assert frame.frame_parity == sent.frame_parity

    # The waveform is not kept, so there is nothing to send
    with pytest.raises(Or25PreambleError):
        frame.to_logical_bytes()
    with pytest.raises(Or25PreambleError):
        frame.encode_uis()

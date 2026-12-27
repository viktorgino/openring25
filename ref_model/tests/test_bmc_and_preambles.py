# SPDX-License-Identifier: MIT
"""Unit tests for OpenRing25 YAML spec loader, Biphase-Mark Coding, and 8-UI preambles."""

from __future__ import annotations

from pathlib import Path
import random
import pytest

from or25_ref import (
    PREAMBLE_WAVEFORMS,
    Or25BmcViolationError,
    Or25Frame,
    Or25PreambleError,
    PreambleType,
    bmc_decode_bytes,
    bmc_decode_uis,
    bmc_encode_bits,
    bmc_encode_bytes,
    encode_preamble,
    load_frame_format_spec,
    match_preamble,
)


def _max_run_length(uis: list[int] | tuple[int, ...]) -> int:
    if not uis:
        return 0
    best = 1
    cur = 1
    for prev, nxt in zip(uis, uis[1:]):
        if nxt == prev:
            cur += 1
            best = max(best, cur)
        else:
            cur = 1
    return best


def test_frame_format_yaml_loads_and_matches_constants() -> None:
    spec = load_frame_format_spec()
    assert spec["schema_id"] == "openring25.frame_format.v1"
    assert spec["compatibility"] == "compatible with the MOST25 physical and link layers"
    consts = spec["constants"]
    assert consts["frame_bytes"] == 64
    assert consts["frame_bits"] == 512
    assert consts["frame_uis"] == 1024
    assert consts["bmc_encoded_bits_per_frame"] == 508
    assert consts["control_block_frames"] == 16
    assert consts["control_block_bytes"] == 32
    assert spec["sample_rates"]["rate_44k1"]["ui_rate_hz"] == 45_158_400
    assert spec["sample_rates"]["rate_48k"]["ui_rate_hz"] == 49_152_000


def test_spec_loader_rejects_missing_or_invalid_schema(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        load_frame_format_spec(tmp_path / "nonexistent_spec.yaml")

    bad_yaml = tmp_path / "bad_schema.yaml"
    bad_yaml.write_text("schema_id: wrong.schema\n", encoding="utf-8")
    with pytest.raises(ValueError):
        load_frame_format_spec(bad_yaml)


def test_bmc_single_bit_truth_table_against_yaml() -> None:
    spec = load_frame_format_spec()
    table = spec["bmc_coding"]["encoding_table"]

    for prev_ui in (0, 1):
        prev_key = f"prev_ui_{prev_ui}"
        for bit in (0, 1):
            entry = table[prev_key][f"bit_{bit}"]
            uis, end_prev = bmc_encode_bits([bit], prev_ui=prev_ui)
            assert uis == entry["ui_list"]
            assert end_prev == entry["next_prev_ui"]
            decoded_bits, dec_prev = bmc_decode_uis(uis, prev_ui=prev_ui)
            assert decoded_bits == [bit]
            assert dec_prev == end_prev


def test_bmc_worked_byte_0xa5_vector_both_polarities() -> None:
    expected_after_0 = [int(c) for c in "1011010011010010"]
    expected_after_1 = [int(c) for c in "0100101100101101"]

    uis_0, end_0 = bmc_encode_bytes(b"\xA5", prev_ui=0)
    assert uis_0 == expected_after_0
    assert end_0 == 0
    assert sum(uis_0) == 8
    raw_0, dec_end_0 = bmc_decode_bytes(uis_0, prev_ui=0)
    assert raw_0 == b"\xA5"
    assert dec_end_0 == 0

    uis_1, end_1 = bmc_encode_bytes(b"\xA5", prev_ui=1)
    assert uis_1 == expected_after_1
    assert end_1 == 1
    assert sum(uis_1) == 8
    raw_1, dec_end_1 = bmc_decode_bytes(uis_1, prev_ui=1)
    assert raw_1 == b"\xA5"
    assert dec_end_1 == 1


def test_bmc_empty_and_randomized_roundtrip_and_run_length_invariant() -> None:
    assert bmc_encode_bits([], prev_ui=0) == ([], 0)
    assert bmc_encode_bytes(b"", prev_ui=1) == ([], 1)
    assert bmc_decode_uis([], prev_ui=0) == ([], 0)
    assert bmc_decode_bytes([], prev_ui=1) == (b"", 1)

    rng = random.Random(25)
    for _ in range(40):
        payload = rng.randbytes(64)
        for prev_ui in (0, 1):
            uis, end_prev = bmc_encode_bytes(payload, prev_ui=prev_ui)
            assert len(uis) == 64 * 16
            assert uis[0] == 1 - prev_ui
            assert _max_run_length(uis) <= 2
            recovered, dec_prev = bmc_decode_bytes(uis, prev_ui=prev_ui)
            assert recovered == payload
            assert dec_prev == end_prev


def test_bmc_error_validation_and_coding_violations() -> None:
    with pytest.raises(ValueError):
        bmc_encode_bits([0, 2], prev_ui=0)
    with pytest.raises(ValueError):
        bmc_encode_bits([0, 1], prev_ui=2)
    with pytest.raises(ValueError):
        bmc_decode_uis([1, 0], prev_ui=-1)
    with pytest.raises(ValueError):
        bmc_decode_uis([1, 2], prev_ui=0)

    # Odd UI count cannot form complete 2-UI BMC bits
    with pytest.raises(Or25BmcViolationError):
        bmc_decode_uis([1, 0, 1], prev_ui=0)

    # Missing mandatory transition at bit 0 boundary (ui0 == prev_ui == 0)
    with pytest.raises(Or25BmcViolationError):
        bmc_decode_uis([0, 1], prev_ui=0)

    # 3-UI run violation mid-stream: [1, 1] leaves prev_ui=1, next ui0=1 violates transition
    with pytest.raises(Or25BmcViolationError):
        bmc_decode_uis([1, 1, 1, 0], prev_ui=0)

    # Non-byte-multiple UI count rejected by bmc_decode_bytes
    with pytest.raises(Or25BmcViolationError):
        bmc_decode_bytes([1, 0, 1, 0], prev_ui=0)


def test_preamble_waveforms_dc_balance_polarity_and_matching() -> None:
    spec = load_frame_format_spec()
    yaml_preambles = spec["preambles"]
    mapping = {
        PreambleType.BLOCK: "OR25_PREAMBLE_BLOCK",
        PreambleType.FRAME: "OR25_PREAMBLE_FRAME",
        PreambleType.ALT: "OR25_PREAMBLE_ALT",
    }

    for ptype, yaml_key in mapping.items():
        y_entry = yaml_preambles[yaml_key]
        assert int(ptype) == y_entry["logical_nibble"]
        for prev_ui in (0, 1):
            expected_str = y_entry[f"ui_after_prev_{prev_ui}"]
            expected_tuple = tuple(int(c) for c in expected_str)
            wf, end_prev = encode_preamble(ptype, prev_ui=prev_ui)
            assert wf == expected_tuple
            assert wf == PREAMBLE_WAVEFORMS[(ptype, prev_ui)]
            assert len(wf) == 8
            assert sum(wf) == 4  # Exact 4 ones + 4 zeros DC balance
            assert wf[0] == 1 - prev_ui  # Mandatory frame-start edge
            assert wf[7] == prev_ui  # Trailing polarity invariance
            assert end_prev == prev_ui
            assert match_preamble(wf, prev_ui=prev_ui) == ptype
            # Opposite prev_ui must NOT match
            assert match_preamble(wf, prev_ui=1 - prev_ui) is None
            # Any single-UI corruption must NOT match any valid preamble
            for idx in range(8):
                corrupted = list(wf)
                corrupted[idx] = 1 - corrupted[idx]
                assert match_preamble(corrupted, prev_ui=prev_ui) is None


def test_preamble_validation_errors() -> None:
    with pytest.raises(Or25PreambleError):
        encode_preamble(0x9, prev_ui=0)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        encode_preamble(PreambleType.BLOCK, prev_ui=3)
    with pytest.raises(ValueError):
        match_preamble([1, 1, 1, 0], prev_ui=0)
    with pytest.raises(ValueError):
        match_preamble([1, 1, 1, 0, 1, 0, 0, 2], prev_ui=0)
    with pytest.raises(ValueError):
        match_preamble([1, 1, 1, 0, 1, 0, 0, 0], prev_ui=2)


def test_preambles_are_strictly_comma_free_across_16_frame_stream() -> None:
    rng = random.Random(25)
    stream: list[int] = []
    prev_ui = 0
    for idx in range(16):
        if idx == 0:
            ptype = PreambleType.BLOCK
        elif idx == 15:
            ptype = PreambleType.ALT
        else:
            ptype = PreambleType.FRAME
        bd = idx  # Every value, including the invalid ones a ring sends at start-up
        payload = rng.randbytes(60)
        split = 4 * bd if bd >= 6 else 0
        frame = Or25Frame(
            preamble=ptype,
            boundary_descriptor=bd,
            sync_payload=payload[:split],
            async_payload=payload[split:] if bd >= 6 else b"",
            unsplit_payload=b"" if bd >= 6 else payload,
            control_slice=rng.randbytes(2),
        )
        f_uis, prev_ui = frame.encode_uis(prev_ui=prev_ui)
        stream.extend(f_uis)

    assert len(stream) == 16 * 1024
    hit_offsets: list[int] = []
    for offset in range(len(stream) - 7):
        preceding = 0 if offset == 0 else stream[offset - 1]
        matched = match_preamble(stream[offset : offset + 8], prev_ui=preceding)
        if matched is not None:
            hit_offsets.append(offset)

    assert hit_offsets == [1024 * k for k in range(16)]

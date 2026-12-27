# SPDX-License-Identifier: MIT
"""The test pattern of a TimingMaster, specs/gateware.md section 8.2."""

from __future__ import annotations

from or25_ref import Or25TestPattern, pattern_errors


def test_first_bytes() -> None:
    """Worked out by hand: 15 ones give 14 zeros, then a one, and so on."""
    assert Or25TestPattern().next_bytes(4) == bytes([0b00000000, 0b00000010, 0b00000000, 0b00001100])


def test_the_pattern_repeats_after_32767_bits_and_not_before() -> None:
    period = 2**15 - 1
    data = Or25TestPattern().next_bytes(2 * period)
    bits = "".join(f"{byte:08b}" for byte in data)
    assert bits[:period] == bits[period : 2 * period]
    assert len({bits[n : n + 15] for n in range(period)}) == period
    assert bits[:period].count("1") == 2**14


def test_parts_make_the_same_pattern_as_the_whole() -> None:
    parts = Or25TestPattern()
    assert parts.next_bytes(60) + parts.next_bytes(1) + parts.next_bytes(59) == Or25TestPattern().next_bytes(120)


def test_errors_are_found_anywhere() -> None:
    data = Or25TestPattern().next_bytes(960)[900:]
    assert pattern_errors(data) == 0
    for bit in range(480):
        damaged = bytearray(data)
        damaged[bit // 8] ^= 0x80 >> bit % 8
        # As a new bit, and as one of the two bits that later ones are made from
        want = (bit >= 15) + (1 <= bit < 466) + (bit < 465)
        assert pattern_errors(damaged) == want >= 1
    assert pattern_errors(b"\x55") == 0


def test_zeros_are_not_the_pattern() -> None:
    assert pattern_errors(bytes(2)) == 1
    assert pattern_errors(bytes(60)) == 480 - 15

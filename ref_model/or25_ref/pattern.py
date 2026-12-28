# SPDX-License-Identifier: MIT
"""Test pattern of a TimingMaster, specs/gateware.md section 8.2."""

from __future__ import annotations

from collections.abc import Sequence

PATTERN_START = 0x7FFF  # the last 15 bits, all ones


class Or25TestPattern:
    """Bits of the recurrence b[n] = b[n-14] ^ b[n-15], which repeats after 32767 bits."""

    def __init__(self) -> None:
        self.state = PATTERN_START

    def next_bytes(self, count: int) -> bytes:
        """The next bytes of the payload. The first bit of each is its bit 7."""
        result = bytearray()
        for _ in range(count):
            for _ in range(8):
                self.state = (self.state << 1 | (self.state >> 13 ^ self.state >> 14) & 1) & 0x7FFF
            result.append(self.state & 0xFF)
        return bytes(result)


def pattern_errors(data: Sequence[int]) -> int:
    """How many bits of these bytes, which follow one another, do not fit the 15 bits before them. A
    single wrong bit counts up to 3 times, less near the ends. After 15 zeros every bit is wrong: zeros
    fit the recurrence, but the pattern never has so many."""
    bits = [byte >> 7 - k & 1 for byte in data for k in range(8)]
    return sum(not any(bits[n - 15 : n]) or bits[n] != bits[n - 14] ^ bits[n - 15] for n in range(15, len(bits)))

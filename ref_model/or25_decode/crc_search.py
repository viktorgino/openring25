# SPDX-License-Identifier: MIT
"""Find the CRC of the control messages from recorded blocks, specs/capture_analysis.md section 5.

All blocks are 32 bytes as sent, the first bit on top.
"""

from __future__ import annotations

import random
from collections.abc import Sequence
from dataclasses import dataclass
from functools import reduce

from or25_ref import Crc16Params

LAST_BYTE = 25
FIRST_BYTES = range(10)
_GROUP, _GROUPS = 6, 40

REVERSED = bytes(int(f"{value:08b}"[::-1], 2) for value in range(256))


def _reverse_16(value: int) -> int:
    return REVERSED[value & 0xFF] << 8 | REVERSED[value >> 8]


def _swap(value: int) -> int:
    return (value & 0xFF) << 8 | value >> 8


# Orders of the 16 CRC bits as sent. A number is made of 1 for swapped bytes and 2 for each byte
# reversed, so the order after another one is the XOR of both.
_ORDERS = (lambda v: v, _swap, lambda v: _swap(_reverse_16(v)), _reverse_16)


def poly_mod(value: int, divisor: int) -> int:
    """Remainder of a division of polynomials over GF(2)."""
    size = divisor.bit_length()
    while (length := value.bit_length()) >= size:
        value ^= divisor << (length - size)
    return value


def poly_gcd(a: int, b: int) -> int:
    while b:
        a, b = b, poly_mod(a, b)
    return a


@dataclass(frozen=True)
class CrcResult:
    """A polynomial that fits. The constant holds the effect of the initial value and the final XOR."""

    poly: int  # without the x^16
    first_byte: int
    data_reversed: bool  # each byte goes in with the last bit sent first
    order: int  # of the CRC bits, see _ORDERS
    constant: int
    good: int  # blocks that fit
    total: int

    def remainder(self, block: bytes) -> int:
        data = block[self.first_byte : LAST_BYTE + 1]
        if self.data_reversed:
            data = data.translate(REVERSED)
        crc = _ORDERS[self.order](int.from_bytes(block[LAST_BYTE + 1 : LAST_BYTE + 3], "big"))
        return poly_mod(int.from_bytes(data, "big") << 16 | crc, 1 << 16 | self.poly)

    def fits(self, block: bytes) -> bool:
        return self.remainder(block) == self.constant

    def parameters(self, msb_first: bool) -> tuple[list[Crc16Params], bool]:
        """The parameters for byte values read in this bit order, and whether the CRC bytes are swapped.

        Without a common pair of initial value and final XOR there is one entry with a final XOR of 0.
        """
        order = self.order ^ (0 if msb_first else 2)
        reflect_in, reflect_out, swapped = self.data_reversed == msb_first, order in (2, 3), order in (1, 2)
        zeros = bytes(LAST_BYTE + 1 - self.first_byte)

        def constant(init: int, final: int) -> int:
            plain = Crc16Params(self.poly, init, False, False, final)
            return plain.compute(zeros)  # the final XOR is the same in both directions for 0 and 0xFFFF

        found = [
            Crc16Params(self.poly, init, reflect_in, reflect_out, final)
            for init in (0x0000, 0xFFFF) for final in (0x0000, 0xFFFF) if constant(init, final) == self.constant
        ]
        if not found:
            init = self.constant
            for _ in range(8 * len(zeros)):  # run the CRC backwards
                init = (init ^ (1 << 16 | self.poly)) >> 1 if init & 1 else init >> 1
            found = [Crc16Params(self.poly, init, reflect_in, reflect_out, 0)]
        return found, swapped


def _common_divisor(words: Sequence[int]) -> int:
    return reduce(poly_gcd, (word ^ words[0] for word in words[1:]), 0)


def find_crc(blocks: Sequence[bytes]) -> list[CrcResult]:
    """All results that fit the most blocks. They differ only in the first covered byte.

    Give each block once. Few blocks, or many damaged ones, give an empty list.
    """
    if len(blocks) < _GROUP + 2:
        return []
    rng = random.Random(0)  # damaged blocks can come at regular distances
    groups = [rng.sample(range(len(blocks)), _GROUP) for _ in range(_GROUPS)]
    found: dict[tuple[int, int, bool, int], CrcResult] = {}
    for first in FIRST_BYTES:
        for data_reversed in (False, True):
            table = REVERSED if data_reversed else bytes(range(256))
            data = [int.from_bytes(block[first : LAST_BYTE + 1].translate(table), "big") << 16 for block in blocks]
            for order, arrange in enumerate(_ORDERS):
                words = [d | arrange(int.from_bytes(b[LAST_BYTE + 1 : LAST_BYTE + 3], "big"))
                         for d, b in zip(data, blocks)]
                tried = set()
                for group in groups:
                    divisor = _common_divisor([words[k] for k in group])
                    if divisor in tried or divisor.bit_length() != 17 or not divisor & 1:
                        continue
                    tried.add(divisor)
                    remainders = [poly_mod(word, divisor) for word in words]
                    constant = max(set(remainders), key=remainders.count)
                    result = CrcResult(divisor & 0xFFFF, first, data_reversed, order, constant,
                                       remainders.count(constant), len(blocks))
                    found[result.poly, first, data_reversed, order] = result
    most = max((result.good for result in found.values()), default=0)
    if most < _GROUP + 2:  # hardly more than the blocks it comes from
        return []
    best = [result for result in found.values() if result.good == most]
    return best if len({(r.poly, r.data_reversed, r.order) for r in best}) == 1 else []

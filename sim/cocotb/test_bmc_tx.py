# SPDX-License-Identifier: Apache-2.0
"""or25_bmc_tx against bmc_encode_bits and encode_preamble. specs/gateware.md section 2.3."""

from __future__ import annotations

import random

import cocotb
from or25_sim import run
from or25_tb import Bench, compare

from or25_ref import PREAMBLE_WAVEFORMS, PreambleType, bmc_encode_bits, encode_preamble

LATENCY = 1


class Stream:
    """Symbols for the module and the UIs that the model sends for them."""

    def __init__(self, rng: random.Random) -> None:
        self.rng = rng
        self.symbols: list[tuple[int, int, int, int]] = []
        self.uis: list[tuple[int]] = []
        self.level = 0

    def _symbol(self, raw: int, first: int, sym: int) -> None:
        # Between two symbols the other inputs have no meaning
        noise = (0, *(self.rng.getrandbits(n) for n in (1, 1, 2)))
        self.symbols += [(1, raw, first, sym), noise]

    def bit(self, bit: int) -> None:
        # sym_first and sym[1] have no meaning for a data bit
        self._symbol(0, self.rng.getrandbits(1), 2 * self.rng.getrandbits(1) + bit)
        uis, self.level = bmc_encode_bits([bit], self.level)
        self.uis += [(ui,) for ui in uis]

    def waveform(self, after_0: tuple[int, ...]) -> None:
        """8 UIs that are not in the model's table. The settings may hold any."""
        for i in range(0, 8, 2):
            self._symbol(1, int(i == 0), 2 * after_0[i] + after_0[i + 1])
        uis = [ui ^ self.level for ui in after_0]
        self.level = uis[-1]
        self.uis += [(ui,) for ui in uis]

    def preamble(self, ptype: PreambleType) -> None:
        uis, _ = encode_preamble(ptype, self.level)
        self.waveform(PREAMBLE_WAVEFORMS[ptype, 0])
        assert self.uis[-8:] == [(ui,) for ui in uis]

    def pause(self, cycles: int) -> None:
        for _ in range(cycles):
            self.symbols.append((0, *(self.rng.getrandbits(n) for n in (1, 1, 2))))
        self.uis += [(0,)] * cycles
        self.level = 0

    def cut_bit(self, bit: int) -> None:
        """A data bit whose second UI is replaced, because the next symbol comes at once."""
        self.symbols.append((1, 0, self.rng.getrandbits(1), 2 * self.rng.getrandbits(1) + bit))
        self.level ^= 1
        self.uis.append((self.level,))

    async def check(self, bench: Bench, what: str) -> None:
        self.pause(4)
        await bench.reset()
        valid, raw, first, sym = zip(*self.symbols)
        trace = await bench.run(
            {"sym_valid": valid, "sym_raw": raw, "sym_first": first, "sym": sym}
        )
        compare(trace, self.uis, LATENCY, what)


@cocotb.test()
async def registered_output(dut) -> None:
    await Bench(dut, ["tx_ui"]).check_registered(
        {"sym_valid": 1, "sym_raw": 1, "sym_first": 1, "sym": 2}
    )


@cocotb.test()
async def data_bits(dut) -> None:
    bench = Bench(dut, ["tx_ui"])
    rng = random.Random(1)
    # Every bit after every level: first bit after dark, then all pairs
    for bits in ([0], [1], [0, 0], [0, 1], [1, 0], [1, 1], rng.choices((0, 1), k=1000)):
        stream = Stream(rng)
        for bit in bits:
            stream.bit(bit)
        await stream.check(bench, f"bits {bits[:8]}")


@cocotb.test()
async def preambles(dut) -> None:
    """Each preamble after both levels, directly after dark, after data and after a preamble."""
    bench = Bench(dut, ["tx_ui"])
    rng = random.Random(2)
    stream = Stream(rng)
    cases = set()
    for ptype in [*PreambleType] * 8:
        for before in ("dark", "low", "high", "preamble"):
            if before == "dark":
                stream.pause(rng.randint(1, 5))
            elif before != "preamble":
                while stream.level != (before == "high"):
                    stream.bit(rng.getrandbits(1))
            cases.add((ptype, before, stream.level))
            stream.preamble(ptype)
            if rng.getrandbits(1):
                stream.bit(rng.getrandbits(1))
    assert {(p, level) for p, _, level in cases} == {(p, n) for p in PreambleType for n in (0, 1)}
    await stream.check(bench, "preambles")


@cocotb.test()
async def other_waveforms(dut) -> None:
    """The waveforms are settings of the modules above, so any 8 UIs can come."""
    bench = Bench(dut, ["tx_ui"])
    rng = random.Random(3)
    stream = Stream(rng)
    for _ in range(100):
        stream.waveform(tuple(rng.choices((0, 1), k=8)))
        for _ in range(rng.randrange(4)):
            stream.bit(rng.getrandbits(1))
    await stream.check(bench, "other waveforms")


@cocotb.test()
async def dark_when_idle(dut) -> None:
    """The light goes off after the last symbol, and the next symbol starts after a 0."""
    bench = Bench(dut, ["tx_ui"])
    rng = random.Random(4)
    stream = Stream(rng)
    last_levels = set()
    for _ in range(150):
        for _ in range(rng.randint(1, 4)):
            stream.bit(rng.getrandbits(1))
        last_levels.add(stream.level)
        stream.pause(rng.choice((1, 1, 2, 3, 20)))
    assert last_levels == {0, 1}
    await stream.check(bench, "pauses")


@cocotb.test()
async def symbol_replaces_the_second_ui(dut) -> None:
    """A symbol in the next cycle starts at once. The bit before it sends only its first UI, and
    that is the level the new symbol goes on from."""
    bench = Bench(dut, ["tx_ui"])
    rng = random.Random(6)
    stream = Stream(rng)
    for _ in range(300):
        for _ in range(8):
            (stream.cut_bit if rng.getrandbits(1) else stream.bit)(rng.getrandbits(1))
        stream.cut_bit(rng.getrandbits(1))
        stream.preamble(rng.choice([*PreambleType]))
        stream.pause(rng.randint(1, 3))
    await stream.check(bench, "cut symbols")


@cocotb.test()
async def reset_in_the_middle(dut) -> None:
    """A symbol that is cut by reset is not finished, and the next one starts after a 0."""
    bench = Bench(dut, ["tx_ui"])
    rng = random.Random(5)
    for cut in range(1, 14):
        stream = Stream(rng)
        stream.preamble(PreambleType.FRAME)
        stream.bit(0)
        stream.bit(0)
        stream.bit(1)
        stream.symbols, stream.uis = stream.symbols[:cut], stream.uis[:cut]
        valid, raw, first, sym = zip(*stream.symbols)
        await bench.reset()
        trace = await bench.run(
            {"sym_valid": valid, "sym_raw": raw, "sym_first": first, "sym": sym}
        )
        assert trace == stream.uis
        stream = Stream(rng)
        if cut % 2:
            # No symbol in cycle 0: the second half of the old one must not appear
            stream.pause(3)
        stream.bit(cut & 1)
        stream.preamble(PreambleType.BLOCK)
        await stream.check(bench, f"after a reset in cycle {cut}")


def test_bmc_tx() -> None:
    run("or25_bmc_tx", __file__)

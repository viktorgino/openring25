# SPDX-License-Identifier: Apache-2.0
"""or25_preamble against match_preamble on the last 9 UIs. specs/gateware.md section 2.2."""

from __future__ import annotations

import random
from collections.abc import Iterator

import cocotb
from or25_sim import run
from or25_stim import (
    MODEL_TO_PORT,
    PRE_ALT,
    PRE_BLOCK,
    PRE_FRAME,
    PRE_NONE,
    encode_frames,
    random_frame,
)
from or25_tb import Bench, compare, measure_latency

from or25_ref import PREAMBLE_WAVEFORMS, PreambleType, match_preamble

OUTPUTS = ("out_n", "out_ui", "out_pre0", "out_pre1")
MAX_LATENCY = 4
Ui = tuple[int, ...]


def to_byte(uis: Ui) -> int:
    """The first UI is the most significant bit, specs/gateware.md section 1, rule 8."""
    return int("".join(map(str, uis)), 2)


def to_uis(byte: int) -> Ui:
    return tuple(int(bit) for bit in f"{byte:08b}")


MODEL_SETTINGS = tuple(
    to_byte(PREAMBLE_WAVEFORMS[ptype, 0])
    for ptype in (PreambleType.BLOCK, PreambleType.FRAME, PreambleType.ALT)
)


def find_type(window: Ui, settings: tuple[int, int, int]) -> int:
    """Type of the preamble in 9 UIs. The model answers when the settings are its own."""
    if settings == MODEL_SETTINGS:
        ptype = match_preamble(window[1:], prev_ui=window[0])
        return PRE_NONE if ptype is None else MODEL_TO_PORT[ptype]
    after_0 = to_byte(tuple(ui ^ window[0] for ui in window[1:]))
    return next((t for t, s in enumerate(settings, PRE_BLOCK) if s == after_0), PRE_NONE)


def model_outputs(cycles: list[Ui], settings: tuple[int, int, int]) -> list[tuple]:
    history: Ui = ()
    rows = []
    for uis in cycles:
        types = [PRE_NONE, PRE_NONE]
        for i, ui in enumerate(uis):
            history = (*history, ui)[-9:]
            if len(history) == 9:
                types[i] = find_type(history, settings)
        rows.append((len(uis), pack(uis), *types))
    return rows


def pack(uis: Ui) -> int:
    return sum(ui << i for i, ui in enumerate(uis))


def split(uis: Ui, sizes: Iterator[int]) -> list[Ui]:
    """Distribute UIs over cycles with 0, 1 or 2 UIs each."""
    cycles, position = [], 0
    while position < len(uis):
        size = next(sizes)
        cycles.append(tuple(uis[position : position + size]))
        position += size
    return cycles


def random_sizes(rng: random.Random, weights: tuple[int, int, int] = (1, 2, 1)) -> Iterator[int]:
    while True:
        yield from rng.choices((0, 1, 2), weights, k=100)


async def check(
    bench: Bench, cycles: list[Ui], what: str, settings: tuple[int, int, int] = MODEL_SETTINGS
) -> list[tuple]:
    """Reset, play the cycles, compare all outputs. Returns the expected outputs."""
    assert cycles[0], "the result for cycle 0 marks the latency"
    await bench.reset(
        cfg_pre_block=settings[0], cfg_pre_frame=settings[1], cfg_pre_alt=settings[2]
    )
    trace = await bench.run({
        "in_n": [len(uis) for uis in cycles],
        "in_ui": [pack(uis) for uis in cycles],
    })
    latency = measure_latency(trace, lambda row: row[0] != 0, MAX_LATENCY)
    expected = model_outputs(cycles, settings)
    compare(trace, expected, latency, f"{what}, settings {settings}")
    return expected


@cocotb.test()
async def registered_outputs(dut) -> None:
    # in_n = 3 is not allowed, so only its lowest bit moves
    await Bench(dut, OUTPUTS).check_registered(
        {"in_n": 1, "in_ui": 1}, cfg_pre_block=0xE8, cfg_pre_frame=0xE2, cfg_pre_alt=0xE4
    )


@cocotb.test()
async def every_alignment(dut) -> None:
    """Each preamble, in both polarities, over every pattern of 1 and 2 UIs per cycle, with and
    without empty cycles between them."""

    def patterns(length: int) -> Iterator[tuple[int, ...]]:
        if length <= 0:
            yield ()
            return
        for size in (1, 2):
            for rest in patterns(length - size):
                yield (size, *rest)

    bench = Bench(dut, OUTPUTS)
    rng = random.Random(1)
    for (ptype, prev_ui), waveform in PREAMBLE_WAVEFORMS.items():
        cycles: list[Ui] = [(rng.getrandbits(1),), (rng.getrandbits(1),)]
        starts = []
        for pattern in patterns(9):
            for empty in (False, True):
                sizes = [s for size in pattern for s in ((0, size) if empty else (size,))]
                # A pattern of 10 UIs ends one UI after the preamble
                uis = (prev_ui, *waveform, rng.getrandbits(1))[: sum(sizes)]
                starts.append(len(cycles))
                cycles += split(uis, iter(sizes))
        expected = await check(bench, cycles, f"{ptype.name} after {prev_ui}")
        # Every single pattern must have ended in a match in its last cycle
        port = MODEL_TO_PORT[ptype]
        ends = [end - 1 for end in (*starts[1:], len(cycles))]
        slots = [expected[end][2:].index(port) for end in ends if port in expected[end][2:]]
        assert len(slots) == len(starts)
        assert {0, 1} == set(slots)


@cocotb.test()
async def nothing_before_nine_uis(dut) -> None:
    """A preamble in the first 8 UIs has no UI before it, so there is no match."""
    bench = Bench(dut, OUTPUTS)
    rng = random.Random(2)
    for (ptype, prev_ui), waveform in PREAMBLE_WAVEFORMS.items():
        port = MODEL_TO_PORT[ptype]
        for sizes in ((1,) * 9, (2,) * 5, (1, 2, 2, 2, 2), (2, 1, 0, 1, 2, 2, 1)):
            # Leave the UI that would complete the match in front of the reset
            await check(bench, [(1 - prev_ui,)] * 9 + [(prev_ui,)] * 9, "before a reset")
            expected = await check(bench, split(waveform, iter(sizes)), "first 8 UIs")
            assert all(row[2:] == (0, 0) for row in expected)
            # The first 5 UIs of a preamble before the reset do not count either
            await check(bench, [(ui,) for ui in (prev_ui, *waveform)[:6]], "cut preamble")
            await check(bench, split(waveform[5:] + (1, 0) * 5, iter([1, 2] * 9)), "rest of it")
            expected = await check(bench, split((prev_ui, *waveform), iter(sizes)), "first 9 UIs")
            assert port in expected[-1][2:]
        # Settings that start with zeros could match an empty history
        for shift in range(1, 8):
            setting = to_byte(waveform) >> shift
            settings = (setting, setting ^ 0xFF, 0x55)
            cycles = split(to_uis(setting)[shift:] + (1, 0) * 8, random_sizes(rng, (0, 1, 1)))
            await check(bench, cycles, "settings with leading zeros", settings)


@cocotb.test()
async def changed_settings(dut) -> None:
    """The waveforms come from the settings, and the first of two equal settings wins."""
    bench = Bench(dut, OUTPUTS)
    rng = random.Random(3)
    a, b, c = 0xE1, 0x9C, 0x3A
    groups = [(a, a, b), (b, a, a), (a, b, a), (a, a, a), (c, b, a), (0x00, 0xFF, 0x80)]
    groups += [tuple(rng.randrange(256) for _ in range(3)) for _ in range(10)]
    groups += [MODEL_SETTINGS[1:] + MODEL_SETTINGS[:1], MODEL_SETTINGS]
    for settings in groups:
        uis = [0, 1]
        for _ in range(60):
            level = uis[-1]
            uis += [ui ^ level for ui in to_uis(rng.choice(settings))]
            uis += rng.choices((0, 1), k=rng.randrange(4))
        cycles = [(uis[0],), *split(tuple(uis[1:]), random_sizes(rng))]
        expected = await check(bench, cycles, "changed settings", settings)
        found = {t for row in expected for t in row[2:]} - {PRE_NONE}
        # Of equal settings, only the first can be reported
        assert found == {PRE_BLOCK + settings.index(s) for s in settings}


@cocotb.test()
async def received_frames(dut) -> None:
    """In valid frames each preamble is found once and nothing else is found."""
    bench = Bench(dut, OUTPUTS)
    rng = random.Random(4)
    types = [PRE_BLOCK, PRE_FRAME, PRE_ALT, PRE_FRAME, PRE_FRAME, PRE_BLOCK]
    for level in (0, 1):
        uis = [1 - level, level]
        uis += encode_frames([random_frame(rng, t) for t in types], prev_ui=level)
        cycles = [(uis[0],), *split(tuple(uis[1:]), random_sizes(rng, (1, 40, 1)))]
        expected = await check(bench, cycles, "frames")
        assert [t for row in expected for t in row[2:] if t] == types


@cocotb.test()
async def random_streams(dut) -> None:
    """Mixtures of whole and damaged preambles and random UIs."""
    bench = Bench(dut, OUTPUTS)
    rng = random.Random(5)
    waveforms = list(PREAMBLE_WAVEFORMS.values())
    for _ in range(4):
        uis: list[int] = []
        while len(uis) < 5000:
            waveform = list(rng.choice(waveforms))
            damage = rng.randrange(3)
            if damage == 1:
                waveform[rng.randrange(8)] ^= 1
            elif damage == 2:
                del waveform[rng.randrange(8)]
            uis += waveform + rng.choices((0, 1), k=rng.randrange(6))
        cycles = [(uis[0],), *split(tuple(uis[1:]), random_sizes(rng))]
        expected = await check(bench, cycles, "random stream")
        found = {(slot, t) for row in expected for slot, t in enumerate(row[2:]) if t}
        assert len(found) == 6, "each type at the first and at the second UI"


def test_preamble() -> None:
    run("or25_preamble", __file__)

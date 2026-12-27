# SPDX-License-Identifier: Apache-2.0
"""or25_rx_io, or25_tx_io and or25_clk. specs/gateware.md sections 2.6 and 2.7."""

from __future__ import annotations

import random
from collections.abc import Sequence

import cocotb
from cocotb.simtime import get_sim_time
from cocotb.triggers import RisingEdge, Timer, ValueChange
from or25_sim import run

QUARTER_UI_PS = 5000  # one sample
LONGEST_DELAY_UIS = 8
LONGEST_TX_DELAY_UIS = 4  # of tx_ui, of the whole bypass, and until a new mode counts
DARK, BYPASS, TRANSMIT, DARK_3 = range(4)  # mode
REF_PERIODS_PS = {"48 kHz": 40690, "44.1 kHz": 44288}  # 512 fs, clocking_cdr.md section 2.2


def signal(length: int, seed: int) -> list[int]:
    """Random levels, then single pulses of one step, both ways and at each step within a UI."""
    levels = random.Random(seed).choices((0, 1), k=length)
    for idle in (0, 1):
        for position in range(4):
            levels += [idle] * (20 + position) + [1 - idle] + [idle] * (23 - position)
    return levels


def constant_delay(sent: Sequence[int], got: Sequence, longest: int) -> int:
    """Find the one delay at which every value arrives once and in order."""
    matches = [
        delay
        for delay in range(longest + 1)
        if list(got[longest:]) == list(sent[longest - delay : len(sent) - delay])
    ]
    assert len(matches) == 1, f"no single delay from 0 to {longest} steps fits, found {matches}"
    return matches[0]


async def quarter_ui(dut, step: int) -> None:
    """Advance to the middle of the next quarter UI, with the clock edges that lie at its start.

    Both clocks change together, as at the outputs of the PLL.
    """
    await Timer(QUARTER_UI_PS // 2, "ps")
    if step % 2 == 0:
        dut.clk_sys.value = int(step % 4 == 0)
        dut.clk_fast.value = 1
    else:
        dut.clk_fast.value = 0
    await Timer(QUARTER_UI_PS - QUARTER_UI_PS // 2, "ps")


@cocotb.test()
async def rx_every_sample_once_and_in_order(dut) -> None:
    """Change the pin in the middle between two samples. Then rx_q, pin_test and the pairs for
    the bypass must hold exactly one sample of every level."""
    pin = signal(6000, seed=1)
    samples: list[str] = []
    copy: list[str] = []
    pairs: list[str] = []
    for step, level in enumerate(pin):
        dut.pin_rx.value = level
        await quarter_ui(dut, step)
        # rx_q changes only with clk_sys, so all four looks at it in a cycle must agree
        rx_q = str(dut.rx_q.value)
        if step % 4 == 0:
            samples += rx_q
        assert rx_q == "".join(samples[-4:]), "rx_q changed between two edges of clk_sys"
        copy.append(str(dut.pin_test.value))
        pair = str(dut.fast_rise.value) + str(dut.fast_fall.value)
        if step % 2 == 0:
            pairs += pair
        assert pair == "".join(pairs[-2:]), "a pair changed between two edges of clk_fast"
    sent = [str(level) for level in pin]
    longest = 4 * LONGEST_DELAY_UIS
    # Position k of samples appears in step k or up to three steps before it
    constant_delay(sent, samples, longest)
    constant_delay(sent, copy, longest)
    constant_delay(sent, pairs, longest)


async def steps(dut, count: int, mode=None, **sources) -> list[str]:
    """Advance from the start of a clk_sys cycle, with inputs that change just after its rising
    edge, as registers do. Returns the levels of the pin. sources may be lists of one value per
    step. Then tx_ui changes in every fourth step, and the pairs in every second one."""
    pin = []
    for step in range(count):
        await quarter_ui(dut, step)
        pin.append(str(dut.pin_tx.value))
        if step == 0 and mode is not None:
            dut.mode.value = mode
        for name, value in sources.items():
            if step % (4 if name == "tx_ui" else 2) == 0:
                getattr(dut, name).value = value[step] if isinstance(value, list) else value
    return pin


async def light(pin, changes: list[str]) -> None:
    """Note every change of a pin, however short."""
    edge = ValueChange(pin)
    while True:
        await edge
        changes.append(f"{pin.value} at {get_sim_time('ns')} ns")


@cocotb.test()
async def tx_dark_from_time_0(dut) -> None:
    """Must run first. The pin is dark before the first clock edge and before any input has a
    value, and it stays dark in the modes 0 and 3 with unknown inputs."""
    assert get_sim_time() == 0
    await Timer(1, "ps")
    assert str(dut.pin_tx.value) == "0", "not dark at time 0"
    changes: list[str] = []
    watch = cocotb.start_soon(light(dut.pin_tx, changes))
    await Timer(1, "us")
    unknown = {name: "X" for name in ("tx_ui", "fast_rise", "fast_fall")}
    dut.mode.value = DARK
    await steps(dut, 400, **unknown)
    for mode in (DARK_3, DARK, DARK_3):
        # Unknown levels must not wait somewhere until the mode changes, and neither must light
        await steps(dut, 100, mode, **unknown)
        await steps(dut, 100, **{name: 1 for name in unknown})
    watch.cancel()
    assert str(dut.pin_tx.value) == "0" and not changes, f"changes of the pin: {changes[:5]}"


@cocotb.test()
async def tx_constant_delay(dut) -> None:
    """Each UI leaves the pin once, two periods of clk_fast long, and always equally late. The
    samples of the receiver do not matter."""
    uis = signal(2000, seed=2)
    # The value is applied in the middle of its first quarter, after pin_tx was read
    sent = [level for level in uis for _ in range(4)]
    noise = random.Random(3).choices((0, 1), k=len(sent))
    pin = await steps(dut, len(sent), TRANSMIT, tx_ui=sent, fast_rise=noise, fast_fall=noise[::-1])
    delay = constant_delay([str(level) for level in sent], pin, 4 * LONGEST_TX_DELAY_UIS)
    assert delay % 2 == 0, "pin_tx does not change with the rising edge of clk_fast"


@cocotb.test()
async def tx_bypass_repeats_the_pairs(dut) -> None:
    """Both samples of each pair, in the right order. tx_ui does not matter."""
    samples = signal(8000, seed=4)
    rise = [samples[step // 2 * 2] for step in range(len(samples))]
    fall = [samples[step // 2 * 2 + 1] for step in range(len(samples))]
    noise = random.Random(5).choices((0, 1), k=len(samples))
    pin = await steps(dut, len(samples), BYPASS, fast_rise=rise, fast_fall=fall, tx_ui=noise)
    constant_delay([str(level) for level in samples], pin, 4 * LONGEST_TX_DELAY_UIS)


@cocotb.test()
async def tx_mode_changes(dut) -> None:
    """Every change of the mode counts within 4 UIs, and light comes only from a source that the
    old or the new mode selects."""
    names = {BYPASS: ("fast_rise", "fast_fall"), TRANSMIT: ("tx_ui",)}
    limit = 4 * LONGEST_TX_DELAY_UIS
    for old in range(4):
        for new in range(4):
            for lit in (BYPASS, TRANSMIT):
                levels = {name: int(m == lit) for m, group in names.items() for name in group}
                before, after = str(int(old == lit)), str(int(new == lit))
                await steps(dut, 2 * limit, old, **levels)
                changes: list[str] = []
                watch = cocotb.start_soon(light(dut.pin_tx, changes))
                pin = await steps(dut, 40, new)
                watch.cancel()
                what = f"mode {old} to {new}, light from mode {lit}"
                # The first look comes before the change
                assert pin[0] == before, f"{what}: {pin}"
                assert set(pin[limit + 1 :]) == {after}, f"{what}: {pin}"
                assert pin == sorted(pin, reverse=before > after), f"{what}: {pin}"
                if before == after == "0":
                    assert not changes, f"{what}: {changes}"
    # Data on both sources. The pin follows the new one from 4 UIs after the change on.
    rng = random.Random(6)
    for old, new in ((DARK, BYPASS), (DARK, TRANSMIT), (BYPASS, TRANSMIT), (TRANSMIT, BYPASS)):
        sources = {name: rng.choices((0, 1), k=400) for group in names.values() for name in group}
        sources["tx_ui"] = [sources["tx_ui"][step // 4 * 4] for step in range(400)]
        for name in names[BYPASS]:
            sources[name] = [sources[name][step // 2 * 2] for step in range(400)]
        await steps(dut, 2 * limit, old, **{name: 0 for name in sources})
        pin = await steps(dut, 400, new, **sources)
        sent = sources["tx_ui"] if new == TRANSMIT else [
            sources[names[BYPASS][step % 2]][step] for step in range(400)
        ]
        constant_delay([str(level) for level in sent[limit:]], pin[limit:], limit)


@cocotb.test()
async def loop_bypass_from_pin_to_pin(dut) -> None:
    """The transmitter pin repeats every sample of the receiver pin at most 4 UIs later."""
    dut.mode.value = DARK
    dut.tx_ui.value = 1
    dut.pin_rx.value = 1
    for mode, name in ((DARK, "dark"), (BYPASS, "bypass"), (DARK_3, "dark"), (BYPASS, "bypass")):
        for step in range(40):
            await quarter_ui(dut, step)
            if step == 0:
                dut.mode.value = mode
        sent, got = signal(6000, seed=7 + mode), []
        for step, level in enumerate(sent):
            # As in rx_every_sample_once_and_in_order
            dut.pin_rx.value = level
            await quarter_ui(dut, step)
            got.append(str(dut.pin_tx.value))
        if name == "dark":
            assert set(got) == {"0"}
        else:
            constant_delay([str(level) for level in sent], got, 4 * LONGEST_TX_DELAY_UIS)


async def reference(dut, period_ps: int, cycles: int) -> None:
    for _ in range(cycles):
        dut.clk_ref.value = 1
        await Timer(period_ps // 2, "ps")
        dut.clk_ref.value = 0
        await Timer(period_ps - period_ps // 2, "ps")


async def record_edges(signal, times: list[int]) -> None:
    edge = RisingEdge(signal)
    while True:
        await edge
        times.append(get_sim_time("ps"))


@cocotb.test()
async def clk_ratio_and_lock(dut) -> None:
    """2048 fs and 1024 fs from 512 fs, with aligned edges, and lock only with a reference."""
    dut.clk_ref.value = 0
    await Timer(3, "us")
    assert dut.pll_lock.value == 0, "locked without a reference"
    for name, period_ps in REF_PERIODS_PS.items():
        await reference(dut, period_ps, 100)
        assert dut.pll_lock.value == 1, f"{name}: no lock"
        fast: list[int] = []
        slow: list[int] = []
        tasks = [
            cocotb.start_soon(record_edges(dut.clk_fast, fast)),
            cocotb.start_soon(record_edges(dut.clk_sys, slow)),
        ]
        start = get_sim_time("ps")
        await reference(dut, period_ps, 100)
        for task in tasks:
            task.cancel()
        # The edges at the start and at the end may or may not be in the list
        inside = [t for t in fast if start < t < get_sim_time("ps")]
        assert len(inside) == 400 - 1, f"{name}: {len(inside)} edges of clk_fast"
        gaps = {b - a for a, b in zip(inside, inside[1:])}
        assert all(abs(gap - period_ps / 4) <= 2 for gap in gaps), f"{name}: {gaps}"
        both = [k for k, t in enumerate(inside) if t in set(slow)]
        assert len(both) in (199, 200), f"{name}: clk_sys has no edge at every other clk_fast edge"
        assert {b - a for a, b in zip(both, both[1:])} == {2}
        assert len([t for t in slow if start < t < get_sim_time("ps")]) == len(both)
        await Timer(5, "us")
        assert dut.pll_lock.value == 0, f"{name}: still locked after the reference stopped"


def test_rx_io() -> None:
    run("or25_rx_io", __file__, prefix="rx_")


def test_tx_io() -> None:
    run("or25_tx_io", __file__, prefix="tx_")


def test_bypass() -> None:
    run("or25_bypass", __file__, prefix="loop_")


def test_clk() -> None:
    run("or25_clk", __file__, prefix="clk_")

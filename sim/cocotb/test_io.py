# SPDX-License-Identifier: Apache-2.0
"""or25_rx_io, or25_tx_io and or25_clk. specs/gateware.md section 2.6."""

from __future__ import annotations

import random
from collections.abc import Sequence

import cocotb
from cocotb.simtime import get_sim_time
from cocotb.triggers import RisingEdge, Timer
from or25_sim import run

QUARTER_UI_PS = 5000  # one sample
LONGEST_DELAY_UIS = 8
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
    """Change the pin in the middle between two samples. Then rx_q and pin_test must hold exactly
    one sample of every level."""
    pin = signal(6000, seed=1)
    samples: list[str] = []
    copy: list[str] = []
    for step, level in enumerate(pin):
        dut.pin_rx.value = level
        await quarter_ui(dut, step)
        # rx_q changes only with clk_sys, so all four looks at it in a cycle must agree
        rx_q = str(dut.rx_q.value)
        if step % 4 == 0:
            samples += rx_q
        assert rx_q == "".join(samples[-4:]), "rx_q changed between two edges of clk_sys"
        copy.append(str(dut.pin_test.value))
    sent = [str(level) for level in pin]
    longest = 4 * LONGEST_DELAY_UIS
    # Position k of samples appears in step k or up to three steps before it
    constant_delay(sent, samples, longest)
    constant_delay(sent, copy, longest)


@cocotb.test()
async def tx_constant_delay(dut) -> None:
    """Each UI leaves the pin once, two periods of clk_fast long, and always equally late."""
    uis = signal(2000, seed=2)
    pin: list[str] = []
    for ui, level in enumerate(uis):
        for quarter in range(4):
            await quarter_ui(dut, quarter)
            if quarter == 0:
                # A register on clk_sys changes just after the edge, never before it
                dut.tx_ui.value = level
            pin.append(str(dut.pin_tx.value))
    # The value was applied in the middle of its first quarter, after pin_tx was read
    sent = [str(level) for level in uis for _ in range(4)]
    delay = constant_delay(sent, pin, 4 * LONGEST_DELAY_UIS)
    assert delay % 2 == 0, "pin_tx does not change with the rising edge of clk_fast"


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


def test_clk() -> None:
    run("or25_clk", __file__, prefix="clk_")

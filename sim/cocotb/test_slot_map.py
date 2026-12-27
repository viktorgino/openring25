# SPDX-License-Identifier: Apache-2.0
"""or25_slot_map, specs/gateware.md section 5.8."""

from __future__ import annotations

import random

import cocotb
from cocotb.triggers import FallingEdge
from or25_host import CLK_HOST_FAST_PS, CLK_HOST_SLOW_PS, start_clock
from or25_sim import run

CLK_SYS_48K_PS, CLK_SYS_44K1_PS = 20_346, 22_144


async def check_all(dut, rng: random.Random, words: list[int]) -> None:
    """Asks for a new slot in every cycle, in both directions at the same time."""
    asked = None
    for _ in range(40):
        await FallingEdge(dut.clk)
        if asked is not None:
            for entry, first_word, slot in ((dut.rx_entry, 0, asked[0]), (dut.tx_entry, 2, asked[1])):
                want = words[first_word + slot // 4] >> 8 * (slot % 4) & 0xFF
                assert int(entry.value) == want, f"slot {slot} of words {first_word} and {first_word + 1}"
        asked = rng.randrange(8), rng.randrange(8)
        dut.rx_slot.value, dut.tx_slot.value = asked


@cocotb.test()
async def words_from_the_host_reach_the_ring_side(dut) -> None:
    """0 after configuration, then each word alone. A write changes nothing else."""
    rng = random.Random(1)
    words = [0] * 4
    dut.wr.value = 0
    dut.wr_addr.value = 0
    dut.wr_data.value = 0
    clocks = [start_clock(dut.wr_clk, CLK_HOST_FAST_PS), start_clock(dut.clk, CLK_SYS_48K_PS)]
    await check_all(dut, rng, words)
    for periods in ((CLK_HOST_FAST_PS, CLK_SYS_44K1_PS), (CLK_HOST_SLOW_PS, CLK_SYS_48K_PS)):
        for clock in clocks:
            clock.stop()
        clocks = [start_clock(dut.wr_clk, periods[0]), start_clock(dut.clk, periods[1])]
        for _ in range(40):
            await FallingEdge(dut.wr_clk)
            address, word, write = rng.randrange(4), rng.getrandbits(32), rng.random() < 0.8
            dut.wr.value = write
            dut.wr_addr.value = address
            dut.wr_data.value = word
            if write:
                words[address] = word
            await FallingEdge(dut.wr_clk)
            dut.wr.value = 0
            dut.wr_addr.value = rng.randrange(4)
            dut.wr_data.value = rng.getrandbits(32)
            await FallingEdge(dut.clk)
            await check_all(dut, rng, words)


def test_slot_map() -> None:
    run("or25_slot_map", __file__)

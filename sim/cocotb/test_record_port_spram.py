# SPDX-License-Identifier: Apache-2.0
"""or25_record_port with SPRAM, hdl/or25_tb_record_port.sv. specs/gateware.md section 6.3.

It has room for 16384 words, too many to fill at the speed of the host. test_record_fifo.py fills
the same memory, and test_record_port.py tests what happens when a port is full."""

from __future__ import annotations

import cocotb
from cocotb.triggers import FallingEdge, Timer
from or25_sim import run
from test_record_port import CLOCKS, WRITE_SPACE, Port


@cocotb.test()
@cocotb.parametrize(clocks=CLOCKS)
async def records_and_reads_at_random_from_spram(dut, clocks: tuple[int, int]) -> None:
    """Records at the fastest rate and slowly, while the host reads. Nothing gets lost."""
    port = Port(dut, *clocks, seed=11)
    await port.start()
    rng = port.rng
    for round_number in range(6):

        async def writer() -> None:
            for _ in range(rng.randrange(4, 10)):
                length = rng.choice((0, 1, 2, 16, rng.randrange(60)))
                await port.write(length, slowly=round_number % 2 == 0, abort=rng.random() < 0.15)

        writing = cocotb.start_soon(writer())
        while not writing.done():
            await Timer(rng.randrange(1, 3_000_000), "ps")
            await port.read(rng.choice((1, 3, 17, 80)))
        await port.quiet_level()
        if round_number % 2 == 1:
            await port.drain()
    port.check_history()
    assert all(r.kept for r in port.done) and len(port.done) >= 20


@cocotb.test()
@cocotb.parametrize(clocks=CLOCKS)
async def reset_empties_the_port_with_spram(dut, clocks: tuple[int, int]) -> None:
    """Also while words are on their way through the crossing."""
    port = Port(dut, *clocks, seed=12)
    await port.start()
    rng = port.rng
    for _ in range(12):
        for _ in range(rng.randrange(1, 4)):
            await port.write(rng.randrange(20))
        await port.read(rng.randrange(8))
        for _ in range(rng.randrange(6)):
            await port.strobe("rec_valid", rec_data=rng.getrandbits(32))
            await port.space(WRITE_SPACE)
        await port.reset()
        for _ in range(30):
            await FallingEdge(dut.clk)
            assert int(dut.level.value) == int(dut.word.value) == 0, "words from before the reset"
        port.done.clear()
        port.taken.clear()
        port.exact.clear()
        port.drops = 0
        for length in (rng.randrange(20), rng.randrange(20)):
            await port.write(length)
        await port.drain()
        port.check_history()
        assert all(r.kept for r in port.done) and len(port.done) == 2


def test_record_port_spram() -> None:
    run("or25_tb_record_port_spram", __file__)

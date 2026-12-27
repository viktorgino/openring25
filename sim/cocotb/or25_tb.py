# SPDX-License-Identifier: Apache-2.0
"""Helpers for tests of modules with one clock, following the cycle rules of specs/gateware.md.

Inputs change and outputs are read at the falling edge. So the inputs of cycle k are stable at
rising edge k, and trace[k] is what the module shows just after edge k.
"""

from __future__ import annotations

import random
from collections.abc import Callable, Mapping, Sequence

from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, RisingEdge, Timer

CLK_NS = 20
Trace = list[tuple[int, ...]]


def values(handles: Sequence) -> tuple[int, ...]:
    """Read signals as unsigned integers. Fails on X and Z."""
    return tuple(int(h.value) for h in handles)


class Bench:
    """Drives a module from lists of input values and records its outputs."""

    def __init__(self, dut, outputs: Sequence[str]) -> None:
        self.dut = dut
        self.outputs = [getattr(dut, name) for name in outputs]
        self.edge = FallingEdge(dut.clk)
        dut.rst.value = 1
        Clock(dut.clk, CLK_NS, "ns").start(start_high=False)

    async def reset(self, cycles: int = 1, **settings: int) -> None:
        """Hold rst for some cycles, change settings, and check that all outputs are idle.

        The other inputs keep the values they had before, which must not matter.
        """
        self.dut.rst.value = 1
        for name, value in settings.items():
            getattr(self.dut, name).value = value
        for _ in range(cycles):
            await RisingEdge(self.dut.clk)
            await self.edge
            idle = values(self.outputs)
            assert not any(idle), f"outputs in reset: {idle}"

    async def run(self, inputs: Mapping[str, Sequence[int]]) -> Trace:
        """Release rst and apply one value of every input per cycle, from the next cycle on."""
        length = len(next(iter(inputs.values())))
        changes: list[list] = [[] for _ in range(length)]
        for name, column in inputs.items():
            assert len(column) == length, name
            handle, last = getattr(self.dut, name), None
            for cycle, value in enumerate(column):
                if value != last:
                    changes[cycle].append((handle, value))
                    last = value
        self.dut.rst.value = 0
        trace: Trace = []
        for change in changes:
            for handle, value in change:
                handle.value = value
            await self.edge
            trace.append(values(self.outputs))
        return trace

    async def check_registered(self, widths: Mapping[str, int], **settings: int) -> None:
        """Outputs must not move when inputs change between two rising clock edges."""
        rng = random.Random(1)
        await self.reset(**settings)
        for _ in range(300):
            before = values(self.outputs)
            for name, width in widths.items():
                getattr(self.dut, name).value = rng.getrandbits(width)
            self.dut.rst.value = 0
            await Timer(CLK_NS // 4, "ns")
            assert values(self.outputs) == before, "an output follows an input without a register"
            await self.edge


def measure_latency(trace: Trace, is_result: Callable[[tuple[int, ...]], bool], limit: int) -> int:
    """Return L of an output whose result for cycle 0 is recognisable."""
    first = next((k for k, row in enumerate(trace) if is_result(row)), None)
    assert first is not None, "no result at all"
    assert first + 1 <= limit, f"latency {first + 1} is above the limit of {limit}"
    return first + 1


def compare(trace: Trace, expected: Trace, latency: int, what: str) -> None:
    """Compare a trace that starts at cycle 0 with the results per cycle."""
    delay = latency - 1
    idle = (0,) * len(trace[0])
    shifted = [idle] * delay + expected[: len(trace) - delay]
    assert len(shifted) == len(trace)
    if trace != shifted:
        bad = next(k for k, (a, b) in enumerate(zip(trace, shifted)) if a != b)
        raise AssertionError(
            f"{what}: cycle {bad - delay}: got {trace[bad]}, expected {shifted[bad]}, "
            f"before it {trace[max(0, bad - 4) : bad]}"
        )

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
BATCH = 64  # cycles that hdl/or25_batch.sv plays at once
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


def _remember(cache: dict, key, value) -> None:
    """Most rows come again soon. The limit keeps the memory small."""
    if len(cache) >= 20000:
        cache.clear()
    cache[key] = value


class Fields(dict[str, int]):
    """Names and widths of the signals that a wrapper joins to one vector, the first on top."""

    def __init__(self, **widths: int) -> None:
        super().__init__(widths)
        self.width = sum(widths.values())
        self._slices: list[slice] = []
        position = 0
        for width in widths.values():
            self._slices.append(slice(position, position + width))
            position += width
        self._packed: dict[tuple[int, ...], str] = {}
        self._unpacked: dict[str, tuple[int, ...]] = {}

    def pack(self, row: tuple[int, ...]) -> str:
        bits = self._packed.get(row)
        if bits is None:
            assert len(row) == len(self)
            bits = "".join(f"{value:0{width}b}" for value, width in zip(row, self.values()))
            assert len(bits) == self.width, f"value out of range in {row}"
            _remember(self._packed, row, bits)
        return bits

    def unpack(self, bits: str) -> tuple[int, ...]:
        """Fails on X and Z."""
        row = self._unpacked.get(bits)
        if row is None:
            assert set(bits) <= {"0", "1"}, ", ".join(
                f"{name} = {bits[field]}" for name, field in zip(self, self._slices)
            )
            row = tuple([int(bits[field], 2) for field in self._slices])
            _remember(self._unpacked, bits, row)
        return row


class BatchBench:
    """Bench for a module in a wrapper with hdl/or25_batch.sv.

    The cycles are the same as in Bench, but the inputs are rows with one value per field.
    """

    def __init__(self, dut, inputs: Fields, outputs: Fields) -> None:
        self.dut, self.batch = dut, dut.batch
        self.inputs, self.outputs = inputs, outputs
        self.started = False
        dut.rst.value = 1

    def _play(self, rows: Sequence[tuple[int, ...]]) -> None:
        self.batch.play.value = int("".join(self.inputs.pack(row) for row in reversed(rows)), 2)

    def _now(self) -> tuple[int, ...]:
        return self.outputs.unpack(str(self.batch.out.value))

    async def reset(self, cycles: int = 1, **settings: int) -> None:
        """Hold rst for some cycles, change settings, and check that all outputs are idle.

        The other inputs have some value, which must not matter.
        """
        if not self.started:
            # Python acts just after a falling edge, when the wrapper has read the outputs
            await FallingEdge(self.batch.clk)
            await Timer(CLK_NS // 8, "ns")
            self._play([tuple(0 for _ in self.inputs)] * BATCH)
            self.started = True
        self.dut.rst.value = 1
        for name, value in settings.items():
            getattr(self.dut, name).value = value
        for _ in range(cycles):
            await Timer(CLK_NS, "ns")
            assert not any(self._now()), f"outputs in reset: {self._now()}"

    async def run(self, rows: Sequence[tuple[int, ...]]) -> Trace:
        """Release rst and apply one row of inputs per cycle. Call it once after each reset."""
        assert self.dut.rst.value == 1
        self.dut.rst.value = 0
        trace: Trace = []
        width = self.outputs.width
        unpack = self.outputs.unpack
        for start in range(0, len(rows), BATCH):
            batch = list(rows[start : start + BATCH])
            used = len(batch)
            self._play(batch + batch[-1:] * (BATCH - used))
            await Timer(used * CLK_NS, "ns")
            record = str(self.batch.record.value)
            trace += [
                unpack(record[position - width : position])
                for position in range(len(record), len(record) - used * width, -width)
            ]
        return trace

    async def check_registered(
        self, widths: Mapping[str, int], first: Sequence[tuple[int, ...]] = (), **settings: int
    ) -> None:
        """Outputs must not move when inputs change between two rising clock edges.

        widths: how many bits of each input may move. The others stay 0.
        first: rows to play before that, to give registers without a reset a value.
        """
        assert set(widths) <= set(self.inputs)
        rng = random.Random(1)
        await self.reset(**settings)
        await self.run(first)
        for _ in range(300):
            before = self._now()
            row = tuple(rng.getrandbits(widths[n]) if n in widths else 0 for n in self.inputs)
            self._play([row] * BATCH)
            await Timer(CLK_NS // 4, "ns")
            assert self._now() == before, "an output follows an input without a register"
            await Timer(CLK_NS - CLK_NS // 4, "ns")


def measure_latency(trace: Trace, is_result: Callable[[tuple[int, ...]], bool], limit: int) -> int:
    """Return L of an output whose result for cycle 0 is recognisable."""
    first = next((k for k, row in enumerate(trace) if is_result(row)), None)
    assert first is not None, "no result at all"
    assert first + 1 <= limit, f"latency {first + 1} is above the limit of {limit}"
    return first + 1


def compare(trace: Trace, expected: Sequence[tuple], latency: int, what: str) -> None:
    """Compare a trace that starts at cycle 0 with the results per cycle.

    None in an expected row stands for an undefined value.
    """
    delay = latency - 1
    idle = (0,) * len(trace[0])
    shifted = [idle] * delay + list(expected[: len(trace) - delay])
    assert len(shifted) == len(trace)

    def fits(got: tuple[int, ...], want: tuple) -> bool:
        return got == want or all(w is None or g == w for g, w in zip(got, want))

    bad = next((k for k, (a, b) in enumerate(zip(trace, shifted)) if not fits(a, b)), None)
    if bad is not None:
        raise AssertionError(
            f"{what}: cycle {bad - delay}: got {trace[bad]}, expected {shifted[bad]}, "
            f"before it {trace[max(0, bad - 4) : bad]}"
        )

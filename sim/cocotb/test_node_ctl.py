# SPDX-License-Identifier: Apache-2.0
"""or25_node_ctl, hdl/or25_tb_node_ctl.sv. specs/gateware.md section 8.1."""

from __future__ import annotations

import random
from dataclasses import dataclass
from itertools import pairwise

import cocotb
from cocotb.triggers import FallingEdge, Timer, ValueChange
from cocotb.utils import get_sim_time
from or25_host import start_clock
from or25_sim import run

from or25_ref import FRAME_UIS

CLK_PS = 20_346
OFF, BYPASS, SLAVE, MASTER = range(4)  # run_role
DARK, REPEAT, SEND = range(3)  # tx_mode

# "At the start of a frame": at most this many cycles before the one with ui_cnt = 0
BORDER = 4
MARGIN = 16  # cycles for registers, on top of limits in frames
NEW_STATE = 2 * FRAME_UIS + MARGIN
# 2 frames with light and 16 without it, counted at the borders of the frames or in between
LIGHT_ON = (FRAME_UIS, 3 * FRAME_UIS + MARGIN)
LIGHT_OFF = (15 * FRAME_UIS, 17 * FRAME_UIS + MARGIN)

STEADY = {DARK: (DARK, 0, 0), REPEAT: (REPEAT, 0, 0), SEND: (SEND, 1, 0)}  # of a slave
SENDING = (SEND, 0, 1)  # a master


@dataclass(frozen=True)
class Row:
    """The outputs from this time on."""

    time: int
    mode: int
    forward: int
    master: int
    ui_cnt: int

    def outputs(self) -> tuple[int, int, int]:
        return self.mode, self.forward, self.master


class NodeBench:
    def __init__(self, dut, seed: int) -> None:
        self.dut = dut
        self.rng = random.Random(seed)
        self.rows: list[Row] = []
        self.inputs: list[tuple[int, dict[str, int]]] = []
        self.now = {"run_role": OFF, "run_wake": 0, "light": 0, "settled": 0, "loop_ready": 0}
        self.latency = 0  # of tx_ui in the frame generator
        self.jumped = False

    async def start(self, **inputs: int) -> None:
        dut = self.dut
        dut.rst.value = 1
        dut.jump.value = dut.jump_to.value = 0
        self.set(**inputs)
        start_clock(dut.clk, CLK_PS)
        for _ in range(3):
            await FallingEdge(dut.clk)
        self._note()
        for name in ("tx_mode", "forward_en", "master_en"):
            cocotb.start_soon(self._watch(getattr(dut, name)))
            cocotb.start_soon(self._never(getattr(dut, f"off_{name}")))
        role = self.now["run_role"]
        self.set(run_role=MASTER)
        await self.reset()
        while not int(dut.tx_ui.value):  # a frame begins with light
            await FallingEdge(dut.clk)
            assert get_sim_time("ps") - self.inputs[0][0] < NEW_STATE * CLK_PS, "a master does not send"
        self.latency = int(dut.ui_cnt.value)
        self.set(run_role=role)
        await self.reset()

    async def reset(self) -> None:
        dut = self.dut
        await FallingEdge(dut.clk)
        dut.rst.value = 1
        await FallingEdge(dut.clk)
        assert int(dut.tx_mode.value) == int(dut.forward_en.value) == int(dut.master_en.value) == 0
        await FallingEdge(dut.clk)
        dut.rst.value = 0
        self.rows.clear()
        self.inputs.clear()
        self._note()
        self.inputs.append((get_sim_time("ps"), dict(self.now)))

    def set(self, **inputs: int) -> None:
        self.now |= inputs
        self.inputs.append((get_sim_time("ps"), dict(self.now)))
        for name, value in self.now.items():
            getattr(self.dut, name).value = value

    def _note(self) -> None:
        dut = self.dut
        row = Row(
            get_sim_time("ps"), int(dut.tx_mode.value), int(dut.forward_en.value),
            int(dut.master_en.value), int(dut.ui_cnt.value),
        )
        if self.rows and self.rows[-1].time == row.time:
            self.rows.pop()
        self.rows.append(row)

    async def _watch(self, handle) -> None:
        change = ValueChange(handle)
        while True:
            await change
            await Timer(1, "ps")
            self._note()

    async def _never(self, handle) -> None:
        change = ValueChange(handle)
        while True:
            # A register can change twice at one edge. Only the value that stays counts.
            await Timer(1, "ps")
            assert int(handle.value) == 0, f"{handle._name} with ALLOW_TX = 0"
            await change

    async def cycles(self, count: int) -> None:
        await Timer(count * CLK_PS - CLK_PS // 2, "ps")
        await FallingEdge(self.dut.clk)

    async def frames(self, count: float) -> None:
        await self.cycles(int(count * FRAME_UIS))

    async def jump(self) -> None:
        """What an alignment of the local frame counter does."""
        self.jumped = True
        self.dut.jump.value = 1
        self.dut.jump_to.value = self.rng.randrange(FRAME_UIS)
        await FallingEdge(self.dut.clk)
        self.dut.jump.value = 0

    def outputs(self) -> tuple[int, int, int]:
        return self.rows[-1].outputs()

    def since(self, time: int) -> list[Row]:
        """The outputs at some time, and all changes after it."""
        last = max(k for k, row in enumerate(self.rows) if row.time <= time)
        return self.rows[last:]

    # ---- Rules for any time ----
    def check_rules(self) -> None:
        end = get_sim_time("ps")
        for before, row in pairwise(self.rows):
            assert not (row.forward and row.master), "both are asked to send"
            assert row.mode <= SEND
            if row.mode == SEND and before.mode != SEND:
                # Not later than the first UI, and not long before it. ui_cnt has moved on by 1.
                border = (row.ui_cnt + BORDER) % FRAME_UIS
                assert border <= BORDER + self.latency, f"tx_mode = 2 at ui_cnt = {row.ui_cnt}"
                assert row.forward or row.master
        # An enable without tx_mode = 2 is only for the next frame
        waiting = None
        longest = (2 if self.jumped else 1) * FRAME_UIS + 2 * BORDER
        for row in [*self.rows, Row(end, *self.outputs(), 0)]:
            idle = row.mode != SEND and (row.forward or row.master)
            if waiting is not None:
                assert row.time - waiting <= longest * CLK_PS, "an enable stays on without sending"
            waiting = (row.time if waiting is None else waiting) if idle else None
        self._check_roles(end)
        self._check_reasons()

    def _check_roles(self, end: int) -> None:
        """2 frames after a change of the role, only states of the new role are left."""
        allowed = {
            OFF: {STEADY[DARK]},
            BYPASS: {STEADY[DARK], STEADY[REPEAT]},
            # With the enable for the next frame already set
            SLAVE: {*STEADY.values(), (DARK, 1, 0), (REPEAT, 1, 0)},
            MASTER: {SENDING},
        }
        begins = [(t, i["run_role"]) for t, i in self.inputs]
        changes = [begins[0], *(b for a, b in pairwise(begins) if a[1] != b[1]), (end, None)]
        wait = NEW_STATE + (FRAME_UIS if self.jumped else 0)
        for (begin, role), (until, _) in pairwise(changes):
            begin += wait * CLK_PS
            if begin < until:
                got = {row.outputs() for row in self.since(begin) if row.time < until}
                assert got <= allowed[role], f"role {role}: {got}"

    def _check_reasons(self) -> None:
        """A slave starts to forward, and any node starts its bypass, only for a reason that was
        there not long before."""

        def recent(time: int, frames: int, reason) -> bool:
            begin = time - (frames * FRAME_UIS + MARGIN) * CLK_PS
            ends = [t for t, _ in self.inputs[1:]] + [time + 1]
            return any(t <= time and e > begin and reason(i) for (t, i), e in zip(self.inputs, ends))

        for before, row in pairwise(self.rows):
            if row.mode == REPEAT != before.mode:
                assert recent(row.time, 18, lambda i: i["light"]), "bypass without light"
            if row.forward > before.forward:
                assert recent(row.time, 2, lambda i: i["run_role"] == SLAVE), "forward in another role"
                assert recent(row.time, 2, lambda i: i["run_wake"] or i["settled"] and i["loop_ready"]), (
                    "forward before the clock has settled"
                )
            if row.master > before.master:
                assert recent(row.time, 2, lambda i: i["run_role"] == MASTER)

    async def expect(self, modes: tuple[int, ...], within: tuple[int, int], what: str, frames: int = 2) -> None:
        """The outputs settle in the last of these modes and pass through the others in this
        order. within: earliest and latest cycle of the last change after now."""
        begin = get_sim_time("ps")
        await self.cycles(within[1] + frames * FRAME_UIS)
        rows = self.since(begin)
        got = [rows[0].mode]
        for row in rows[1:]:
            got += [row.mode] if row.mode != got[-1] else []
        assert tuple(got) == modes, f"{what}: tx_mode went through {got}, expected {modes}"
        want = SENDING if self.now["run_role"] == MASTER else STEADY[modes[-1]]
        assert self.outputs() == want, f"{what}: ends with {self.outputs()}"
        if len(modes) > 1:
            arrived = next(r for r in rows[::-1] if r.mode != modes[-1])
            arrived = next(r.time for r in rows if r.time > arrived.time)
            late = (arrived - begin) // CLK_PS
            assert within[0] <= late <= within[1], f"{what}: after {late} cycles, expected {within}"
            assert rows[-1].time - begin <= (within[1] + BORDER) * CLK_PS


SOON = (0, NEW_STATE)
STAY = (0, 0)


@cocotb.test()
async def rows_of_the_table(dut) -> None:
    """Every state and every arrow, one input at a time."""
    bench = NodeBench(dut, 1)
    await bench.start()

    async def step(modes: tuple[int, ...], within: tuple[int, int] = SOON, frames: int = 2, **inputs: int) -> None:
        await bench.cycles(bench.rng.randrange(1, FRAME_UIS))
        bench.set(**inputs)
        await bench.expect(modes, within, f"{inputs} with {bench.now}", frames)

    # Off: nothing makes it send
    await step((DARK,), STAY)
    await step((DARK,), STAY, run_wake=1, settled=1, loop_ready=1, light=1)
    await step((DARK,), STAY, run_wake=0, settled=0, loop_ready=0, light=0, frames=18)
    # Bypass: follows the light
    await step((DARK,), STAY, run_role=BYPASS)
    await step((DARK,), STAY, run_wake=1, settled=1, loop_ready=1)
    await step((DARK, REPEAT), LIGHT_ON, light=1)
    await step((REPEAT, DARK), LIGHT_OFF, light=0)
    # Slave without light: dark, whatever the clock does
    await step((DARK,), STAY, run_wake=0, run_role=SLAVE)
    await step((DARK,), STAY, settled=0, loop_ready=0)
    # Light opens the bypass, and the clock loop has to be ready in both ways
    await step((DARK, REPEAT), LIGHT_ON, light=1)
    await step((REPEAT,), STAY, settled=1)
    await step((REPEAT,), STAY, settled=0, loop_ready=1)
    await step((REPEAT, SEND), settled=1)
    # Not back to bypass after a loss of lock, and dark only without light
    await step((SEND,), STAY, settled=0)
    await step((SEND,), STAY, loop_ready=0)
    await step((SEND, DARK), LIGHT_OFF, light=0)
    # From the bypass to dark
    await step((DARK, REPEAT), LIGHT_ON, light=1)
    await step((REPEAT, DARK), LIGHT_OFF, light=0)
    # A slave that wakes the ring does not wait for anything
    await step((DARK, SEND), run_wake=1)
    await step((SEND,), STAY, light=1)
    await step((SEND,), STAY, light=0, frames=20)
    await step((SEND, DARK), run_wake=0)
    await step((DARK, REPEAT), LIGHT_ON, light=1)
    await step((REPEAT, SEND), run_wake=1)
    await step((SEND,), STAY, run_wake=0)
    # Light with a clock that is ready: through the bypass
    await step((SEND, DARK), LIGHT_OFF, light=0)
    await step((DARK,), STAY, settled=1, loop_ready=1)
    await step((DARK, REPEAT, SEND), (LIGHT_ON[0], LIGHT_ON[1] + FRAME_UIS), light=1)
    # Off, and master: sends without light and without a clock loop
    await step((SEND, DARK), run_role=OFF)
    await step((DARK, SEND), run_role=MASTER)
    await step((SEND,), STAY, settled=0, loop_ready=0, light=0, frames=20)
    await step((SEND,), STAY, run_wake=1, light=1)
    await step((SEND, DARK), run_role=OFF)
    bench.check_rules()


@cocotb.test()
async def pulses_of_the_light(dut) -> None:
    """Pulses of less than a frame, and gaps of up to 14 frames, change nothing. They do not add
    up either."""
    bench = NodeBench(dut, 2)
    await bench.start(run_role=BYPASS)
    rng = bench.rng
    await bench.frames(2)
    for length in (1, 10, 500, 1000, 1000, 1000, 1000):
        bench.set(light=1)
        await bench.cycles(length)
        bench.set(light=0)
        await bench.cycles(rng.randrange(1100, 3000))
        assert len(bench.rows) == 1, f"tx_mode changed after light for {length} cycles"

    async def flicker(level: int) -> None:
        """A short pulse of the other level in each of 20 frames, somewhere in the frame."""
        for _ in range(20):
            before = rng.randrange(1, FRAME_UIS - 20)
            await bench.cycles(before)
            bench.set(light=1 - level)
            await bench.cycles(10)
            bench.set(light=level)
            await bench.cycles(FRAME_UIS - 10 - before)

    await flicker(0)
    assert len(bench.rows) == 1, "tx_mode changed after short pulses"
    bench.set(light=1)
    await bench.expect((DARK, REPEAT), LIGHT_ON, "light")
    changes = len(bench.rows)
    await flicker(1)
    assert len(bench.rows) == changes, "tx_mode changed after short gaps"
    for gap, light in ((14, 3), (14, 3), (1, 1.5), (5, 2.5), (8, 2.5), (0.01, 0.5), (13.9, 3)):
        bench.set(light=0)
        await bench.frames(gap)
        bench.set(light=1)
        await bench.frames(light)
        assert len(bench.rows) == changes, f"tx_mode changed after {gap} dark frames"
    bench.check_rules()


@cocotb.test()
async def every_change_of_the_role(dut) -> None:
    """All 12 changes from a settled state, at any position in the frame. A node that becomes a
    slave begins as one: it does not go on sending because it was a master."""
    bench = NodeBench(dut, 3)
    await bench.start(light=1)
    await bench.frames(4)
    final = {OFF: (DARK, 0, 0), BYPASS: (REPEAT, 0, 0), SLAVE: (REPEAT, 0, 0), MASTER: SENDING}
    pairs = [(a, b) for a in range(4) for b in range(4) if a != b]
    for number, (old, new) in enumerate(pairs * 2):
        ready = number // len(pairs)
        bench.set(run_role=old, settled=ready, loop_ready=ready)
        await bench.frames(4)
        await bench.cycles(bench.rng.randrange(1, FRAME_UIS))
        bench.set(run_role=new)
        begin = get_sim_time("ps")
        await bench.frames(5)
        want = STEADY[SEND] if new == SLAVE and ready else final[new]
        assert bench.outputs() == want, f"role {old} to {new}: {bench.outputs()}"
        # A slave opens its bypass first, and then needs the next border
        limit = NEW_STATE + (2 * FRAME_UIS if new == SLAVE else 0)
        assert bench.rows[-1].time - begin <= limit * CLK_PS, f"role {old} to {new} is slow"
        if new == SLAVE and not ready:
            assert not any(r.forward for r in bench.since(begin)[1:]), "forward without a settled clock"
    bench.check_rules()


@cocotb.test()
async def anything_at_any_time(dut) -> None:
    """Random inputs, resets and jumps of ui_cnt, checked against the rules for any time."""
    bench = NodeBench(dut, 4)
    await bench.start()
    rng = bench.rng
    sent = 0
    for _ in range(11):
        bench.jumped = False
        for _ in range(35):
            name = rng.choice(("run_role", "run_role", "run_wake", "light", "settled", "loop_ready"))
            if name == "run_role":
                bench.set(run_role=rng.choice((OFF, BYPASS, SLAVE, SLAVE, MASTER)))
            else:
                bench.set(**{name: 1 - bench.now[name]})
            if rng.random() < 0.08:
                await bench.jump()
            await bench.cycles(rng.choice((1, 2, *(rng.randrange(1, most) for most in (300, 2000, 4000)))))
        bench.check_rules()
        sent += sum(b.mode == SEND != a.mode for a, b in pairwise(bench.rows))
        await bench.reset()
        # After a reset the light has to be there for two frames again
        if bench.now["run_role"] == BYPASS:
            await bench.cycles(FRAME_UIS - 50)
            assert bench.outputs() == (DARK, 0, 0)
    assert sent > 25


def test_node_ctl() -> None:
    run("or25_tb_node_ctl", __file__)

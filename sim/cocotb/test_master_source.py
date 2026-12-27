# SPDX-License-Identifier: Apache-2.0
"""or25_master_source with the real or25_tx_frame, hdl/or25_tb_master_source.sv, decoded by the
reference model. specs/gateware.md section 8.2."""

from __future__ import annotations

import random
from dataclasses import dataclass

import cocotb
from cocotb.triggers import FallingEdge, Timer
from or25_host import start_clock
from or25_sim import run
from or25_stim import MODEL_TO_PORT, PRE_BLOCK, PRE_FRAME, make_frame

from or25_ref import FRAME_UIS, FrameWireProfile, Or25Frame, Or25FrameLockFsm, Or25TestPattern

CLK_PS = 20_346
GROUP = 16
OPEN_BD = 4  # as long as the ring is not known to be closed
PAYLOAD = 60  # bytes 61 and 62 are the control bytes, and 0
LONGEST_LATENCY = 5  # 4 of tx_ui, and one for the register that collects the UIs
# lock_stable is no run_ input, so a frame must follow it. Around the tick both values are right.
STABLE_MARGIN = 4


@dataclass
class Frame:
    """What the inputs are for the frame that begins with one tick."""

    payload: bytes
    mask: bytes
    insert: bytes
    en: int = 1
    pattern: bytes | None = None  # sent in place of the payload

    def sent_bytes(self) -> bytes:
        mixed = (p & ~m | i & m for p, m, i in zip(self.pattern or self.payload, self.mask, self.insert))
        return bytes(b & 0xFF for b in mixed) + bytes(2)


def random_frame(rng: random.Random, en: int = 1) -> Frame:
    payload = rng.choice((rng.randbytes(PAYLOAD), rng.randbytes(PAYLOAD), bytes(PAYLOAD)))
    mask = bytes(rng.choice((0, 0, 255, 255, rng.randrange(256))) for _ in range(62))
    return Frame(payload, mask, rng.randbytes(62), en)


class MasterBench:
    """Plays a list of frames. Inputs have a value for each cycle, so that the frames can be
    checked afterwards against what was present at their ticks."""

    def __init__(self, dut, seed: int) -> None:
        self.dut = dut
        self.rng = random.Random(seed)
        self.latency = 0

    async def start(self) -> None:
        dut = self.dut
        dut.rst.value = 1
        dut.jump.value = dut.jump_to.value = 0
        dut.en.value = dut.lock_stable.value = dut.run_bd.value = dut.run_pattern.value = 0
        start_clock(dut.clk, CLK_PS)
        for _ in range(4):
            await FallingEdge(dut.clk)

    async def play(
        self,
        frames: list[Frame],
        bd: list[tuple[int, int]],
        stable: list[tuple[int, int]],
        jumps: dict[int, tuple[int, int]] | None = None,
    ) -> list[Or25Frame | None]:
        """bd, stable: values with the cycle from which on they are present, the first at 0.
        jumps: number of a frame, and from where to where ui_cnt jumps in it. Returns the
        frames that no jump has cut short, or None for a dark one."""
        dut, rng = self.dut, self.rng
        jumps = jumps or {}
        ticks, whole, changes = [], [], {}

        def at(when: int, **inputs: int) -> None:
            changes.setdefault(when, {}).update(inputs)

        # The reset ends with ui_cnt = 0. Go on from there to shortly before the first frame.
        at(0, en=0, jump=1, jump_to=FRAME_UIS - 24)
        at(1, jump=0)
        cycle = 25

        for number, frame in enumerate(frames):
            ticks.append(cycle)
            whole.append(number not in jumps)
            begin = cycle - rng.randrange(1, 15)
            data = {
                "next_payload": int.from_bytes(frame.payload, "big"),
                "next_mask": int.from_bytes(frame.mask, "big"),
                "next_insert": int.from_bytes(frame.insert, "big"),
            }
            at(begin, **data)
            at(cycle - rng.randrange(1, 15), en=frame.en, run_pattern=int(frame.pattern is not None))
            if number in jumps:
                source, target = jumps[number]
                at(cycle + source, jump=1, jump_to=target)
                at(cycle + source + 1, jump=0)
                cycle += source + 1 + (FRAME_UIS - target) % FRAME_UIS
            else:
                cycle += FRAME_UIS
        for when, value in bd:
            at(when, run_bd=value)
        for when, value in stable:
            at(when, lock_stable=value)

        uis = await self._run(changes, cycle)
        if not self.latency:
            first = next(tick for tick, frame in zip(ticks, frames) if frame.en)
            self.latency = uis.index(1) - first
            assert 1 <= self.latency <= LONGEST_LATENCY
        self.uis = uis[self.latency :]
        results = []
        for number, (tick, frame) in enumerate(zip(ticks, frames)):
            if not whole[number]:
                continue
            got = self.uis[tick : tick + FRAME_UIS]
            if not frame.en:
                assert not any(got), f"light in the dark frame {number}"
                results.append(None)
                continue
            level = self.uis[tick - 1]
            decoded, parity_ok, _ = Or25Frame.decode_uis(got, level, profile=FrameWireProfile())
            assert parity_ok
            want = make_frame(
                MODEL_TO_PORT[decoded.preamble], decoded.boundary_descriptor, frame.sent_bytes(), 0
            )
            assert decoded == want, f"frame {number}: {decoded}, expected {want}"
            allowed = self._descriptors(tick, bd, stable)
            assert decoded.boundary_descriptor in allowed, f"frame {number}: descriptor not in {allowed}"
            results.append(decoded)
        return results

    async def _run(self, changes: dict[int, dict[str, int]], cycles: int) -> list[int]:
        """Release the reset and return the UIs of all cycles, and some more."""
        dut = self.dut
        reads = {FRAME_UIS * (n + 1) for n in range(cycles // FRAME_UIS + 1)}
        uis: list[int] = []
        now = 0
        dut.rst.value = 0
        for when in sorted(reads | set(changes)):
            if when > now:
                await Timer((when - now) * CLK_PS - CLK_PS // 4, "ps")
                await FallingEdge(dut.clk)
                now = when
            for name, value in changes.get(when, {}).items():
                getattr(dut, name).value = value
            if when in reads:
                uis += [int(ui) for ui in str(dut.sent.value)]
                assert int(dut.status.value) == 0
        await Timer(CLK_PS, "ps")
        await FallingEdge(dut.clk)
        dut.rst.value = 1
        await Timer(2 * CLK_PS, "ps")
        assert int(dut.tx_ui.value) == 0
        await FallingEdge(dut.clk)
        return uis

    @staticmethod
    def _descriptors(tick: int, bd: list[tuple[int, int]], stable: list[tuple[int, int]]) -> set[int]:
        def present(values: list[tuple[int, int]], since: int, until: int) -> set[int]:
            ends = [when for when, _ in values[1:]] + [1 << 40]
            return {v for (when, v), end in zip(values, ends) if when <= until and end > since}

        # A run_ setting may take 2 frames, and until then each bit can be the old or the new one
        numbers = {0}
        settings = present(bd, tick - 2 * FRAME_UIS, tick)
        for bit in range(4):
            numbers = {n | v & 1 << bit for n in numbers for v in settings}
        closed = {n if n >= 6 else OPEN_BD for n in numbers}
        result = set()
        for value in present(stable, tick - STABLE_MARGIN, tick):
            result |= closed if value else {OPEN_BD}
        return result


def types(frames: list[Or25Frame | None]) -> list[int]:
    return [MODEL_TO_PORT[f.preamble] if f else 0 for f in frames]


def groups(count: int) -> list[int]:
    return [PRE_FRAME if n % GROUP else PRE_BLOCK for n in range(count)]


@cocotb.test()
async def payload_descriptor_and_groups(dut) -> None:
    """A run with changing settings, checked frame by frame and by the model's receiver."""
    bench = MasterBench(dut, 1)
    await bench.start()
    rng = bench.rng
    frames = [random_frame(rng) for _ in range(70)]
    cycles = len(frames) * FRAME_UIS
    bd = [(0, 9)] + [(when + rng.randrange(1000), rng.randrange(16)) for when in range(4000, cycles, 4500)]
    stable = [(0, 0)] + [(when + rng.randrange(1500), n % 2) for n, when in enumerate(range(3000, cycles, 2500), 1)]
    sent = await bench.play(frames, bd, stable)
    assert types(sent) == groups(len(frames))
    assert len({f.boundary_descriptor for f in sent}) > 4
    received = Or25FrameLockFsm().push_uis([0] + bench.uis)
    assert all(r.preamble_ok and r.bmc_ok and r.parity_ok for r in received)
    assert [r.frame for r in received][:66] == sent[3:69]


@cocotb.test()
async def every_descriptor(dut) -> None:
    """Values below 6 are sent as 4, and all are while the lock is not stable."""
    bench = MasterBench(dut, 2)
    await bench.start()
    for value in range(16):
        # The descriptor is there from the start. The lock comes for the third and fourth frame.
        frames = [random_frame(bench.rng) for _ in range(5)]
        lock = [(0, 0), (FRAME_UIS + 50, 1), (3 * FRAME_UIS + 900, 0)]
        sent = await bench.play(frames, [(0, value)], lock)
        closed = value if value >= 6 else OPEN_BD
        assert [f.boundary_descriptor for f in sent] == [OPEN_BD, OPEN_BD, closed, closed, OPEN_BD]


@cocotb.test()
async def groups_start_with_en(dut) -> None:
    """After dark frames the next one is the first of a group, wherever the group before ended."""
    bench = MasterBench(dut, 3)
    await bench.start()
    enables = []
    for dark, lit in ((2, 5), (1, 1), (1, 17), (3, 16), (1, 15), (2, 3)):
        enables += [0] * dark + [1] * lit
    frames = [random_frame(bench.rng, en) for en in enables]
    sent = await bench.play(frames, [(0, 15)], [(0, 1)])
    want, position = [], 0
    for en in enables:
        want += groups(GROUP)[position % GROUP : position % GROUP + 1] if en else [0]
        position = position + 1 if en else 0
    assert types(sent) == want


@cocotb.test()
async def pattern_in_place_of_the_payload(dut) -> None:
    """The pattern begins anew with en, and goes on in frames that do not show it."""
    bench = MasterBench(dut, 5)
    await bench.start()
    rng = bench.rng
    frames = []
    for dark, shown in ((1, "1111111111"), (2, "0"), (1, "0010110111"), (1, "1")):
        frames += [random_frame(rng, 0) for _ in range(dark)]
        source = Or25TestPattern()
        for show in shown:
            frame = random_frame(rng)
            data = source.next_bytes(PAYLOAD)
            frame.pattern = data if show == "1" else None
            frames.append(frame)
    frames[2].mask = frames[3].mask = bytes(62)  # nothing but the pattern
    await bench.play(frames, [(0, 9)], [(0, 1)])


@cocotb.test()
async def jumps_and_resets(dut) -> None:
    """After a jump of ui_cnt the next frame is right again, also if the jump leads to its start.
    The contract does not say whether a frame that was cut short counts for the group, so both
    are allowed. A reset starts a new group."""
    bench = MasterBench(dut, 4)
    await bench.start()
    rng = bench.rng
    jumps = {2: (500, 1000), 4: (30, 700), 6: (1000, 3), 9: (400, 400)}
    jumps |= {12: (700, 0), 15: (8, 0), 17: (1022, 0), 20: (5, 1016)}
    frames = [random_frame(rng) for _ in range(45)]
    sent = await bench.play(frames, [(0, 7)], [(0, 1)], jumps)
    possible = {0}
    numbers = [n for n in range(len(frames)) if n not in jumps]
    before = -1
    for number, kind in zip(numbers, types(sent), strict=True):
        cut = number - before - 1
        possible = {p + extra for p in possible for extra in range(cut + 1)}
        possible = {p + 1 for p in possible if groups(GROUP)[p % GROUP] == kind}
        assert possible, f"frame {number}: wrong place in the group"
        before = number
    for count in (3, 17, 2):
        sent = await bench.play([random_frame(rng) for _ in range(count)], [(0, 6)], [(0, 1)])
        assert types(sent) == groups(count)


def test_master_source() -> None:
    run("or25_tb_master_source", __file__)

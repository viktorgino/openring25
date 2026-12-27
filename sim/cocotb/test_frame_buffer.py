# SPDX-License-Identifier: Apache-2.0
"""or25_frame_buffer against Or25FrameBuffer. specs/gateware.md section 5.1.

If a frame_end and a tick are close together, either order is allowed, and the held boundary
descriptor may change at the same time. The check therefore follows several copies of the model,
one for each allowed order and value, and drops those that do not fit the outputs.
"""

from __future__ import annotations

import copy
import pickle
import random
from collections.abc import Callable
from dataclasses import dataclass, field

import cocotb
from or25_channels import RESET, Played, Player, Timeline, drive_bd, ticks_of, ui_counts
from or25_sim import run

from or25_ref import BD_MIN, FRAME_UIS, SHARED_PAYLOAD_BYTES, Or25FrameBuffer

INPUTS = {
    "rst": 1, "byte_valid": 1, "byte_idx": 6, "byte_data": 8, "frame_end": 1, "frame_bmc_ok": 1,
    "frame_parity_ok": 1, "lost": 1, "bd_valid": 1, "bd": 4, "ui_cnt": 10, "rd_idx": 6,
}
OUTPUTS = {"rd_data": 8, "rd_active": 1, "underflow": 1, "overflow": 1}
LIMIT = 8  # cycles until a frame_end or a tick has taken effect
MONITOR = 2  # cycles until the ring monitor has answered a frame_end


@dataclass(frozen=True)
class Push:
    cycle: int  # of frame_end
    payload: bytes | None


@dataclass
class Seen:
    """What a check has met, to prove that a test reaches the cases it is meant for."""

    underflows: int = 0
    overflows: int = 0
    active: int = 0
    silent: int = 0
    distances: set[int] = field(default_factory=set)
    underflow_distances: set[int] = field(default_factory=set)
    overflow_distances: set[int] = field(default_factory=set)


class Reception:
    """Frames as or25_frame_lock and or25_ring_monitor deliver them."""

    def __init__(self, rng: random.Random, player: Player, length: int, reset: int = RESET) -> None:
        self.rng = rng
        self.player = player
        self.stimulus = player.stimulus(length)
        self.length = length
        self.end = reset + 20  # cycle of the last frame_end
        self.pushes: list[Push] = []
        self.bd = Timeline(None)
        self.lost: list[int] = []

    def frame(
        self, end: int, bd: int, *, errors: str = "", lost: int | None = None, monitor: int = MONITOR
    ) -> None:
        """A frame that fills the time from the last frame_end to this one.

        errors: "b" for a line code and "p" for a parity error. lost: cycle of a loss of lock, which
        ends the frame if it is not after its end.
        """
        rng = self.rng
        payload = rng.randbytes(SHARED_PAYLOAD_BYTES)
        data = bytes([bd]) + payload + rng.randbytes(3)
        start, length = self.end, end - self.end
        self.end = end
        for number, value in enumerate(data):
            cycle = start + (16 * (number + 1) * length) // FRAME_UIS
            if lost is not None and cycle > lost:
                break
            self.stimulus.pulse(cycle, byte_valid=1, byte_idx=number, byte_data=value)
        else:
            self.stimulus.pulse(
                end, frame_end=1, frame_bmc_ok=int("b" not in errors), frame_parity_ok=int(not errors)
            )
            self.pushes.append(Push(end, None if errors else payload))
            if not errors:
                self.bd.set(end + monitor, bd)
        if lost is not None:
            self.stimulus.pulse(lost, lost=1)
            self.bd.set(lost + monitor, None)
            self.lost.append(lost)
            self.end = max(self.end, lost)

    async def check(self, counts: list[int] | None = None, reset: int = RESET) -> Seen:
        counts = counts or ui_counts(self.length)
        drive_bd(self.stimulus, self.bd)
        self.stimulus.column("ui_cnt", counts)
        # Numbers without a byte come up as often as three others
        numbers = [*range(64)] + [0, 61, 62, 63] * 2
        wanted = self.rng.choices(numbers, k=self.length)
        self.stimulus.column("rd_idx", wanted)
        played = await self.player.play(self.stimulus)
        played.check_idle(*OUTPUTS, first=reset - RESET, last=reset)
        return check(played, wanted, ticks_of(counts, reset), self.pushes, self.bd, reset)


def bytes_read(played: Played, data: list[int], wanted: list[int], first: int, last: int) -> dict[int, int]:
    """Return number -> value of all bytes that came out after the cycles first to last."""
    found: dict[int, int] = {}
    for cycle in range(first, last + 1):
        number = wanted[cycle - 1]  # latency 2
        if found.setdefault(number, data[cycle]) != data[cycle]:
            raise AssertionError(
                f"byte {number} is {data[cycle]:02x} after cycle {cycle}, and was {found[number]:02x} before"
            )
    return found


def check(
    played: Played, wanted: list[int], ticks: list[int], pushes: list[Push], bd: Timeline, reset: int = RESET
) -> Seen:
    seen = Seen()
    data = played.column("rd_data")
    active = played.column("rd_active")
    pulses = {name: [c for c in played.cycles(name) if c >= reset] for name in ("underflow", "overflow")}
    unexplained = {name: set(cycles) for name, cycles in pulses.items()}
    models = [Or25FrameBuffer()]

    def observed(name: str, cycle: int) -> int:
        """Number of pulses that the event of this cycle can have caused."""
        near = {c for c in unexplained[name] if cycle <= c <= cycle + LIMIT}
        unexplained[name] -= near
        return len(near)

    def step(model: Or25FrameBuffer, action: Callable) -> tuple[Or25FrameBuffer, object, int, int]:
        after = copy.deepcopy(model)
        result = action(after)
        return (
            after, result, after.underflow_count - model.underflow_count,
            after.overflow_count - model.overflow_count,
        )

    # Ticks and frame ends in order, those that lie close together in one group
    waiting = sorted([(tick, None) for tick in ticks] + [(p.cycle, p) for p in pushes], key=lambda e: e[0])
    groups: list[list] = []
    for event in waiting:
        if event[0] + LIMIT + 1 >= len(played.rows):
            continue  # its result is not in the trace
        if groups and event[0] - groups[-1][-1][0] <= LIMIT:
            groups[-1].append(event)
        else:
            groups.append([event])
    tick_after = dict(zip(ticks, [*ticks[1:], len(played.rows)]))

    for group in groups:
        kinds = [push is None for _, push in group]
        assert kinds in ([True], [False], [True, False], [False, True]), "bad test: events too close"
        tick = next((cycle for cycle, push in group if push is None), None)
        push = next((push for _, push in group if push is not None), None)
        got_push = got_tick = None
        if push is not None:
            got_push = observed("overflow", push.cycle)
            held_after = bd.within(push.cycle + MONITOR, push.cycle + LIMIT)
        if tick is not None:
            got_tick = observed("underflow", tick)
            held = bd.within(tick, tick + LIMIT)
            steady = active[tick + LIMIT : tick_after[tick]]
            assert len(set(steady)) == 1, f"rd_active changes later than {LIMIT} cycles after the tick {tick}"
            window = active[tick - 1 : tick + LIMIT + 1]
            assert sum(a != b for a, b in zip(window, window[1:])) <= 1, f"rd_active flickers at tick {tick}"
            found = bytes_read(played, data, wanted, tick + LIMIT, tick_after[tick] - 1)

        fitting: dict[bytes, tuple[Or25FrameBuffer, object]] = {}
        expected = []
        orders = [("push", "tick"), ("tick", "push")] if len(group) == 2 else [("push" if push else "tick",)]
        for model in models:
            for order in orders:
                branches = [(model, None, 0, 0)]
                for kind in order:
                    next_branches = []
                    for before, shown, unders, overs in branches:
                        for value in held_after if kind == "push" else held:
                            if kind == "push":
                                payload = push.payload
                                after, _, u, o = step(before, lambda m: m.push_frame(payload, value))
                            else:
                                after, shown, u, o = step(before, lambda m: m.tick(value))
                            next_branches.append((after, shown, unders + u, overs + o))
                    branches = next_branches
                for after, shown, unders, overs in branches:
                    fits = (got_tick is None or unders == got_tick) and (got_push is None or overs == got_push)
                    if tick is not None:
                        fits = fits and steady[0] == (shown is not None)
                        fits = fits and all(
                            value == (shown[number - 1] if shown and 1 <= number <= 60 else 0)
                            for number, value in found.items()
                        )
                    if fits:
                        fitting[pickle.dumps(vars(after))] = (after, shown)
                    else:
                        expected.append((order, shown.hex() if shown else None, unders, overs))
        if not fitting:
            got = (steady[0], bytes(found.get(n, 0) for n in range(1, 61)).hex()) if tick is not None else ""
            raise AssertionError(
                f"tick {tick}, frame_end {push and push.cycle}: got {got}, underflow {got_tick}, "
                f"overflow {got_push}, allowed (order, frame, underflow, overflow): {expected[:4]}"
            )
        models = [model for model, _ in fitting.values()]

        if tick is not None:
            shown = {result for _, result in fitting.values()}
            seen.active += None not in shown
            seen.silent += shown == {None}
        if len(group) == 2:
            distance = push.cycle - tick
            seen.distances.add(distance)
            if got_tick:
                seen.underflow_distances.add(distance)
            if got_push:
                seen.overflow_distances.add(distance)
        seen.underflows += got_tick or 0
        seen.overflows += got_push or 0
    late = {name: sorted(c for c in cycles if c < groups[-1][-1][0]) for name, cycles in unexplained.items()}
    assert not any(late.values()), f"pulses that no event explains: {late}"
    return seen


def player(dut) -> Player:
    return Player(dut, INPUTS, OUTPUTS)


@cocotb.test()
async def a_slow_drift_past_the_tick(dut) -> None:
    """frame_end moves over the tick by one cycle per frame, both ways, with 2 or 3 frames stored."""
    rng = random.Random(1)
    for step in (1, -1):
        for monitor in (1, 2):
            frames = 40
            reception = Reception(rng, player(dut), (frames + 3) * FRAME_UIS)
            for n in range(frames):
                offset = step * (n - frames // 2)
                reception.frame(RESET + (n + 1) * FRAME_UIS + offset, 6 + n % 10, monitor=monitor)
            seen = await reception.check()
            assert set(range(-LIMIT, LIMIT + 1)) <= seen.distances
            assert seen.active >= frames - 4 and not seen.overflows


@cocotb.test()
async def fast_drift(dut) -> None:
    """The clocks are so far apart that the buffer runs empty or full again and again."""
    rng = random.Random(2)
    for lengths, underflow in (((1060, 1160), True), ((890, 990), False)):
        for bad in (0.0, 0.35):
            frames = 80
            ends = [RESET + rng.randrange(FRAME_UIS)]
            for _ in range(frames):
                ends.append(ends[-1] + rng.randint(*lengths))
            reception = Reception(rng, player(dut), ends[-1] + 2 * FRAME_UIS)
            reception.end = ends[0] - FRAME_UIS if ends[0] > FRAME_UIS + RESET else RESET + 1
            for end in ends[1:]:
                errors = rng.choice(("b", "p", "bp")) if rng.random() < bad else ""
                reception.frame(end, rng.randrange(BD_MIN, 16), errors=errors)
            seen = await reception.check()
            # The last underflow comes because the frames stop
            assert seen.underflows >= 3 if underflow else seen.overflows >= 2, seen
            assert seen.overflows == 0 if underflow else seen.underflows <= 1, seen


@cocotb.test()
async def every_event_near_a_tick(dut) -> None:
    """Stay near the tick for some frames, then drift by one frame, so that the fill level changes.

    Bad frames, other boundary descriptors and losses of lock come at the same time.
    """
    rng = random.Random(3)
    total = Seen()
    for _ in range(2):
        reception = Reception(rng, player(dut), 200 * FRAME_UIS)
        near, direction = 2, 1
        while near < 188:
            for _ in range(rng.randint(1, 3)):
                near += 1
                end = RESET + near * FRAME_UIS + rng.randint(-LIMIT - 2, LIMIT + 2)
                errors = rng.choice(("b", "p")) if rng.random() < 0.15 else ""
                bd = rng.randrange(BD_MIN) if rng.random() < 0.04 else rng.randrange(BD_MIN, 16)
                reception.frame(end, bd, errors=errors, monitor=rng.randint(1, 2))
            # n frames within n + 1 or n - 1 ticks
            if rng.random() < 0.2:
                direction = -direction
            frames = rng.randint(5, 7)
            target = near + frames + direction
            goal = RESET + target * FRAME_UIS + rng.randint(-LIMIT - 2, LIMIT + 2)
            start = end
            for n in range(1, frames + 1):
                end = start + (goal - start) * n // frames
                reception.frame(end, rng.randrange(BD_MIN, 16), monitor=rng.randint(1, 2))
            near = target
        seen = await reception.check()
        total.underflows += seen.underflows
        total.overflows += seen.overflows
        total.distances |= seen.distances
        total.underflow_distances |= seen.underflow_distances
        total.overflow_distances |= seen.overflow_distances
    assert set(range(-LIMIT, LIMIT + 1)) <= total.distances
    assert total.underflows >= 5 and total.overflows >= 5, total
    assert len(total.underflow_distances) >= 3 and len(total.overflow_distances) >= 3, total


@cocotb.test()
async def boundary_descriptors(dut) -> None:
    """The buffer runs only with a held descriptor of 6 to 15, and starts with two frames."""
    rng = random.Random(4)
    # Each value for one frame and for several frames, between good ones
    descriptors = [bd for low in range(16) for bd in [low] * rng.randint(1, 4) + [rng.randrange(6, 16)] * 5]
    reception = Reception(rng, player(dut), (len(descriptors) + 3) * FRAME_UIS)
    for n, bd in enumerate(descriptors):
        reception.frame(RESET + (n + 1) * FRAME_UIS + 300, bd, monitor=1 + n % 2)
    seen = await reception.check()
    assert seen.silent >= 6 * 2 and seen.active >= 60 and not seen.underflows and not seen.overflows


@cocotb.test()
async def descriptor_too_low_between_two_ticks(dut) -> None:
    """The buffer stops at the frame_end, also if the descriptor is good again at the next tick."""
    rng = random.Random(9)
    reception = Reception(rng, player(dut), 74 * FRAME_UIS)
    for round_ in range(9):
        base = RESET + 8 * round_ * FRAME_UIS
        for n, (offset, bd) in enumerate(((500, 8), (500, 9), (500, 10), (300, 11), (12, 5), (-12, 7), (20, 8))):
            reception.frame(base + (n + 1) * FRAME_UIS + offset, bd, monitor=1 + round_ % 2)
    seen = await reception.check()
    assert seen.silent >= 8 * 2 and seen.active >= 9 * 3


@cocotb.test()
async def bad_frames(dut) -> None:
    """All patterns of good and bad frames in groups of 6, with both kinds of error."""
    rng = random.Random(5)
    pattern = [bit for word in rng.sample(range(64), 26) for bit in f"{word:06b}"]
    reception = Reception(rng, player(dut), (len(pattern) + 3) * FRAME_UIS)
    for n, bad in enumerate(pattern):
        errors = rng.choice(("b", "p", "bp")) if bad == "1" else ""
        reception.frame(RESET + (n + 1) * FRAME_UIS + 500, 9, errors=errors)
    seen = await reception.check()
    assert seen.silent > 10 and seen.active > 60 and not seen.underflows


@cocotb.test()
async def lost_at_each_point(dut) -> None:
    """A loss of lock at any point of a frame and of the local frame, then a new start."""
    rng = random.Random(6)
    reception = Reception(rng, player(dut), 30 * 8 * FRAME_UIS)
    offset = 0
    # Relative to the end of the frame in progress. Up to 0 the frame is not finished, or just so.
    for n, point in enumerate([-1000, -700, -16, -8, -1, 0, 1, 2, 3, 4, 5, 6, 8, 9, 12] * 2):
        base = RESET + 8 * n * FRAME_UIS
        # Each second loss comes close to a tick
        offset = rng.randint(-LIMIT - 1, LIMIT + 1) - point if n % 2 else rng.randrange(40, 900)
        for k in range(1, 6):
            end = base + k * FRAME_UIS + offset
            lost = end + point if k == 5 else None
            reception.frame(end, 7 + k, lost=lost, monitor=1 + n % 4 // 2)
        # Frame lock needs three more frames before it delivers one
        reception.end = base + 8 * FRAME_UIS + 40 - FRAME_UIS + 200
    seen = await reception.check()
    assert seen.active > 60 and seen.silent > 60


@cocotb.test()
async def local_frames_of_other_lengths(dut) -> None:
    """or25_pfd moves ui_cnt when it aligns. A tick is still what starts a frame."""
    rng = random.Random(7)
    counts = [0] * RESET
    for shift in [0] * 4 + [120] * 40 + [-120] * 50:
        jump = rng.randrange(200, 800)
        counts += [*range(jump), *range(jump + shift + rng.randint(-40, 40), FRAME_UIS)]
    reception = Reception(rng, player(dut), len(counts))
    while reception.end < len(counts) - 2 * FRAME_UIS:
        errors = "p" if rng.random() < 0.1 else ""
        reception.frame(reception.end + FRAME_UIS + rng.randint(-1, 1), rng.randrange(6, 16), errors=errors)
    seen = await reception.check(counts)
    assert seen.active > 50 and seen.underflows and seen.overflows, seen


@cocotb.test()
async def reset_empties_the_buffer(dut) -> None:
    """After a reset at any point, no frame from before it comes out."""
    rng = random.Random(8)
    for frames, cut in ((1, 500), (2, 3), (4, 900), (4, 40), (5, 1000)):
        reset = RESET + frames * FRAME_UIS + cut + RESET
        length = reset + 7 * FRAME_UIS + 50
        old = Reception(rng, player(dut), length)
        for n in range(frames):
            old.frame(RESET + (n + 1) * FRAME_UIS, 8)
        new = Reception(rng, player(dut), length, reset)
        new.stimulus = old.stimulus
        new.stimulus.hold(reset - RESET, rst=1, bd_valid=0, bd=0)
        new.stimulus.hold(reset, rst=0)
        for cycle, bd in old.bd.changes:
            if cycle < reset - RESET:
                new.stimulus.hold(cycle, bd_valid=int(bd is not None), bd=bd or 0)
        for n in range(4):
            new.frame(reset + (n + 1) * FRAME_UIS + 100, 8)
        counts = ui_counts(reset - RESET) + ui_counts(length - reset + RESET)
        seen = await new.check(counts, reset)
        assert seen.active == 4 and seen.underflows == 1 and seen.silent == 4


def test_frame_buffer() -> None:
    run("or25_frame_buffer_bench", __file__)

# SPDX-License-Identifier: Apache-2.0
"""or25_forward against forward_frame and filler_frame. specs/gateware.md section 4.4."""

from __future__ import annotations

import random
from collections import Counter
from collections.abc import Callable, Iterable

import cocotb
from or25_sim import run
from or25_stim import PRE_ALT, PRE_BLOCK, PRE_FRAME, Stream, pack
from or25_tb import BatchBench, Fields, Trace

from or25_ref import (
    FRAME_UIS,
    PREAMBLE_WAVEFORMS,
    FrameWireProfile,
    Or25CodingError,
    Or25Frame,
    Or25FrameLockFsm,
    PreambleType,
    filler_frame,
    forward_frame,
)

# Of hdl/or25_forward_batch.sv. The tag says which answers the requests of a frame get.
INPUTS = Fields(en=1, ui_cnt=10, locked=1, pos_n=2, pos_ui=2, pos_cnt=10, tag=16)
OUTPUTS = Fields(tx_ui=1, forwarding=1, ins_req=1, ins_idx=6)
MAX_LATENCY = 4
REQUESTS = 62
MIN_LAG, MAX_LAG = 3, 27
LAST_LOSS = 1020  # up to this ui_cnt, a loss of lock makes the parity bit wrong
LOCK_POSITION = 7  # or25_frame_lock always locks at a checkpoint
PRE_FRAME_UIS = int("".join(map(str, PREAMBLE_WAVEFORMS[PreambleType.FRAME, 0])), 2)
PROFILES = [FrameWireProfile(m, p) for m in (True, False) for p in (True, False)]

# Kinds of frames that were checked, summed over all tests of a run
total: Counter[str] = Counter()


def answer(tag: int, idx: int) -> tuple[int, int]:
    """Mask and data for a byte, as in the wrapper."""
    if not tag:
        return 0, 0
    h = (tag ^ idx) * 40503 & 0xFFFF
    h = (h ^ h >> 7) * 30011 & 0xFFFF
    h ^= h >> 9
    return h >> 8, h & 0xFF


class Link:
    """The received frames and the local counter, cycle by cycle, as rows of inputs.

    The position of the next received UI minus ui_cnt is the lag that this UI gets.
    """

    def __init__(
        self,
        rng: random.Random,
        profile: FrameWireProfile = PROFILES[0],
        *,
        lag: int = 16,
        cnt: int = 0,
        locked: bool = True,
        pre_frame: int = PRE_FRAME_UIS,
    ) -> None:
        self.rng, self.profile, self.pre_frame = rng, profile, pre_frame
        self.stream = Stream(rng, (rng.getrandbits(1),), profile)
        self.damage: list[Callable[[Stream, int], object]] = []  # for the next frames, or none
        self.cnt = cnt
        self.next = 1 + (cnt + lag) % FRAME_UIS  # index of the next UI in the stream
        self.locked = False
        self.lock_at = -1
        self.lose_at = -1
        if locked:
            self.lock_from(self.next)
        self.en = True
        self.tag = 0
        self.rows: list[tuple[int, ...]] = []
        self.arrivals: list[int] = []  # index of the first UI of each cycle

    def position(self, index: int) -> int:
        """Position in the frame of a UI of the stream."""
        return (index - 1) % FRAME_UIS

    def lock_from(self, index: int) -> None:
        """The lock comes with the first checkpoint from this UI on."""
        self.lock_at = index + (LOCK_POSITION - self.position(index)) % FRAME_UIS

    @property
    def lag(self) -> int:
        return (self.position(self.next) - self.cnt + 512) % FRAME_UIS - 512

    def lose_lock(self) -> None:
        """The next UI is the one that ends the lock. The next lock comes as soon as it can."""
        self.lose_at = self.next
        self.lock_from(self.next + FRAME_UIS)

    def step(self, count: int = 1) -> None:
        """One cycle in which this number of UIs arrive."""
        while len(self.stream.uis) < self.next + 2:
            start = self.stream.frame(self.rng.choice((PRE_BLOCK, PRE_FRAME, PRE_ALT)))
            if self.damage:
                self.damage.pop(0)(self.stream, start)
        seen = []
        self.arrivals.append(self.next)
        for index in range(self.next, self.next + count):
            if index == self.lose_at:
                self.locked = False
            if index == self.lock_at:
                self.locked = True
            if self.locked:
                seen.append((self.position(index), self.stream.uis[index]))
        self.next += count
        if self.cnt == 0:
            self.tag = self.rng.choice((0, self.rng.randrange(1, 1 << 16)))
        # en counts only with ui_cnt = 0, so it is just the other way round beside that cycle
        en = self.en if self.cnt == 0 else not self.en if self.cnt in (1, 1023) else (
            self.rng.random() < 0.5
        )
        self.rows.append((
            int(en), self.cnt, int(self.locked), len(seen), pack(tuple(ui for _, ui in seen)),
            seen[0][0] if seen else 0, self.tag,
        ))
        self.cnt = (self.cnt + 1) % FRAME_UIS

    def steady(self, cycles: int, lag: int | None = None) -> None:
        """Mostly one UI per cycle. The lag moves to the given one, but not near the ends of a
        frame."""
        for _ in range(cycles):
            apart = 0 if lag is None else lag - self.lag
            if not apart or not 100 < self.cnt < 900 or self.cnt % 8:
                self.step()
            else:
                self.step(2 if apart > 0 else 0)

    def wander(self, cycles: int, weights: tuple[int, int, int]) -> None:
        """Any number of UIs in each cycle, as long as the lag stays within its limits."""
        for count in self.rng.choices((0, 1, 2), weights, k=cycles):
            if (count == 0 and self.lag <= MIN_LAG) or (count == 2 and self.lag >= MAX_LAG):
                count = 1
            self.step(count)

    def run_to(self, cnt: int) -> None:
        self.steady((cnt - self.cnt) % FRAME_UIS)


class ForwardBench(BatchBench):
    latency = 0

    def __init__(self, dut) -> None:
        super().__init__(dut, INPUTS, OUTPUTS)

    async def setup(self, link: Link) -> None:
        await self.reset(
            cfg_pre_frame=link.pre_frame,
            cfg_msb_first=int(link.profile.msb_first),
            cfg_parity_bd=int(link.profile.parity_covers_bd),
        )

    async def play(self, link: Link) -> Trace:
        await self.setup(link)
        return await self.run(link.rows)

    async def check(self, link: Link, what: str) -> list[int]:
        """Reset, play, and check every frame that no jump cut short. Returns the sent UIs."""
        if not self.latency:
            # A filler frame starts with light after the dark
            first = Link(random.Random(0), locked=False)
            first.steady(16)
            trace = await self.play(first)
            lit = next((k for k, row in enumerate(trace) if row[0]), None)
            assert lit is not None, "no light at all"
            assert lit < MAX_LATENCY, f"latency {lit + 1} is above the limit"
            type(self).latency = lit + 1
        link.steady(MAX_LATENCY)  # to see the end of the last frame
        trace = await self.play(link)
        light = [row[0] for row in trace[self.latency - 1 :]]
        counts = [row[1] for row in link.rows]
        starts = [k for k, count in enumerate(counts) if count == 0]
        assert not any(light[: starts[0]]), f"{what}: light before the first ui_cnt = 0"
        assert not any(any(row[1:]) for row in trace[: starts[0]]), f"{what}: started too early"
        end = checked = 0
        for start in starts:
            if counts[start : start + FRAME_UIS] != list(range(FRAME_UIS)):
                continue
            where = f"{what}: frame {checked} at cycle {start}"
            # After a frame that was cut short, the level is whatever was sent last
            level = light[start - 1] if start else 0
            kind = self._check_frame(link, trace, light, start, level, start == end, where)
            total[kind] += 1
            end = start + FRAME_UIS
            checked += 1
        assert checked, "no complete frame to check"
        return light

    def _check_frame(
        self, link: Link, trace: Trace, light: list[int], start: int, level: int,
        follows: bool, where: str,
    ) -> str:
        rows = link.rows[start : start + FRAME_UIS]
        got = light[start : start + FRAME_UIS]
        tag = rows[0][-1]
        wrong_parity = False
        exact = FRAME_UIS  # so many UIs are defined
        first = self._received_from(link, start)
        if not rows[0][0]:
            kind, expected = "dark", [0] * FRAME_UIS
        elif first is None:
            kind, expected = "filler", self._filler(link.pre_frame, level)
        else:
            kind = "forwarded"
            uis = link.stream.uis[first : first + FRAME_UIS]
            inserts = {idx: answer(tag, idx) for idx in range(1, REQUESTS + 1)}
            expected = forward_frame(
                uis, link.stream.uis[first - 1], level, inserts=inserts, profile=link.profile
            )[0]
            unlocked = next((k for k, row in enumerate(rows) if not row[2]), None)
            if unlocked is not None and unlocked <= LAST_LOSS:
                # What was sent before the loss could be seen is still right
                kind = "forwarded, broken off"
                wrong_parity = True
                exact = max(0, unlocked - self.latency + 1)
            elif unlocked is not None:
                kind = "forwarded, broken off at the end"
                exact = FRAME_UIS - 1
        wrong = [ui for ui in range(exact) if got[ui] != expected[ui]]
        assert not wrong, f"{where}, {kind}: {len(wrong)} wrong UIs, the first is {wrong[0]}"
        if kind != "dark":
            try:
                _, parity_ok, _ = Or25Frame.decode_uis(
                    got, level, verify_parity=False, require_preamble=False, profile=link.profile
                )
            except Or25CodingError as error:
                raise AssertionError(f"{where}, {kind}: {error}") from error
            assert not (wrong_parity and parity_ok), f"{where}: right parity after a loss of lock"

        forwarded = int(kind.startswith("forwarded"))
        flags = [row[1] for row in trace[start : start + FRAME_UIS]]
        assert flags[4:] == [forwarded] * (FRAME_UIS - 4), f"{where}, {kind}: forwarding"
        changes = [flags[k] != flags[k - 1] for k in range(1, 5)].count(True)
        assert changes <= 1, f"{where}: forwarding changes {changes} times"

        requests = [(k, row[3]) for k, row in enumerate(trace[start : start + FRAME_UIS]) if row[2]]
        if not follows:
            # Requests of a frame that was cut short may still come out
            while requests and requests[0][1] != 1 and requests[0][0] < MAX_LATENCY:
                requests.pop(0)
        numbers = [number for _, number in requests]
        assert numbers == list(range(1, forwarded * REQUESTS + 1)), f"{where}, {kind}: {numbers}"
        early = [number for ui_cnt, number in requests if ui_cnt < 16 * number - 16]
        assert not early, f"{where}: bytes {early} asked for too early"
        assert all(row[3] == 0 for row in trace[start : start + FRAME_UIS] if not row[2]), where
        return kind

    @staticmethod
    def _received_from(link: Link, start: int) -> int | None:
        """Index of UI 0 of the frame to forward, or None if there is nothing to forward."""
        for cycle in range(start, max(-1, start - MAX_LAG - 1), -1):
            _, _, locked, pos_n, _, pos_cnt, _ = link.rows[cycle]
            if not locked:
                return None
            if pos_n and pos_cnt == 0 or pos_n == 2 and pos_cnt == FRAME_UIS - 1:
                first = link.arrivals[cycle] + (pos_cnt != 0)
                # The test itself must stay within the contract: every UI arrives in time
                for k in range(cycle, start + FRAME_UIS):
                    for index in range(link.arrivals[k], link.arrivals[k] + link.rows[k][3]):
                        lag = index - first - (k - start)
                        assert MIN_LAG <= lag <= MAX_LAG or index >= first + FRAME_UIS
                return first
        return None

    @staticmethod
    def _filler(pre_frame: int, level: int) -> list[int]:
        """filler_frame has the preamble of the model. Only its end matters for the rest."""
        preamble = [int(ui) ^ level for ui in f"{pre_frame:08b}"]
        return preamble + filler_frame(preamble[-1])[0][8:]


@cocotb.test()
async def registered_outputs(dut) -> None:
    # pos_n = 3 is not allowed, so only its lowest bit moves
    await ForwardBench(dut).check_registered(
        {"en": 1, "ui_cnt": 4, "locked": 1, "pos_n": 1, "pos_ui": 1, "pos_cnt": 4},
        cfg_pre_frame=PRE_FRAME_UIS, cfg_msb_first=1, cfg_parity_bd=1,
    )


@cocotb.test()
async def every_lag(dut) -> None:
    """Each lag at the start and at the end of a frame, with a change in the middle. A receiver
    behind the module gets all frames."""
    bench = ForwardBench(dut)
    rng = random.Random(1)
    lags = [*range(MIN_LAG, MAX_LAG + 1)]
    for profile, plan in zip(PROFILES, (lags, lags[::-1], lags[::2], lags[::-3])):
        link = Link(rng, profile, lag=plan[0])
        for lag in [plan[0], *plan, plan[-1]]:
            link.steady(FRAME_UIS, lag)
            assert link.lag == lag
        light = await bench.check(link, f"every lag, {profile}")
        # Frame lock needs a UI in front of the first preamble and three frames to lock
        results = Or25FrameLockFsm(profile=profile).push_uis([0] + light)
        assert len(results) == len(plan) + 2 - 3
        assert all(r.preamble_ok and r.bmc_ok and r.parity_ok for r in results)
        for number, result in enumerate(results, 3):
            tag = link.rows[number * FRAME_UIS][-1]
            sent = result.frame.shared_payload + result.frame.control_slice
            uis = link.stream.uis[1 + number * FRAME_UIS :][:FRAME_UIS]
            frame, _, _ = Or25Frame.decode_uis(
                uis, link.stream.uis[number * FRAME_UIS], profile=profile
            )
            came = frame.shared_payload + frame.control_slice
            for idx in range(1, REQUESTS + 1):
                mask, data = answer(tag, idx)
                assert sent[idx - 1] == came[idx - 1] & ~mask | data & mask
            assert (result.frame.preamble, result.frame.status) == (frame.preamble, frame.status)
            assert result.frame.boundary_descriptor == frame.boundary_descriptor


@cocotb.test()
async def wandering_lag(dut) -> None:
    """The lag changes in any cycle, from one limit to the other."""
    bench = ForwardBench(dut)
    rng = random.Random(2)
    for profile in PROFILES:
        link = Link(rng, profile, lag=rng.randint(MIN_LAG, MAX_LAG))
        for weights in ((1, 1, 1), (4, 1, 4), (1, 0, 3), (3, 0, 1), (1, 20, 1), (1, 0, 1)):
            link.wander(FRAME_UIS, weights)
        await bench.check(link, f"wandering lag, {profile}")


@cocotb.test()
async def errors_stay_visible(dut) -> None:
    """Wrong bits and missing edges in every field. The parity bit that is sent is wrong too."""
    bench = ForwardBench(dut)
    rng = random.Random(3)
    bits = (4, 5, 7, 8, 9, 15, 16, 300, 495, 496, 503, 504, 510, 511)

    def broken(*positions: int) -> Callable[[Stream, int], None]:
        def damage(stream: Stream, start: int) -> None:
            for position in positions:
                stream.invert_from(start + position)
        return damage

    for profile in PROFILES:
        link = Link(rng, profile, lag=rng.randint(MIN_LAG, MAX_LAG))
        chosen = bits if profile == PROFILES[0] else (4, 7, 8, rng.randrange(9, 510), 511)
        link.damage = [broken()]
        # An even UI of a bit is a line code error, an odd one makes the bit wrong
        link.damage += [broken(2 * bit + first) for bit in chosen for first in (0, 1)]
        # Two errors of one kind, or both kinds, must not cancel out
        link.damage += [broken(300, 700), broken(300, 701), broken(301, 700), broken(300, 302, 304)]
        # A wrong data bit in the preamble turns the level around but is no error of the frame
        link.damage += [broken(1), broken(6), broken(7), broken(0)]
        link.steady((len(link.damage) + 1) * FRAME_UIS)
        light = await bench.check(link, f"errors, {profile}")
        results = [
            Or25Frame.decode_uis(
                light[start : start + FRAME_UIS], light[start - 1], verify_parity=False,
                require_preamble=False, profile=profile,
            )[1]
            for start in range(FRAME_UIS, FRAME_UIS * (1 + 2 * len(chosen)), FRAME_UIS)
        ]
        # The parity bit does not cover the descriptor in every profile
        expected = [
            bool(first) and bit < 8 and not profile.parity_covers_bd
            for bit in chosen for first in (0, 1)
        ]
        assert results == expected


@cocotb.test()
async def unknown_preambles(dut) -> None:
    """The first 8 UIs go through as they came, relative to the UI before them."""
    bench = ForwardBench(dut)
    rng = random.Random(4)
    waveforms = [0x00, 0xFF, 0xAA, 0x55, 0x01, 0xFE, 0x80, *rng.sample(range(256), 14)]

    def replace(waveform: int) -> Callable[[Stream, int], None]:
        def damage(stream: Stream, start: int) -> None:
            uis = [int(ui) for ui in f"{waveform:08b}"]
            if uis[-1] != stream.uis[start + 7]:
                stream.invert_from(start + 8)
            stream.uis[start : start + 8] = uis
        return damage

    link = Link(rng, lag=4)
    link.damage = [replace(waveform) for waveform in waveforms]
    link.steady((len(waveforms) + 1) * FRAME_UIS)
    await bench.check(link, "unknown preambles")


@cocotb.test()
async def start_of_reception(dut) -> None:
    """The first lock comes at position 7. The frame that has already begun is not forwarded,
    even if the lock comes before its ui_cnt = 0."""
    bench = ForwardBench(dut)
    rng = random.Random(5)
    for profile in PROFILES[1:3]:
        for lag in (3, 6, 7, 8, 9, 15, 16, 24, 27):
            for locked in (False, True):
                link = Link(rng, profile, lag=lag, cnt=rng.randrange(900, 1010))
                if not locked:
                    link.lock_from(link.next + FRAME_UIS)
                link.steady(2 * FRAME_UIS + 200)
                await bench.check(link, f"start with a lag of {lag}")


@cocotb.test()
async def loss_of_lock(dut) -> None:
    """The lock ends in any cycle of a frame or before it."""
    bench = ForwardBench(dut)
    rng = random.Random(6)
    # The value of ui_cnt in the first cycle without a lock. Below 0: the frame before.
    places = (-20, -4, -3, -2, -1, 0, 1, 2, 3, 4, 5, 7, 8, 9, 10, 14, 15, 16, 17, 501, 1006, 1007,
              1008, 1017, 1018, 1019, 1020, 1021, 1022, 1023)
    before = total["forwarded, broken off"], total["forwarded, broken off at the end"]
    for lag in (3, 16, 27):
        link = Link(rng, rng.choice(PROFILES), lag=lag)
        for place in places:
            while not link.locked:
                link.step()
            link.run_to(0)
            if lag > LOCK_POSITION:  # the lock came after the start of this frame
                link.step()
                link.run_to(0)
            link.run_to(place % FRAME_UIS)
            link.lose_lock()
            link.step(rng.choice((1, 1, 2)) if lag < 27 else 1)
            link.steady(FRAME_UIS // 2, lag)
        link.steady(FRAME_UIS)
        await bench.check(link, f"loss of lock, lag {lag}")
    broken, at_the_end = total["forwarded, broken off"], total["forwarded, broken off at the end"]
    assert broken - before[0] > 60 and at_the_end - before[1] >= 9


@cocotb.test()
async def switching_on_and_off(dut) -> None:
    """en counts only at ui_cnt = 0, with and without a lock."""
    bench = ForwardBench(dut)
    rng = random.Random(7)
    # Parity that leaves out the descriptor lets frames end at both levels
    link = Link(rng, PROFILES[1], lag=10)
    for en in (1, 1, 0, 1, 0, 0, 1, 1, 0, 1, 1):
        link.run_to(1)
        link.en = bool(en)
        link.step()
    link.steady(3 * FRAME_UIS)
    link.lose_lock()
    for en in (0, 1, 0, 0, 1, 1, 0):
        link.en = bool(en)
        link.steady(1)
        link.run_to(1)
    await bench.check(link, "switching")


@cocotb.test()
async def other_filler_preamble(dut) -> None:
    """The preamble of filler frames is a setting. Forwarded ones do not use it."""
    bench = ForwardBench(dut)
    rng = random.Random(8)
    for pre_frame in (0xE4, 0x01, 0x9A, 0x35):
        link = Link(rng, PROFILES[2], locked=False, pre_frame=pre_frame)
        link.lock_from(link.next + 2 * FRAME_UIS)
        link.steady(5 * FRAME_UIS)
        await bench.check(link, f"preamble {pre_frame:02x}")


@cocotb.test()
async def jumps(dut) -> None:
    """ui_cnt jumps, as with an alignment of or25_pfd. The next frame is correct again, if the
    lag is then within its limits."""
    bench = ForwardBench(dut)
    rng = random.Random(9)
    link = Link(rng, lag=16)
    link.steady(2 * FRAME_UIS)
    for source in (3, 7, 12, 500, 501, 1010, 1019, 1023):
        for lag in (3, 27, rng.randint(MIN_LAG, MAX_LAG)):
            link.run_to(source)
            link.step()
            link.cnt = (link.cnt + link.lag - lag) % FRAME_UIS
            link.steady(FRAME_UIS)
            link.run_to(5)
    # Far away from the received frames for a while. What is sent then is not defined.
    for source, away in ((400, 300), (1000, -300), (5, 511), (900, 100)):
        link.run_to(source)
        link.cnt = (link.cnt + away) % FRAME_UIS
        link.steady(FRAME_UIS - link.cnt - 20)
        lag = rng.randint(MIN_LAG, MAX_LAG)
        link.cnt = (link.cnt + link.lag - lag) % FRAME_UIS
        link.run_to(1023)
        link.steady(2 * FRAME_UIS)
    await bench.check(link, "jumps")


@cocotb.test()
async def jumps_to_zero(dut) -> None:
    """A jump can also land on 0, also twice for the same received frame."""
    bench = ForwardBench(dut)
    rng = random.Random(10)
    link = Link(rng, lag=16)
    link.steady(FRAME_UIS)
    for source in (0, 1, 2, 3, 7, 8, 9, 14, 15, 16, 17):
        link.steady(FRAME_UIS // 2, 5)
        link.run_to(source)
        link.step()
        link.cnt = 0
        assert MIN_LAG <= link.lag <= MAX_LAG
        link.steady(FRAME_UIS)
    for lag in (MIN_LAG, 8, 20, MAX_LAG):
        link.run_to(700)
        while link.position(link.next) != lag:
            link.step()
        link.cnt = 0
        link.steady(FRAME_UIS + 200)
    await bench.check(link, "jumps to 0")


@cocotb.test()
async def reset_in_the_middle(dut) -> None:
    """Reset ends a frame at once. A frame whose start came before the reset is not forwarded."""
    bench = ForwardBench(dut)
    rng = random.Random(11)
    for cut in (1025, 1500, 2030, 2040, 2047, 2048, 2049, 2060):
        for lag in (3, 16, 27):
            link = Link(rng, lag=lag)
            link.steady(cut)
            await bench.play(link)
            link = Link(rng, rng.choice(PROFILES), lag=lag, cnt=rng.randrange(1000, 1024))
            link.steady(1200)
            await bench.check(link, f"after a reset in cycle {cut}")


@cocotb.test()
async def everything_at_once(dut) -> None:
    """Random lags, damaged frames, losses of lock, dark frames and jumps."""
    bench = ForwardBench(dut)
    rng = random.Random(12)

    def damage(stream: Stream, start: int) -> None:
        kind = rng.randrange(8)
        if kind < 3:
            stream.invert_from(start + rng.randrange(FRAME_UIS))
        elif kind == 3:
            stream.uis[start + rng.randrange(FRAME_UIS)] ^= 1

    for number in range(8):
        link = Link(rng, rng.choice(PROFILES), lag=rng.randint(MIN_LAG, MAX_LAG))
        link.damage = [damage] * 40
        for _ in range(14):
            link.en = rng.random() < 0.9
            link.wander(rng.randrange(1, 1500), rng.choice(((1, 6, 1), (1, 1, 1), (0, 1, 0))))
            event = rng.randrange(8)
            if event == 0 and link.locked:
                link.lose_lock()
            elif event == 1:
                link.cnt = (link.cnt + link.lag - rng.randint(MIN_LAG, MAX_LAG)) % FRAME_UIS
        link.wander(FRAME_UIS * 2, (1, 6, 1))
        await bench.check(link, f"everything at once {number}")


@cocotb.test()
async def nothing_left_out(dut) -> None:
    """Must run last."""
    kinds: Iterable[str] = (
        "dark", "filler", "forwarded", "forwarded, broken off", "forwarded, broken off at the end"
    )
    assert all(total[kind] > 8 for kind in kinds), total


def test_forward() -> None:
    run("or25_forward_batch", __file__)

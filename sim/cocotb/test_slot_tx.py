# SPDX-License-Identifier: Apache-2.0
"""or25_slot_tx against place_slots. specs/gateware.md section 5.4."""

from __future__ import annotations

import random
from itertools import product

import cocotb
from or25_channels import RESET, Player, Timeline, drive_bd, mixes, pack_map, ui_counts
from or25_sim import run

from or25_ref import AUDIO_SLOTS, FRAME_UIS, SlotMap, place_slots

INPUTS = {
    "rst": 1, "ui_cnt": 10, "run_en": 1, "bd_valid": 1, "bd": 4, "run_map": 64, "run_lsb_first": 1,
    "cap_valid": 1, "cap_idx": 3, "cap_word": 32, "ins_req": 1, "ins_idx": 6,
}
OUTPUTS = {"ins_mask": 8, "ins_data": 8}
LOOK = 64  # run_en and bd are looked at so many cycles before a tick
LAST_BYTE = 62


def capture_window(tdm: bool, slot: int) -> tuple[int, int]:
    """First and last cycle after a tick in which or25_i2s can deliver the word of a slot.

    The word is complete one bit clock after the last bit of the slot, i2s section 5.3.
    """
    bit, early = (4, 1) if tdm else (16, 5)
    end = (32 * (slot + 1) + 1) * bit
    return end - early + 1, end + 64 + 1


class Bench:
    """Plays local frames, with captured words, settings and requests at random times."""

    def __init__(self, dut, rng: random.Random, frames: int, tdm: bool = True) -> None:
        self.player = Player(dut, INPUTS, OUTPUTS)
        self.rng = rng
        self.tdm = tdm
        self.frames = frames
        self.stimulus = self.player.stimulus(self.tick(frames))
        self.enable = Timeline(1)
        self.bd = Timeline(15)
        self.settings = Timeline((0, 0))
        # words[n] belongs to the I2S frame that starts with tick n, as slot -> word
        self.words: dict[int, dict[int, int]] = {-1: {}}

    @staticmethod
    def tick(n: int) -> int:
        return RESET + n * FRAME_UIS

    def captures(self, missing: float = 0.0, first: int = 0) -> None:
        """Words for all I2S frames from number first on."""
        rng = self.rng
        for n in range(first, self.frames):
            words = self.words[n] = {}
            for slot in range(AUDIO_SLOTS if self.tdm else 2):
                if rng.random() < missing:
                    continue
                window = capture_window(self.tdm, slot)
                cycle = self.tick(n) + rng.choice((window[0], window[1], rng.randint(*window)))
                if cycle < self.stimulus.length:
                    words[slot] = rng.choice((rng.getrandbits(32), rng.getrandbits(32), 0xFFFFFFFF))
                    self.stimulus.pulse(cycle, cap_valid=1, cap_idx=slot, cap_word=words[slot])

    def requests(self, n: int) -> list[tuple[int, int]]:
        """All bytes at least once in a random order and at random times, from the first cycle on."""
        rng = self.rng
        cycles = range(self.tick(n) + 1, self.tick(n + 1))
        style = rng.randrange(4)
        order = rng.sample(range(1, LAST_BYTE + 1), LAST_BYTE)
        if style == 0:
            times = [*cycles[: 2 * LAST_BYTE]]  # one per cycle, right after the tick
            order += sorted(order, reverse=True)
        elif style == 1:
            times = [cycles[0] + 16 * k for k in range(LAST_BYTE)]  # like or25_forward
            order.sort()
        else:
            order += rng.choices(order, k=180)
            times = sorted(rng.sample(cycles, len(order)))
            times[-1] = cycles[-1]
        return list(zip(times, order, strict=True))

    async def play(self, reset: tuple[int, int] | None = None) -> dict[int, dict[int, int | None]]:
        """Return byte number -> data for each frame, None for a byte with mask 0."""
        stimulus = self.stimulus
        counts = ui_counts(stimulus.length)
        if reset:
            counts[reset[0] : reset[1]] = [0] * (reset[1] - reset[0])
            stimulus.hold(reset[0], rst=1)
            stimulus.hold(reset[1], rst=0)
        stimulus.column("ui_cnt", counts)
        for cycle, value in self.enable.changes:
            stimulus.hold(cycle, run_en=value)
        for cycle, (run_map, lsb_first) in self.settings.changes:
            stimulus.hold(cycle, run_map=run_map, run_lsb_first=lsb_first)
        drive_bd(stimulus, self.bd)
        asked = {n: self.requests(n) for n in range(self.frames)}
        for requests in asked.values():
            for cycle, number in requests:
                stimulus.pulse(cycle, ins_req=1, ins_idx=number)
        stimulus.noise(self.rng, "cap_idx", "cap_word")
        played = await self.player.play(stimulus)
        played.check_idle(*OUTPUTS)
        if reset:
            played.check_idle(*OUTPUTS, first=reset[0], last=reset[1])

        frames = {}
        for n, requests in asked.items():
            if n == 0 or reset and self.tick(n) <= reset[1] and self.tick(n + 1) > reset[0]:
                continue  # its settings are looked at during the reset
            answers: dict[int, int | None] = {}
            for cycle, number in requests:
                mask, data = played.value("ins_mask", cycle), played.value("ins_data", cycle)
                assert mask in (0, 0xFF), f"mask {mask:02x} for byte {number}"
                assert mask or not data, f"data {data:02x} with mask 0 for byte {number}"
                answer = data if mask else None
                if answers.setdefault(number, answer) != answer:
                    raise AssertionError(f"frame {n}, byte {number}: got {answer}, before it {answers[number]}")
            frames[n] = answers
        return frames

    def expected(self, n: int, settings: tuple[int, int], enable: int, bd: int | None) -> dict[int, int | None]:
        run_map, lsb_first = settings
        maps = [
            SlotMap(run_map >> 8 * s & 63, (run_map >> 8 * s + 6 & 3) + 1, bool(lsb_first))
            for s in range(AUDIO_SLOTS)
        ]
        words = [self.words.get(n - 2, {}).get(slot, 0) for slot in range(AUDIO_SLOTS)]
        placed = place_slots(words, maps, bd) if enable and bd is not None else {}
        return {number: placed.get(number) for number in range(1, LAST_BYTE + 1)}

    def allowed(self, n: int) -> list[dict[int, int | None]]:
        """The contents that frame n may have, with everything that changes near its start."""
        tick = self.tick(n)
        found = self.settings.within(max(0, tick - 2 * FRAME_UIS), tick + FRAME_UIS - 1)
        assert len(found) <= 2, "bad test: changes too close"
        old, new = (run_map | lsb_first << 64 for run_map, lsb_first in (found[0], found[-1]))
        assert (old ^ new).bit_count() <= 8, "bad test: too many combinations"
        choices = product(
            mixes(old, new), self.enable.within(tick - LOOK, tick), self.bd.within(tick - LOOK, tick)
        )
        return [
            self.expected(n, (mixed & (1 << 64) - 1, mixed >> 64), enable, bd) for mixed, enable, bd in choices
        ]

    async def check(self) -> int:
        """Play and compare all frames. Return how many had only one allowed content."""
        single = 0
        for n, answers in (await self.play()).items():
            allowed = self.allowed(n)
            wanted = [{number: content[number] for number in answers} for content in allowed]
            if answers not in wanted:
                wrong = {k: (v, wanted[0][k]) for k, v in answers.items() if v != wanted[0][k]}
                raise AssertionError(
                    f"frame {n} fits none of {len(wanted)} contents. Byte: (got, expected) for the first: {wrong}"
                )
            single += len(wanted) == 1
        return single


def random_maps(rng: random.Random, lsb_first: bool, bd: int = 15) -> tuple[int, int]:
    """Slots all over the payload, some around the end of the streaming part for this bd."""
    slots = [
        SlotMap(rng.choice((0, rng.randrange(64), rng.randint(4 * bd - 4, min(63, 4 * bd + 2)))), rng.randint(1, 4))
        for _ in range(AUDIO_SLOTS)
    ]
    return pack_map(slots), int(lsb_first)


@cocotb.test()
async def words_go_into_the_second_next_frame(dut) -> None:
    """All slot sizes and byte orders, all descriptors, words at the first and last moment."""
    rng = random.Random(1)
    descriptors = [None, *range(16)] * 2
    rng.shuffle(descriptors)
    for tdm in (True, False):
        for lsb_first in (False, True):
            bench = Bench(dut, rng, 12, tdm)
            values = [descriptors.pop() for _ in range(6)]
            bench.settings = Timeline(random_maps(rng, lsb_first, max(6, *(bd or 0 for bd in values))))
            for n in range(1, bench.frames):
                bench.bd.set(bench.tick(n) - 300, values[n // 2] if n % 2 else 15 - n // 2)
            bench.captures()
            assert await bench.check() == bench.frames - 1


@cocotb.test()
async def every_place(dut) -> None:
    """Each first_byte with each size, eight per play."""
    rng = random.Random(2)
    places = [(first, size) for first in range(64) for size in range(1, 5) if first > 54 or (first + size) % 5 == 0]
    rng.shuffle(places)
    while places:
        group = [places.pop() for _ in range(min(8, len(places)))]
        bench = Bench(dut, rng, 4)
        slots = [SlotMap(*place) for place in group] + [SlotMap()] * (8 - len(group))
        bench.settings = Timeline((pack_map(slots), rng.getrandbits(1)))
        bench.captures()
        assert await bench.check() == 3


@cocotb.test()
async def the_higher_slot_wins(dut) -> None:
    """Slots that overlap in every way."""
    rng = random.Random(3)
    for lsb_first in (0, 1):
        for _ in range(3):
            bench = Bench(dut, rng, 5)
            slots = [SlotMap(rng.randint(20, 26), rng.randint(1, 4)) for _ in range(AUDIO_SLOTS)]
            bench.settings = Timeline((pack_map(slots), lsb_first))
            bench.captures()
            await bench.check()


@cocotb.test()
async def missing_words_are_zero(dut) -> None:
    """A word that did not come is sent as 0, not as the one of an older frame."""
    rng = random.Random(4)
    for tdm in (True, False):
        bench = Bench(dut, rng, 16, tdm)
        slots = [SlotMap(1 + 4 * slot, 4) for slot in range(AUDIO_SLOTS)]
        bench.settings = Timeline((pack_map(slots), 0))
        # or25_i2s may deliver a last word for the frame that the reset cut off
        window = capture_window(tdm, 7 if tdm else 1)
        slot = 7 if tdm else 1
        bench.words[-1] = {slot: 0x12345678}
        bench.stimulus.pulse(RESET + window[0] - FRAME_UIS, cap_valid=1, cap_idx=slot, cap_word=0x12345678)
        bench.captures(missing=0.4)
        assert await bench.check() == bench.frames - 1


@cocotb.test()
async def switches_near_the_tick(dut) -> None:
    """run_en and bd count only in the 64 cycles before a tick, and once for the whole frame."""
    rng = random.Random(5)
    offsets = [*range(-LOOK - 6, -LOOK + 3), -32, *range(-4, 5), 100, 500, 800]
    for signal in ("enable", "bd"):
        bench = Bench(dut, rng, len(offsets) + 2)
        slots = [SlotMap(first, 1) for first in (24, 25, 28, 29, 40, 41, 59, 60)]
        bench.settings = Timeline((pack_map(slots), 0))
        value = 1
        for n, offset in enumerate(offsets, 1):
            if signal == "enable":
                value = 1 - value
                bench.enable.set(bench.tick(n) + offset, value)
            else:
                bench.bd.set(bench.tick(n) + offset, rng.choice((None, 5, 6, 7, 10, 14, 15)))
        bench.captures()
        assert await bench.check() >= 14


@cocotb.test()
async def settings_that_change(dut) -> None:
    """A frame uses the old or the new value of each bit, and after two frames only new ones."""
    rng = random.Random(6)
    bench = Bench(dut, rng, 42)
    run_map, lsb_first = random_maps(rng, False)
    bench.settings = Timeline((run_map, lsb_first))
    for n in range(2, bench.frames - 3, 4):
        for bit in rng.sample(range(64), 6):
            run_map ^= 1 << bit
        lsb_first ^= rng.getrandbits(1)
        cycle = bench.tick(n) + rng.choice((-1, 0, 1, 30, 990, rng.randrange(FRAME_UIS)))
        bench.settings.set(cycle, (run_map, lsb_first))
    bench.captures()
    assert await bench.check() >= 9


@cocotb.test()
async def reset_in_the_middle(dut) -> None:
    """After a reset at any point, no word from before it is sent."""
    rng = random.Random(7)
    for cut in (3, 200, 900):
        bench = Bench(dut, rng, 7)
        bench.settings = Timeline((pack_map([SlotMap(1 + 4 * slot, 4) for slot in range(8)]), 0))
        bench.captures()
        start = bench.tick(3) + cut
        for cycle in range(start, bench.stimulus.length):
            bench.stimulus.pulse(cycle, cap_valid=0)
        # Whole frames after the reset, so that its end is again a tick
        end = bench.tick(4)
        frames = await bench.play(reset=(start, end))
        for n in (5, 6):
            silent = {number: 0 if number <= 32 else None for number in range(1, LAST_BYTE + 1)}
            assert frames[n] == {number: silent[number] for number in frames[n]}, f"frame {n}, reset {cut}"


def test_slot_tx() -> None:
    run("or25_slot_tx_bench", __file__)

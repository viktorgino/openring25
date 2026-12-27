# SPDX-License-Identifier: Apache-2.0
"""or25_slot_rx against extract_slots. specs/gateware.md section 5.2."""

from __future__ import annotations

import random
from collections.abc import Sequence
from dataclasses import dataclass

import cocotb
from or25_channels import RESET, Player, Timeline, drive_bd, mixes, pack_map, ui_counts
from or25_sim import run

from or25_ref import AUDIO_SLOTS, FRAME_UIS, SHARED_PAYLOAD_BYTES, SlotMap, extract_slots

INPUTS = {
    "rst": 1, "ui_cnt": 10, "bd_valid": 1, "bd": 4, "run_map": 64, "run_lsb_first": 1, "rd_active": 1,
    "fb_write": 1, "fb_idx": 6, "fb_data": 8, "fb_swap": 1, "fb_noise": 1,
}
OUTPUTS = {"rd_idx": 6, "slot_valid": 1, "slot_idx": 3, "slot_word": 32}
BUFFER_DELAY = 8  # or25_frame_buffer shows the new frame at most so many cycles after the tick
BD_WINDOW = 8
FIRST, LAST = 8, 500  # cycles after the tick in which the results come
START = 80  # end of the reset. It is long enough to load the first frame into the buffer.


@dataclass(frozen=True)
class Frame:
    maps: Sequence[SlotMap]
    bd: int | None
    payload: bytes | None


def random_maps(rng: random.Random, lsb_first: bool, bd: int = 15) -> list[SlotMap]:
    """Slots all over the payload, many of them around the end of the streaming part."""
    slots = []
    for _ in range(AUDIO_SLOTS):
        near_the_end = rng.randint(max(0, 4 * bd - 5), min(63, 4 * bd + 3))
        first = rng.choice((near_the_end, rng.randrange(64)))
        slots.append(SlotMap(first, rng.randint(1, 4), lsb_first))
    return slots


def random_payload(rng: random.Random) -> bytes:
    return rng.randbytes(SHARED_PAYLOAD_BYTES)


class Bench:
    def __init__(self, dut) -> None:
        self.player = Player(dut, INPUTS, OUTPUTS)
        self.reading: list[int] = []  # cycles after a tick in which rd_idx changed

    async def play(
        self, rng: random.Random, frames: Sequence[Frame], bd: Timeline | None = None,
        settings: Timeline | None = None, reset_at: int | None = None,
    ) -> list[list[int]]:
        """Play frames and return the slot words of each one.

        The settings and bd are those of each frame, unless a Timeline replaces them. Without
        one, bd is something else as soon as nobody may look at it any more.
        """
        length = START + len(frames) * FRAME_UIS
        stimulus = self.player.stimulus(length)
        stimulus.hold(RESET, rst=1)
        stimulus.hold(START, rst=0)
        stimulus.column("ui_cnt", ui_counts(length, START))
        if settings:
            for cycle, (run_map, lsb_first) in settings.changes:
                stimulus.hold(cycle, run_map=run_map, run_lsb_first=lsb_first)
        if bd:
            drive_bd(stimulus, bd)
        for n, frame in enumerate(frames):
            tick = START + n * FRAME_UIS
            if not settings:
                # New settings may take two frames, so they come at least two frames before
                assert frame.maps == frames[0].maps
                stimulus.hold(0, run_map=pack_map(frame.maps), run_lsb_first=int(frame.maps[0].lsb_first))
            if not bd:
                stimulus.hold(tick, bd_valid=int(frame.bd is not None), bd=frame.bd or 0)
                later = rng.randrange(16)
                stimulus.hold(tick + BD_WINDOW + 1, bd_valid=int(later > 0), bd=later)
            # The buffer: until it shows the new frame, rd_data and rd_active may be old or new
            if frame.payload is not None:
                for number, value in enumerate(frame.payload, 1):
                    stimulus.pulse(tick - 70 + number, fb_write=1, fb_idx=number, fb_data=value)
            for cycle in range(tick, tick + BUFFER_DELAY):
                stimulus.pulse(cycle, fb_noise=1, fb_data=rng.randrange(256))
            stimulus.pulse(tick + rng.randrange(1, BUFFER_DELAY), fb_swap=1, fb_noise=1, fb_data=rng.randrange(256))
            stimulus.hold(tick + rng.randint(1, BUFFER_DELAY + 1), rd_active=int(frame.payload is not None))
        if reset_at is not None:
            stimulus.hold(reset_at, rst=1)
        played = await self.player.play(stimulus)
        played.check_idle("slot_valid", last=START)
        if reset_at is not None:
            played.check_idle("slot_valid", first=reset_at, last=length)

        numbers = played.column("rd_idx")
        self.reading = sorted({(c - START) % FRAME_UIS for c in range(START, length) if numbers[c] != numbers[c - 1]})
        valid = played.cycles("slot_valid")
        results = []
        for n in range(len(frames)):
            tick = START + n * FRAME_UIS
            cycles = [cycle for cycle in valid if tick <= cycle < tick + FRAME_UIS]
            if reset_at is not None and tick + LAST >= reset_at:
                break
            assert [played.value("slot_idx", c) for c in cycles] == list(range(AUDIO_SLOTS)), f"frame {n}"
            assert tick + FIRST <= cycles[0] and cycles[-1] <= tick + LAST, f"frame {n}: {cycles[0]} to {cycles[-1]}"
            results.append([played.value("slot_word", c) for c in cycles])
        return results


def words_for(frame: Frame) -> list[int]:
    return extract_slots(frame.payload, frame.maps, frame.bd)


@cocotb.test()
async def slots_around_the_end_of_the_payload(dut) -> None:
    """Each size and byte order with each descriptor, with first_byte around the last valid place."""
    bench, rng = Bench(dut), random.Random(1)
    reached = set()
    for lsb_first in (False, True):
        for size in range(1, 5):
            # Eight places in a row per setting: for each bd the last valid one and its neighbours
            for low, bds in ((21 - size, (6, 5)), (37 - size, (10, 9)), (57 - size, (15, 14))):
                maps = [SlotMap(low + k, size, lsb_first) for k in range(8)]
                frames = [Frame(maps, bd, random_payload(rng)) for bd in bds]
                results = await bench.play(rng, frames)
                for frame, got in zip(frames, results, strict=True):
                    assert got == words_for(frame), f"bd {frame.bd}, {maps}"
                    reached |= {(size, s.first_byte + size - 1 - 4 * frame.bd) for s in maps}
    assert {(size, over) for size in range(1, 5) for over in (0, 1)} <= reached


@cocotb.test()
async def all_descriptors(dut) -> None:
    """bd 0 to 15 and none, with random slots, some of them off, and with silent frames."""
    bench, rng = Bench(dut), random.Random(2)
    for lsb_first in (False, True):
        for bd in range(16):
            maps = random_maps(rng, lsb_first, max(bd, 6))
            maps[rng.randrange(8)] = SlotMap(0, rng.randint(1, 4), lsb_first)
            frames = [
                Frame(maps, bd, random_payload(rng)),
                Frame(maps, rng.randrange(6, 16), random_payload(rng)),
                Frame(maps, None, random_payload(rng)) if bd % 2 else Frame(maps, 15, None),
            ]
            for frame, got in zip(frames, await bench.play(rng, frames), strict=True):
                assert got == words_for(frame), frame


@cocotb.test()
async def overlapping_slots(dut) -> None:
    """All slots may read the same bytes."""
    bench, rng = Bench(dut), random.Random(3)
    for first in (1, 57):
        for lsb_first in (False, True):
            maps = [SlotMap(first, 4, lsb_first)] * 2 + [SlotMap(first + n % 3, 2, lsb_first) for n in range(6)]
            frames = [Frame(maps, 15, random_payload(rng)) for _ in range(2)]
            for frame, got in zip(frames, await bench.play(rng, frames), strict=True):
                assert got == words_for(frame), frame


@cocotb.test()
async def bd_that_changes_near_the_tick(dut) -> None:
    """bd is looked at once in the first 8 cycles, so all slots of a frame use the same value."""
    bench, rng = Bench(dut), random.Random(4)
    maps = [SlotMap(first, 1) for first in (24, 25, 28, 29, 40, 41, 59, 60)]
    changes = [*range(-3, BD_WINDOW + 4)] * 2 + [FIRST + 6 * n for n in range(10)] + [500, 900]
    line = Timeline(7)
    frames = []
    for n, change in enumerate(changes):
        frames.append(Frame(maps, None, random_payload(rng)))
        line.set(START + n * FRAME_UIS + change if n else START + 20, rng.choice((None, 3, 6, 7, 10, 14, 15)))
    single = 0
    for n, got in enumerate(await bench.play(rng, frames, bd=line)):
        tick = START + n * FRAME_UIS
        allowed = line.within(tick, tick + BD_WINDOW)
        single += len(allowed) == 1
        expected = [words_for(Frame(maps, bd, frames[n].payload)) for bd in allowed]
        assert got in expected, f"frame {n}, bd {allowed}: got {got}, expected {expected}"
    assert single >= 20


@cocotb.test()
async def settings_that_change(dut) -> None:
    """A frame uses the old or the new value of each bit, and after two frames only new ones."""
    bench, rng = Bench(dut), random.Random(5)
    settings = Timeline((pack_map(random_maps(rng, False)), 0))
    count = 120
    # Half of the changes come while the module reads. Another frame shows when that is.
    await bench.play(rng, [Frame([SlotMap(1 + 5 * n, 4) for n in range(8)], 15, random_payload(rng))])
    assert len(bench.reading) > 8
    frames = [Frame((), 15, random_payload(rng)) for _ in range(count)]
    for n in range(2, count, 3):
        lsb_first = rng.getrandbits(1)
        cycle = START + n * FRAME_UIS + rng.choice((-1, 0, 1, rng.randrange(500), *rng.choices(bench.reading, k=4)))
        settings.set(cycle, (pack_map(random_maps(rng, False)), lsb_first))
    old_values = 0
    for n, got in enumerate(await bench.play(rng, frames, settings=settings)):
        tick = START + n * FRAME_UIS
        # The values that were set within the 2 frames before the tick, or later in this frame
        found = settings.within(max(0, tick - 2 * FRAME_UIS), tick + LAST)
        assert len(found) <= 2, "bad test: changes too close"
        maps, orders = [value for value, _ in found], sorted({order for _, order in found})
        possible = {
            order: [
                {
                    SlotMap(m & 63, (m >> 6) + 1, bool(order)).extract(frames[n].payload, 15)
                    for m in mixes(maps[0] >> 8 * slot & 255, maps[-1] >> 8 * slot & 255)
                }
                for slot in range(AUDIO_SLOTS)
            ]
            for order in orders
        }
        fits = [all(word in words for word, words in zip(got, slots)) for slots in possible.values()]
        assert any(fits), f"frame {n}: got {[f'{w:08x}' for w in got]} for {found}"
        old_values += len(found) == 1
    assert old_values >= 12


@cocotb.test()
async def reset_in_the_middle(dut) -> None:
    """No result comes in reset, wherever it interrupts a frame."""
    bench, rng = Bench(dut), random.Random(6)
    maps = random_maps(rng, False)
    for cut in (4, 12, 20, 50, 90, 200, 400):
        frames = [Frame(maps, 15, random_payload(rng)) for _ in range(2)]
        got = await bench.play(rng, frames, reset_at=START + FRAME_UIS + cut)
        assert got == [words_for(frames[0])]


def test_slot_rx() -> None:
    run("or25_slot_rx_bench", __file__)

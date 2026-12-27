# SPDX-License-Identifier: Apache-2.0
"""or25_i2s: pins, words sent and words received. specs/gateware.md section 5.3.

The words are not compared with a table of bits only. A model of an external codec reads and
writes them, which knows nothing but the clocks at the pins.
"""

from __future__ import annotations

import random
from collections.abc import Sequence
from dataclasses import dataclass

import cocotb
from or25_channels import RESET, Played, Player, Stimulus, ticks_of, ui_counts
from or25_sim import run

from or25_ref import AUDIO_SLOTS, FRAME_UIS

INPUTS = {
    "rst": 1, "ui_cnt": 10, "cfg_tdm": 1, "cfg_mclk_512": 1, "slot_valid": 1, "slot_idx": 3,
    "slot_word": 32, "sdin": 1, "loop": 2,
}
OUTPUTS = {
    "i2s_mclk": 1, "i2s_bclk": 1, "i2s_lrclk": 1, "i2s_sdout": 1,
    "cap_valid": 1, "cap_idx": 3, "cap_word": 32,
}
CAPTURE_LIMIT = 64  # cycles from the end of the last bit to cap_valid
WORD_BITS = 32


@dataclass(frozen=True)
class Mode:
    tdm: int
    mclk_512: int = 0

    @property
    def slots(self) -> int:
        return AUDIO_SLOTS if self.tdm else 2

    @property
    def bit_cycles(self) -> int:
        return 4 if self.tdm else 16

    @property
    def bits(self) -> int:
        return self.slots * WORD_BITS

    @property
    def sample_window(self) -> int:
        """In how many cycles before a falling edge of i2s_bclk i2s_sdin may be sampled."""
        return 2 if self.tdm else 6

    def pins(self, count: int) -> tuple[int, int, int]:
        """i2s_mclk, i2s_bclk and i2s_lrclk for a value of ui_cnt."""
        mclk = count & 1 if self.mclk_512 else count >> 1 & 1
        if self.tdm:
            return mclk, count >> 1 & 1, int(count < 4)
        return mclk, count >> 3 & 1, count >> 9


MODES = [Mode(0, 0), Mode(0, 1), Mode(1, 0), Mode(1, 1)]


def random_words(rng: random.Random) -> list[int]:
    return [rng.getrandbits(WORD_BITS) for _ in range(AUDIO_SLOTS)]


def setup(dut, mode: Mode, frames: int, counts: Sequence[int] | None = None) -> tuple[Player, Stimulus]:
    player = Player(dut, INPUTS, OUTPUTS)
    counts = counts or ui_counts(RESET + frames * FRAME_UIS)
    stimulus = player.stimulus(len(counts))
    stimulus.column("ui_cnt", counts)
    stimulus.hold(0, cfg_tdm=mode.tdm, cfg_mclk_512=mode.mclk_512)
    return player, stimulus


async def play(player: Player, stimulus: Stimulus, rng: random.Random) -> Played:
    stimulus.noise(rng, "slot_idx", "slot_word")
    played = await player.play(stimulus)
    played.check_idle("i2s_sdout", "cap_valid")
    return played


def send(stimulus: Stimulus, cycles: Sequence[int], words: Sequence[tuple[int, int]]) -> None:
    for cycle, (slot, word) in zip(cycles, words, strict=True):
        stimulus.pulse(cycle, slot_valid=1, slot_idx=slot, slot_word=word)


class Codec:
    """Finds the words at the pins as a codec does: it samples at the rising edges of i2s_bclk.

    I2S: a word starts with the second rising edge after a change of i2s_lrclk. TDM: the first word
    starts with the second rising edge after the start of the pulse on i2s_lrclk.
    """

    def __init__(self, mode: Mode, played: Played) -> None:
        self.mode = mode
        self.bclk = played.column("i2s_bclk")
        self.lrclk = played.column("i2s_lrclk")
        self.sdout = played.column("i2s_sdout")

    def rising_edges(self) -> list[int]:
        return [k for k in range(RESET, len(self.bclk)) if self.bclk[k] and not self.bclk[k - 1]]

    def read(self) -> list[list[int]]:
        """Return the slot words of all complete frames."""
        bits: list[int] | None = None
        frames = []
        last_select = None
        for cycle in self.rising_edges():
            # Data and i2s_lrclk have been stable since the falling edge
            before = slice(cycle - self.mode.bit_cycles // 2, cycle + 1)
            assert len(set(self.sdout[before])) == 1, f"i2s_sdout changes before the rising edge {cycle}"
            assert len(set(self.lrclk[before])) == 1, f"i2s_lrclk changes before the rising edge {cycle}"
            select = self.lrclk[cycle]
            if bits is not None:
                bits.append(self.sdout[cycle])
            start = select == self.mode.tdm and last_select == 1 - self.mode.tdm
            last_select = select
            if start:
                if bits is not None:
                    assert len(bits) == self.mode.bits, f"frame of {len(bits)} bits before cycle {cycle}"
                    frames.append(to_words(bits))
                bits = []
        return frames


def to_words(bits: Sequence[int]) -> list[int]:
    text = "".join(map(str, bits))
    return [int(text[k : k + WORD_BITS], 2) for k in range(0, len(text), WORD_BITS)]


def drive_sdin(stimulus: Stimulus, mode: Mode, words: Sequence[Sequence[int]]) -> None:
    """Send the words of each frame. Each bit is right only where it may be sampled.

    The first word starts one bit after the tick. Edge F is the one that makes i2s_bclk fall at
    the end of a bit. The cycles before this edge are F and the ones before it.
    """
    line = [0] * stimulus.length
    for n, frame in enumerate(words):
        bits = "".join(f"{word:032b}" for word in frame[: mode.slots])
        for number, bit in enumerate(bits):
            end = RESET + n * FRAME_UIS + (number + 2) * mode.bit_cycles
            for cycle in range(end - mode.bit_cycles + 1, end + 1):
                if cycle < len(line):
                    line[cycle] = int(bit) ^ (cycle <= end - mode.sample_window)
    stimulus.column("sdin", line)


def check_captures(played: Played, mode: Mode, ticks: Sequence[int], words: Sequence[Sequence[int]]) -> None:
    """ticks and words: the frames that must come. Words before the first of them do not count."""
    valid = played.cycles("cap_valid")
    first_end = ticks[0] + (WORD_BITS + 1) * mode.bit_cycles
    valid = [cycle for cycle in valid if cycle > first_end - mode.sample_window]
    for n, (tick, frame) in enumerate(zip(ticks, words, strict=True)):
        for slot in range(mode.slots):
            end = tick + ((slot + 1) * WORD_BITS + 1) * mode.bit_cycles
            if end + CAPTURE_LIMIT >= len(played.rows):
                return
            assert valid, f"frame {n}: slot {slot} did not come"
            cycle = valid.pop(0)
            got = played.value("cap_idx", cycle), played.value("cap_word", cycle)
            assert got == (slot, frame[slot]), f"frame {n}, slot {slot}: got {got[0]}, {got[1]:08x}, expected {frame[slot]:08x}"
            assert end - mode.sample_window < cycle <= end + CAPTURE_LIMIT, f"slot {slot} {cycle - end} cycles after its end"


@cocotb.test()
async def clock_pins(dut) -> None:
    """The clocks follow ui_cnt in every cycle, also where it jumps, and never stop."""
    rng = random.Random(1)
    for mode in MODES:
        counts = ui_counts(RESET + 2 * FRAME_UIS)
        while len(counts) < 4 * FRAME_UIS:
            start = rng.randrange(FRAME_UIS)
            counts += range(start, min(FRAME_UIS, start + rng.randint(1, 60)))
        player, stimulus = setup(dut, mode, 0, counts)
        played = await play(player, stimulus, rng)
        got = list(zip(played.column("i2s_mclk"), played.column("i2s_bclk"), played.column("i2s_lrclk")))
        for cycle in range(RESET, len(counts)):
            assert got[cycle] == mode.pins(counts[cycle]), f"{mode}, ui_cnt {counts[cycle]}: {got[cycle]}"


@cocotb.test()
async def words_sent(dut) -> None:
    """The codec reads the words that came in the frame before, in any order and at any time."""
    rng = random.Random(2)
    for mode in MODES:
        count = 12
        player, stimulus = setup(dut, mode, count + 3)
        # The codec knows where a frame starts from the second tick on
        expected = []
        for n in range(count):
            words = random_words(rng)
            # Slots without a word, more and more of them, and one frame with none at all
            present = [slot for slot in range(AUDIO_SLOTS) if n < 5 or rng.random() < 0.5]
            if n == 8:
                present = []
            rng.shuffle(present)
            tick = RESET + n * FRAME_UIS
            cycles = sorted(rng.sample(range(tick + 1, tick + FRAME_UIS), len(present)))
            if n == 1:
                cycles = list(range(tick + 1, tick + 9))
            elif n == 2:
                cycles = list(range(tick + FRAME_UIS - 8, tick + FRAME_UIS))
            send(stimulus, cycles, [(slot, words[slot]) for slot in present])
            expected.append([words[slot] if slot in present else 0 for slot in range(mode.slots)])
        expected += [[0] * mode.slots]
        played = await play(player, stimulus, rng)
        assert Codec(mode, played).read() == expected, mode


@cocotb.test()
async def every_bit_of_sdout(dut) -> None:
    """i2s_sdout in each cycle: one bit after i2s_lrclk, stable for the whole bit."""
    rng = random.Random(3)
    for mode in (Mode(0), Mode(1)):
        player, stimulus = setup(dut, mode, 4)
        sent = []
        for n in range(4):
            words = random_words(rng)
            send(stimulus, [RESET + n * FRAME_UIS + 100 + slot for slot in range(8)], list(enumerate(words)))
            sent += [int(bit) for word in words[: mode.slots] for bit in f"{word:032b}"]
        played = await play(player, stimulus, rng)
        # A frame of zeros and one bit, then the words
        bits = ([0] * (mode.bits + 1) + sent)[: 4 * mode.bits]
        expected = [bit for bit in bits for _ in range(mode.bit_cycles)]
        got = played.column("i2s_sdout")[RESET:]
        wrong = [cycle for cycle, (a, b) in enumerate(zip(got, expected, strict=True)) if a != b]
        assert not wrong, f"{mode}: first wrong level in cycle {wrong[0]}"


@cocotb.test()
async def words_received(dut) -> None:
    """i2s_sdin is right only in the cycles in which it may be sampled."""
    rng = random.Random(4)
    for mode in MODES:
        count = 8
        player, stimulus = setup(dut, mode, count)
        words = [random_words(rng) for _ in range(count)]
        words[1] = [0x80000000, 0x00000001] * 4
        drive_sdin(stimulus, mode, words)
        played = await play(player, stimulus, rng)
        check_captures(played, mode, ticks_of(ui_counts(stimulus.length)), words)


@cocotb.test()
async def loopback(dut) -> None:
    """i2s_sdout connected to i2s_sdin, with 0 to 2 registers on the way."""
    rng = random.Random(5)
    for mode in (Mode(0), Mode(1)):
        for registers in (0, 1, 2):
            count = 5
            player, stimulus = setup(dut, mode, count)
            stimulus.hold(0, loop=registers + 1)
            words = [[0] * AUDIO_SLOTS]
            for n in range(count - 1):
                words.append(random_words(rng))
                cycles = [RESET + n * FRAME_UIS + 8 + 60 * slot for slot in range(8)]
                send(stimulus, cycles, list(enumerate(words[-1])))
            played = await play(player, stimulus, rng)
            check_captures(played, mode, ticks_of(ui_counts(stimulus.length)), words)


@cocotb.test()
async def after_a_jump(dut) -> None:
    """When ui_cnt has jumped, the next frame that starts is complete, in both directions."""
    rng = random.Random(6)
    for mode in (Mode(0), Mode(1)):
        for source, target in ((300, 777), (900, 130), (515, 515), (640, 1000)):
            counts = [0] * RESET + [*range(source + 1), *range(target, FRAME_UIS)] + [*range(FRAME_UIS)] * 3
            player, stimulus = setup(dut, mode, 0, counts)
            ticks = ticks_of(counts)
            words = random_words(rng)
            send(stimulus, [ticks[0] + 20 + 30 * slot for slot in range(8)], list(enumerate(words)))
            stimulus.hold(0, loop=2)
            played = await play(player, stimulus, rng)
            check_captures(played, mode, ticks[1:3], [words, [0] * 8])


@cocotb.test()
async def reset_in_the_middle(dut) -> None:
    """Words that came before a reset are not sent after it."""
    rng = random.Random(7)
    for mode in (Mode(0), Mode(1)):
        for cut in (400, 1500):
            start = cut + 2 * RESET
            counts = [*ui_counts(RESET + cut), *ui_counts(RESET + 3 * FRAME_UIS)]
            player, stimulus = setup(dut, mode, 0, counts)
            send(stimulus, [RESET + 50 + slot for slot in range(8)], [(slot, 0xFFFFFFFF) for slot in range(8)])
            stimulus.hold(start - RESET, rst=1)
            stimulus.hold(start, rst=0)
            played = await play(player, stimulus, rng)
            played.check_idle("i2s_sdout", "cap_valid", first=start - RESET, last=start)
            assert not any(played.column("i2s_sdout")[start:]), f"{mode}, reset after {cut} cycles"


def test_i2s() -> None:
    run("or25_i2s_bench", __file__)

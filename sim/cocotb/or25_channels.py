# SPDX-License-Identifier: Apache-2.0
"""Helpers for the tests of rtl/channels, specs/gateware.md section 5.

These tests run for hundreds of frames of 1024 cycles. So a test first writes a table with the
inputs of every cycle, hdl/or25_player.sv plays it, and the test then checks the trace. Cycle k is
line k of both: the inputs that edge k samples, and the outputs just after edge k.

"At most n cycles after" an event in cycle k means: visible after edge k + n at the latest.
"""

from __future__ import annotations

import random
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from cocotb.triggers import RisingEdge, Timer
from or25_sim import REPO_ROOT

from or25_ref import FRAME_UIS

RESET = 3  # cycles with rst = 1 at the start of a table
FIFO_GAP = 8  # least distance between two write events of or25_record_fifo


class Stimulus:
    """The inputs of a module for every cycle. A signal that is not set is 0."""

    def __init__(self, fields: Mapping[str, int], length: int) -> None:
        """fields: name and width of each signal, in the order of "drive" in the bench."""
        self.length = length
        self._place: dict[str, tuple[int, int]] = {}
        shift = 0
        for name, width in reversed(fields.items()):
            self._place[name] = (shift, (1 << width) - 1)
            shift += width
        self._pulses: list[int] = [0] * length  # values for one cycle
        self._pulse_masks: dict[int, int] = {}
        self._holds: dict[int, tuple[int, int]] = {}  # cycle -> (mask, value) from there on
        self.hold(0, rst=1)
        self.hold(RESET, rst=0)

    def _pack(self, signals: Mapping[str, int]) -> tuple[int, int]:
        mask = word = 0
        for name, value in signals.items():
            shift, ones = self._place[name]
            assert 0 <= value <= ones, f"{name} = {value}"
            mask |= ones << shift
            word |= value << shift
        return mask, word

    def pulse(self, cycle: int, **signals: int) -> None:
        """Set signals for one cycle. They replace the values of hold and column."""
        mask, word = self._pack(signals)
        self._pulses[cycle] = (self._pulses[cycle] & ~mask) | word
        self._pulse_masks[cycle] = self._pulse_masks.get(cycle, 0) | mask

    def hold(self, cycle: int, **signals: int) -> None:
        """Set signals from this cycle on."""
        mask, word = self._pack(signals)
        old_mask, old_word = self._holds.get(cycle, (0, 0))
        self._holds[cycle] = (old_mask | mask, (old_word & ~mask) | word)

    def column(self, name: str, values: Sequence[int]) -> None:
        """Set a signal in every cycle."""
        shift, ones = self._place[name]
        assert len(values) == self.length and 0 <= min(values) and max(values) <= ones, name
        masks = self._pulse_masks
        for cycle, value in enumerate(values):
            if value and not (cycle in masks and masks[cycle] >> shift & 1):
                self._pulses[cycle] |= value << shift

    def noise(self, rng: random.Random, *names: str) -> None:
        """Fill signals that have no meaning in some cycles with random values.

        Call it after the pulses, which it leaves alone.
        """
        for name in names:
            ones = self._place[name][1]
            self.column(name, rng.choices([0, ones, *(rng.randint(0, ones) for _ in range(62))], k=self.length))

    def lines(self) -> Iterable[str]:
        held = 0
        masks = self._pulse_masks
        for cycle, word in enumerate(self._pulses):
            if cycle in self._holds:
                mask, value = self._holds[cycle]
                held = (held & ~mask) | value
            base = held & ~masks[cycle] if cycle in masks else held
            yield f"{base | word:x}\n"


class Played:
    """The outputs of a module for every cycle."""

    def __init__(self, fields: Mapping[str, int], rows: list[str]) -> None:
        self.rows = rows
        self._place: dict[str, slice] = {}
        start = 0
        for name, width in fields.items():
            self._place[name] = slice(start, start + (width + 3) // 4)
            start = self._place[name].stop
        assert len(rows[0]) == start, "seen of the bench does not fit the list of outputs"

    def value(self, name: str, cycle: int) -> int:
        text = self.rows[cycle][self._place[name]]
        assert not set(text) & set("xXzZ"), f"{name} is unknown after cycle {cycle}: {text}"
        return int(text, 16)

    def column(self, name: str) -> list[int]:
        place = self._place[name]
        texts = [row[place] for row in self.rows]
        try:
            return [int(text, 16) for text in texts]
        except ValueError:
            bad = next(k for k, text in enumerate(texts) if set(text) & set("xXzZ"))
            raise AssertionError(f"{name} is unknown after cycle {bad}") from None

    def cycles(self, name: str) -> list[int]:
        """Cycles after which a signal of one bit is 1."""
        return [cycle for cycle, value in enumerate(self.column(name)) if value]

    def check_idle(self, *names: str, first: int = 0, last: int = RESET) -> None:
        """Signals must be 0 in reset."""
        for name in names:
            for cycle in range(first, last):
                assert self.value(name, cycle) == 0, f"{name} is not 0 in reset, cycle {cycle}"


class Player:
    def __init__(self, bench, inputs: Mapping[str, int], outputs: Mapping[str, int]) -> None:
        self.player = bench.player if hasattr(bench, "player") else bench.bench.player
        self.inputs = inputs
        self.outputs = outputs
        # The build directory of or25_sim.run
        self.folder = REPO_ROOT / "sim" / "build" / bench._name

    def stimulus(self, length: int) -> Stimulus:
        return Stimulus(self.inputs, length)

    async def play(self, stimulus: Stimulus) -> Played:
        paths = {"stimulus_path": self.folder / "stimulus.txt", "trace_path": self.folder / "trace.txt"}
        with open(paths["stimulus_path"], "w", encoding="ascii", newline="\n") as file:
            file.writelines(stimulus.lines())
        for name, path in paths.items():
            # A path is a Verilog string: 8 bits per character, unused ones in front are 0
            getattr(self.player, name).value = int.from_bytes(path.as_posix().encode(), "big")
        self.player.length.value = stimulus.length
        self.player.go.value = 1
        await RisingEdge(self.player.done)
        self.player.go.value = 0
        await Timer(1, "ns")
        # $writememh may add comments with addresses
        text = paths["trace_path"].read_text(encoding="ascii")
        rows = [line for line in text.split("\n") if line and line[0] != "/"]
        assert len(rows) == stimulus.length, f"{len(rows)} of {stimulus.length} cycles were played"
        moved = int(self.player.moved.value)
        assert moved < 0, f"an output changed without a clock edge after cycle {moved}"
        return Played(self.outputs, rows)


# ---- Local frames ----


def ui_counts(length: int, reset: int = RESET) -> list[int]:
    """ui_cnt for every cycle. As in or25_pfd, it is 0 in reset and in the first cycle after it."""
    return [0] * reset + [cycle % FRAME_UIS for cycle in range(length - reset)]


def ticks_of(counts: Sequence[int], reset: int = RESET) -> list[int]:
    return [cycle for cycle, count in enumerate(counts) if count == 0 and cycle >= reset]


class Timeline:
    """A value that changes in some cycles, such as the held boundary descriptor."""

    def __init__(self, first) -> None:
        self.changes = [(0, first)]

    def set(self, cycle: int, value) -> None:
        assert cycle >= self.changes[-1][0], "changes must be in order"
        if cycle == self.changes[-1][0]:
            self.changes.pop()
        self.changes.append((cycle, value))

    def within(self, first: int, last: int) -> list:
        """All values from cycle first to cycle last, without repetitions."""
        found: list = []
        current = None
        for cycle, value in self.changes:
            if cycle <= first:
                current = value
                continue
            if not found:
                found.append(current)
            if cycle > last:
                break
            if value not in found:
                found.append(value)
        return found or [current]


def drive_bd(stimulus: Stimulus, line: Timeline) -> None:
    """Drive bd_valid and bd from a Timeline of int or None."""
    for cycle, bd in line.changes:
        stimulus.hold(cycle, bd_valid=int(bd is not None), bd=bd or 0)


def mixes(old: int, new: int) -> Iterable[int]:
    """All values that take each bit from either old or new."""
    changed = old ^ new
    part = changed
    while True:
        yield new ^ part
        if not part:
            return
        part = (part - 1) & changed


def pack_map(slots: Sequence) -> int:
    """run_map for a list of 8 SlotMap."""
    return sum((slot.size - 1 << 6 | slot.first_byte) << 8 * n for n, slot in enumerate(slots))


# ---- Records ----


@dataclass(frozen=True)
class Record:
    commit: int  # cycle after which rec_commit was visible
    words: list[int]  # header first


def collect_records(played: Played) -> tuple[list[Record], int]:
    """Read the write side of or25_record_fifo. Return the records and the number of aborts."""
    kinds = ("rec_valid", "rec_commit", "rec_abort")
    events = sorted((cycle, kind) for kind in kinds for cycle in played.cycles(kind))
    records: list[Record] = []
    body: list[int] = []
    aborts = 0
    before = -FIFO_GAP
    for cycle, kind in events:
        assert cycle - before >= FIFO_GAP, f"{kind} after cycle {cycle}, only {cycle - before} after the last event"
        before = cycle
        if kind == "rec_valid":
            body.append(played.value("rec_data", cycle))
        elif kind == "rec_abort":
            body = []
            aborts += 1
        else:
            records.append(Record(cycle, [played.value("rec_header", cycle), *body]))
            body = []
    assert not body, "the last record has no end"
    return records, aborts


def hex_words(words: Sequence[int]) -> str:
    return " ".join(f"{word:08x}" for word in words)


def match_records(
    records: list[Record],
    events: Sequence[tuple[int, list[list[int]]]],
    limit: int = 500,
) -> None:
    """Compare records with the events that cause them, one record or none for each.

    events: cycle of blk_valid or frame_end, and the allowed records. An empty one means none.
    """
    left = list(records)
    for cycle, allowed in events:
        in_time = bool(left) and cycle <= left[0].commit <= cycle + limit
        if in_time and left[0].words in allowed:
            left.pop(0)
            continue
        if [] not in allowed:
            got = f"got {hex_words(left[0].words)} after cycle {left[0].commit}" if left else "got none"
            wanted = " or ".join(hex_words(words) for words in allowed)
            raise AssertionError(f"event in cycle {cycle}: expected {wanted}, {got}")
    assert not left, f"record without an event after cycle {left[0].commit}: {hex_words(left[0].words)}"

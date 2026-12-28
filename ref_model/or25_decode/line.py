# SPDX-License-Identifier: MIT
"""From edges to frames, specs/capture_analysis.md section 3.

Nothing here depends on the preamble table, the bit order or the parity rule, because a recording
is meant to answer questions about them.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from itertools import chain, islice

from or25_ref import FRAME_UIS

from .recording import Recording

RATES_HZ = (44_100, 48_000)
LONGEST_PULSE_UIS = 8
PREAMBLE_UIS = 8
_PROBE_EDGES = 3000
_PIECE_EDGES = 4096
# Loop gains per edge. The grid settles within about 100 edges.
_PHASE_GAIN, _PERIOD_GAIN, _SHIFT_GAIN = 0.05, 0.0006, 0.01
_LARGEST_OFFSET = 1e-3  # of the period


class SignalError(ValueError):
    """The recording does not hold a signal of a known rate."""


@dataclass
class SignalQuality:
    """What the recovery of the UIs measured. All in seconds unless named otherwise."""

    nominal_rate_hz: int = 0
    uis: int = 0  # recovered, and how long they took
    duration: float = 0.0
    shift: float = 0.0  # rising edges are this much late and falling ones early
    edges: int = 0
    glitches: int = 0
    signal_losses: int = 0
    square_sum: float = 0.0
    largest_error: float = 0.0

    @property
    def ui(self) -> float:
        return self.duration / self.uis if self.uis else 0.0

    @property
    def rate_ppm(self) -> float:
        """Difference of the frame rate from the nominal one, by the clock of the analyser."""
        return (1 / (self.ui * FRAME_UIS * self.nominal_rate_hz) - 1) * 1e6

    @property
    def rms_error(self) -> float:
        """Of the edges against the grid, without the pulse width distortion."""
        return math.sqrt(self.square_sum / self.edges) if self.edges else 0.0

    @property
    def pulse_width_distortion(self) -> float:
        """High pulses are longer by this, low pulses shorter."""
        return -2 * self.shift


def find_rate(edges: list[float]) -> int:
    """The nominal frame rate that fits the distances between edges of the same direction."""
    best, best_misfit = 0, 0.15  # any other signal gives about 0.25
    for rate in RATES_HZ:
        ui = 1 / (rate * FRAME_UIS)
        steps = [(b - a) / ui for a, b in zip(edges, edges[2:]) if b - a < 6.5 * ui]
        if len(steps) < 100:
            continue
        misfit = sum(abs(step - round(step)) for step in steps) / len(steps)
        if misfit < best_misfit:
            best, best_misfit = rate, misfit
    if not best:
        raise SignalError("No signal of 44.1 or 48 kHz. Is it the right channel, and the sample rate high enough?")
    return best


@dataclass(frozen=True)
class UiPiece:
    """Recovered UIs as a string of 0 and 1."""

    time: float  # of the first UI
    ui: float
    uis: str
    restart: bool  # there was no signal before it


def recover_uis(recording: Recording, quality: SignalQuality) -> Iterator[UiPiece]:
    """Follow the UI grid from edge to edge. Fills in quality on the way."""
    source = iter(recording.edges)
    probe = list(islice(source, _PROBE_EDGES))
    quality.nominal_rate_hz = find_rate(probe)
    nominal = 1 / (quality.nominal_rate_hz * FRAME_UIS)
    low, high = nominal * (1 - _LARGEST_OFFSET), nominal * (1 + _LARGEST_OFFSET)
    runs = [[text * n for n in range(LONGEST_PULSE_UIS + 1)] for text in "01"]

    ui, shift = nominal, 0.0
    level = recording.first_level  # before the edge
    grid = begin = -math.inf
    restart = True
    parts: list[str] = []

    def piece() -> UiPiece:
        return UiPiece(begin, ui, "".join(parts), restart)

    for time in chain(probe, source):
        distance = time - grid - (-shift if level else shift)
        steps = round(distance / ui) if distance < 1 else LONGEST_PULSE_UIS + 1
        if steps > LONGEST_PULSE_UIS:
            if parts:
                yield piece()
                parts, restart = [], True
                quality.signal_losses += 1
            grid = begin = time + (shift if level else -shift)
        elif steps <= 0:
            quality.glitches += 1
        else:
            parts.append(runs[level][steps])
            error = distance - steps * ui
            advance = steps * ui + _PHASE_GAIN * error
            grid += advance
            quality.uis += steps
            quality.duration += advance
            ui = min(high, max(low, ui + _PERIOD_GAIN * error))
            shift += _SHIFT_GAIN * (-error if level else error)
            quality.edges += 1
            quality.square_sum += error * error
            quality.largest_error = max(quality.largest_error, abs(error))
            if len(parts) >= _PIECE_EDGES:
                quality.shift = shift
                yield piece()
                parts, restart, begin = [], False, grid
        level = 1 - level
    quality.shift = shift
    if parts:
        yield piece()


@dataclass(frozen=True)
class RawFrame:
    """A frame as it was sent, without any reading of its content."""

    time: float
    lock: int  # goes up with each new search
    number: int  # of the frame since then
    preamble: str  # 8 UIs, as if the level before had been 0
    bits: int | None  # wire bits 4 to 511, the first on top. None after a line code violation.

    @property
    def known_start(self) -> bool:
        """There was a pulse of 3 UIs where the frame has to start."""
        return _starts_frame("0" + self.preamble, 1)


# A pulse of exactly 3 UIs. Only preambles have one.
_LONG_PULSE = re.compile(r"(?<=0)111(?!1)|(?<=1)000(?!0)")
_INVERT = str.maketrans("01", "10")
_ALL_ONES = (1 << (FRAME_UIS - PREAMBLE_UIS) // 2) - 1
_MOST_MISSES = 3
_LARGEST_SLIP = 4


def _starts_frame(uis: str, place: int) -> bool:
    return bool(_LONG_PULSE.match(uis, place)) and not _LONG_PULSE.search(uis, max(0, place - 7), place + 2)


def _decode(uis: str, last: str) -> int | None:
    """Bits of a series of UI pairs after the level last, or None if a pair does not begin with an edge."""
    first, second = uis[0::2], uis[1::2]
    begin = int(first, 2)
    if begin ^ int(last + second[:-1], 2) != _ALL_ONES:
        return None
    return begin ^ int(second, 2)


def find_frames(pieces: Iterable[UiPiece]) -> Iterator[RawFrame]:
    """Find the frame grid by its long pulses and cut the UIs into frames."""
    text, base = "", 0  # UIs not used yet, and the number of the first of them
    marks: list[tuple[int, float, float]] = []  # number of a UI, its time and the period
    place = 1  # of the next frame or of the search. The UI before it is needed too.
    lock = number = misses = 0
    locked = False

    def time_at(position: int) -> float:
        while len(marks) > 1 and marks[1][0] <= position:
            marks.pop(0)
        count, time, period = marks[0]
        return time + (position - count) * period

    for piece in pieces:
        if piece.restart:
            # It begins with an edge, so the level before it was the other one
            text, base, marks, place, locked = piece.uis[0].translate(_INVERT), -1, [], 1, False
        marks.append((base + len(text), piece.time, piece.ui))
        text += piece.uis
        while True:
            if not locked:
                start = None
                for pulse in _LONG_PULSE.finditer(text, place):
                    place = pulse.start()
                    if place + 2 * FRAME_UIS + PREAMBLE_UIS > len(text):
                        break
                    if all(_starts_frame(text, place + k * FRAME_UIS) for k in range(3)):
                        start = place
                        break
                else:
                    place = max(place, len(text) - 3)
                if start is None:
                    break
                locked, number, misses = True, 0, 0
                lock += 1
            # The next frame must be here too, to look for a slip
            if place + 2 * FRAME_UIS + _LARGEST_SLIP + PREAMBLE_UIS > len(text):
                break
            if _starts_frame(text, place):
                misses = 0
            else:
                slip = next(
                    (s for n in range(1, _LARGEST_SLIP + 1) for s in (-n, n)
                     if _starts_frame(text, place + s) and _starts_frame(text, place + s + FRAME_UIS)), 0)
                place += slip
                misses = 0 if slip else misses + 1
                if misses >= _MOST_MISSES:
                    locked = False
                    continue
            last, preamble = text[place - 1], text[place : place + PREAMBLE_UIS]
            yield RawFrame(
                time_at(base + place), lock, number,
                preamble.translate(_INVERT) if last == "1" else preamble,
                _decode(text[place + PREAMBLE_UIS : place + FRAME_UIS], preamble[-1]))
            place += FRAME_UIS
            number += 1
        used = max(0, place - PREAMBLE_UIS)
        text, base, place = text[used:], base + used, place - used

# SPDX-License-Identifier: MIT
"""Recordings of logic analysers as a series of edges, specs/capture_analysis.md section 2."""

from __future__ import annotations

import configparser
import re
import struct
import zipfile
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from itertools import islice
from pathlib import Path


class RecordingError(ValueError):
    """The file cannot be read as a recording."""


@dataclass(frozen=True)
class Recording:
    """A signal as its level at the start and the times in seconds at which it changes."""

    first_level: int
    edges: Iterable[float]


_PIECE = 1 << 22  # bytes of samples that are looked at in one go


def edges_of_samples(pieces: Iterable[bytes], rate_hz: float) -> Recording:
    """pieces: one byte for each sample, 0 or 1."""
    source = iter(pieces)
    first = next((piece for piece in source if piece), None)
    if first is None:
        raise RecordingError("There are no samples")

    def edges() -> Iterator[float]:
        level, begin = first[0], 0
        piece = first
        while True:
            place = 0
            while (place := piece.find(1 - level, place)) >= 0:
                yield (begin + place) / rate_hz
                level = 1 - level
            begin += len(piece)
            following = next(source, None)
            if following is None:
                return
            piece = following

    return Recording(first[0], edges())


def _one_channel(pieces: Iterable[bytes], channel: int, unit: int) -> Iterator[bytes]:
    if not 0 <= channel < 8 * unit:
        raise RecordingError(f"There is no channel {channel}, only 0 to {8 * unit - 1}")
    table = bytes(value >> channel % 8 & 1 for value in range(256))
    skip = 0  # the bytes of a sample can be in two pieces
    for piece in pieces:
        yield piece[(channel // 8 - skip) % unit :: unit].translate(table)
        skip = (skip + len(piece)) % unit


def _number(channel: str | None) -> int:
    if channel is None:
        return 0
    if not channel.isdecimal():
        raise RecordingError(f"This format needs the number of the channel, not {channel!r}")
    return int(channel)


def _raw(path: Path, channel: str | None, rate_hz: float | None) -> Recording:
    if not rate_hz:
        raise RecordingError("A raw file does not tell its sample rate")

    def pieces() -> Iterator[bytes]:
        with path.open("rb") as file:
            while piece := file.read(_PIECE):
                yield piece

    return edges_of_samples(_one_channel(pieces(), _number(channel), 1), rate_hz)


_UNITS = {"": 1.0, "k": 1e3, "M": 1e6, "G": 1e9}


def _sigrok(path: Path, channel: str | None, rate_hz: float | None) -> Recording:
    with zipfile.ZipFile(path) as archive:
        text = archive.read("metadata").decode("utf-8")
        names = set(archive.namelist())
    metadata = configparser.ConfigParser()
    metadata.read_string(text)
    device = next((metadata[name] for name in metadata.sections() if "capturefile" in metadata[name]), None)
    if device is None:
        raise RecordingError("The file has no logic channels")
    rate = re.fullmatch(r"([\d.]+)\s*([kMG]?)(?:Hz)?", device.get("samplerate", "").strip())
    if rate and not rate_hz:
        rate_hz = float(rate[1]) * _UNITS[rate[2]]
    if not rate_hz:
        raise RecordingError("The file does not tell its sample rate")
    labels = {device[key]: int(key[5:]) - 1 for key in device if re.fullmatch(r"probe\d+", key)}
    number = labels[channel] if channel in labels else _number(channel)
    base = device["capturefile"]
    parts = [base] if base in names else []
    while f"{base}-{len(parts) + 1}" in names:
        parts.append(f"{base}-{len(parts) + 1}")

    def pieces() -> Iterator[bytes]:
        with zipfile.ZipFile(path) as archive:
            for part in parts:
                with archive.open(part) as file:
                    while piece := file.read(_PIECE):
                        yield piece

    return edges_of_samples(_one_channel(pieces(), number, device.getint("unitsize", 1)), rate_hz)


def _changes(points: Iterator[tuple[float, int]]) -> Recording:
    """Points at which the level is given, whether it changes there or not."""
    first = next(points, None)
    if first is None:
        raise RecordingError("The channel has no data")

    def edges() -> Iterator[float]:
        level = first[1]
        for time, new in points:
            if new != level:
                level = new
                yield time

    return Recording(first[1], edges())


_SECONDS = {"s": 1.0, "ms": 1e-3, "us": 1e-6, "ns": 1e-9, "ps": 1e-12, "fs": 1e-15}


def _vcd(path: Path, channel: str | None, _rate: float | None) -> Recording:
    head = ""
    with path.open(encoding="utf-8", errors="replace") as file:
        for line in file:
            head += line
            if "$enddefinitions" in line:
                break
    scale = re.search(r"\$timescale\s+(\d+)\s*([munpf]?s)\s+\$end", head)
    signals = re.findall(r"\$var\s+\w+\s+1\s+(\S+)\s+(\S+).*?\$end", head)
    if not scale or not signals:
        raise RecordingError("The VCD file has no time scale or no signal of one bit")
    unit = int(scale[1]) * _SECONDS[scale[2]]
    names = {name: code for code, name in signals}
    if channel in names:
        code = names[channel]
    elif _number(channel) < len(signals):
        code = signals[_number(channel)][0]
    else:
        raise RecordingError(f"There is no channel {channel}, only {', '.join(names)}")

    def points() -> Iterator[tuple[float, int]]:
        time = 0
        wanted = {"0" + code: 0, "1" + code: 1}
        with path.open(encoding="utf-8", errors="replace") as file:
            for line in file:  # the header
                if "$enddefinitions" in line:
                    break
            for line in file:
                for word in line.split():
                    if word[0] == "#":
                        time = int(word[1:])
                    elif word in wanted:
                        yield time * unit, wanted[word]

    return _changes(points())


def _csv(path: Path, channel: str | None, _rate: float | None) -> Recording:
    with path.open(encoding="utf-8-sig") as file:
        names = [name.strip().strip('"') for name in file.readline().split(",")]
    if len(names) < 2 or not names[0].lower().startswith("time"):
        raise RecordingError("The first line must name a time column and the channels")
    if channel in names[1:]:
        column = names.index(channel)
    elif _number(channel) + 1 < len(names):
        column = _number(channel) + 1
    else:
        raise RecordingError(f"There is no channel {channel}, only {', '.join(names[1:])}")

    def points() -> Iterator[tuple[float, int]]:
        with path.open(encoding="utf-8-sig") as file:
            for line in islice(file, 1, None):
                cells = line.split(",")
                if len(cells) > column:
                    yield float(cells[0]), int(cells[column])

    return _changes(points())


_SALEAE = struct.Struct("<8siiIddQ")


def _saleae(path: Path, _channel: str | None, _rate: float | None) -> Recording:
    with path.open("rb") as file:
        header = file.read(_SALEAE.size)
    if len(header) < _SALEAE.size or not header.startswith(b"<SALEAE>"):
        raise RecordingError("This is not a file of Saleae Logic 2")
    _, version, kind, first_level, _, _, count = _SALEAE.unpack(header)
    if version != 0 or kind != 0:
        raise RecordingError(f"Only digital data of version 0 can be read, not type {kind}, version {version}")

    def edges() -> Iterator[float]:
        with path.open("rb") as file:
            file.seek(_SALEAE.size)
            left = count
            while left > 0:
                data = file.read(8 * min(left, 1 << 16))
                if not data or len(data) % 8:
                    raise RecordingError("The file ends too early")
                left -= len(data) // 8
                yield from struct.unpack(f"<{len(data) // 8}d", data)

    return Recording(first_level & 1, edges())


_FORMATS = {".sr": _sigrok, ".vcd": _vcd, ".csv": _csv, ".bin": _saleae, ".raw": _raw}


def open_recording(path: str | Path, *, channel: str | None = None, rate_hz: float | None = None) -> Recording:
    """channel: its name or number, the first one by default. rate_hz: if the file does not tell it."""
    path = Path(path)
    if path.suffix.lower() not in _FORMATS:
        raise RecordingError(f"Unknown file type {path.suffix!r}, known are {', '.join(_FORMATS)}")
    try:
        return _FORMATS[path.suffix.lower()](path, channel, rate_hz)
    except (zipfile.BadZipFile, KeyError, configparser.Error) as error:
        raise RecordingError(f"The file is damaged: {error}") from error

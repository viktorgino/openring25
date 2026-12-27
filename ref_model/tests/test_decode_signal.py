# SPDX-License-Identifier: MIT
"""or25_decode: files, UIs and frames, specs/capture_analysis.md sections 1 to 3."""

from __future__ import annotations

import random
import struct
import zipfile
from dataclasses import replace
from itertools import accumulate
from pathlib import Path

import pytest
from recordings import CLEAN, Line, Ring

from or25_decode import (
    RawFrame,
    Recording,
    RecordingError,
    SignalError,
    SignalQuality,
    edges_of_samples,
    find_frames,
    open_recording,
    recover_uis,
    to_model,
)
from or25_ref import FrameWireProfile, Or25FrameLockFsm

UI = 1 / (44_100 * 1024)


def decode(edges, first_level: int = 0) -> tuple[list[RawFrame], SignalQuality]:
    quality = SignalQuality()
    return list(find_frames(recover_uis(Recording(first_level, edges), quality))), quality


# ---- Files ----

TIMES = [1e-6, 3e-6, 3.5e-6, 9e-6]  # the level is 0 at first


def samples(rate: int = 2_000_000, size: int = 24) -> list[int]:
    return [sum(k / rate >= time - 1e-12 for time in TIMES) % 2 for k in range(size)]


def write_sr(path: Path, metadata: str, parts: dict[str, bytes]) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("version", "2")
        archive.writestr("metadata", metadata)
        for name, data in parts.items():
            archive.writestr(name, data)
    return path


SR = "[global]\nsigrok version=0.5.2\n\n[device 1]\ncapturefile=logic-1\ntotal probes=16\n" \
     "samplerate=2 MHz\nprobe1=CLK\nprobe10=RX\nunitsize=2\n"


def _sr(path: Path) -> tuple[Path, dict]:
    data = b"".join(bytes([k % 2, bit << 1 | (1 - bit)]) for k, bit in enumerate(samples()))
    # The second piece begins in the middle of a sample
    return write_sr(path / "a.sr", SR, {"logic-1-1": data[:9], "logic-1-2": data[9:]}), {"channel": "RX"}


def _vcd(path: Path) -> tuple[Path, dict]:
    lines = ["$timescale 100 ns $end", "$scope module top $end", "$var wire 1 ! CLK $end",
             "$var wire 1 \" RX $end", "$upscope $end", "$enddefinitions $end", '#0 0! 0"']
    lines += [f'#{round(time * 1e7)} {(k + 1) % 2}" 1!' for k, time in enumerate(TIMES)]
    (path / "a.vcd").write_text("\n".join(lines))
    return path / "a.vcd", {"channel": "RX"}


def _csv(path: Path) -> tuple[Path, dict]:
    lines = ["Time [s],CLK,RX", "0.0,0,0", "0.0000005,1,0"]
    lines += [f"{time:.9f},1,{(k + 1) % 2}" for k, time in enumerate(TIMES)]
    (path / "a.csv").write_text("\n".join(lines) + "\n")
    return path / "a.csv", {"channel": "1"}


def _bin(path: Path) -> tuple[Path, dict]:
    head = struct.pack("<8siiIddQ", b"<SALEAE>", 0, 0, 0, 0.0, 12e-6, len(TIMES))
    (path / "a.bin").write_bytes(head + struct.pack("<4d", *TIMES))
    return path / "a.bin", {}


def _raw(path: Path) -> tuple[Path, dict]:
    (path / "a.raw").write_bytes(bytes(0x80 | bit << 3 for bit in samples()))
    return path / "a.raw", {"channel": "3", "rate_hz": 2e6}


@pytest.mark.parametrize("write", [_sr, _vcd, _csv, _bin, _raw])
def test_each_format_gives_the_same_edges(write, tmp_path: Path) -> None:
    path, options = write(tmp_path)
    recording = open_recording(path, **options)
    assert recording.first_level == 0
    assert list(recording.edges) == pytest.approx(TIMES)


def test_edges_at_the_border_of_pieces() -> None:
    recording = edges_of_samples([b"", b"\1\1\0", b"\1", b"", b"\1\0"], 1.0)
    assert recording.first_level == 1
    assert list(recording.edges) == [2, 3, 5]


@pytest.mark.parametrize(
    ("name", "content", "options", "message"),
    [
        ("a.xyz", b"", {}, "Unknown file type"),
        ("a.raw", b"\0", {}, "sample rate"),
        ("a.raw", b"", {"rate_hz": 1.0}, "no samples"),
        ("a.raw", b"\0", {"rate_hz": 1.0, "channel": "8"}, "no channel 8"),
        ("a.raw", b"\0", {"rate_hz": 1.0, "channel": "RX"}, "number of the channel"),
        ("a.sr", b"no zip", {}, "damaged"),
        ("a.bin", b"\0" * 60, {}, "Saleae"),
        ("a.bin", struct.pack("<8siiIddQ", b"<SALEAE>", 0, 1, 0, 0, 0, 0), {}, "type 1"),
        ("a.vcd", b"$enddefinitions $end\n", {}, "time scale"),
        ("a.vcd", b"$timescale 1ns $end $var wire 1 ! D $end\n$enddefinitions $end\n", {}, "no data"),
        ("a.vcd", b"$timescale 1ns $end $var wire 1 ! D $end\n$enddefinitions $end\n", {"channel": "1"}, "only D"),
        ("a.csv", b"1,2\n", {}, "first line"),
        ("a.csv", b"Time,D\n0,1\n", {"channel": "4"}, "only D"),
    ],
)
def test_unusable_files_are_refused(name: str, content: bytes, options: dict, message: str, tmp_path: Path) -> None:
    (tmp_path / name).write_bytes(content)
    with pytest.raises(RecordingError, match=message):
        open_recording(tmp_path / name, **options)


@pytest.mark.parametrize(
    ("metadata", "message"), [("[global]\n", "no logic"), (SR.replace("samplerate=2 MHz\n", ""), "sample rate")])
def test_unusable_sigrok_files_are_refused(metadata: str, message: str, tmp_path: Path) -> None:
    with pytest.raises(RecordingError, match=message):
        open_recording(write_sr(tmp_path / "a.sr", metadata, {}))


def test_a_short_saleae_file_is_noticed(tmp_path: Path) -> None:
    path, _ = _bin(tmp_path)
    path.write_bytes(path.read_bytes()[:-3])
    with pytest.raises(RecordingError, match="too early"):
        list(open_recording(path).edges)


# ---- UIs and frames ----


@pytest.mark.parametrize("profile", [FrameWireProfile(), FrameWireProfile(msb_first=False, parity_covers_bd=False)])
@pytest.mark.parametrize("bd", [4, 11, 15])
def test_frames_are_those_of_the_reference_model(profile: FrameWireProfile, bd: int) -> None:
    uis = Ring(frame_profile=profile, bd=bd).frames(48)
    frames, _ = decode(CLEAN.edges(uis))
    fsm = Or25FrameLockFsm(k_lock=1, profile=profile)
    wanted = [out for out in fsm.push_uis([0, *map(int, uis)]) if out.frame_locked]
    # The model needs one more preamble before it locks, the decoder leaves out the last two frames
    assert len(frames) == 46
    assert [to_model(frame, profile) for frame in frames[1:]] == wanted[: len(frames) - 1]


@pytest.mark.parametrize(
    "line",
    [
        Line(),
        Line(frame_rate=48_000 * (1 - 300e-6)),
        Line(sample_rate=200e6, longer_high=3e-9, jitter=0.8e-9),
        Line(frame_rate=48_000, sample_rate=200e6, longer_high=-3e-9, jitter=0.8e-9),
        Line(sample_rate=500e6, longer_high=6e-9, jitter=0.5e-9),
    ],
)
def test_frames_survive_the_way_into_the_file(line: Line) -> None:
    uis = Ring().frames(256)
    frames, quality = decode(line.edges(uis, begin=1e-3))
    wanted, _ = decode(CLEAN.edges(uis))
    assert [frame.bits for frame in frames] == [frame.bits for frame in wanted]
    assert [frame.preamble for frame in frames] == [frame.preamble for frame in wanted]
    assert None not in [frame.bits for frame in frames]
    nominal = round(line.frame_rate, -2)
    assert quality.nominal_rate_hz == nominal
    assert quality.rate_ppm == pytest.approx((line.frame_rate / nominal - 1) * 1e6, abs=3)
    assert quality.pulse_width_distortion == pytest.approx(line.longer_high, abs=0.5e-9)
    # A sample adds an error between 0 and its period, a mean one of which cannot be seen
    assert quality.rms_error == pytest.approx((line.jitter**2 + (1 / line.sample_rate) ** 2 / 12) ** 0.5, rel=0.15)
    for k in (0, 100, 250):
        assert frames[k].time == pytest.approx(1e-3 + k / line.frame_rate, abs=UI)


def test_an_inverted_signal_gives_the_same_frames() -> None:
    uis = Ring().frames(32)
    edges = CLEAN.edges(uis)
    normal, inverted = decode(edges)[0], decode(edges, first_level=1)[0]
    assert normal == inverted


def test_no_signal_and_wrong_signals_are_refused() -> None:
    rng = random.Random(3)
    noise = list(accumulate(rng.uniform(0.6, 3) * UI for _ in range(5000)))
    for edges in ([], [1.0, 2.0], [k * 1e-7 for k in range(5000)], noise):
        with pytest.raises(SignalError):
            decode(edges)


def test_a_glitch_does_no_harm() -> None:
    uis = Ring().frames(64)
    edges = CLEAN.edges(uis)
    k = next(k for k in range(20_000, 30_000) if edges[k + 1] - edges[k] > 1.5 * UI)
    frames, quality = decode([*edges[: k + 1], edges[k] + UI, edges[k] + UI + 1e-9, *edges[k + 1 :]])
    assert quality.glitches == 1
    assert [frame.bits for frame in frames] == [frame.bits for frame in decode(edges)[0]]


def test_a_loss_of_signal_starts_a_new_search() -> None:
    ring = Ring()
    first, second = ring.frames(32), ring.frames(32)
    edges = CLEAN.edges(first + "0")
    edges += CLEAN.edges(second, begin=edges[-1] + 5e-3 + 0.4 * UI, before=str(len(edges) % 2))
    frames, quality = decode(edges)
    assert quality.signal_losses == 1
    assert [sum(frame.lock == lock for frame in frames) for lock in (1, 2)] == [30, 30]
    assert frames[30].time - frames[0].time > 5e-3
    assert None not in [frame.bits for frame in frames]


def damaged(uis: str, frame: int, begin: int, new: str) -> str:
    place = 1024 * frame + begin
    return uis[:place] + new + uis[place + len(new) :]


def test_line_code_errors_and_unknown_preambles_keep_the_frame_grid() -> None:
    uis = Ring().frames(64)
    good = decode(CLEAN.edges(uis))[0]
    text = uis[1024 * 20 + 100 : 1024 * 20 + 108]
    broken = damaged(uis, 20, 100, "".join("10"[int(c)] if k == 4 else c for k, c in enumerate(text)))
    last = uis[1024 * 30 - 1]
    strange = "10101010" if last == "0" else "01010101"  # no long pulse at all
    broken = damaged(broken, 30, 0, strange)
    frames = decode(CLEAN.edges(broken))[0]
    assert [k for k, (a, b) in enumerate(zip(frames, good)) if (a.preamble, a.bits) != (b.preamble, b.bits)] == [20, 30]
    assert frames[20].bits is None
    assert (frames[30].preamble, frames[30].known_start, frames[30].bits) == ("10101010", False, good[30].bits)
    assert not to_model(frames[20], FrameWireProfile()).bmc_ok
    assert to_model(frames[30], FrameWireProfile()).preamble_type is None


def test_lost_and_added_uis_move_the_frame_grid() -> None:
    uis = Ring().frames(64)
    good = decode(CLEAN.edges(uis))[0]
    for cut in (uis[: 1024 * 20 + 500] + uis[1024 * 20 + 502 :], uis[: 1024 * 20 + 500] + "10" + uis[1024 * 20 + 500 :]):
        frames = decode(CLEAN.edges(cut))[0]
        assert {frame.lock for frame in frames} == {1}
        same = [a.bits == b.bits for a, b in zip(frames, good)]
        assert all(same[:20]) and all(same[21:]) and len(frames) >= 61


def test_another_place_of_the_frames_starts_a_new_search() -> None:
    ring = Ring()
    uis = ring.frames(32) + ring.frames(32)
    frames = decode(CLEAN.edges(uis[: 1024 * 30] + uis[1024 * 30 + 300 :]))[0]
    assert sorted({frame.lock for frame in frames}) == [1, 2]
    again = [frame for frame in frames if frame.lock == 2]
    assert again[0].number == 0 and len(again) >= 28 and None not in [frame.bits for frame in again]


def test_a_new_kind_of_preamble_is_no_error() -> None:
    uis = Ring(super_block_preamble="11101100").frames(64 * 16 + 32)
    preambles = [frame.preamble for frame in decode(CLEAN.edges(uis))[0]]
    assert [k for k, preamble in enumerate(preambles) if preamble == "11101100"] == [0, 1024]

# SPDX-License-Identifier: MIT
"""Command line of the decoder: python3 -m or25_decode ring.sr"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import (
    RecordingError,
    SignalError,
    SignalQuality,
    analyse,
    find_frames,
    open_recording,
    recover_uis,
    report_text,
    write_pcap,
)


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="or25_decode", description="Decode a logic analyser recording of a ring. See specs/capture_analysis.md.")
    parser.add_argument("recording", type=Path, help=".sr, .vcd, .csv, .bin (Saleae Logic 2) or .raw")
    parser.add_argument("-c", "--channel", help="name or number of the channel, default the first one")
    parser.add_argument("-s", "--samplerate", type=float, metavar="HZ", help="for a .raw file")
    parser.add_argument("-n", "--frames", type=int, metavar="N", help="stop after this many frames")
    parser.add_argument("-w", "--pcap", type=Path, metavar="FILE", help="also write a file for Wireshark")
    options = parser.parse_args(arguments)
    quality = SignalQuality()
    frames = []
    try:
        recording = open_recording(options.recording, channel=options.channel, rate_hz=options.samplerate)
        for frame in find_frames(recover_uis(recording, quality)):
            frames.append(frame)
            if options.frames and len(frames) >= options.frames:
                break
        if not frames:
            raise SignalError("There is a signal, but no frames in it")
    except (OSError, RecordingError, SignalError) as error:
        print(f"or25_decode: {error}", file=sys.stderr)
        return 1
    analysis = analyse(frames)
    if options.pcap:
        with options.pcap.open("wb") as file:
            write_pcap(file, frames, analysis)
    print(report_text(quality, frames, analysis))
    return 0


if __name__ == "__main__":
    sys.exit(main())

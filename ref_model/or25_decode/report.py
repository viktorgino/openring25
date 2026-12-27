# SPDX-License-Identifier: MIT
"""Output of the decoder, specs/capture_analysis.md section 6."""

from __future__ import annotations

import struct
from collections.abc import Sequence
from typing import BinaryIO

from or25_ref import (
    BD_MIN,
    CaptureFilter,
    FrameControlStatus,
    FrameLockOutput,
    FrameLockState,
    FrameWireProfile,
    Or25ControlBlock,
    Or25Frame,
    block_record,
    capture_record,
)

from .analysis import _KNOWN_PREAMBLES, Analysis, boundary_bits, parity_ok, payload
from .crc_search import REVERSED
from .line import RawFrame, SignalQuality

_EVERYTHING = CaptureFilter(streaming=True, packet=True, control=True)


def to_model(frame: RawFrame, profile: FrameWireProfile) -> FrameLockOutput:
    """The frame as the frame lock of the reference model would give it."""
    preamble = _KNOWN_PREAMBLES.get(frame.preamble)
    decoded = None
    if frame.bits is not None:
        bd = profile.order(boundary_bits(frame), 4)
        content = payload(frame)
        if not profile.msb_first:
            content = content.translate(REVERSED)
        split = 4 * bd if bd >= BD_MIN else 0
        decoded = Or25Frame(
            preamble=preamble, boundary_descriptor=bd, sync_payload=content[:split],
            async_payload=content[split:60] if split else b"", unsplit_payload=b"" if split else content[:60],
            control_slice=content[60:], status=FrameControlStatus.from_u7(profile.order(frame.bits >> 1 & 0x7F, 7)))
    return FrameLockOutput(
        frame=decoded, preamble_type=preamble, preamble_ok=preamble is not None, bmc_ok=decoded is not None,
        parity_ok=decoded is not None and parity_ok(frame, profile.parity_covers_bd),
        state=FrameLockState.LOCKED, frame_locked=True)


def write_pcap(out: BinaryIO, frames: Sequence[RawFrame], analysis: Analysis) -> None:
    """Write frames and blocks for sw/wireshark/openring25.lua. The times begin with the recording."""
    out.write(struct.pack(">IHHIIII", 0xA1B2C3D4, 2, 4, 0, 0, 256, 147))
    packets = []
    for frame in frames:
        words = capture_record(to_model(frame, analysis.frame_profile), frame.number, _EVERYTHING)
        packets.append((frame.time, 1, 7, words))
    period = 16 * (frames[1].time - frames[0].time) if len(frames) > 1 else 0.0
    for block in analysis.blocks:
        content = block.content if analysis.frame_profile.msb_first else block.content.translate(REVERSED)
        if analysis.crc is not None:
            crc_ok = analysis.crc.fits(block.content)
        else:
            crc_ok = Or25ControlBlock.unpack(content, verify_crc=False, profile=analysis.control_profile)[1]
        # A block is complete with its last frame
        packets.append((block.time + period, 2, 0, block_record(content, block.error_mask, crc_ok, block.number)))
    for time, kind, parts, words in sorted(packets, key=lambda packet: packet[0]):
        content = struct.pack(f">4B{len(words)}I", 1, kind, parts, 0, *words)
        microseconds = max(0, round(time * 1e6))
        out.write(struct.pack(">IIII", *divmod(microseconds, 1_000_000), len(content), len(content)))
        out.write(content)


def report_text(quality: SignalQuality, frames: Sequence[RawFrame], analysis: Analysis) -> str:
    whole = sum(frame.bits is not None for frame in frames)
    covers = analysis.frame_profile.parity_covers_bd
    wrong_parity = sum(frame.bits is not None and not parity_ok(frame, covers) for frame in frames)
    damaged_blocks = sum(block.error_mask != 0 for block in analysis.blocks)
    lines = [
        "Signal",
        f"  Frame rate {quality.nominal_rate_hz / 1000:g} kHz, {quality.rate_ppm:+.0f} ppm by the clock of the analyser",
        f"  High pulses are {quality.pulse_width_distortion * 1e9:+.2f} ns longer than they should be",
        f"  Edges are off by {quality.rms_error * 1e9:.2f} ns RMS, at most {quality.largest_error * 1e9:.2f} ns. "
        f"Half a UI is {quality.ui * 0.5e9:.2f} ns.",
        f"  {quality.glitches} glitches, {quality.signal_losses} losses of signal",
        "",
        "Frames",
        f"  {len(frames)} frames, {len(frames) - whole} with line code errors, {wrong_parity} with wrong parity",
        f"  {len({frame.lock for frame in frames})} starts of the frame search",
        f"  {len(analysis.blocks)} control blocks, {damaged_blocks} with damaged frames",
        "  BD as sent (wire bits 4 to 7), and when it changed:",
        *(f"    {time * 1e3:10.3f} ms  {bits:04b}" for time, bits in analysis.boundary_changes[:20]),
    ]
    if len(analysis.boundary_changes) > 20:
        lines.append(f"    and {len(analysis.boundary_changes) - 20} more changes")
    lines += ["", "Open questions of specs/SOURCES.md section 3"]
    for finding in analysis.findings:
        lines += ["", f"  {finding.question}: {finding.verdict.value.upper()}. {finding.answer}"]
        lines += [f"      {line}" for line in finding.evidence]
    lines += [
        "", "Values for the reference model. What is not settled above keeps its assumed value.",
        f"  {analysis.frame_profile}", f"  {analysis.control_profile}", "",
    ]
    return "\n".join(lines)

# SPDX-License-Identifier: MIT
"""Decoder for logic analyser recordings of a ring, specs/capture_analysis.md."""

from .analysis import Analysis, Finding, RawBlock, Verdict, analyse, find_blocks
from .crc_search import CrcResult, find_crc
from .line import RawFrame, SignalError, SignalQuality, find_frames, recover_uis
from .recording import Recording, RecordingError, edges_of_samples, open_recording
from .report import report_text, to_model, write_pcap

__all__ = [
    "Analysis",
    "CrcResult",
    "Finding",
    "RawBlock",
    "RawFrame",
    "Recording",
    "RecordingError",
    "SignalError",
    "SignalQuality",
    "Verdict",
    "analyse",
    "edges_of_samples",
    "find_blocks",
    "find_crc",
    "find_frames",
    "open_recording",
    "recover_uis",
    "report_text",
    "to_model",
    "write_pcap",
]

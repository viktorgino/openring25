# SPDX-License-Identifier: MIT
"""Routing between streaming bytes of a frame and I2S/TDM slots, specs/clocking_cdr.md section 6."""

from __future__ import annotations

from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass

from .frame import BD_MIN, SHARED_PAYLOAD_BYTES

AUDIO_SLOTS: int = 8
BUFFER_FRAMES: int = 4
START_FRAMES: int = 2


@dataclass(frozen=True)
class SlotMap:
    """Place of one audio slot in a frame.

    first_byte: frame byte 1..60 that holds the start of the sample, 0 switches the slot off.
    size: bytes per sample, 1..4. The sample fills the slot from its most significant bit.
    lsb_first: the first byte in the frame is the least significant one (the byte order on a
    real ring is ASSUMED, specs/SOURCES.md section 3).
    """

    first_byte: int = 0
    size: int = 2
    lsb_first: bool = False

    def __post_init__(self) -> None:
        if not 0 <= self.first_byte <= 63 or not 1 <= self.size <= 4:
            raise ValueError("first_byte must be 0 to 63 and size 1 to 4")

    def usable(self, bd: int) -> bool:
        """True if the whole sample lies in the streaming part of a frame with this BD."""
        if self.first_byte == 0 or bd < BD_MIN:
            return False
        return self.first_byte + self.size - 1 <= 4 * bd

    def extract(self, payload: bytes, bd: int) -> int:
        """Return the 32-bit slot word taken from frame bytes 1..60."""
        if not self.usable(bd):
            return 0
        sample = payload[self.first_byte - 1 : self.first_byte - 1 + self.size]
        if self.lsb_first:
            sample = sample[::-1]
        return int.from_bytes(sample.ljust(4, b"\0"), "big")

    def place(self, word: int, bd: int) -> dict[int, int]:
        """Return frame byte number -> value for a 32-bit slot word that is to be sent."""
        if not self.usable(bd):
            return {}
        sample = word.to_bytes(4, "big")[: self.size]
        if self.lsb_first:
            sample = sample[::-1]
        return {self.first_byte + i: value for i, value in enumerate(sample)}


def place_slots(words: Sequence[int], maps: Sequence[SlotMap], bd: int) -> dict[int, int]:
    """Return frame byte number -> value for all slots. If two overlap, the higher slot wins."""
    placed: dict[int, int] = {}
    for word, slot_map in zip(words, maps, strict=True):
        placed.update(slot_map.place(word, bd))
    return placed


def extract_slots(payload: bytes | None, maps: Sequence[SlotMap], bd: int | None) -> list[int]:
    """Return the slot words for one frame of the buffer. Without a frame, all are 0."""
    if payload is None or bd is None:
        return [0] * len(maps)
    return [slot_map.extract(payload, bd) for slot_map in maps]


class Or25FrameBuffer:
    """Frames on their way from the receiver to a user that runs on the local frame counter.

    The audio output uses it, and the TimingMaster to pass payload on around the ring. A damaged
    frame is replaced by the frame before it, but only once in a row.
    """

    def __init__(self) -> None:
        self.underflow_count: int = 0
        self.overflow_count: int = 0
        self.stop()

    def stop(self) -> None:
        """Empty the buffer, as while there is no valid boundary descriptor."""
        self.running: bool = False
        self._frames: deque[bytes | None] = deque()
        self._repeat: bytes | None = None

    def push_frame(self, payload: bytes | None, bd: int | None) -> None:
        """Store bytes 1..60 of a received frame, or None for one with an error.

        bd: the held boundary descriptor after this frame, from Or25RingMonitor.
        """
        if payload is not None and len(payload) != SHARED_PAYLOAD_BYTES:
            raise ValueError(f"Expected {SHARED_PAYLOAD_BYTES} bytes, got {len(payload)}")
        if bd is None or bd < BD_MIN:
            self.stop()
            return
        if len(self._frames) == BUFFER_FRAMES:
            self.overflow_count += 1
            self.stop()
        self._frames.append(payload)

    def tick(self, bd: int | None) -> bytes | None:
        """Start a local frame: return the payload to use in it, or None for silence."""
        if bd is None or bd < BD_MIN:
            self.stop()
            return None
        if not self.running:
            if len(self._frames) < START_FRAMES:
                return None
            self.running = True
        elif not self._frames:
            self.underflow_count += 1
            self.stop()
            return None
        frame = self._frames.popleft()
        payload = self._repeat if frame is None else frame
        self._repeat = frame
        return payload

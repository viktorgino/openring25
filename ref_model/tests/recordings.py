# SPDX-License-Identifier: MIT
"""Recordings of an invented ring for the tests of or25_decode.

The ring can use other wire values than the assumed ones. The decoder must find them.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field, replace

from or25_ref import (
    ControlWireProfile,
    FrameControlStatus,
    FrameWireProfile,
    Or25ControlBlock,
    Or25Frame,
    PreambleType,
)


@dataclass
class Ring:
    frame_profile: FrameWireProfile = FrameWireProfile()
    control_profile: ControlWireProfile = ControlWireProfile()
    bd: int = 11
    super_block_preamble: str | None = None  # UIs after a level of 0, instead of the block preamble
    idle_every: int = 3  # each such block is empty
    fixed_arbitration: bytes | None = None
    swap_crc: bool = False
    nodes: tuple[int, ...] = (0x0100, 0x0102, 0x0103)
    targets: tuple[int, ...] = (0x0100, 0x0102, 0x0103, 0x03C8, 0x0322, 0x0401)
    seed: int = 1
    level: int = 0
    _blocks_sent: int = 0
    _rng: random.Random = field(init=False)

    def __post_init__(self) -> None:
        self._rng = random.Random(self.seed)

    def _content(self) -> bytes:
        rng, place = self._rng, self._blocks_sent % 64
        if place in (0, 1):
            return b"\xA5" + bytes([0x11 * (place + 1)]) * 31  # stands for the allocation table
        if self._blocks_sent % self.idle_every == 0:
            return bytes(32)
        block = Or25ControlBlock(
            target_addr=rng.choice(self.targets),
            source_addr=rng.choice(self.nodes), msg_type=0, data=rng.randbytes(17),
            arbitration=self.fixed_arbitration or rng.randbytes(4), ack=1, profile=self.control_profile)
        content = block.pack()
        return content[:26] + content[27:25:-1] + content[28:] if self.swap_crc else content

    def frames(self, count: int, bd: int | None = None) -> str:
        """The UIs of whole blocks, at least so many frames."""
        uis: list[str] = []
        bd = self.bd if bd is None else bd
        for _ in range((count + 15) // 16):
            content = self._content()
            for k in range(16):
                payload = self._rng.randbytes(60)
                split = 4 * bd if bd >= 6 else 0
                frame = Or25Frame(
                    preamble=PreambleType.FRAME if k else PreambleType.BLOCK, boundary_descriptor=bd,
                    sync_payload=payload[:split], async_payload=payload[split:] if split else b"",
                    unsplit_payload=b"" if split else payload, control_slice=content[2 * k : 2 * k + 2],
                    status=FrameControlStatus.from_u7(0x40))
                sent, level = frame.encode_uis(self.level, profile=self.frame_profile)
                text = "".join(map(str, sent))
                if k == 0 and self._blocks_sent % 64 == 0 and self.super_block_preamble:
                    begin = self.super_block_preamble
                    text = (begin if self.level == 0 else begin.translate(str.maketrans("01", "10"))) + text[8:]
                uis.append(text)
                self.level = level
            self._blocks_sent += 1
        return "".join(uis)


@dataclass(frozen=True)
class Line:
    """What happens to the signal on its way into the file."""

    frame_rate: float = 44_100 * (1 + 120e-6)
    longer_high: float = 2e-9  # pulse width distortion
    jitter: float = 0.6e-9  # RMS
    sample_rate: float | None = 400e6
    seed: int = 2

    def edges(self, uis: str, begin: float = 0.0, before: str = "0") -> list[float]:
        rng = random.Random(self.seed)
        ui = 1 / (self.frame_rate * 1024)
        times = []
        last = before
        for k, level in enumerate(uis):
            if level != last:
                time = begin + k * ui + rng.gauss(0, self.jitter)
                time += (-0.5 if level == "1" else 0.5) * self.longer_high
                if self.sample_rate:
                    time = int(time * self.sample_rate + 1) / self.sample_rate
                times.append(time)
                last = level
        return times


CLEAN = replace(Line(), jitter=0.0, longer_high=0.0, sample_rate=None)

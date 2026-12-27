# SPDX-License-Identifier: Apache-2.0
"""Encoded frames for the tests, made by the reference model."""

from __future__ import annotations

import random
from collections.abc import Iterator, Sequence

from or25_ref import (
    ASSUMED_FRAME_PROFILE,
    BD_MIN,
    FRAME_UIS,
    FrameControlStatus,
    FrameWireProfile,
    Or25Frame,
    PreambleType,
    synthesize_quad_oversampled_stream,
)

# Values on the preamble type ports, specs/gateware.md section 1
PRE_NONE, PRE_BLOCK, PRE_FRAME, PRE_ALT = range(4)
PORT_TO_MODEL = {
    PRE_BLOCK: PreambleType.BLOCK,
    PRE_FRAME: PreambleType.FRAME,
    PRE_ALT: PreambleType.ALT,
}
MODEL_TO_PORT = {ptype: port for port, ptype in PORT_TO_MODEL.items()}

Ui = tuple[int, ...]  # the UIs of one cycle, or of a waveform


def pack(uis: Ui) -> int:
    """The value of ui[1:0] and pos_ui[1:0]: the first UI is in bit 0."""
    return sum(ui << i for i, ui in enumerate(uis))


def split(uis: Sequence[int], sizes: Iterator[int]) -> list[Ui]:
    """Distribute UIs over cycles with 0, 1 or 2 UIs each."""
    cycles, position = [], 0
    while position < len(uis):
        size = next(sizes)
        cycles.append(tuple(uis[position : position + size]))
        position += size
    return cycles


def random_sizes(rng: random.Random, weights: tuple[int, int, int] = (1, 2, 1)) -> Iterator[int]:
    while True:
        yield from rng.choices((0, 1, 2), weights, k=100)


def make_frame(pre_type: int, bd: int, data: bytes, status: int) -> Or25Frame:
    """Build a frame from port values. data holds bytes 1 to 62."""
    split = 4 * bd if bd >= BD_MIN else 0
    return Or25Frame(
        preamble=PORT_TO_MODEL[pre_type],
        boundary_descriptor=bd,
        sync_payload=data[:split],
        async_payload=data[split:60] if split else b"",
        control_slice=data[60:],
        status=FrameControlStatus.from_u7(status),
        unsplit_payload=b"" if split else data[:60],
    )


def random_frame(rng: random.Random, pre_type: int) -> Or25Frame:
    return make_frame(pre_type, rng.randrange(16), rng.randbytes(62), rng.getrandbits(7))


def encode_frames(
    frames: list[Or25Frame], prev_ui: int = 0, profile: FrameWireProfile = ASSUMED_FRAME_PROFILE
) -> list[int]:
    uis: list[int] = []
    for frame in frames:
        frame_uis, prev_ui = frame.encode_uis(prev_ui, profile=profile)
        uis += frame_uis
    return uis


def received_samples(
    rng: random.Random, frames: int, *, jitter_pp: float = 0.0, **signal: float
) -> list[tuple[int, int, int, int]]:
    """Samples of random frames, four per UI. signal: see synthesize_quad_oversampled_stream."""
    uis = encode_frames([random_frame(rng, PRE_FRAME if k else PRE_BLOCK) for k in range(frames)])
    jitter = [rng.uniform(-0.5, 0.5) * jitter_pp for _ in range(len(uis) + 1)]
    return synthesize_quad_oversampled_stream(uis, jitter_ui=jitter, **signal)


class Stream:
    """UIs of whole and damaged frames in a row. Each frame fits the level before it."""

    def __init__(
        self,
        rng: random.Random,
        start: Sequence[int] = (0, 1),
        profile: FrameWireProfile = ASSUMED_FRAME_PROFILE,
    ) -> None:
        self.rng = rng
        self.uis = list(start)
        self.profile = profile

    def frame(self, pre_type: int = PRE_FRAME, frame: Or25Frame | None = None) -> int:
        """Append a frame, a random one by default. Returns the position of its first UI."""
        start = len(self.uis)
        frame = frame or random_frame(self.rng, pre_type)
        self.uis += frame.encode_uis(self.uis[-1], profile=self.profile)[0]
        return start

    def noise(self, length: int) -> None:
        self.uis += self.rng.choices((0, 1), k=length)

    def invert_from(self, position: int) -> None:
        """In a frame, an odd position flips one data bit. An even one breaks the line code."""
        self.uis[position:] = [1 - ui for ui in self.uis[position:]]

    def run_until(self, position: int, length: int) -> None:
        """Replace UIs so that a run of exactly this length ends at the position."""
        first = position - length + 1
        level = 1 - self.uis[first - 1]
        self.uis[first : position + 1] = [level] * length
        self.uis[position + 1 : position + 2] = [1 - level]

    def damage(self, start: int, longest_run: int) -> str:
        """Damage the frame that begins at start, which must be the last one. Returns how."""
        rng, uis = self.rng, self.uis
        position = start + rng.randrange(1, FRAME_UIS)
        kind = rng.choice(
            ("flip", "burst", "parity", "code", "delete", "insert", "run", "noise", "cut",
             "preamble", "preamble", "none", "none", "none")
        )
        if kind == "flip":
            uis[position] ^= 1
        elif kind == "burst":
            end = position + rng.randrange(2, 30)
            uis[position:end] = [rng.getrandbits(1) for _ in uis[position:end]]
        elif kind == "parity":
            self.invert_from(start + rng.randrange(9, FRAME_UIS, 2))
        elif kind == "code":
            self.invert_from(start + rng.randrange(8, FRAME_UIS, 2))
        elif kind == "delete":
            del uis[position : position + rng.randrange(1, 4)]
        elif kind == "insert":
            uis[position:position] = rng.choices((0, 1), k=rng.randrange(1, 4))
        elif kind == "run":
            length = max(2, longest_run + rng.randrange(-2, 3))
            uis[position:position] = [rng.getrandbits(1)] * length
        elif kind == "noise":
            self.noise(rng.randrange(1, 300))
        elif kind == "cut":
            del uis[position:]
        elif kind == "preamble":
            uis[start + rng.randrange(8)] ^= 1
        return kind

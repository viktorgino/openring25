# SPDX-License-Identifier: Apache-2.0
"""Encoded frames for the tests, made by the reference model."""

from __future__ import annotations

import random

from or25_ref import (
    ASSUMED_FRAME_PROFILE,
    BD_MIN,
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

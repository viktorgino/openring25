# SPDX-License-Identifier: MIT
"""Write frames of a ring for the driver tests as a C++ header. They come from the reference model,
so that the driver is not tested against its own idea of a frame. The build runs this script.

Usage: python3 sw/tests/make_vectors.py build/vectors.hpp     needs ref_model
"""

from __future__ import annotations

import pathlib
import random
import sys
from dataclasses import dataclass, replace

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "ref_model"))

from or25_ref import (  # noqa: E402  (needs the path above)
    BD_MIN,
    CONTROL_BLOCK_FRAMES,
    FrameControlStatus,
    Or25ControlBlock,
    Or25Frame,
    PreambleType,
)

BYTES = 62


@dataclass(frozen=True)
class Message:
    source: int
    bad_crc: bool = False


def ring(seed: int, bd: int, messages: list[Message]) -> list[Or25Frame]:
    """One control block for each message, with random content, which can be repeated for ever."""
    rng = random.Random(seed)
    split = 4 * bd if bd >= BD_MIN else 0
    frames = []
    for message in messages:
        block = Or25ControlBlock(
            target_addr=0x0101, source_addr=message.source, msg_type=0, data=rng.randbytes(17), ack=1,
            arbitration=rng.randbytes(4),
        )
        if message.bad_crc:
            block = replace(block, crc_override=block.crc ^ 0x0100)
        content = block.pack()
        for k in range(CONTROL_BLOCK_FRAMES):
            payload = rng.randbytes(60)
            frames.append(Or25Frame(
                preamble=PreambleType.FRAME if k else PreambleType.BLOCK,
                boundary_descriptor=bd,
                sync_payload=payload[:split],
                async_payload=payload[split:] if split else b"",
                unsplit_payload=b"" if split else payload,
                control_slice=content[2 * k : 2 * k + 2],
                status=FrameControlStatus.from_u7(rng.getrandbits(7)),
            ))
    return frames


def table(name: str, frames: list[Or25Frame]) -> str:
    level, uis, rows = 0, [], []
    for frame in frames:
        frame_uis, level = frame.encode_uis(level)
        uis += frame_uis
        data = ", ".join(map(str, frame.shared_payload + frame.control_slice))
        block = int(frame.preamble is PreambleType.BLOCK)
        rows.append(f"    {{{block}, {frame.boundary_descriptor}, {frame.status.to_u7()}, {{{data}}}}},")
    bits = "".join(map(str, uis))
    words = [f"0x{int(bits[k : k + 64], 2):016x}" for k in range(0, len(bits), 64)]
    lines = [f"    {', '.join(words[k : k + 4])}," for k in range(0, len(words), 4)]
    return "\n".join([
        f"inline constexpr Frame {name}_frames[] = {{", *rows, "};",
        f"inline constexpr std::uint64_t {name}_uis[] = {{", *lines, "};", "",
    ])


def main() -> None:
    # Only addresses for which control_channel.md section 7 names a use, one of them no node's own
    running = ring(1, 11, [
        Message(0x0100), Message(0x0101), Message(0x0402), Message(0x0180),
        Message(0x0100), Message(0x0103, bad_crc=True), Message(0x03C8), Message(0x0100),
    ])
    text = "\n".join([
        "// SPDX-License-Identifier: MIT",
        "// Made by sw/tests/make_vectors.py",
        "#pragma once",
        "",
        "#include <cstdint>",
        "",
        "namespace vectors {",
        "",
        "struct Frame {",
        "    bool block;  // it has the block preamble",
        "    std::uint8_t bd, status;",
        f"    std::uint8_t bytes[{BYTES}];  // frame bytes 1 to 62",
        "};",
        "",
        table("running", running),
        table("starting", ring(2, 4, [Message(0x0100), Message(0x0100)])),
        "}  // namespace vectors",
        "",
    ])
    pathlib.Path(sys.argv[1]).write_text(text, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()

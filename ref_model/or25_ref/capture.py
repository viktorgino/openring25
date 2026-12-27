# SPDX-License-Identifier: MIT
"""Records of received frames for the host, specs/gateware.md section 5."""

from __future__ import annotations

from dataclasses import dataclass

from .bmc import PreambleType
from .cdr import FrameLockOutput
from .frame import BD_MIN, SHARED_PAYLOAD_QUADLETS

PREAMBLE_CODES: dict[PreambleType | None, int] = {
    None: 0,
    PreambleType.BLOCK: 1,
    PreambleType.FRAME: 2,
    PreambleType.ALT: 3,
}


@dataclass(frozen=True)
class CaptureFilter:
    """Which parts of a frame go into its record. With no part selected, nothing is recorded."""

    streaming: bool = False
    packet: bool = False
    control: bool = False

    @property
    def active(self) -> bool:
        return self.streaming or self.packet or self.control

    def quadlets(self, bd: int) -> list[int]:
        """Numbers (0..14) of the payload quadlets to record. A BD below 6 has no split."""
        if bd < BD_MIN:
            wanted = self.streaming or self.packet
            return list(range(SHARED_PAYLOAD_QUADLETS)) if wanted else []
        return [
            q
            for q in range(SHARED_PAYLOAD_QUADLETS)
            if (self.streaming if q < bd else self.packet)
        ]


def capture_record(out: FrameLockOutput, sequence: int, selected: CaptureFilter) -> list[int]:
    """Return the 32-bit words of the record of one frame, header first.

    Header: number of words that follow (31..27), line code ok (26), parity ok (25), 0 (24),
    preamble code (23..22), 0 (21..20), BD (19..16), status field (15..9), 0 (8),
    frame sequence number (7..0). Then byte 61, byte 62 and two zero bytes if control is
    selected, then the payload quadlets. The first byte on the wire is the most significant.
    A frame with a line code error has only the header, with BD and status set to 0.
    """
    if not selected.active or not out.frame_locked:
        return []
    header = (
        (int(out.bmc_ok) << 26)
        | (int(out.parity_ok) << 25)
        | (PREAMBLE_CODES[out.preamble_type] << 22)
        | (sequence & 0xFF)
    )
    body: list[int] = []
    if out.frame is not None:
        frame = out.frame
        header |= frame.boundary_descriptor << 16
        header |= frame.status.to_u7() << 9
        if selected.control:
            body.append(int.from_bytes(frame.control_slice + b"\0\0", "big"))
        body += [
            int.from_bytes(frame.shared_payload[4 * q : 4 * q + 4], "big")
            for q in selected.quadlets(frame.boundary_descriptor)
        ]
    return [header | (len(body) << 27), *body]


def block_record(block: bytes, err_mask: int, crc_ok: bool, sequence: int) -> list[int]:
    """Return the 9 words of the record of one control block, header first.

    Header: 8 (31..27), CRC ok (26), block sequence number (25..16), frame error mask (15..0).
    """
    header = (8 << 27) | (int(crc_ok) << 26) | ((sequence & 0x3FF) << 16) | err_mask
    return [header, *(int.from_bytes(block[4 * i : 4 * i + 4], "big") for i in range(8))]

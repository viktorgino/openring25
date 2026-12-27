# SPDX-License-Identifier: MIT
"""Answers to the open questions about the ring, specs/capture_analysis.md section 4."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from enum import Enum
from itertools import groupby

from or25_ref import (
    CONTROL_BLOCK_FRAMES,
    PREAMBLE_WAVEFORMS,
    AddressClass,
    ControlWireProfile,
    FrameWireProfile,
    PreambleType,
    classify_address,
)

from .crc_search import REVERSED, CrcResult, find_crc
from .line import RawFrame

SUPER_BLOCK = 64
_START_FRAMES = 16
_MOST_CRC_BLOCKS = 2000
_KNOWN_PREAMBLES = {
    "".join(map(str, uis)): kind for (kind, last), uis in PREAMBLE_WAVEFORMS.items() if last == 0
}


class Verdict(Enum):
    SETTLED = "settled"
    HINT = "hint"
    OPEN = "open"


@dataclass
class Finding:
    """The answer to one question, with the numbers it comes from."""

    question: str  # number in specs/SOURCES.md section 3, and a title
    verdict: Verdict
    answer: str
    evidence: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class RawBlock:
    """The control bytes of 16 frames as sent, the first bit of each byte on top."""

    time: float
    lock: int
    number: int  # of the block since the start of the search
    content: bytes
    error_mask: int  # frames with a wrong parity or line code


def payload(frame: RawFrame) -> bytes:
    """Bytes 1 to 62 as sent. Only for a frame that is not damaged."""
    return (frame.bits >> 8 & (1 << 496) - 1).to_bytes(62, "big")


def boundary_bits(frame: RawFrame) -> int:
    """Wire bits 4 to 7, the first on top."""
    return frame.bits >> 504


def parity_ok(frame: RawFrame, covers_bd: bool = True) -> bool:
    bits = frame.bits if covers_bd else frame.bits & (1 << 504) - 1
    return bits.bit_count() % 2 == 0


def block_phase(frames: Sequence[RawFrame]) -> int | None:
    """Which of 16 frames begins a block, from the frames of one search."""
    usual = Counter(frame.preamble for frame in frames).most_common(1)[0][0]
    others = Counter(
        frame.number % CONTROL_BLOCK_FRAMES for frame in frames if frame.preamble != usual and frame.known_start)
    if not others:
        return None
    phase, count = others.most_common(1)[0]
    return phase if count >= 2 else None


def find_blocks(frames: Sequence[RawFrame], parity_covers_bd: bool = True) -> list[RawBlock]:
    """Put the control bytes of 16 frames together."""
    blocks = []
    for lock, group in groupby(frames, key=lambda frame: frame.lock):
        members = list(group)
        phase = block_phase(members)
        if phase is None:
            continue
        for begin in range(phase, len(members) - CONTROL_BLOCK_FRAMES + 1, CONTROL_BLOCK_FRAMES):
            content, errors = b"", 0
            for k, frame in enumerate(members[begin : begin + CONTROL_BLOCK_FRAMES]):
                content += payload(frame)[60:] if frame.bits is not None else b"\0\0"
                if frame.bits is None or not parity_ok(frame, parity_covers_bd):
                    errors |= 1 << k
            blocks.append(RawBlock(members[begin].time, lock, begin // CONTROL_BLOCK_FRAMES, content, errors))
    return blocks


def _share(part: int, whole: int) -> str:
    return f"{part} of {whole} ({100 * part / whole:.1f} %)" if whole else "none"


def _bits(value: int, width: int) -> str:
    return f"{value:0{width}b}"


# ---- Question 1 ----


def study_preambles(frames: Sequence[RawFrame]) -> Finding:
    counts = Counter(frame.preamble for frame in frames)
    evidence, unknown = [], []
    for preamble, count in counts.most_common(12):
        kind = _KNOWN_PREAMBLES.get(preamble)
        places = [(frame.lock, frame.number) for frame in frames if frame.preamble == preamble]
        steps = Counter(b[1] - a[1] for a, b in zip(places, places[1:]) if a[0] == b[0])
        usual = ", ".join(f"{step} ({n} times)" for step, n in steps.most_common(3)) or "only one"
        first = next(frame.time for frame in frames if frame.preamble == preamble)
        evidence.append(
            f"{preamble}  {kind.name if kind else 'unknown':7}  {count} times, first at {first * 1e3:.3f} ms, "
            f"distance in frames: {usual}")
        # An error hardly ever comes twice in the same shape
        if (kind is None or kind is PreambleType.ALT) and count > 1:
            unknown.append(preamble)
    answer = "Only the frame and block preambles were seen"
    if unknown:
        answer = f"Other preambles than those of frames and blocks: {', '.join(unknown)}"
    return Finding("1, preambles", Verdict.HINT if unknown else Verdict.OPEN, answer, evidence)


# ---- Questions 2 and 3 ----


def _orders() -> Iterable[tuple[bool, bool]]:
    return ((msb, big) for msb in (True, False) for big in (True, False))


def _is_message(content: bytes, msb_first: bool, big_endian: bool) -> bool:
    data = content if msb_first else content.translate(REVERSED)
    order = "big" if big_endian else "little"
    nodes = (AddressClass.DYNAMIC_LOGICAL, AddressClass.NODE_POSITION)
    many = (AddressClass.GROUP, AddressClass.BLOCKING_BROADCAST, AddressClass.UNBLOCKING_BROADCAST)
    return (
        data[8] <= 5
        and classify_address(int.from_bytes(data[6:8], order)) in nodes
        and classify_address(int.from_bytes(data[4:6], order)) in nodes + many
    )


def study_order(frames: Sequence[RawFrame], messages: Sequence[bytes]) -> tuple[Finding, bool | None, bool | None]:
    """The finding, and if settled whether the most significant bit and byte come first."""
    evidence = []
    by_start = None
    start = [boundary_bits(frame) for frame in frames[:_START_FRAMES] if frame.bits is not None]
    evidence.append(f"BD bits of the first frames: {' '.join(_bits(bd, 4) for bd in start)}")
    if len(start) == _START_FRAMES and set(start) <= {0b0100}:
        by_start = True
    elif len(start) == _START_FRAMES and set(start) <= {0b0010}:
        by_start = False

    counts = {order: sum(_is_message(message, *order) for message in messages) for order in _orders()}
    for (msb, big), count in counts.items():
        evidence.append(
            f"Most significant {'bit' if msb else 'bit last'}, {'high' if big else 'low'} byte first: "
            f"{_share(count, len(messages))} different blocks have usual addresses")
    best = max(counts, key=lambda order: counts[order])
    others = max(count for order, count in counts.items() if order != best)
    total = len(messages)
    clear = total >= 8 and counts[best] >= 0.9 * total and others < 0.1 * total
    msb_first = by_start if by_start is not None else best[0] if clear else None
    if by_start is not None and clear and best[0] != by_start:
        return Finding("2, bit and byte order", Verdict.OPEN,
                       "The BD at the start and the addresses do not agree", evidence), None, None
    if msb_first is None:
        verdict, answer = Verdict.OPEN, "Not enough evidence"
        if counts[best] > 2 * others and counts[best] >= 4:
            verdict = Verdict.HINT
            answer = f"Probably the {'most' if best[0] else 'least'} significant bit first"
        return Finding("2, bit and byte order", verdict, answer, evidence), None, None
    answer = f"The {'most' if msb_first else 'least'} significant bit comes first"
    if clear:
        answer += f", and in 16-bit fields the {'high' if best[1] else 'low'} byte"
    else:
        answer += ". The byte order is open."
    return Finding("2, bit and byte order", Verdict.SETTLED, answer, evidence), msb_first, best[1] if clear else None


def study_parity(frames: Sequence[RawFrame]) -> tuple[Finding, bool | None]:
    whole = [frame for frame in frames if frame.bits is not None]
    telling = [frame for frame in whole if boundary_bits(frame).bit_count() % 2]
    right = {covers: sum(parity_ok(frame, covers) for frame in telling) for covers in (True, False)}
    evidence = [
        f"Right parity in {_share(sum(map(parity_ok, whole)), len(whole))} frames if it covers the BD",
        f"Frames with an odd number of ones in the BD: {len(telling)}",
    ]
    for covers, name in ((True, "with"), (False, "without")):
        evidence.append(f"Of these, right {name} the BD: {_share(right[covers], len(telling))}")
    for covers, answer in ((True, "Parity covers the BD"), (False, "Parity does not cover the BD")):
        if len(telling) >= 16 and right[covers] >= 0.99 * len(telling):
            return Finding("3, parity over the BD", Verdict.SETTLED, answer, evidence), covers
    return Finding("3, parity over the BD", Verdict.OPEN,
                   "No BD with an odd number of ones, record a start from dark" if len(telling) < 16
                   else "Neither rule fits", evidence), None


# ---- Question 4 ----


def _is_settled(crc: CrcResult) -> bool:
    return crc.good >= 16 and 2 * crc.good > crc.total


def study_crc(results: Sequence[CrcResult], different: int, msb_first: bool) -> Finding:
    """results: from find_crc, the best one first."""
    name = "4, CRC of control messages"
    if not results:
        return Finding(name, Verdict.OPEN, f"No polynomial found in {different} different blocks")
    evidence = []
    for result in results:
        found, swapped = result.parameters(msb_first)
        for p in found:
            evidence.append(
                f"From byte {result.first_byte}: polynomial 0x{p.poly:04X}, initial value 0x{p.init:04X}, "
                f"reflected input {p.refin}, output {p.refout}, final XOR 0x{p.xorout:04X}"
                f"{', low byte first' if swapped else ''}")
    best = results[0]
    evidence.append(f"It fits {_share(best.good, best.total)} different blocks")
    evidence.append(f"The bytes are read with the {'most' if msb_first else 'least'} significant bit first")
    verdict = Verdict.SETTLED if _is_settled(best) else Verdict.HINT
    answer = f"The polynomial is 0x{best.poly:04X}"
    if len(results) > 1:
        answer += f". The first covered byte is one of {', '.join(map(str, sorted(r.first_byte for r in results)))}."
    return Finding(name, verdict, answer, evidence)


# ---- Questions 5 to 8 ----


def _most_common(name: str, values: Iterable[bytes]) -> list[str]:
    counts = Counter(values)
    lines = [f"{name}: {len(counts)} different values"]
    return lines + [f"  {value.hex(' ')}: {count} times" for value, count in counts.most_common(12)]


def study_fields(blocks: Sequence[RawBlock], is_good) -> list[Finding]:
    good = [block.content for block in blocks if is_good(block.content)]
    rest = [block.content for block in blocks if not is_good(block.content)]
    arbitration = _most_common("Bytes 0 to 3 of messages", (content[:4] for content in good))
    arbitration += _most_common("Bytes 0 to 3 of all other blocks", (content[:4] for content in rest))
    arbitration += _most_common("Whole other blocks", rest)
    acknowledgement = _most_common(
        "Target address and bytes 28 to 29", (content[4:6] + content[28:30] for content in good))
    acknowledgement += _most_common("Bytes 30 to 31", (content[30:] for content in good))
    return [
        Finding("5, arbitration and idle blocks", Verdict.OPEN, "See the values", arbitration),
        Finding("6, acknowledgement", Verdict.OPEN, "See the values", acknowledgement),
    ]


def study_super_block(frames: Sequence[RawFrame], blocks: Sequence[RawBlock], is_good) -> Finding:
    """The longest part without a new search counts, because only there the blocks have fixed places."""
    name = "7, super block"
    if not blocks:
        return Finding(name, Verdict.OPEN, "No blocks")
    lock = Counter(block.lock for block in blocks).most_common(1)[0][0]
    mine = [block for block in blocks if block.lock == lock and not block.error_mask]
    places: dict[int, list[bytes]] = {}
    for block in mine:
        places.setdefault(block.number % SUPER_BLOCK, []).append(block.content)
    evidence, special = [], []
    for place, contents in sorted(places.items()):
        messages = sum(map(is_good, contents))
        if len(contents) >= 3 and any(map(any, contents)) and messages <= 0.1 * len(contents):
            special.append(place)
            different = len(set(contents))
            evidence.append(f"Block {place}: {len(contents)} times, {different} different, last {contents[-1].hex(' ')}")
    members = [frame for frame in frames if frame.lock == lock]
    phase = block_phase(members)
    usual = {preamble for preamble, _ in Counter(frame.preamble for frame in frames).most_common(2)}
    marks = sorted({(frame.number - phase) // CONTROL_BLOCK_FRAMES % SUPER_BLOCK
                    for frame in members if frame.preamble not in usual and frame.known_start})
    evidence.insert(0, f"{len(mine)} blocks in the longest part. Blocks are counted from its first one.")
    evidence.append(f"Other preambles came in blocks {', '.join(map(str, marks)) or 'none'}")
    if 0 < len(special) <= 4:
        return Finding(name, Verdict.HINT, f"Blocks {', '.join(map(str, special))} of 64 never carry a message", evidence)
    return Finding(name, Verdict.OPEN, "No few blocks stand out. This needs 3 super blocks.", evidence)


def study_status(frames: Sequence[RawFrame]) -> Finding:
    values = [frame.bits >> 1 & 0x7F for frame in frames if frame.bits is not None]
    evidence = []
    for bit in range(7):
        series = [value >> (6 - bit) & 1 for value in values]
        changes = sum(a != b for a, b in zip(series, series[1:]))
        evidence.append(f"Wire bit {504 + bit}: 1 in {_share(sum(series), len(series))} frames, {changes} changes")
    evidence += [f"  {_bits(value, 7)}: {count} times" for value, count in Counter(values).most_common(12)]
    return Finding("8, frame status bits", Verdict.OPEN, "See the values", evidence)


# ---- All together ----


@dataclass
class Analysis:
    findings: list[Finding]
    frame_profile: FrameWireProfile
    control_profile: ControlWireProfile
    crc: CrcResult | None
    blocks: list[RawBlock]
    boundary_changes: list[tuple[float, int]]  # times, and the bits as sent


def analyse(frames: Sequence[RawFrame]) -> Analysis:
    parity, covers_bd = study_parity(frames)
    blocks = find_blocks(frames, covers_bd is not False)
    whole = [block for block in blocks if not block.error_mask & 0x3FFF]
    # Each content once, without the acknowledgement. An empty block fits a CRC only by its constant.
    different = [content for content in dict.fromkeys(block.content[:28] for block in whole) if any(content)]
    # A result with a common initial value first
    results = sorted(find_crc(different[:_MOST_CRC_BLOCKS]),
                     key=lambda result: result.parameters(True)[0][0].init not in (0, 0xFFFF))
    crc = results[0] if results else None
    settled_crc = crc is not None and _is_settled(crc)

    def is_good(content: bytes) -> bool:
        # Zeros fit any CRC that begins with 0
        return any(content[crc.first_byte if crc else 0 : 28]) and (crc is None or crc.fits(content))

    messages = [content for content in different if is_good(content)] if settled_crc else different
    order, msb_first, big_endian = study_order(frames, messages)
    read_msb_first = msb_first is not False  # ASSUMED while it is not settled
    crc_finding = study_crc(results, len(different), read_msb_first)

    control = ControlWireProfile()
    if settled_crc:
        found, swapped = crc.parameters(read_msb_first)
        if swapped or big_endian is False:
            crc_finding.evidence.append("The reference model cannot use this CRC, because it reads the high byte first")
        else:
            control = ControlWireProfile(crc=found[0], crc_first_byte=crc.first_byte)

    changes: list[tuple[float, int]] = []
    for frame in frames:
        if frame.bits is not None and (parity_ok(frame) or parity_ok(frame, False)):
            if not changes or changes[-1][1] != boundary_bits(frame):
                changes.append((frame.time, boundary_bits(frame)))
    return Analysis(
        findings=[
            study_preambles(frames), order, parity, crc_finding,
            *study_fields(blocks, is_good), study_super_block(frames, blocks, is_good), study_status(frames),
        ],
        frame_profile=FrameWireProfile(msb_first=read_msb_first, parity_covers_bd=covers_bd is not False),
        control_profile=control, crc=crc, blocks=blocks, boundary_changes=changes,
    )

# SPDX-License-Identifier: Apache-2.0
"""What or25_top must send in each role, made by the reference model, and what it did send.

specs/gateware.md sections 4.4, 5.4 and 8. A test records fot_tx with Sent, plays a stream of whole
frames with play_frames, and compares the frames with those of slave_frames or master_frames.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace

from cocotb.triggers import First, RisingEdge, Timer
from cocotb.utils import get_sim_time
from or25_board import Board
from or25_stim import PRE_BLOCK, PRE_FRAME, make_frame

from or25_ref import (
    ASSUMED_FRAME_PROFILE,
    AUDIO_SLOTS,
    BD_MIN,
    BD_STARTUP,
    CONTROL_BLOCK_FRAMES,
    FRAME_UIS,
    FrameWireProfile,
    Or25CodingError,
    Or25Frame,
    Or25FrameBuffer,
    Or25FrameLockFsm,
    Or25RingMonitor,
    Or25TestPattern,
    SlotMap,
    filler_frame,
    forward_frame,
    place_slots,
)

Uis = list[int]
Inserts = Mapping[int, tuple[int, int]]

NODE_DELAY = 26  # UIs, see play_frames
LATE_LOCK = 2  # frames, the clock recovery may need a moment before it finds the first preamble


# ---- What was sent ----


class Sent:
    """The light of fot_tx since start(), which must be called in the dark. The first light is the
    start of a frame, and all others follow without a gap."""

    def __init__(self, board: Board) -> None:
        self.board = board

    async def start(self) -> None:
        self.ui_ps = 5e11 / self.board.chip.frequency
        await self.board.tx.start(self.ui_ps)

    async def lit(self, frames: float) -> None:
        """Wait for the first light, which must come after so many frames at most."""
        edge = RisingEdge(self.board.dut.fot_tx)
        limit = Timer(frames * FRAME_UIS * self.ui_ps, "ps", round_mode="ceil")
        assert await First(edge, limit) is edge, f"no light after {frames} frames"
        self.begin = get_sim_time("ps")

    def time_of(self, number: float) -> float:
        """When frame number begins, if the clock does not change."""
        return self.begin + number * FRAME_UIS * self.ui_ps

    async def until(self, number: float) -> None:
        await until_ps(self.time_of(number))

    def frames(self) -> list[Uis]:
        uis = self.board.tx.read()
        first = uis.index(1)
        assert self.board.tx.worst < 0.02, f"an edge is {self.board.tx.worst:.3f} UI away from its place"
        return [uis[k : k + FRAME_UIS] for k in range(first, len(uis) - FRAME_UIS + 1, FRAME_UIS)]


async def until_ps(time: float) -> None:
    wait = round(time - get_sim_time("ps"))
    assert wait > 0, "too late for this test"
    await Timer(wait, "ps")


async def play_frames(board: Board, sent: Sent, uis: Uis, number: int, *, delay: float = NODE_DELAY) -> None:
    """Play a stream so that its first frame can be the sent frame number: it comes delay UIs earlier.

    A node with a phase error of 0 has a lag of 16 UIs in its buffer, and its other parts take 0 to 16
    UIs. With the default the lag is therefore 10 to 26, and 3 to 27 is allowed.
    """
    # The first edge of a segment comes one UI after its start
    await until_ps(sent.time_of(number) - delay * sent.ui_ps - board.light.ui_ps)
    await board.light.play(uis)


# ---- What a slave sends ----


@dataclass(frozen=True)
class Received:
    """One frame of a stream, as frame lock and the ring monitor see it."""

    uis: Uis
    prev: int  # the UI before it
    locked: bool  # already at its first UI
    ends_locked: bool
    good_after: int  # frames since the lock, at the end of this one
    held: tuple[int | None, int | None]  # boundary descriptor early and late in the time before the tick


def received(uis: Uis, profile: FrameWireProfile = ASSUMED_FRAME_PROFILE, k_lock: int = 3) -> list[Received]:
    """uis: whole frames, the first one after the dark. The last ones may be damaged or a constant."""
    assert len(uis) % FRAME_UIS == 0
    fsm, monitor = Or25FrameLockFsm(profile=profile, k_lock=k_lock), Or25RingMonitor()
    fsm.push_ui(0)
    frames = []
    age, early = 0, None
    for first in range(0, len(uis), FRAME_UIS):
        content, before = uis[first : first + FRAME_UIS], early
        for n, ui in enumerate(content):
            out = fsm.push_ui(ui)
            if out is not None:
                monitor.step(out)
            if n == 0:
                locked, late = fsm.frame_locked, monitor.boundary_descriptor
            elif n == FRAME_UIS - 80:  # 64 cycles before the next tick or earlier
                early = monitor.boundary_descriptor
        age = age + 1 if locked and fsm.frame_locked else 0
        prev = uis[first - 1] if first else 0
        frames.append(Received(content, prev, locked, fsm.frame_locked, age, (before, late)))
    return frames


@dataclass
class Audio:
    """Words for the ring. word_of gives the 8 slot words that belong into a sent frame."""

    maps: Sequence[SlotMap]
    word_of: Callable[[int], Sequence[int]]

    def inserts(self, number: int, bd: int | None) -> dict[int, tuple[int, int]]:
        if bd is None or bd < BD_MIN:
            return {}
        return {n: (0xFF, v) for n, v in place_slots(self.word_of(number), self.maps, bd).items()}


def check_slave_frames(
    sent: Sequence[Uis], stream: Sequence[Received], first: int, *, prev: int = 0, audio: Audio | None = None,
    profile: FrameWireProfile = ASSUMED_FRAME_PROFILE, filler_preamble: Uis | None = None,
) -> list[int]:
    """sent[first + k] is stream[k], or a filler frame while there is no lock. Before and after the
    stream come filler frames only. Returns the numbers of the stream frames that were forwarded."""

    def filler() -> Uis:
        uis = filler_frame(prev)[0]
        if filler_preamble is not None:
            uis[:8] = [ui ^ prev for ui in filler_preamble]
        return uis

    passed = []
    for number, got in enumerate(sent):
        k = number - first
        frame = stream[k] if 0 <= k < len(stream) else None
        if frame is None or not frame.locked:
            wanted = [filler()]
        elif not frame.ends_locked:
            check_broken_frame(got, frame, prev, f"sent frame {number}", profile)
            passed.append(k)
            prev = got[-1]
            continue
        else:
            # After a late lock, the first frame that goes through comes before the first descriptor
            late = (None,) if frame.good_after <= LATE_LOCK + 1 and k - 1 not in passed else ()
            bds = dict.fromkeys(frame.held + late) if audio else [None]
            wanted = [
                forward_frame(frame.uis, frame.prev, prev, profile=profile,
                              inserts=audio.inserts(number, bd) if audio else None)[0]
                for bd in bds
            ]
            if got in wanted:
                passed.append(k)
            elif frame.good_after <= LATE_LOCK and k - 1 not in passed:
                wanted.append(filler())
        assert got in wanted, f"sent frame {number}, received frame {k}: {difference(got, wanted, prev, profile)}"
        prev = got[-1]
    return passed


def check_broken_frame(got: Uis, frame: Received, prev: int, what: str, profile: FrameWireProfile) -> None:
    """The lock was lost after the preamble, which goes through as it came. The rest has valid line code
    and a wrong parity bit."""
    assert got[:8] == [ui ^ frame.prev ^ prev for ui in frame.uis[:8]], f"{what}: wrong preamble {got[:8]}"
    try:
        _, parity_ok, _ = Or25Frame.decode_uis(got, prev, verify_parity=False, require_preamble=False, profile=profile)
    except Or25CodingError as error:
        raise AssertionError(f"{what}: {error}") from error
    assert not parity_ok, f"{what}: right parity although the lock was lost in this frame"


def difference(got: Uis, wanted: Sequence[Uis], prev: int, profile: FrameWireProfile) -> str:
    """The first wrong UI for each allowed frame, and the bytes that differ, if both can be decoded."""
    text = []
    for uis in wanted:
        first = next(n for n in range(FRAME_UIS) if got[n] != uis[n])
        text.append(f"differs from UI {first} on")
        try:
            a, b = (
                Or25Frame.decode_uis(x, prev, verify_parity=False, require_preamble=False, profile=profile)
                for x in (got, uis)
            )
        except Or25CodingError as error:
            text.append(str(error))
            continue
        pairs = [
            ("preamble", a[0].preamble, b[0].preamble), ("bd", a[0].boundary_descriptor, b[0].boundary_descriptor),
            ("status", a[0].status.to_u7(), b[0].status.to_u7()), ("parity_ok", a[1], b[1]),
        ]
        contents = [x[0].shared_payload + x[0].control_slice for x in (a, b)]
        pairs += [(f"byte {n + 1}", x, y) for n, (x, y) in enumerate(zip(*contents))]
        text += [f"{name} {x}, expected {y}" for name, x, y in pairs if x != y][:6]
    return "; ".join(text)


# ---- What a master sends ----


def master_frames(
    count: int, *, master_bd: int, n_stable: int = 4096, uis: Uis = (), first: float = 0.0, latency: float = 20.0,
    audio: Audio | None = None, pattern: bool = False, profile: FrameWireProfile = ASSUMED_FRAME_PROFILE,
) -> list[Or25Frame]:
    """Frames of a master from the start of sending on.

    uis: a stream from the ring that begins with the sent frame number first, which must be far from
    a whole number, so that latency (UIs from the pin to the monitor) does not matter.
    """
    fsm, monitor, buffer = Or25FrameLockFsm(profile=profile), Or25RingMonitor(n_stable), Or25FrameBuffer()
    fsm.push_ui(0)
    source = Or25TestPattern()
    place = 0
    frames = []
    for number in range(count):
        while place < len(uis) and place < (number - first) * FRAME_UIS - latency:
            out = fsm.push_ui(uis[place])
            place += 1
            if out is not None:
                monitor.step(out)
                if out.frame_locked:
                    good = out.frame is not None and out.parity_ok
                    buffer.push_frame(out.frame.shared_payload if good else None, monitor.boundary_descriptor)
        payload = bytearray(buffer.tick(monitor.boundary_descriptor) or bytes(60))
        if pattern:
            payload = bytearray(source.next_bytes(60))
        if audio:
            for n, (_, value) in audio.inserts(number, monitor.boundary_descriptor).items():
                payload[n - 1] = value
        bd = master_bd if monitor.lock_stable and master_bd >= BD_MIN else BD_STARTUP
        pre = PRE_FRAME if number % CONTROL_BLOCK_FRAMES else PRE_BLOCK
        frames.append(make_frame(pre, bd, bytes(payload) + bytes(2), 0))
    return frames


def check_master_frames(
    sent: Sequence[Uis], frames: Sequence[Or25Frame], *, prev: int = 0, own_preambles: Mapping[int, int] | None = None,
    profile: FrameWireProfile = ASSUMED_FRAME_PROFILE,
) -> None:
    """own_preambles: waveforms after a 0, as in LINE_PREAMBLE, for each PreambleType."""
    assert len(sent) <= len(frames)
    for number, (got, frame) in enumerate(zip(sent, frames)):
        uis, _ = frame.encode_uis(prev, profile=profile)
        if own_preambles:
            uis[:8] = [(own_preambles[frame.preamble] >> 7 - n & 1) ^ prev for n in range(8)]
        assert got == uis, f"sent frame {number}: {difference(got, [uis], prev, profile)}"
        prev = got[-1]


# ---- Audio for the ring ----


class Microphone:
    """The codec sends random words. words_for gives those that belong into a sent frame."""

    def __init__(self, board: Board, sent: Sent, words: Sequence[Sequence[int]], *, tdm: int) -> None:
        self.board, self.sent, self.words, self.tdm = board, sent, words, tdm

    async def start(self) -> None:
        """While the clocks of the audio port run."""
        pin = self.board.dut.i2s_lrclk
        await self.board.codec.start(tdm=self.tdm, send=self.words)
        await (pin.rising_edge if self.tdm else pin.falling_edge)
        self.begin = get_sim_time("ps")

    def words_for(self, number: int) -> list[int]:
        """An I2S frame is used in the second ring frame after it."""
        frame = (self.sent.time_of(number) - self.begin) / (FRAME_UIS * self.sent.ui_ps)
        assert abs(frame - round(frame)) < 0.02, "the audio frames do not begin together with the ring frames"
        sample = round(frame) - 2
        slots = AUDIO_SLOTS if self.tdm else 2
        # The first words were on their way when the codec started
        words = self.words[sample % len(self.words)] if sample >= 0 else [0] * AUDIO_SLOTS
        return [*words[:slots], *[0] * (AUDIO_SLOTS - slots)]


def lsb_first(maps: Sequence[SlotMap]) -> list[SlotMap]:
    return [replace(m, lsb_first=True) for m in maps]

# SPDX-License-Identifier: Apache-2.0
"""or25_top at its pins with ALLOW_TX = 1, specs/gateware.md section 3 and phy_layer.md section 6.

test_top.py tests all that does not need the transmitter. Here the light of fot_tx is compared with
the reference model UI by UI, or25_sending.py.

A slave that is woken by light needs about 1200 frames until it sends, because it measures the clock of
the ring over 1024 frames. This takes minutes, so only the loop_ tests wait for it. The others use
CORE_CTRL.wake, with which a slave sends at once, and start the ring at a time at which the phase fits.
"""

from __future__ import annotations

import os
import random
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from itertools import pairwise

import cocotb
import pytest
from cocotb.triggers import First, RisingEdge, Timer, ValueChange
from cocotb.utils import get_sim_time
from or25_board import FS, Board, ui_ps
from or25_framing import Reception
from or25_host import pack
from or25_sending import (
    NODE_DELAY,
    Audio,
    Microphone,
    Sent,
    check_master_frames,
    check_slave_frames,
    lsb_first,
    master_frames,
    play_frames,
    received,
    until_ps,
)
from or25_si5351 import US
from or25_sim import run
from or25_stim import PRE_BLOCK, PRE_FRAME, Stream, encode_frames, make_frame, ring_frames
from test_top import (
    LOCK_FRAMES,
    READY_LIMIT_MS,
    WAVES,
    audio_frames,
    check_fields,
    damaged_stream,
    find_run,
    map_words,
    status_with,
    with_other_waves,
    write_maps,
)

from or25_ref import (
    AUDIO_SLOTS,
    FRAME_UIS,
    ClockLoopState,
    ClockRate,
    FrameWireProfile,
    PreambleType,
    SlotMap,
    forward_frame,
    place_slots,
    setup_writes,
)

OFF, BYPASS, SLAVE, MASTER = range(4)  # CORE_CTRL.role
DARK, REPEATS, FRAMES = range(3)  # CORE_STATUS.tx_mode
ROLE_FRAMES = 2  # a new role takes effect
LOST_FRAMES, FOUND_FRAMES = 16, 2  # without light, with light
START_SETTLE_FRAMES = 480
SLAVE_LIMIT_MS = 60  # section 3.5

# Slots of all sizes, that touch and overlap. With a boundary descriptor of 11 the streaming bytes end
# with 44, so slot 5 is not used and slot 4 just fits.
TDM_MAPS = [
    SlotMap(1, 1), SlotMap(2, 2), SlotMap(8, 3), SlotMap(10, 4),
    SlotMap(41, 4), SlotMap(42, 4), SlotMap(20, 4), SlotMap(21, 1),
]
I2S_MAPS = [SlotMap(3, 4), SlotMap(38, 3), *[SlotMap()] * 6]


def random_words(rng: random.Random, frames: int) -> list[list[int]]:
    return [[rng.getrandbits(32) for _ in range(AUDIO_SLOTS)] for _ in range(frames)]


async def write_tx_maps(board: Board, maps: Sequence[SlotMap]) -> None:
    low, high = map_words(maps)
    await board.host.write("TX_MAP.LOW", low)
    await board.host.write("TX_MAP.HIGH", high)


async def control(board: Board, role: int, **fields: int) -> None:
    await board.host.write("CORE_CTRL", pack("CORE_CTRL", run=1, role=role, **fields))


async def frames_of(board: Board, count: float) -> None:
    """Wait for so many frames of the node."""
    await Timer(count * FRAME_UIS * 5e11 / board.chip.frequency, "ps", round_mode="round")


async def start_sending(board: Board, role: int, *, limit: float = 4, **fields: int) -> Sent:
    """From the dark. The PLL is locked. limit: 2 frames for the role, and up to 1 to its next start."""
    sent = Sent(board)
    await sent.start()
    await control(board, role, **fields)
    await sent.lit(limit)
    return sent


async def next_light(dut) -> int:
    """The time in ps at which fot_tx rises next."""
    await RisingEdge(dut.fot_tx)
    return get_sim_time("ps")


async def is_dark(board: Board, frames: float, what: str) -> None:
    """From now on for so many frames."""
    await board.tx.clear()
    await frames_of(board, frames)
    assert str(board.dut.fot_tx.value) == "0" and not board.tx.was_lit, f"light {what}"


# ---- In the dark ----


@cocotb.test()
async def cold_start_as_a_master(dut) -> None:
    """Must run first in its simulation. No light in any role before the clock chip is set up."""
    board = Board(dut, ready=False, dark=False)
    board.chip.power_up(init_polls=3)
    async with board:
        await board.light.play(encode_frames(ring_frames(random.Random(1), 16)), again=0)
        for role in (BYPASS, SLAVE, OFF, MASTER):
            await control(board, role, wake=1, master_bd=12)
            await Timer(50, "us")
        sent = Sent(board)
        await board.tx.start(sent_unit := ui_ps())
        assert not board.tx.was_lit and board.chip.frequency == 0, "too slow for this test"
        edge = RisingEdge(dut.fot_tx)
        assert await First(edge, Timer(READY_LIMIT_MS, "ms")) is edge
        assert board.chip.frequency == 512 * 44_100
        writes = [(t.register, t.data) for t in board.chip.log if t.kind == "write"]
        assert writes == setup_writes(ClockRate.FS_44K1), "light before the end of the set-up"
        assert (await board.host.status("CLOCK_STATUS"))["ready"] == 1
        sent.ui_ps, sent.begin = sent_unit, 0
        await board.light.frames(4)
        check_master_frames(sent.frames()[:2], master_frames(2, master_bd=12))


@cocotb.test()
async def off_is_always_dark(dut) -> None:
    """Role 0 with light, a closed ring and everything else that could make the node send."""
    rng = random.Random(2)
    async with Board(dut, dark=False) as board:
        host = board.host
        await host.write("STABLE_LIMIT", 2)
        await host.write("AUDIO_CTRL", pack("AUDIO_CTRL", tx_enable=1))
        await host.write("TX_MAP.LOW", 0x01010101)
        await host.write("SETTLE_FRAMES", 1)
        await host.write("PHASE_LIMITS", pack("PHASE_LIMITS", settle_limit=511))
        await board.tx.clear()
        for level in (None, 1, 0):
            board.light.status(level)
            await board.light.play(encode_frames(ring_frames(rng, 16, bds=(12,))), again=0)
            await control(board, OFF, wake=1, master_bd=12)
            await frames_of(board, 9)
            expected = {"tx_allowed": 1, "tx_mode": DARK, "forwarding": 0, "ring_closed": 1, "settled": 1}
            status = await host.status("CORE_STATUS")
            check_fields({name: status[name] for name in expected}, expected)
            await host.write("CORE_CTRL", 0)
            await board.light.stop()
            await frames_of(board, 1)
        board.light.status(None)
        assert not board.tx.was_lit, "light with role 0"


@cocotb.test()
async def off_while_the_node_restarts(dut) -> None:
    """Dark with run = 0, and while a new rate is set up, for each role. Then it sends again."""
    rng = random.Random(3)
    rate = ClockRate.FS_44K1
    async with Board(dut, dark=False) as board:
        host = board.host
        board.light.status(0)  # steady light without a signal is enough for a bypass
        uis = encode_frames(ring_frames(rng, 16))
        for role, mode in ((MASTER, FRAMES), (BYPASS, REPEATS), (SLAVE, FRAMES)):
            board.light.set(rate)
            await board.light.play(uis, again=0)
            sent = await start_sending(board, role, wake=int(role == SLAVE), limit=6)
            await sent.until(2.3)
            assert (await host.status("CORE_STATUS"))["tx_mode"] == mode
            await host.write("CORE_CTRL", 0)
            await is_dark(board, 4, f"with run = 0 and role {role}")
            sent = await start_sending(board, role, wake=int(role == SLAVE), limit=6)
            await sent.until(2.3)
            rate = ClockRate(1 - rate)
            await host.write("CLOCK_CTRL", pack("CLOCK_CTRL", rate=int(rate)))
            await frames_of(board, ROLE_FRAMES + 0.2)
            assert board.chip.frequency, "the clock has stopped already"
            assert str(dut.fot_tx.value) == "0", f"role {role} sends while a new rate is set up"
            lit = cocotb.start_soon(next_light(dut))
            await board.wait("CLOCK_STATUS", limit_us=5000, step_us=20, ready=1)
            ready = board.chip.log[-1].end
            assert board.chip.frequency == 512 * FS[rate]
            await frames_of(board, 6)
            assert lit.done(), f"role {role} does not send at the new rate"
            # It may send as soon as the chip is set up, but not before
            assert lit.result() >= ready, f"role {role} sends {(ready - lit.result()) / US:.0f} us before the clock"
            assert (await host.status("CORE_STATUS"))["tx_mode"] == mode
            await host.write("CORE_CTRL", 0)
            await board.light.stop()
            await frames_of(board, 1)
        board.light.status(None)


# ---- Bypass ----


async def edges_of(pin, times: list[int]) -> None:
    change = ValueChange(pin)
    while True:
        await change
        times.append(get_sim_time("ps"))


@cocotb.test()
async def bypass_repeats_the_signal(dut) -> None:
    """Each edge comes out with a constant delay, but for the grid of the samples. The bypass needs
    neither frames nor their lock."""
    rng = random.Random(4)
    async with Board(dut, dark=False) as board:
        stream = Stream(rng, (0, 1))
        stream.frame()
        stream.noise(500)
        # Valid pulses of 1 to 3 UIs without any meaning
        while len(stream.uis) < 8 * FRAME_UIS:
            stream.uis += [1 - stream.uis[-1]] * rng.choice((1, 1, 2, 3))
        board.light.set(ppm=700.0, dcd_ui=0.3, jitter_pp=0.08)
        await board.light.play(stream.uis, again=2)
        await control(board, BYPASS)
        await frames_of(board, ROLE_FRAMES + FOUND_FRAMES + 1)
        status = await board.host.status("CORE_STATUS")
        assert (status["tx_mode"], status["forwarding"], status["frame_locked"]) == (REPEATS, 0, 0)
        came, went = [], []
        tasks = [cocotb.start_soon(edges_of(*args)) for args in ((dut.fot_rx, came), (dut.fot_tx, went))]
        await frames_of(board, 3)
        for task in tasks:
            task.cancel()
        ui = 5e11 / board.chip.frequency
        went = went[next(k for k, time in enumerate(went) if time > came[0] + 4 * ui) :]
        # The first edge that went out after 4 UIs came at most 4 UIs before
        fits = []
        for skip in range(8):
            delays = [(b - a) / ui for a, b in zip(came[skip:], went)]
            if max(delays) - min(delays) <= 0.25 + 0.002:
                fits.append((min(delays), max(delays)))
        assert len(fits) == 1, "the edges do not come out with a constant delay"
        assert len(went) > 1500
        low, high = fits[0]
        dut._log.info(f"bypass delay {low:.3f} to {high:.3f} UI")
        assert 0 < low and high <= 4, f"the bypass delay is {low:.2f} to {high:.2f} UI"


@cocotb.test()
async def bypass_follows_the_light(dut) -> None:
    """fot_rx_status alone decides. Short pulses on it change nothing."""
    rng = random.Random(5)
    async with Board(dut, dark=False) as board:
        light, status = board.light, board.host.status
        await light.play(encode_frames(ring_frames(rng, 16)), again=0)
        light.status(1)
        await control(board, BYPASS)
        await frames_of(board, ROLE_FRAMES + 1)
        await is_dark(board, 3, "in the bypass without light")
        light.status(0)
        await Timer(3, "us")
        light.status(1)
        await is_dark(board, 4, "after a pulse of the status")
        light.status(0)
        await is_dark(board, FOUND_FRAMES - 1, "too early")
        await frames_of(board, 2)
        assert (await status("CORE_STATUS"))["tx_mode"] == REPEATS and board.tx.was_lit
        light.status(1)
        await frames_of(board, LOST_FRAMES - 2)
        light.status(0)
        await frames_of(board, 1)
        light.status(1)
        await frames_of(board, LOST_FRAMES - 1)
        assert (await status("CORE_STATUS"))["tx_mode"] == REPEATS, "dark too early"
        await board.tx.start(board.light.ui_ps / 4)
        await frames_of(board, 2)
        await is_dark(board, 1, "in the bypass 18 frames after the light went off")
        assert (await status("CORE_STATUS"))["tx_mode"] == DARK


# ---- Slave ----


def slave_stream(rng: random.Random, profile: FrameWireProfile) -> list[int]:
    """Frames of all kinds in one row: a ring that is not closed, then one that is, with damaged
    frames, a loss of lock without a loss of light, and the lock again."""
    frames = ring_frames(rng, 38, bds=(5,))[:10] + ring_frames(rng, 38, bds=(11,))[10:]
    frames[13] = make_frame(3, 11, rng.randbytes(62), 0x55)  # the alternative preamble
    what = {15: "parity", 17: "code", 20: "preamble"}
    stream, starts = damaged_stream(rng, frames, profile, what)
    uis = stream.uis[2:-300]
    for first in (starts[24] - 2, starts[25] - 2):
        uis[first : first + FRAME_UIS] = [uis[first - 1]] * FRAME_UIS
    return uis


@cocotb.test()
async def slave_forwards_and_puts_in_audio(dut) -> None:
    """Every UI that is sent, from the first one after run = 1 on, with audio of the I2S pins."""
    rng = random.Random(6)
    maps = TDM_MAPS
    uis = slave_stream(rng, FrameWireProfile())
    frames = received(uis + [0] * FRAME_UIS)  # the lock is lost a bit later than the light
    end = 7 + len(frames) - 1
    async with Board(dut, dark=False) as board:
        host = board.host
        await write_tx_maps(board, maps)
        await host.write("AUDIO_CTRL", pack("AUDIO_CTRL", tdm=1, tx_enable=1, rx_lsb_first=1))
        sent = await start_sending(board, SLAVE, wake=1)
        microphone = Microphone(board, sent, random_words(rng, 50), tdm=1)
        await microphone.start()
        await play_frames(board, sent, uis, 7)
        await sent.until(7 + 20.5)
        status = await host.status("CORE_STATUS")
        assert (status["tx_mode"], status["forwarding"], status["bd"]) == (FRAMES, 1, 11)
        # Filler frames are no forwarding
        await sent.until(7 + 27.5)
        status = await host.status("CORE_STATUS")
        assert (status["tx_mode"], status["forwarding"], status["frame_locked"]) == (FRAMES, 0, 0)
        await sent.until(end - 2.5)
        await host.write("AUDIO_CTRL", pack("AUDIO_CTRL", tdm=1, tx_enable=0))
        await sent.until(end + 4.2)
        got = sent.frames()
        assert len(got) >= end + 2
        passed = check_slave_frames(got[: end - 2], frames, 7, audio=Audio(maps, microphone.words_for))
        assert {*range(6, 25), *range(32, len(frames) - 3)} <= {*passed} and not {25, 26, 27, 28} & {*passed}, passed
        # Without tx_enable the last frame goes through as it came. It may take effect one frame earlier.
        plain = check_slave_frames(got[end - 1 :], frames, 7 - (end - 1), prev=got[end - 2][-1])
        assert plain[0] == len(frames) - 2


@cocotb.test()
async def slave_with_another_line_format(dut) -> None:
    """All settings of the line format, I2S with 2 slots, and a ring that is faster than the node,
    so that the lag in the buffer goes through all allowed values."""
    rng = random.Random(7)
    profile = FrameWireProfile(msb_first=False, parity_covers_bd=False)
    maps, ppm = lsb_first(I2S_MAPS), 600.0
    first, start_delay = 6, 10.0
    plain = encode_frames(ring_frames(rng, 70, bds=(10,)), profile=profile)
    frames = received(plain, profile)
    starts = range(0, len(plain), FRAME_UIS)
    other = received(with_other_waves([0, *plain], [s + 1 for s in starts])[1:], profile)
    block, frame, alt = (WAVES[pre][1] for pre in (PRE_BLOCK, PRE_FRAME, 3))
    # The model knows only one set of waveforms, so frames has the locks and other has the UIs
    frames = [a.__class__(b.uis, b.prev, *[getattr(a, n) for n in ("locked", "ends_locked", "good_after", "held")])
              for a, b in zip(frames, other)]
    async with Board(dut, dark=False) as board:
        host = board.host
        await write_tx_maps(board, maps)
        await host.write("LINE_PREAMBLE", pack("LINE_PREAMBLE", block=block, frame=frame, alt=alt))
        await host.write("LINE_FORMAT", pack("LINE_FORMAT", msb_first=0, parity_bd=0))
        await host.write("AUDIO_CTRL", pack("AUDIO_CTRL", tx_enable=1, tx_lsb_first=1))
        await host.write("PHASE_LIMITS", pack("PHASE_LIMITS", settle_limit=2))
        await host.write("SETTLE_FRAMES", 1)
        sent = await start_sending(board, SLAVE, wake=1)
        microphone = Microphone(board, sent, random_words(rng, 40), tdm=0)
        await microphone.start()
        board.light.set(ppm=ppm)
        await play_frames(board, sent, [ui for f in frames for ui in f.uis], first, delay=start_delay)

        def delay(number: float) -> float:
            """UIs from the pin to the pin for a frame of the stream."""
            return start_delay + number * FRAME_UIS * (sent.ui_ps / board.light.ui_ps - 1)

        # The lag is 15, 16 or 17 while the node says that it is settled
        settled = []
        for k in range(6, len(frames)):
            await sent.until(first + k + 0.5)
            if (await host.status("CORE_STATUS"))["settled"]:
                settled.append(k)
        await sent.until(first + len(frames) + 1.2)
        assert settled and settled == [*range(settled[0], settled[-1] + 1)], settled
        middle = delay((settled[0] + settled[-1]) / 2)
        pipeline = middle - 16
        dut._log.info(f"node delay {middle:.1f} UI at the nominal lag, seen in frames {settled}")
        assert middle <= 32 + 1, f"the node delay is {middle:.1f} UI"
        good = [k for k in range(5, len(frames)) if 4 < delay(k) - pipeline and delay(k + 1) - pipeline < 26]
        assert len(good) > 30 and good[-1] < len(frames) - 1, "the stream does not reach all lags"
        got = sent.frames()
        a, b = good[0], good[-1] + 1
        audio = Audio(maps, lambda k: microphone.words_for(k + first + a))
        passed = check_slave_frames(
            got[first + a : first + b], frames[a:b], 0, prev=got[first + a - 1][-1], audio=audio, profile=profile
        )
        assert len(passed) == b - a
        filler = [frame >> 7 - n & 1 for n in range(8)]
        check_slave_frames(got[: first + 2], [], 0, profile=profile, filler_preamble=filler)


@cocotb.test()
async def unplug_a_slave_and_plug_it_in(dut) -> None:
    """Without wake. The slave goes on through a loss of lock, gets dark without light, and then
    begins with the bypass again."""
    rng = random.Random(8)
    frames = ring_frames(rng, 30, bds=(9,))
    uis = encode_frames(frames)
    gap = 14 * FRAME_UIS
    uis[gap : gap + 2 * FRAME_UIS] = [uis[gap - 1]] * 2 * FRAME_UIS
    end = len(uis) - 524  # the light goes off inside the last frame
    stream = received(uis[:end] + [0] * 524)
    async with Board(dut, dark=False) as board:
        host, light = board.host, board.light
        await host.write("SETTLE_FRAMES", 4095)
        sent = await start_sending(board, SLAVE, wake=1)
        await play_frames(board, sent, uis[:end], 4)
        await sent.until(4 + 8)
        await control(board, SLAVE, wake=0)
        await sent.until(4 + 14 + 1.7)
        status = await host.status("CORE_STATUS")
        assert (status["frame_locked"], status["tx_mode"], status["light"]) == (0, FRAMES, 1)
        await light.finished()
        gone = get_sim_time("ps")
        await frames_of(board, LOST_FRAMES - 2)
        assert (await host.status("CORE_STATUS"))["tx_mode"] == FRAMES
        await frames_of(board, 4)
        # tx_edge is the time of the last edge
        lasted = (float(dut.tx_edge.value) * 1e3 - gone) / (FRAME_UIS * sent.ui_ps)
        assert LOST_FRAMES - 1 <= lasted <= LOST_FRAMES + 2, f"light for {lasted:.1f} frames without light"
        await is_dark(board, 2, "without light")
        status = await host.status("CORE_STATUS")
        assert (status["tx_mode"], status["forwarding"], status["light"]) == (DARK, 0, 0)
        got = sent.frames()
        assert len(got) >= 4 + 30 + LOST_FRAMES - 3
        passed = check_slave_frames(got, stream, 4)
        assert set(range(6, 14)) | set(range(22, 29)) <= set(passed)

        await board.tx.start(sent.ui_ps)
        await board.tx.clear()
        await light.play(uis[:gap], again=0)
        await frames_of(board, FOUND_FRAMES - 1)
        assert not board.tx.was_lit, "light too early"
        await frames_of(board, 2.5)
        assert board.tx.was_lit, "no bypass with light"
        await frames_of(board, 8)
        status = await host.status("CORE_STATUS")
        assert (status["tx_mode"], status["forwarding"], status["frame_locked"]) == (REPEATS, 0, 1)
        repeated = Reception(board.tx.read()).frames
        assert len(repeated) >= 4 and all(out.frame in frames and out.parity_ok for out in repeated)


@cocotb.test()
async def role_changes_take_two_frames(dut) -> None:
    """Between all roles with run = 1. Each source sends only while its mode is selected."""
    rng = random.Random(9)
    frames = ring_frames(rng, 16, bds=(9,))
    payloads = {f.shared_payload for f in frames}
    async with Board(dut, dark=False) as board:
        host = board.host
        sent = Sent(board)
        await sent.start()
        await board.light.play(encode_frames(frames), again=0)
        await control(board, OFF)
        for role in (MASTER, BYPASS, SLAVE, OFF, BYPASS, MASTER, SLAVE, MASTER, OFF, SLAVE):
            # A slave that sends stays in this state without wake, but for the last one it is new
            fields = {"wake": 1} if role == SLAVE else {}
            await control(board, role, master_bd=8, **fields)
            await frames_of(board, ROLE_FRAMES + 0.1)
            mode = {OFF: DARK, BYPASS: REPEATS, SLAVE: FRAMES, MASTER: FRAMES}[role]
            assert (await host.status("CORE_STATUS"))["tx_mode"] == mode, f"role {role}"
            if role == OFF:
                await is_dark(board, 2, "with role 0")
                continue
            await frames_of(board, 1)
            await board.tx.start(sent.ui_ps)
            await frames_of(board, 8.5)
            outs = Reception(board.tx.read()).frames
            if role == MASTER:
                assert len(outs) >= 3 and all(out.frame.boundary_descriptor == 4 for out in outs)
                assert all(out.parity_ok and out.frame.status.to_u7() == 0 for out in outs)
            elif role == BYPASS:
                assert len(outs) >= 3 and all(out.parity_ok and out.frame in frames for out in outs)
            else:
                # The phase is random, so what a slave forwards is no use
                assert (await host.status("CORE_STATUS"))["forwarding"] == 1
        assert payloads


# ---- Master ----


@cocotb.test()
async def master_on_a_ring_with_others(dut) -> None:
    """Every UI that is sent: without light, with frames of other nodes that are passed on, own audio
    in them, damaged frames, and again without light."""
    rng = random.Random(10)
    maps, stable = TDM_MAPS, 14
    frames = ring_frames(rng, 34, bds=(11,))
    stream, _ = damaged_stream(rng, frames, FrameWireProfile(), {12: "parity", 20: "code", 21: "parity"})
    uis = stream.uis[2:-300]
    first = 18 + 0.3
    async with Board(dut, dark=False) as board:
        host = board.host
        await host.write("STABLE_LIMIT", stable)
        await write_tx_maps(board, maps)
        await host.write("AUDIO_CTRL", pack("AUDIO_CTRL", tdm=1, tx_enable=1, tx_lsb_first=1))
        sent = await start_sending(board, MASTER, master_bd=13)
        microphone = Microphone(board, sent, random_words(rng, 50), tdm=1)
        await microphone.start()
        await play_frames(board, sent, uis, 18, delay=-0.3 * FRAME_UIS)
        await sent.until(first + 30)
        status = await host.status("CORE_STATUS")
        assert (status["tx_mode"], status["ring_closed"], status["bd"], status["forwarding"]) == (FRAMES, 1, 11, 0)
        await sent.until(first + len(frames) + 6)
        got = sent.frames()
        assert len(got) >= 18 + len(frames) + 4
        wanted = master_frames(
            len(got), master_bd=13, n_stable=stable, uis=uis + [0] * 6 * FRAME_UIS, first=first,
            audio=Audio(lsb_first(maps), microphone.words_for),
        )
        # The test reaches all that it wants to: both boundary descriptors, and payload with both
        assert {f.boundary_descriptor for f in wanted} == {4, 13}
        assert sum(any(f.shared_payload) for f in wanted if f.boundary_descriptor == 4) > 5
        assert {(f.boundary_descriptor, any(f.shared_payload)) for f in wanted[-3:]} == {(4, False)}
        check_master_frames(got, wanted)


@cocotb.test()
async def master_on_a_ring_of_its_own(dut) -> None:
    """Its own light comes back, with another line format. The boundary descriptor follows CORE_CTRL
    while the lock is stable, and only the values 6 to 15 are sent."""
    rng = random.Random(11)
    profile = FrameWireProfile(msb_first=False, parity_covers_bd=False)
    waves = {t: WAVES[p][1] for t, p in ((PreambleType.BLOCK, PRE_BLOCK), (PreambleType.FRAME, PRE_FRAME))}
    maps, stable = I2S_MAPS, 9
    words = random_words(rng, 64)
    async with Board(dut, dark=False) as board:
        host = board.host
        await host.write("STABLE_LIMIT", stable)
        await host.write("LINE_PREAMBLE", pack("LINE_PREAMBLE", block=WAVES[1][1], frame=WAVES[2][1], alt=WAVES[3][1]))
        await host.write("LINE_FORMAT", pack("LINE_FORMAT", msb_first=0, parity_bd=0))
        await write_tx_maps(board, maps)
        await write_maps(board, maps)
        await host.write("AUDIO_CTRL", pack("AUDIO_CTRL", tx_enable=1))
        board.light.loop(3000.0)
        sent = await start_sending(board, MASTER, master_bd=5)
        microphone = Microphone(board, sent, words, tdm=0)
        await microphone.start()
        await sent.until(16)
        status = await host.status("CORE_STATUS")
        assert (status["lock_stable"], status["ring_closed"], status["bd"]) == (1, 0, 4), "5 must be sent as 4"
        await control(board, MASTER, master_bd=10)
        await sent.until(33)
        status = await host.status("CORE_STATUS")
        assert (status["ring_closed"], status["bd"]) == (1, 10)
        heard = board.codec.read()
        await sent.until(39)
        got = sent.frames()
        # In the frames from the change on, bd is the new one. It needs up to 2 frames.
        for change in (16, 17, 18):
            wanted = [
                make_frame(PRE_FRAME if k % 16 else PRE_BLOCK, 4 if k < change else 10, bytes(62), 0) for k in range(16 + 4)
            ]
            uis = [f.encode_uis(0, profile=profile)[0] for f in wanted]
            if all([a ^ g[0] ^ 1 for a in g[8:16]] == u[8:16] for g, u in zip(got, uis)):
                break
        else:
            raise AssertionError("the boundary descriptor is not 4 and then 10")
        # The payload comes when the 10 has gone round. From then on it is the audio of the node alone.
        frames = []
        audio = Audio(maps, microphone.words_for)
        for k in range(change, len(got)):
            payload = bytearray(62)
            for n, (_, value) in audio.inserts(k, 10).items():
                payload[n - 1] = value
            frames.append(make_frame(PRE_FRAME if k % 16 else PRE_BLOCK, 10, bytes(payload), 0))
        check_master_frames(got[:change], wanted[:change], own_preambles=waves, profile=profile)
        silent = change + next(k for k, g in enumerate(got[change:]) if len(set(zip(g[17::2], g[16::2]))) > 2)
        assert silent - change <= 4, f"no audio {silent - change} frames after the change"
        check_master_frames(
            got[change:silent], wanted[change:silent], prev=got[change - 1][-1], own_preambles=waves, profile=profile
        )
        check_master_frames(
            got[silent:], frames[silent - change :], prev=got[silent - 1][-1], own_preambles=waves, profile=profile
        )
        # And it comes out at the pins again
        heard = [pair for pair in heard if any(pair)]
        spoken = audio_frames(
            [make_frame(PRE_FRAME, 10, bytes(p), 0) for p in (audio_payload(words[k % 64][:2], maps) for k in range(128))],
            set(), maps, 2,
        )
        assert len(heard) >= 6 and any(spoken[k : k + len(heard)] == heard for k in range(64)), "not the audio that was sent"


def audio_payload(words: Sequence[int], maps: Sequence[SlotMap], bd: int = 10) -> bytes:
    payload = bytearray(62)
    for n, value in place_slots([*words, *[0] * (AUDIO_SLOTS - len(words))], maps, bd).items():
        payload[n - 1] = value
    return bytes(payload)


# ---- The reference clock ----


@cocotb.test()
async def clock_stops_while_the_node_sends(dut) -> None:
    """The pin keeps its level until the clock is back, as section 3.3 says. Then it is dark first,
    and whole frames follow without the host."""
    rng = random.Random(12)
    async with Board(dut, dark=False) as board:
        host = board.host
        for role in (MASTER, SLAVE):
            sent = await start_sending(board, role, wake=1)
            for _ in range(2):
                await frames_of(board, rng.uniform(2, 4))
                board.chip.broken = True
                await Timer(3, "us")
                edge, level = ValueChange(dut.fot_tx), int(dut.fot_tx.value)
                assert await First(edge, Timer(20, "us")) is not edge, "fot_tx changes without a clock"
                status = await host.status("CORE_STATUS")
                assert (status["pll_locked"], status["tx_mode"], status["forwarding"]) == (0, DARK, 0)
                board.chip.broken = False
                # The old mode and its data are in the registers of the pin until the clock runs
                old = Timer(3, "us")
                if await First(edge, old) is edge:
                    await Timer(8 * sent.ui_ps, "ps", round_mode="ceil")
                assert int(dut.fot_tx.value) == 0, "not dark after the clock is back"
                await is_dark(board, 0.01, "before the first frame")
                await sent.start()
                await sent.lit(5)
                await sent.until(4.2)
                got = sent.frames()
                assert len(got) >= 3
                if role == MASTER:
                    check_master_frames(got, master_frames(len(got), master_bd=4))
                else:
                    assert check_slave_frames(got, [], 0) == []
                assert (await host.status("CORE_STATUS"))["tx_mode"] == FRAMES
            await host.write("CORE_CTRL", 0)
            await is_dark(board, 1, "with run = 0")


# ---- A bit of everything, also for the netlist ----


@cocotb.test()
async def short_look_at_the_transmitter(dut) -> None:
    """All sources of fot_tx, with audio from the pins, in a short run."""
    rng = random.Random(13)
    maps = TDM_MAPS
    frames = ring_frames(rng, 13, bds=(11,))
    uis = encode_frames(frames)
    async with Board(dut, dark=False) as board:
        host = board.host
        await write_tx_maps(board, maps)
        await host.write("AUDIO_CTRL", pack("AUDIO_CTRL", tdm=1, tx_enable=1))
        await host.write("STABLE_LIMIT", 6)
        sent = await start_sending(board, SLAVE, wake=1)
        microphone = Microphone(board, sent, random_words(rng, 30), tdm=1)
        await microphone.start()
        await play_frames(board, sent, uis, 3)
        await sent.until(3 + len(frames) + 1.5)
        got = sent.frames()[: 3 + len(frames)]
        passed = check_slave_frames(got, received(uis), 3, audio=Audio(maps, microphone.words_for))
        assert set(range(6, len(frames))) <= set(passed)
        await control(board, OFF)
        await frames_of(board, ROLE_FRAMES + 0.1)
        await is_dark(board, 1, "with role 0")

        for pattern in (0, 1):
            sent = await start_sending(board, MASTER, master_bd=9, test_pattern=pattern)
            microphone = Microphone(board, sent, random_words(rng, 30), tdm=1)
            await microphone.start()
            await play_frames(board, sent, uis, 2, delay=-0.3 * FRAME_UIS)
            await sent.until(2.3 + len(frames))
            got = sent.frames()
            wanted = master_frames(
                len(got), master_bd=9, n_stable=6, uis=uis, first=2.3, audio=Audio(maps, microphone.words_for),
                pattern=bool(pattern),
            )
            assert {f.boundary_descriptor for f in wanted} == {4, 9}
            check_master_frames(got, wanted)
            await control(board, OFF)
            await frames_of(board, ROLE_FRAMES + 0.1)


# ---- The real loop ----


CONSTANT_WORDS = [0x13579BDF, 0x2468ACE0, *[0] * 6]


class WokenSlave:
    """A slave that gets light from a player, which repeats a list of frames, and nothing from the host.
    The audio is the same in each frame, because the clock moves until the loop has settled."""

    def __init__(self, board: Board, uis: list[int]) -> None:
        self.board, self.uis = board, uis
        inserts = {n: (0xFF, v) for n, v in place_slots(CONSTANT_WORDS, I2S_MAPS, 11).items()}
        period = range(0, len(uis), FRAME_UIS)
        # Where the level changes within each frame that it has to send. The level itself can be either.
        self.own = [
            changes(forward_frame(uis[k : k + FRAME_UIS], uis[k - 1], 0, inserts=inserts)[0]) for k in period
        ]
        # Twice, because the model needs some frames until it has locked
        self.received = [out.frame for out in Reception([0] + uis * 2).frames]

    async def start(self, settle_frames: int, *, limit: int) -> None:
        """Settings, light and the bypass."""
        host = self.board.host
        self.settle_frames = settle_frames
        await write_tx_maps(self.board, I2S_MAPS)
        await host.write("AUDIO_CTRL", pack("AUDIO_CTRL", tx_enable=1))
        await host.write("SETTLE_FRAMES", settle_frames)
        await self.board.codec.start(send=[CONSTANT_WORDS])
        await control(self.board, SLAVE)
        await self.light(limit)

    async def light(self, limit: int = 8) -> None:
        light = self.board.light
        self.begin = get_sim_time("ps") + light.ui_ps
        await light.play(self.uis, again=0)
        await self.board.wait("CORE_STATUS", limit_us=limit * 23, frame_locked=1)
        self.locked = get_sim_time("ps")

    async def until_it_sends(self) -> float:
        """Until the first light of its own. Returns the frames since the lock. The model needs a slip
        count over 1024 frames, and after it at most 3 sums over 128 frames until the alignment works."""
        board, light = self.board, self.board.light
        await light.frames(6)
        await board.tx.start(light.ui_ps)
        states: list[int] = []
        while True:
            state = (await board.host.status("CLOCK_STATUS"))["state"]
            states += [state] if state not in states[-1:] else []
            status = await board.host.status("CORE_STATUS")
            passed = (get_sim_time("ps") - self.locked) / (FRAME_UIS * light.ui_ps)
            if status["tx_mode"] == FRAMES:
                assert status["settled"], f"sends after {passed:.0f} frames before the clock has settled"
                break
            what = f"after {passed:.0f} frames: {status}, loop {states}"
            assert (status["tx_mode"], status["forwarding"], status["frame_locked"]) == (REPEATS, 0, 1), what
            assert passed < 1024 + 3 * 128 + self.settle_frames + 20, what
            await light.frames(2)
        assert states[:2] == [ClockLoopState.MEASURE, ClockLoopState.FAST], states
        return passed

    async def check(self, frames: int) -> None:
        """Wait, and check all that was sent since until_it_sends began: good frames of the bypass, and
        then, without a damaged one, those of the node. Measures the delay of the node."""
        board, ui = self.board, self.board.light.ui_ps
        marks = []
        for _ in range(4):
            await board.light.frames(frames / 4)
            # The time of the last edge, and the number of UIs up to it
            marks.append((int(board.dut.tx_count.value), float(board.dut.tx_edge.value) * 1e3))
        got = board.tx.read()
        edges = changes(got)
        last, number = self._last_frame(edges)
        good = 0
        while last >= good * FRAME_UIS:
            place = last - good * FRAME_UIS
            if edges[place : place + FRAME_UIS - 1] != self.own[(number - good) % len(self.own)]:
                break
            good += 1
        first = last - (good - 1) * FRAME_UIS
        # The bypass before it may be cut anywhere
        repeated = Reception(got[: first + 1])
        whole = [out.frame for out in repeated.frames if out.parity_ok]
        assert len(repeated.runs) == 1 and len(whole) == len(repeated.frames), "damaged frames before the own ones"
        wrong = [k for k, frame in enumerate(whole) if frame not in self.received]
        assert not wrong, f"frames {wrong} of {len(whole)} in the bypass are not those of the ring"
        # The model reports the frames from the fourth on, so the first of received is number 3
        after = (self.received.index(whole[-1]) + 3 + 1) % len(self.own)
        begins = (number - good + 1) % len(self.own)
        # What is left is the part of a frame where the recording began, and the first UIs of the frame that
        # the node then sent itself: its delay is longer than that of the bypass, by 36 UIs at most
        rest = first - (3 + len(whole)) * FRAME_UIS
        what = f"{len(whole)} frames of the bypass up to number {after - 1}, {rest} UIs, {good} own ones from {begins} on"
        assert begins == after and 0 < rest <= FRAME_UIS + 36, what
        assert good >= frames - 2, f"{good} own frames"

        delays = []
        for count, edge in marks:
            begin = edge - ((count - first) % FRAME_UIS) * ui
            delays.append((begin - self.begin) / ui % FRAME_UIS)
        text = ", ".join(f"{delay:.1f}" for delay in delays)
        board.dut._log.info(f"{len(whole)} frames of the bypass, {good} own ones, node delay {text} UI")
        # At most 32 UIs at a phase error of 0. While it is settled the error is below 4 UIs.
        assert max(delays) <= 32 + 4, f"the node delay is {text} UI"

    def _last_frame(self, edges: list[int]) -> tuple[int, int]:
        """The place of the last whole frame of the node, and its number in the list."""
        length = FRAME_UIS - 1
        for place in range(len(edges) - length, len(edges) - length - FRAME_UIS, -1):
            for number, own in enumerate(self.own):
                if edges[place : place + 16] == own[:16] and edges[place : place + length] == own:
                    return place, number
        raise AssertionError("no whole frame with the audio of the node at the end")


def changes(uis: Sequence[int]) -> list[int]:
    return [a ^ b for a, b in pairwise(uis)]


LOOP_CASES = {"fast": (ClockRate.FS_48K, 1100.0, -25.0), "slow": (ClockRate.FS_44K1, -1100.0, 25.0)}


async def slave_on_a_ring(board: Board, name: str, settle_frames: int) -> None:
    """From the dark to frames of the node, on a ring that is as far away as allowed."""
    rate, ppm, crystal = LOOP_CASES[name]
    host = board.host
    if rate:
        await host.write("CLOCK_CTRL", pack("CLOCK_CTRL", rate=int(rate)))
        await Timer(300, "us")
        await board.wait("CLOCK_STATUS", limit_us=6000, step_us=20, ready=1)
        await board.wait("CORE_STATUS", limit_us=100, pll_locked=1)
    board.chip.ppm = crystal
    await host.write("CLOCK_CTRL", pack("CLOCK_CTRL", rate=int(rate), track=1))
    board.light.set(rate, ppm)
    slave = WokenSlave(board, encode_frames(ring_frames(random.Random(14), 32, bds=(11,))))
    await slave.start(settle_frames, limit=LOCK_FRAMES)
    passed = await slave.until_it_sends()
    # A shorter SETTLE_FRAMES saves just these frames
    time_ms = (passed + START_SETTLE_FRAMES - settle_frames) / FS[rate] * 1e3
    board.dut._log.info(f"sends {passed:.0f} frames after the lock, {time_ms:.1f} ms with the start values")
    assert time_ms <= SLAVE_LIMIT_MS
    await slave.check(24)
    assert abs(board.chip.frequency / (512 * FS[rate] * (1 + ppm * 1e-6)) - 1) < 5e-6, "not the clock of the ring"


@cocotb.test()
async def loop_with_a_fast_ring(dut) -> None:
    """Here the loop is ready last."""
    async with Board(dut, dark=False) as board:
        await slave_on_a_ring(board, "fast", 24)


@cocotb.test()
async def loop_with_a_slow_ring(dut) -> None:
    """Here the phase has settled last, more than 2 sums over 128 frames after the alignment."""
    async with Board(dut, dark=False) as board:
        await slave_on_a_ring(board, "slow", 300)


@cocotb.test()
async def aligned_before_it_sends(dut) -> None:
    """The phase is 1 to 3 UIs wrong from the start on, which counts as settled. The alignment moves
    the frames of the node, so it must come before the first of them (clocking_cdr.md section 5.1)."""
    async with Board(dut, dark=False) as board:
        await board.host.write("CLOCK_CTRL", pack("CLOCK_CTRL", track=1))
        board.light.set(ppm=0.2)
        slave = WokenSlave(board, encode_frames(ring_frames(random.Random(15), 32, bds=(11,))))
        await slave.start(2, limit=LOCK_FRAMES)
        # Move the light in steps of 3 UIs. The window has 7 of them, so the first hit is not its middle.
        settled = True
        for step in range(FRAME_UIS // 3 + 1):
            await board.light.frames(3)
            before, settled = settled, bool((await board.host.status("CORE_STATUS"))["settled"])
            if settled and not before:
                break
            await board.light.stop()
            frame, lrclk = FRAME_UIS * board.light.ui_ps, dut.i2s_lrclk
            await lrclk.falling_edge  # a frame of the node begins
            # The delay of the node is 16 UIs for the lag, and up to 16 more
            await Timer(frame * 3 - (14 + 3 * step) * board.light.ui_ps, "ps", round_mode="round")
            await slave.light()
        else:
            raise AssertionError("never settled")
        dut._log.info(f"settled with step {step}")
        await slave.until_it_sends()
        await slave.check(2 * 128 + 24)


# ---- Two nodes ----


class Node(Board):
    """One of the two boards of or25_ring, with a fibre at its receiver."""

    def __init__(self, dut, crystal: float) -> None:
        super().__init__(dut, dark=False)
        self.crystal = crystal

    async def __aenter__(self) -> Node:
        await super().__aenter__()
        # The level now comes from the fibre
        self.light.force(0)
        self.light.status(1)
        self.chip.ppm = self.crystal
        await self.host.write("STABLE_LIMIT", 8)
        await self.host.write("AUDIO_CTRL", pack("AUDIO_CTRL", tdm=1, tx_enable=1))
        return self


async def two_nodes(dut, *, wake: bool) -> None:
    """A master and a slave with their own crystals. First the slave repeats the light, then it sends."""
    rng = random.Random(16)
    maps = [[SlotMap(first, 4), SlotMap(first + 4, 3)] + [SlotMap()] * 6 for first in (1, 9)]
    words = [[row[:2] + [0] * 6 for row in random_words(rng, 101)] for _ in range(2)]
    heard = [[[row[0], row[1] & ~0xFF, *row[2:]] for row in w] for w in words]
    # Both chips must be there from the start on
    nodes = master, slave = Node(dut.a, 20.0), Node(dut.b, -20.0)
    async with master, slave:
        for node, own, other, sent_words in zip(nodes, maps, maps[::-1], words):
            await write_tx_maps(node, own)
            await write_maps(node, other)
        dut.to_a.delay.value, dut.to_b.delay.value = 250.0, 100.0  # 50 m and 20 m
        await slave.host.write("CLOCK_CTRL", pack("CLOCK_CTRL", track=1))
        await slave.host.write("SETTLE_FRAMES", 24)
        sent = await start_sending(master, MASTER, master_bd=12)
        frame = FRAME_UIS * sent.ui_ps

        # Without the loop the phase must fit from the start. It depends on the time of run = 1: look at
        # it once, and begin again at the right time. See play_frames for the delay.
        begin = get_sim_time("ps")
        await control(slave, SLAVE)
        await slave.dut.i2s_lrclk.rising_edge
        await slave.dut.i2s_lrclk.rising_edge
        phase = (get_sim_time("ps") - sent.begin) % frame
        await slave.host.write("CORE_CTRL", 0)
        wanted = 100_000 + (NODE_DELAY - 2) * sent.ui_ps
        await until_ps(begin + 4 * frame + (wanted - phase) % frame)
        await control(slave, SLAVE)
        dut.to_a.plugged.value = dut.to_b.plugged.value = 1

        async def closed(limit: int) -> None:
            for node in nodes:
                await node.wait("CORE_STATUS", limit_us=limit * 23, step_us=20, ring_closed=1, bd=12)

        await closed(2 * LOCK_FRAMES + 8)
        for node, w in zip(nodes, words):
            await node.codec.start(tdm=1, send=w)
        assert (await slave.host.status("CORE_STATUS"))["tx_mode"] == REPEATS
        assert (await master.host.status("CORE_STATUS"))["tx_mode"] == FRAMES
        await frames_of(master, 18)
        check_audio(slave, heard[0], "from the master through the bypass")
        assert master.codec.read()[-4:] == [[0] * 8] * 4, "audio of a slave in its bypass"

        if wake:
            await control(slave, SLAVE, wake=1)
            limit = 3
        else:
            limit = 1024 + 3 * 128 + 24 + 20
        await slave.wait("CORE_STATUS", limit_us=limit * 23, step_us=20, tx_mode=FRAMES)
        # The slave delays the light by some UIs more, so the master has to find the frames again
        await frames_of(master, 6)
        await closed(2 * LOCK_FRAMES + 8)
        await frames_of(master, 8)
        before = [await node.host.counters() for node in nodes]
        for node, w in zip(nodes, words):
            await node.codec.start(tdm=1, send=w)
        await frames_of(master, 20)
        check_audio(slave, heard[0], "from the master to the slave")
        check_audio(master, heard[1], "from the slave to the master")
        for node, old in zip(nodes, before):
            new = await node.host.counters()
            wrong = [name for name in new if new[name] != old[name] and name != "BLOCK_COUNT.low" and name != "BLOCK_COUNT.high"]
            assert not wrong, f"{wrong} went up on a closed ring"
            status = await node.host.status("CORE_STATUS")
            expected = {"ring_closed": 1, "bd": 12, "tx_mode": FRAMES, "forwarding": int(node is slave)}
            check_fields({name: status[name] for name in expected}, expected)


def check_audio(node: Board, words: Sequence[list[int]], what: str) -> None:
    """The last words that the codec got are the ones that the other one sent, without a gap."""
    got = node.codec.read()[-9:]
    assert len(got) == 9
    find_run(got, words, what)


@cocotb.test()
async def ring_of_two(dut) -> None:
    await two_nodes(dut, wake=True)


@cocotb.test()
async def long_ring_of_two(dut) -> None:
    await two_nodes(dut, wake=False)


@cocotb.test()
async def long_run_with_the_start_values(dut) -> None:
    async with Board(dut, dark=False) as board:
        await slave_on_a_ring(board, "slow", START_SETTLE_FRAMES)


# ---- pytest ----

ALLOW = {"ALLOW_TX": 1}


def test_top_that_sends() -> None:
    """One simulation for each group of tests, side by side, as in test_top.py."""
    with ThreadPoolExecutor() as pool:
        jobs = [
            pool.submit(lambda: run("or25_board", __file__, prefix=(
                "cold_", "off_", "bypass_", "slave_", "unplug_", "role_", "master_", "clock_", "short_",
                "loop_with_a_fast", "loop_with_a_slow", "aligned_",
            ), parameters=ALLOW)),
            pool.submit(lambda: run("or25_ring", __file__, prefix="ring_")),
            pool.submit(lambda: run("or25_board", __file__, prefix="short_", netlist="or25_top", parameters=ALLOW)),
        ]
    for job in jobs:
        job.result()


@pytest.mark.skipif(not os.environ.get("OR25_LONG"), reason="takes about 10 minutes, set OR25_LONG=1 to run it")
def test_long_runs() -> None:
    """The clock loop with nothing made shorter, and on a ring of two nodes."""
    with ThreadPoolExecutor() as pool:
        jobs = [
            pool.submit(lambda: run("or25_board", __file__, prefix="long_run_", parameters=ALLOW)),
            pool.submit(lambda: run("or25_ring", __file__, prefix="long_ring_")),
        ]
    for job in jobs:
        job.result()

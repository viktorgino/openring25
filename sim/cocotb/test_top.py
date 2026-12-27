# SPDX-License-Identifier: Apache-2.0
"""or25_top at its pins with ALLOW_TX = 0, specs/gateware.md section 3 and specs/host_interface.md.

The board of or25_board.py is around it. What the host must see comes from the model, which gets
the UIs that were sent. The simulator does about 5 frames per second, so the tests are in groups
that run side by side, and each frame has to serve several checks.
"""

from __future__ import annotations

import random
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import cocotb
from cocotb.triggers import Event, FallingEdge, First, RisingEdge, Timer
from cocotb.utils import get_sim_time
from or25_board import (
    HOST_FAST,
    HOST_NOMINAL,
    HOST_SLOW,
    WRITABLE,
    Board,
)
from or25_framing import Block, Reception
from or25_host import REGISTERS, from_bits, pack, to_bits, unpack
from or25_si5351 import US
from or25_sim import run
from or25_stim import (
    PRE_ALT,
    PRE_BLOCK,
    PRE_FRAME,
    Stream,
    encode_frames,
    make_frame,
    random_frame,
    ring_frames,
)

from or25_ref import (
    AUDIO_SLOTS,
    FRAME_UIS,
    CaptureFilter,
    ClockLoopState,
    ClockRate,
    ControlWireProfile,
    Crc16Params,
    FrameLockState,
    FrameWireProfile,
    SlotMap,
    bmc_encode_bits,
    block_record,
    capture_record,
    extract_slots,
    feedback_registers,
    setup_writes,
)

READY_LIMIT_MS = 20  # section 3.5, and the other limits from there in frames
LOCK_FRAMES, FIRST_DATA_FRAMES = 32, 8
STATUS_AGE_US = 2  # host_interface.md section 3
NEVER_LOST = {"LOCK_COUNT.low": 0, "LOCK_COUNT.high": 0}

# Signals at the limits of the receiver output (SP4), phy_layer.md section 2.3
WIDE = {"dcd_ui": 0.316, "jitter_pp": 0.084}
NARROW = {"dcd_ui": -0.15, "jitter_pp": 0.107}

EVENTS = [name for name, f in REGISTERS["IRQ_STATUS"].fields.items() if f.lsb < 16]
ON, OFF = "0", "1"  # the LEDs light at 0


def now_us() -> float:
    return get_sim_time("ps") / US


def check_fields(got: dict[str, int], want: dict[str, int], what: str = "") -> None:
    wrong = {name: f"{got[name]}, expected {want[name]}" for name in want if got[name] != want[name]}
    assert got.keys() == want.keys() and not wrong, f"{what}: {wrong}"


def leds(dut) -> tuple[str, str]:
    return str(dut.led_green_n.value), str(dut.led_red_n.value)


async def events(board: Board) -> set[str]:
    """The events in IRQ_STATUS, which are cleared."""
    value = await board.host.read("IRQ_STATUS")
    await board.host.write("IRQ_STATUS", value)
    return {name for name in EVENTS if unpack("IRQ_STATUS", value)[name]}


async def until_green(board: Board, frames: float, level: str = ON) -> None:
    """Until the green LED shows this level, which it must do in time."""
    pin = board.dut.led_green_n
    if str(pin.value) == level:
        return
    edge = FallingEdge(pin) if level == ON else RisingEdge(pin)
    limit = Timer(frames * FRAME_UIS * board.light.ui_ps + 2 * STATUS_AGE_US * US, "ps", round_mode="ceil")
    assert await First(edge, limit) is edge, f"green LED is not {level} after {frames} frames"


def split_records(words: Sequence[int]) -> list[list[int]]:
    records = []
    place = 0
    while place < len(words):
        size = 1 + (words[place] >> 27)
        records.append(list(words[place : place + size]))
        place += size
    assert not records or len(records[-1]) == 1 + (records[-1][0] >> 27), "the last record is not complete"
    return records


def check_captures(records: list[list[int]], want: Reception, selected: CaptureFilter) -> None:
    """All frames of the model without a gap. Only the first two after each lock may be missing,
    because the clock recovery may need a moment before it finds the first preamble."""
    count = 0
    for number, frames in enumerate(want.runs):
        for late in range(3):
            expected = [capture_record(out, count + k, selected) for k, out in enumerate(frames[late:])]
            if records[count : count + 1] == expected[:1]:
                break
        for k, record in enumerate(expected):
            got = records[count + k] if count + k < len(records) else []
            assert got == record, f"lock {number}, record {k}: {hexes(got)}, expected {hexes(record)}"
        count += len(expected)
    assert count == len(records), f"{len(records) - count} capture records too many"


def check_blocks(records: list[list[int]], blocks: Sequence[Block], sequence: int = 0) -> None:
    assert len(records) == len(blocks), f"{len(records)} control records, expected {len(blocks)}"
    for k, (record, block) in enumerate(zip(records, blocks)):
        # Undefined bytes and an undefined CRC result are taken from the record
        got = b"".join(word.to_bytes(4, "big") for word in record[1:])
        content = bytes(a if a is not None else b for a, b in zip(block.content, got, strict=True))
        crc_ok = bool(record[0] >> 26 & 1) if block.crc_ok is None else block.crc_ok
        expected = block_record(content, block.err_mask, crc_ok, sequence + k)
        assert record == expected, f"control record {k}: {hexes(record)}, expected {hexes(expected)}"


def hexes(words: Sequence[int]) -> str:
    return " ".join(f"{word:08x}" for word in words)


class Reader:
    """A host that waits for the interrupt and then reads the FIFOs at the full speed of the SPI."""

    def __init__(self, board: Board, threshold: int) -> None:
        self.board, self.threshold = board, threshold
        self.words: dict[str, list[int]] = {"CAPTURE": [], "CONTROL": []}
        self.stop = Event()
        self.reads = 0

    async def start(self, selected: CaptureFilter) -> None:
        host = self.board.host
        await host.write("CAPTURE_CTRL", pack(
            "CAPTURE_CTRL", streaming=int(selected.streaming), packet=int(selected.packet),
            control=int(selected.control), threshold=self.threshold,
        ))
        await host.write("CONTROL_CTRL", pack("CONTROL_CTRL", enable=1))
        await host.write("IRQ_ENABLE", pack("IRQ_ENABLE", conditions=3))
        self.task = cocotb.start_soon(self._run())

    async def _run(self) -> None:
        host, irq = self.board.host, self.board.dut.hspi_irq_n
        while not self.stop.is_set():
            if str(irq.value) != "0":
                edge = FallingEdge(irq)
                await First(edge, self.stop.wait())
                continue
            status = await host.status("IRQ_STATUS")
            assert status["capture_ready"] or status["control_ready"], "an interrupt without a reason"
            for name in self.words:
                if status[f"{name.lower()}_ready"]:
                    self.words[name] += await host.read_fifo(name)
                    self.reads += 1

    async def finish(self) -> tuple[list[list[int]], list[list[int]]]:
        """Read what is left. Returns the capture records and the control records."""
        self.stop.set()
        await self.task
        await Timer(30, "us")  # more than a frame, for the last record
        for name in self.words:
            self.words[name] += await self.board.host.read_fifo(name)
            assert await self.board.host.read(f"{name}_DATA") == 0, "an empty FIFO does not read as 0"
            assert await self.board.host.read(f"{name}_LEVEL") == 0
        return split_records(self.words["CAPTURE"]), split_records(self.words["CONTROL"])


# ---- Start with a chip that answers ----


@cocotb.test()
async def start_without_any_help(dut) -> None:
    """Must run first. The host only looks. The chip needs a while before it can be written."""
    board = Board(dut, ready=False)
    board.chip.power_up(init_polls=3)
    async with board:
        host = board.host
        # The registers work long before clk_ref
        assert board.chip.frequency == 0
        await registers_have_reset_values(board)
        await registers_can_be_written(board)
        for level in (0, 1, 0, 1):
            board.light.status(level)
            await Timer(STATUS_AGE_US, "us")
            check_fields((await host.status("CORE_STATUS")), status_with(light=1 - level))
            assert leds(dut) == (OFF, OFF), "an LED is on without a PLL"
        board.light.status(None)
        assert board.chip.frequency == 0 and not int(dut.ref_on.value), "too slow for this test"
        ready = await board.wait("CLOCK_STATUS", limit_us=READY_LIMIT_MS * 1000 - now_us(), step_us=20, ready=1)
        assert ready == {"ready": 1, "state": ClockLoopState.MANUAL, "trim": 0}
        assert board.chip.frequency == 512 * 44_100
        writes = [(t.register, t.data) for t in board.chip.log if t.kind == "write"]
        assert writes == setup_writes(ClockRate.FS_44K1), "not the set-up of the model"
        check_fields(await board.wait("CORE_STATUS", limit_us=100, pll_locked=1), status_with(pll_locked=1))
        assert await events(board) == set(), "events of a normal start"
        await Timer(STATUS_AGE_US, "us")
        assert leds(dut) == (OFF, ON), "red LED is off without light"
        # run = 0: a signal has no effect but on the pins that need only the PLL
        dut.i2s_moved.value = 0
        await board.light.play(encode_frames(ring_frames(random.Random(1), 16)), again=0)
        await board.light.frames(6)
        assert leds(dut) == (OFF, OFF)
        check_fields(await host.status("CORE_STATUS"), status_with(pll_locked=1, light=1))
        assert not int(dut.i2s_moved.value), "an I2S pin is not 0 with run = 0"
        await host.write("CORE_CTRL", pack("CORE_CTRL", run=1))
        await until_green(board, LOCK_FRAMES)
        await board.wait("CORE_STATUS", limit_us=2 * STATUS_AGE_US, frame_locked=1)
        assert await events(board) == {"lock_gained"}


def status_with(**fields: int) -> dict[str, int]:
    return dict.fromkeys(REGISTERS["CORE_STATUS"].fields, 0) | fields


async def registers_have_reset_values(board: Board) -> None:
    for name, register in REGISTERS.items():
        value = await board.host.read(name)
        assert value == register.reset, f"{name} is {value:08x} after the start"


async def registers_can_be_written(board: Board) -> None:
    """With run = 0, each writable bit but run, and nothing that changes the clock."""
    rng = random.Random(2)
    names = [name for name in WRITABLE if name not in ("CORE_CTRL", "CLOCK_CTRL", "CLOCK_TRIM")]
    first = {name: rng.getrandbits(32) & REGISTERS[name].mask for name in names}
    for values in (first, {name: ~value & REGISTERS[name].mask for name, value in first.items()}):
        for name, value in values.items():
            await board.host.write(name, value)
        for name, value in values.items():
            assert await board.host.read(name) == value, name
    for name in names:
        await board.host.write(name, REGISTERS[name].reset)


@cocotb.test()
async def start_locked_settings(dut) -> None:
    """The settings of the line format keep their values while run = 1, all others can change."""
    locked = {
        "AUDIO_CTRL": ("tdm", "mclk_512"), "LINE_PREAMBLE": None, "LINE_FORMAT": None, "CDR_LIMITS": None,
        "LOCK_LIMITS": None, "STABLE_LIMIT": None, "PHASE_LIMITS": None, "SETTLE_FRAMES": None,
        "CRC_POLY": None, "CRC_FORMAT": None,
    }
    async with Board(dut) as board:
        host = board.host
        for run_bit in (1, 0):
            await host.write("CORE_CTRL", pack("CORE_CTRL", run=run_bit))
            for name in [n for n in WRITABLE if n not in ("CORE_CTRL", "CLOCK_CTRL", "CLOCK_TRIM")]:
                register = REGISTERS[name]
                fields = locked.get(name, ()) or (register.fields if name in locked else ())
                kept = sum(register.fields[f].mask for f in fields) if run_bit else 0
                await host.write(name, ~register.reset & register.mask)
                expected = register.reset & kept | ~register.reset & register.mask & ~kept
                assert await host.read(name) == expected, f"{name} with run = {run_bit}"
                await host.write(name, register.reset)
        assert await host.read("CORE_CTRL") == pack("CORE_CTRL", run=0)


# ---- Start without the chip ----


@cocotb.test()
async def cold_start_without_a_chip(dut) -> None:
    """Must run first in its simulation. The host can see what is wrong, and the gateware goes on
    trying. Later the chip dies in operation."""
    board = Board(dut, ready=False)
    board.chip.power_up(absent=True)
    async with board:
        host = board.host
        await host.write("IRQ_ENABLE", pack("IRQ_ENABLE", events=1 << 6))
        if str(dut.hspi_irq_n.value) == "1":
            await First(FallingEdge(dut.hspi_irq_n), Timer(2, "ms"))
        assert str(dut.hspi_irq_n.value) == "0", "no interrupt without a chip"
        assert await events(board) == {"clock_fault"}
        assert str(dut.hspi_irq_n.value) == "1"
        first = now_us()
        board.light.status(0)
        await Timer(STATUS_AGE_US, "us")
        check_fields(await host.status("CORE_STATUS"), status_with(light=1))
        assert (await host.status("CLOCK_STATUS"))["ready"] == 0
        assert leds(dut) == (OFF, OFF)
        board.light.status(None)
        await registers_can_be_written(board)
        await host.write("IRQ_ENABLE", pack("IRQ_ENABLE", events=1 << 6))
        await First(FallingEdge(dut.hspi_irq_n), Timer(25, "ms"))
        assert 1.9e3 < now_us() - first < 20.5e3 and await events(board) == {"clock_fault"}, "no second try"
        board.chip.power_up()
        await host.write("IRQ_ENABLE", 0)
        await board.wait("CLOCK_STATUS", limit_us=23_000, step_us=50, ready=1)
        await board.wait("CORE_STATUS", limit_us=100, pll_locked=1)
        assert await events(board) == set()

        await host.write("CORE_CTRL", pack("CORE_CTRL", run=1))
        await host.write("STABLE_LIMIT", 5)
        await board.light.play(encode_frames(ring_frames(random.Random(3), 16)), again=0)
        await until_green(board, LOCK_FRAMES)
        before = await host.counters()
        assert await events(board) == {"lock_gained"}
        board.chip.power_up(absent=True)
        await board.wait("CORE_STATUS", limit_us=20, pll_locked=0)
        await Timer(STATUS_AGE_US, "us")
        check_fields(await host.status("CORE_STATUS"), status_with(light=1))
        assert leds(dut) == (OFF, OFF)
        assert await events(board) == {"pll_lost"}
        # The gateware notices a dead chip with the next trim
        await host.write("CLOCK_TRIM", 5)
        await board.wait("CLOCK_STATUS", limit_us=500, ready=0)
        assert await events(board) == {"clock_fault"}
        board.chip.power_up()
        await board.wait("CLOCK_STATUS", limit_us=23_000, step_us=50, ready=1)
        await until_green(board, LOCK_FRAMES)
        assert await events(board) == {"lock_gained"}
        assert await host.counters() == before
        assert board.chip.memory[33] == feedback_registers(ClockRate.FS_44K1, 5)[-1]


# ---- Records and counters ----


def damaged_stream(
    rng: random.Random, frames: Sequence, profile: FrameWireProfile, what: dict[int, str]
) -> tuple[Stream, list[int]]:
    """The frames in a row, and the position of each. what: number of a frame and what is wrong with it.

    parity, code: one bit or one edge. preamble: not recognised. dark: a dark time after it, in
    which the lock is lost. short: a dark time after which only the positions are wrong.
    """
    stream = Stream(rng, (0, 1), profile)
    starts = []
    for number, frame in enumerate(frames):
        start = stream.frame(frame=frame)
        starts.append(start)
        kind = what.get(number)
        if kind == "parity":
            stream.invert_from(start + rng.randrange(17, FRAME_UIS, 2))
        elif kind == "code":
            stream.invert_from(start + rng.randrange(16, FRAME_UIS, 2))
        elif kind == "preamble":
            stream.uis[start + 2] ^= 1
        elif kind == "dark":
            stream.uis += [stream.uis[-1]] * rng.randrange(1500, 3000)
        elif kind == "short":
            stream.uis += [stream.uis[-1]] * 30
    # The light goes off at the end
    stream.uis += [0] * 300
    return stream, starts


async def record_everything(
    board: Board, uis: Sequence[int], want: Reception, selected: CaptureFilter, *, threshold: int, ppm: float,
    rate: ClockRate = ClockRate.FS_44K1, **signal: float,
) -> None:
    """Play a stream once with a reading host, and compare records, counters and events."""
    dut, host = board.dut, board.host
    before = await host.counters()
    reader = Reader(board, threshold)
    await reader.start(selected)
    board.light.set(rate, ppm, **signal)
    await board.light.play(uis)
    await until_green(board, LOCK_FRAMES)
    locked = now_us()
    if threshold == 1:
        await FallingEdge(dut.hspi_irq_n)
        frames = (now_us() - locked) * US / board.light.ui_ps / FRAME_UIS
        assert frames <= FIRST_DATA_FRAMES, f"first record {frames:.1f} frames after the lock"
    await board.light.finished()
    captures, controls = await reader.finish()
    check_captures(captures, want, selected)
    check_blocks(controls, want.blocks)
    after = await host.counters()
    counted = {name: (after[name] - before[name]) & 0xFFFF for name in after}
    check_fields(counted, {name: want.counters[name] for name in after}, "counters")
    assert await events(board) == {"lock_gained", "lock_lost"}
    assert (await host.status("CORE_STATUS"))["light"] == 0


@cocotb.test()
async def receive_all_kinds_of_errors(dut) -> None:
    """At the largest clock offset and the worst signal, with the fastest clk_host."""
    rng = random.Random(10)
    frames = ring_frames(rng, 6 * 16 + 3, bad_crc=(2,))
    # Code errors only where the CRC result of the block stays defined
    what = {
        5: "dark", 20: "parity", 27: "preamble", 30: "code", 31: "code", 35: "parity", 36: "parity",
        46: "code", 48: "preamble", 51: "dark", 57: "code", 60: "parity", 70: "parity", 71: "parity", 95: "code",
    }
    profile = FrameWireProfile()
    stream, _ = damaged_stream(rng, frames, profile, what)
    want = Reception(stream.uis)
    # Six different numbers, so that no two counters can be mixed up
    assert want.counters == {
        "FRAME_ERRORS.low": 5, "FRAME_ERRORS.high": 6, "LOCK_COUNT.low": 3, "LOCK_COUNT.high": 2,
        "BLOCK_COUNT.low": 4, "BLOCK_COUNT.high": 1,
    }, dict(want.counters)
    async with Board(dut) as board:
        board.host_period(HOST_FAST)
        await board.host.write("CORE_CTRL", pack("CORE_CTRL", run=1))
        await record_everything(
            board, stream.uis, want, CaptureFilter(True, True, True), threshold=1, ppm=1100.0, **WIDE
        )


WAVES = {  # the three waveforms, and others that change places with them
    PRE_BLOCK: (0xE8, 0xE2), PRE_FRAME: (0xE2, 0xE4), PRE_ALT: (0xE4, 0xE8),
}


def with_other_waves(uis: Sequence[int], starts: Sequence[int]) -> list[int]:
    """The same frames with the second waveform of WAVES in each preamble that is intact."""
    other = {}
    for old, new in WAVES.values():
        for invert in (0, 0xFF):
            other[old ^ invert] = to_bits(new ^ invert, 8)
    uis = list(uis)
    for start in starts:
        uis[start : start + 8] = other.get(from_bits(uis[start : start + 8]), uis[start : start + 8])
    return uis


@cocotb.test()
async def receive_another_line_format(dut) -> None:
    """All settings of the line format and the limits differ from their start values, and the
    signal has the other limits."""
    rng = random.Random(11)
    profile = FrameWireProfile(msb_first=False, parity_covers_bd=False)
    crc = Crc16Params(poly=0x8005, init=0x1D0F, refin=True, refout=False, xorout=0xA5C3)
    control = ControlWireProfile(crc=crc, crc_first_byte=3, crc_last_byte=24)
    limits = {"k_lock": 5, "k_loss": 2, "los_timeout": 200}
    frames = ring_frames(rng, 70, bad_crc=(3,), profile=control)
    # After the short dark time two preambles in a row are missing, which loses the lock with
    # k_loss = 2. The bad preamble at the start of block 4 loses the block lock with k_miss = 1.
    what = {10: "short", 25: "parity", 40: "code", 50: "preamble", 64: "preamble"}
    stream, starts = damaged_stream(rng, frames, profile, what)
    want = Reception(stream.uis, profile=profile, control=control, k_miss=1, **limits)
    assert [block.crc_ok for block in want.blocks] == [None, False]
    assert (want.counters["LOCK_COUNT.low"], want.counters["LOCK_COUNT.high"]) == (2, 1)
    stream.uis = with_other_waves(stream.uis, starts)
    async with Board(dut) as board:
        host = board.host
        board.host_period(HOST_SLOW)
        block, frame, alt = (WAVES[pre][1] for pre in (PRE_BLOCK, PRE_FRAME, PRE_ALT))
        await host.write("LINE_PREAMBLE", pack("LINE_PREAMBLE", block=block, frame=frame, alt=alt))
        await host.write("LINE_FORMAT", pack("LINE_FORMAT", msb_first=0, parity_bd=0))
        await host.write("CDR_LIMITS", pack("CDR_LIMITS", n_cdr=4, n_viol=31))
        await host.write("LOCK_LIMITS", pack("LOCK_LIMITS", k_miss=1, **limits))
        await host.write("CRC_POLY", pack("CRC_POLY", poly=crc.poly, init=crc.init))
        await host.write("CRC_FORMAT", pack(
            "CRC_FORMAT", xorout=crc.xorout, refin=int(crc.refin), refout=int(crc.refout),
            first=control.crc_first_byte, last=control.crc_last_byte,
        ))
        await host.write("CORE_CTRL", pack("CORE_CTRL", run=1))
        await record_everything(
            board, stream.uis, want, CaptureFilter(streaming=True), threshold=300, ppm=-1100.0, **NARROW
        )
        board.host_period(HOST_NOMINAL)


# ---- Status, step by step ----


@cocotb.test()
async def status_of_a_ring_that_closes(dut) -> None:
    """Each field of CORE_STATUS, and each interrupt, on the way from the dark to a closed ring and
    back. Only the frames that change something are waited for."""
    rng = random.Random(20)
    stable = 17
    async with Board(dut) as board:
        host, light = board.host, board.light
        await host.write("STABLE_LIMIT", stable)
        await host.write("LOCK_LIMITS", pack("LOCK_LIMITS", k_lock=15))
        await host.write("PHASE_LIMITS", pack("PHASE_LIMITS", settle_limit=511))
        await host.write("SETTLE_FRAMES", 10)
        await host.write("CAPTURE_CTRL", pack("CAPTURE_CTRL", control=1, threshold=9))
        await host.write("CORE_CTRL", pack("CORE_CTRL", run=1, role=2, master_bd=9))
        lit = {"pll_locked": 1, "light": 1}

        # Valid data bits without a preamble
        uis, _ = bmc_encode_bits(rng.choices((0, 1), k=1024), 0)
        await light.play(uis, again=0)
        await light.frames(1)
        check_fields(await host.status("CORE_STATUS"), status_with(**lit, frame_state=FrameLockState.PREAMBLE_HUNT))

        # A ring that is not closed. The parity error in frame 28 hides another boundary descriptor.
        frames = ring_frames(rng, 32, bds=(3,))
        frames[28] = make_frame(PRE_FRAME, 12, rng.randbytes(62), 0)
        stream, _ = damaged_stream(rng, frames, FrameWireProfile(), {28: "parity"})
        await light.play(stream.uis[2:-300], queue=True)
        await light.frames(4)
        hunting = await host.status("CORE_STATUS")
        check_fields(hunting, status_with(**lit, frame_state=FrameLockState.TENTATIVE_LOCK))
        await until_green(board, 15 + 2)
        lock_time = now_us()
        frame_us = FRAME_UIS * light.ui_ps / US

        async def after_lock(count: float) -> dict[str, int]:
            """The status when so many frames were received."""
            await Timer(lock_time + (count + 0.4) * frame_us - now_us(), "us", round_mode="round")
            return await host.status("CORE_STATUS")

        locked = lit | {"frame_state": FrameLockState.LOCKED, "frame_locked": 1}
        check_fields(await host.status("CORE_STATUS"), status_with(**locked))
        # settled needs 10 frames in a row
        check_fields(await after_lock(8), status_with(**locked, bd_valid=1, bd=3))
        check_fields(await after_lock(12), status_with(**locked, bd_valid=1, bd=3, settled=1))
        # The lock came with frame 15, so frame 28 is number 13
        check_fields(await after_lock(14.5), status_with(**locked, bd_valid=1, bd=3, settled=1))
        assert await events(board) == {"lock_gained"}

        # The lock becomes stable, and the ring closes with frame 32, the next one
        await light.play(encode_frames(ring_frames(rng, 32, bds=(10,))), again=0, queue=True)
        # The second start of a block after the lock gives the block lock, here in frame 32. The limit
        # of 48 frames is for a lock right after the start of a block, and leaves the same margin.
        steady = locked | {"bd_valid": 1, "settled": 1, "lock_stable": 1}
        check_fields(await after_lock(17), status_with(**steady, bd=3))
        check_fields(await after_lock(18), status_with(**steady, bd=10, ring_closed=1, block_locked=1))
        await each_interrupt(board, {"ring_changed"})
        await light.play(encode_frames(ring_frames(rng, 16, bds=(5,))), again=0)
        await until_green(board, 3, OFF)
        await Timer(STATUS_AGE_US, "us")
        assert await events(board) == {"lock_lost", "ring_changed"}
        await until_green(board, 15 + 2)
        await light.frames(2)
        check_fields(await host.status("CORE_STATUS"), status_with(**locked, bd_valid=1, bd=5))
        assert await events(board) == {"lock_gained"}


async def each_interrupt(board: Board, present: set[str]) -> None:
    """hspi_irq_n follows each bit of IRQ_ENABLE, and only for the events that are present."""
    host, pin = board.host, board.dut.hspi_irq_n
    status = await host.read("IRQ_STATUS")
    fields = REGISTERS["IRQ_STATUS"].fields
    now = {name for name in fields if fields[name].get(status)}
    assert now & set(EVENTS) == present, f"events {now}, expected {present}"
    assert "capture_ready" in now
    for name in fields:
        await host.write("IRQ_ENABLE", fields[name].mask)
        assert str(pin.value) == str(int(name not in now)), f"interrupt for {name} while {now}"
    await host.write("IRQ_ENABLE", 0)
    for name in EVENTS:  # a 1 clears its own event only
        await host.write("IRQ_STATUS", fields[name].mask)
        present = present - {name}
        assert {e for e in EVENTS if fields[e].get(await host.read("IRQ_STATUS"))} == present


@cocotb.test()
async def status_goes_away_with_run(dut) -> None:
    """run = 0 is no loss of lock. It empties the records and clears the status, and what it ends
    begins again with run = 1. The frames are already there then."""
    rng = random.Random(21)
    async with Board(dut) as board:
        host = board.host
        await host.write("STABLE_LIMIT", 2)
        await host.write("AUDIO_CTRL", pack("AUDIO_CTRL", tdm=1))  # i2s_lrclk is 1 at the start of a frame
        await host.write("CAPTURE_CTRL", pack("CAPTURE_CTRL", control=1))
        await host.write("CLOCK_CTRL", pack("CLOCK_CTRL", track=1))
        frames = ring_frames(rng, 16, bds=(7,))
        await board.light.play(encode_frames(frames), again=0)
        assert (await host.status("CLOCK_STATUS"))["state"] == ClockLoopState.HOLD
        for _ in range(2):
            before = await host.counters()
            await host.write("CORE_CTRL", pack("CORE_CTRL", run=1))
            await until_green(board, LOCK_FRAMES)
            await board.light.frames(4)
            closed = await host.status("CORE_STATUS")
            assert closed["ring_closed"] and closed["lock_stable"] and closed["bd"] == 7
            assert await events(board) == {"lock_gained", "ring_changed"}
            assert (await host.status("CLOCK_STATUS"))["state"] == ClockLoopState.MEASURE
            records = split_records(await host.read_fifo("CAPTURE"))
            assert len(records) >= 3 and [record[0] & 0xFF for record in records] == [*range(len(records))]
            slices = [f.control_slice for f in frames]
            assert all(record[1].to_bytes(4, "big")[:2] in slices for record in records), "not control bytes"
            await board.light.frames(1)
            await host.write("CORE_CTRL", pack("CORE_CTRL", run=0))
            await Timer(STATUS_AGE_US, "us")
            check_fields(await host.status("CORE_STATUS"), status_with(pll_locked=1, light=1))
            assert await events(board) == {"ring_changed"}
            assert await host.read("CAPTURE_LEVEL") == 0 and await host.read("CAPTURE_DATA") == 0
            assert (await host.status("CLOCK_STATUS"))["state"] == ClockLoopState.HOLD
            assert await host.counters() == before
            dut.i2s_moved.value = 0
            await Timer(5, "us")
            assert not int(dut.i2s_moved.value), "an I2S pin is not 0 with run = 0"


# ---- Audio ----


def audio_frames(frames: Sequence, damaged: set[int], maps: Sequence[SlotMap], slots: int) -> list[list[int]]:
    """The words of each frame on its way through the buffer: a damaged frame is replaced by the one
    before it, but only once in a row."""
    words = []
    for number, frame in enumerate(frames):
        source = number - 1 if number in damaged else number
        payload = None if source in damaged else frames[source].shared_payload
        words.append(extract_slots(payload, maps, frame.boundary_descriptor)[:slots])
    return words


def map_words(maps: Sequence[SlotMap]) -> tuple[int, int]:
    value = sum((m.size - 1 << 6 | m.first_byte) << 8 * n for n, m in enumerate(maps))
    return value & 0xFFFFFFFF, value >> 32


async def write_maps(board: Board, maps: Sequence[SlotMap]) -> None:
    low, high = map_words(maps)
    await board.host.write("RX_MAP.LOW", low)
    await board.host.write("RX_MAP.HIGH", high)


def find_run(got: Sequence[list[int]], words: Sequence[list[int]], what: str) -> int:
    """got is a run of words. Returns the number of the first one."""
    first = [k for k in range(len(words)) if list(words[k : k + len(got)]) == list(got)]
    if len(first) != 1:
        best = next((k for k, w in enumerate(words) if w == got[0]), None)
        raise AssertionError(f"{what}: {len(first)} places fit. The first frame is number {best}: {got[:3]}")
    return first[0]


AUDIO_CASES = {
    # tdm, mclk_512, rx_lsb_first, boundary descriptor, two slot maps
    "i2s": (0, 1, 0, 15, [
        [SlotMap(1, 2), SlotMap(3, 2)] + [SlotMap(9, 4)] * 6,
        [SlotMap(57, 4), SlotMap(20, 3)] + [SlotMap(9, 4)] * 6,
    ]),
    "tdm": (1, 0, 1, 11, [
        [SlotMap(5, 1), SlotMap(6, 2), SlotMap(8, 3), SlotMap(11, 4), SlotMap(41, 4), SlotMap(42, 3),
         SlotMap(43, 2), SlotMap(1, 1)],  # slot 5 ends with the last streaming byte 44, slot 4 too
        [SlotMap(), SlotMap(42, 4), SlotMap(7, 4), SlotMap(7, 2), SlotMap(44, 1), SlotMap(45, 1),
         SlotMap(33, 4), SlotMap(21, 4)],
    ]),
}


@cocotb.test()
@cocotb.parametrize(name=tuple(AUDIO_CASES))
async def audio_of_the_ring(dut, name: str) -> None:
    """The words at the I2S pins are the samples of the model, frame after frame. A damaged frame,
    a new slot map while the audio runs, and silence before and after."""
    tdm, mclk_512, lsb_first, bd, given = AUDIO_CASES[name]
    rng = random.Random(30 + tdm)
    slots = AUDIO_SLOTS if tdm else 2
    maps = [[replace(m, lsb_first=bool(lsb_first)) for m in slot_map] for slot_map in given]
    frames = ring_frames(rng, 40, bds=(bd,))
    damaged = {13, 16, 17}
    stream, _ = damaged_stream(rng, frames, FrameWireProfile(), {13: "parity", 16: "code", 17: "parity"})
    first, second = (audio_frames(frames, damaged, m, slots) for m in maps)
    silence = [0] * slots
    assert first[17] == silence and first[13] == first[12]
    async with Board(dut) as board:
        host, codec = board.host, board.codec
        await write_maps(board, maps[0])
        await host.write("AUDIO_CTRL", pack(
            "AUDIO_CTRL", tdm=tdm, mclk_512=mclk_512, rx_lsb_first=lsb_first, tx_lsb_first=1 - lsb_first,
            tx_enable=1,
        ))
        await host.write("CORE_CTRL", pack("CORE_CTRL", run=1))
        await codec.start(tdm=tdm)
        # Nearly as fast as the ring, so that a frame is repeated or lost in the buffer at no time
        board.light.set(ppm=20.0)
        await board.light.play(stream.uis)
        await until_green(board, LOCK_FRAMES)
        lock = codec.count
        await board.light.frames(20)
        await write_maps(board, maps[1])
        change = codec.count
        await until_green(board, 40, OFF)
        end = codec.count
        await board.light.frames(5)
        got = codec.read()
        assert codec.mclks == (512 if mclk_512 else 256)
    start = next(k for k, words in enumerate(got) if words != silence)
    # The frames that the codec finishes now were begun up to two frames before
    assert lock <= start <= lock + FIRST_DATA_FRAMES + 1, f"first sample {start - lock} frames after the lock"
    # got[k] was complete before the change, and got[change + 4] begins 2 frames after it at least
    place = find_run(got[start:change], first, f"{name}, first map")
    assert place <= 6 and change - start > 14, "the test does not reach the damaged frames"
    offset = place - start
    assert got[change + 4 : end] == second[change + 4 + offset : end + offset], f"{name}, second map"
    assert end - change > 10
    assert got[-2:] == [silence] * 2, "no silence after the loss of light"


@cocotb.test()
async def audio_needs_a_valid_boundary_descriptor(dut) -> None:
    """Silence with a boundary descriptor below 6, and the clocks go on without light."""
    rng = random.Random(33)
    async with Board(dut) as board:
        await write_maps(board, [SlotMap(1, 4)] * 8)
        await board.host.write("CORE_CTRL", pack("CORE_CTRL", run=1))
        await board.codec.start()
        await board.light.play(encode_frames(ring_frames(rng, 16, bds=(5,))), again=0)
        await until_green(board, LOCK_FRAMES)
        await board.light.frames(8)
        frames = ring_frames(rng, 16, bds=(6,))
        await board.light.play(encode_frames(frames), queue=True)
        await board.light.finished()
        await board.light.frames(4)
        got = board.codec.read()
        words = audio_frames(frames, set(), [SlotMap(1, 4)] * 8, 2)
        first = next(k for k, pair in enumerate(got) if pair != [0, 0])
        last = max(k for k, pair in enumerate(got) if pair != [0, 0])
        assert find_run(got[first : last + 1], words, "after the change") <= 3 and last - first >= 10
        assert len(got) - last > 2


# ---- A bit of everything, also for the netlist ----


@cocotb.test()
async def short_look_at_each_output(dut) -> None:
    """The block RAMs, the SPRAM and the paths to the host and to the audio pins in one short run."""
    rng = random.Random(35)
    selected = CaptureFilter(streaming=True, control=True)
    maps = [SlotMap(4 * n + 1, 4) for n in range(AUDIO_SLOTS)]
    frames = ring_frames(rng, 26, bds=(8,))
    # The block starts early, so that it is complete after few frames
    frames = frames[10:16] + frames[:16] + [replace(frames[0], status=frames[5].status)] + frames[1:4]
    stream, _ = damaged_stream(rng, frames, FrameWireProfile(), {10: "parity"})
    want = Reception(stream.uis)
    assert len(want.blocks) == 1 and want.blocks[0].err_mask == 1 << 4
    async with Board(dut) as board:
        host = board.host
        await write_maps(board, maps)
        await host.write("AUDIO_CTRL", pack("AUDIO_CTRL", tdm=1))
        await host.write("CORE_CTRL", pack("CORE_CTRL", run=1))
        await board.codec.start(tdm=1)
        await record_everything(board, stream.uis, want, selected, threshold=20, ppm=200.0)
        got = [words for words in board.codec.read() if any(words)]
        place = find_run(got, audio_frames(frames, {10}, maps, AUDIO_SLOTS), "audio")
        assert place <= 6 and len(got) >= 12
        await Timer(STATUS_AGE_US, "us")
        assert leds(dut) == (OFF, ON)


# ---- The reference clock ----


@cocotb.test()
async def clock_stops_and_comes_back(dut) -> None:
    """At random times, with a closed ring and records on their way. The host does nothing."""
    rng = random.Random(40)
    async with Board(dut) as board:
        host = board.host
        await host.write("STABLE_LIMIT", 1)
        await host.write("CAPTURE_CTRL", pack("CAPTURE_CTRL", streaming=1, packet=1))
        await host.write("CONTROL_CTRL", pack("CONTROL_CTRL", enable=1))
        frames = ring_frames(rng, 32, bds=(9,))
        # A frame with a parity error in each round, so that the counters are not 0
        stream, _ = damaged_stream(rng, frames, FrameWireProfile(), {8: "parity"})
        sent = [out.frame.shared_payload for out in Reception(stream.uis * 2).frames]
        await board.light.play(stream.uis[2:-300], again=0)
        await host.write("CORE_CTRL", pack("CORE_CTRL", run=1))
        for round_number in range(3):
            await until_green(board, LOCK_FRAMES)
            await board.light.frames(rng.uniform(4, 9) + 16 * (round_number == 1))
            assert (await host.status("CORE_STATUS"))["ring_closed"]
            assert await events(board) == {"lock_gained", "ring_changed"}
            before = await host.counters()
            board.chip.broken = True
            await Timer(rng.uniform(3, 30), "us", round_mode="round")
            check_fields(await host.status("CORE_STATUS"), status_with(light=1), "status without a clock")
            assert leds(dut) == (OFF, OFF)
            assert await events(board) == {"pll_lost", "ring_changed"}
            assert (await host.status("CLOCK_STATUS"))["ready"] == 1
            assert await host.read("CAPTURE_LEVEL") == 0 and await host.read("CONTROL_LEVEL") == 0
            assert await host.read("CAPTURE_DATA") == 0
            now = await host.counters()
            assert all(now[name] - before[name] in ((0, 1) if name == "FRAME_ERRORS.high" else (0,)) for name in now)
            board.chip.broken = False
            await until_green(board, LOCK_FRAMES + 4)
            records = await records_after(board, 3)
            for k, record in enumerate(records):
                payload = b"".join(word.to_bytes(4, "big") for word in record[1:])
                assert record[0] & 0xFF == k and payload in sent, "a record from before the stop"
        assert (await host.counters())["LOCK_COUNT.low"] == 0


@cocotb.test()
async def clock_lock_drops_for_a_moment(dut) -> None:
    """The PLL reports a loss of lock that lasts one cycle of clk_ref at most, so that an edge of
    clk_host may miss it. The ring side is reset, and the host side must notice every time: the
    levels start again from 0, and the event is there."""
    rng = random.Random(41)
    async with Board(dut) as board:
        host = board.host
        await host.write("STABLE_LIMIT", 1)
        await host.write("CAPTURE_CTRL", pack("CAPTURE_CTRL", streaming=1, packet=1))
        uis = encode_frames(ring_frames(rng, 16, bds=(9,)))
        await board.light.play(uis, again=0)
        await host.write("CORE_CTRL", pack("CORE_CTRL", run=1))
        for round_number in range(16):
            await until_green(board, LOCK_FRAMES)
            await events(board)
            await board.light.frames(rng.uniform(3, 5))
            level = await host.read("CAPTURE_LEVEL")
            assert level >= 16
            await host.read_words(REGISTERS["CAPTURE_DATA"].number, rng.randrange(1, level), same=True)
            await Timer(rng.randrange(1, 60_000), "ps")
            pll = dut.top.clocks.pll
            pll.locked.value = 0  # the model sets it again with the next edge of clk_ref
            await Timer(45, "ns")
            assert int(pll.locked.value) == 1
            await Timer(STATUS_AGE_US, "us")
            assert await host.read("CAPTURE_LEVEL") == 0, f"round {round_number}"
            assert "pll_lost" in await events(board), f"round {round_number}"
            await until_green(board, LOCK_FRAMES + 4)
            for k, record in enumerate(await records_after(board, 2)):
                assert record[0] & 0xFF == k, f"round {round_number}: a record from before the reset"
            await host.write("CORE_CTRL", 0)
            await Timer(STATUS_AGE_US, "us")
            await host.write("CORE_CTRL", pack("CORE_CTRL", run=1))


async def records_after(board: Board, frames: int) -> list[list[int]]:
    await board.light.frames(frames + 0.5)
    return split_records(await board.host.read_fifo("CAPTURE"))


@cocotb.test()
async def clock_with_the_other_rate(dut) -> None:
    """A new rate with run = 1 sets up the chip again, and reception goes on with the new clock. The
    trim moves the frequency, up to its limit."""
    rng = random.Random(41)
    async with Board(dut) as board:
        host, chip = board.host, board.chip
        board.host_period(HOST_FAST)  # the hardest case for the times on the I2C lines
        await host.write("CORE_CTRL", pack("CORE_CTRL", run=1))
        for rate in (ClockRate.FS_48K, ClockRate.FS_44K1):
            chip.log.clear()
            await host.write("CLOCK_CTRL", pack("CLOCK_CTRL", rate=int(rate)))
            await Timer(5, "us")
            assert (await host.status("CLOCK_STATUS"))["ready"] == 0
            await board.wait("CORE_STATUS", limit_us=500, step_us=10, pll_locked=0)
            await board.wait("CLOCK_STATUS", limit_us=5000, step_us=20, ready=1)
            await board.wait("CORE_STATUS", limit_us=100, pll_locked=1)
            assert chip.frequency == 512 * {ClockRate.FS_48K: 48_000, ClockRate.FS_44K1: 44_100}[rate]
            assert [(t.register, t.data) for t in chip.log if t.kind == "write"] == setup_writes(rate)
            assert await events(board) == {"pll_lost"}
            board.light.set(rate, -300.0)
            await board.light.play(encode_frames(ring_frames(rng, 16)), again=0)
            await until_green(board, LOCK_FRAMES)
            await board.light.stop()
            await until_green(board, 1, OFF)
            assert await events(board) == {"lock_gained", "lock_lost"}
        for trim, used in ((-12_345, -12_345), (65_535, 60_000), (-65_536, -60_000)):
            await host.write("CLOCK_TRIM", trim & 0x1FFFF)
            await Timer(400, "us")
            status = await host.status("CLOCK_STATUS")
            assert status == {"trim": used & 0x1FFFF, "state": ClockLoopState.MANUAL, "ready": 1}
            assert bytes(chip.memory[26 + k] for k in range(8)) == feedback_registers(ClockRate.FS_44K1, used)
            assert abs(chip.frequency / (512 * 44_100 * (1 + used / 1e6 / 32.514048)) - 1) < 1e-9
        assert await events(board) == set(), "a new trim must not disturb the PLL"
        board.host_period(HOST_NOMINAL)


# ---- Single pins ----


@cocotb.test()
async def pins_of_the_receiver(dut) -> None:
    """rx_test repeats the samples, also with run = 0. The LEDs show light and lock for each type of
    preamble."""
    async with Board(dut) as board:
        light = board.light
        rng = random.Random(50)
        # Single samples of both levels far apart as well, not only random ones. A bit more than one
        # sample each, so that the clock moves through all positions.
        sent = rng.choices((0, 1), k=1500) + ([0] * 37 + [1]) * 6 + ([1] * 37 + [0]) * 6
        sample = 1e12 / board.chip.frequency / 8
        level = Timer(sample, "ps", round_mode="round")
        got = []
        for value in sent:
            light.force(value)
            await level
            got.append(str(dut.rx_test.value))
        longest = 34  # 8 UIs, and the two samples of a clock period
        delays = [
            d for d in range(longest + 1)
            if got[longest:] == [str(value) for value in sent[longest - d : len(sent) - d]]
        ]
        assert len(delays) == 1, f"rx_test is not a delayed copy of fot_rx, delays that fit: {delays}"
        light.force(None)

        await board.host.write("CORE_CTRL", pack("CORE_CTRL", run=1))
        for pre_type in (PRE_BLOCK, PRE_FRAME, PRE_ALT):
            await Timer(STATUS_AGE_US, "us")
            assert leds(dut) == (OFF, ON)
            await light.play(encode_frames([random_frame(rng, pre_type) for _ in range(12)]))
            await Timer(STATUS_AGE_US, "us")
            assert leds(dut) == (OFF, OFF)
            await until_green(board, 6)
            assert leds(dut) == (ON, OFF)
            steady = RisingEdge(dut.led_green_n)
            assert await First(steady, Timer(4 * FRAME_UIS * light.ui_ps, "ps", round_mode="round")) is not steady
            await light.stop()
            await until_green(board, 1, OFF)
        assert await events(board) == {"lock_gained", "lock_lost"}
        assert (await board.host.counters())["LOCK_COUNT.low"] % 3 == 0


@cocotb.test()
async def pins_that_must_stay_quiet(dut) -> None:
    """Whatever the host writes and the pins do, fot_tx is 0, uart_tx is 1, hspi_miso is released
    without hspi_cs_n and no I2C line is driven high. Board checks them all the time."""
    rng = random.Random(51)
    async with Board(dut) as board:
        host = board.host
        await board.light.play(encode_frames(ring_frames(rng, 32)), again=0)
        await host.write("CORE_CTRL", pack("CORE_CTRL", run=1))
        pins = [cocotb.start_soon(toggle(pin, seed)) for seed, pin in enumerate((dut.i2s_sdin, dut.uart_rx))]
        for role in (1, 2, 3, 0, 3, 2):
            for name in WRITABLE:
                # The rate stays, because a new set-up takes long
                value = rng.getrandbits(32) & (~1 if name == "CLOCK_CTRL" else ~0)
                await host.write(name, value)
            await host.write("CORE_CTRL", pack("CORE_CTRL", run=1, role=role, wake=1, master_bd=rng.randrange(16)))
            board.light.status(rng.choice((0, 1, None)))
            await board.light.frames(3.3)
            status = await host.status("CORE_STATUS")
            assert (status["tx_mode"], status["tx_allowed"], status["forwarding"]) == (0, 0, 0)
            board.check_pins()
        board.light.status(None)
        # Transfers that stop at any bit and commands that do not exist
        for count in (0, 1, 7, 8, 13, 31, 33, 47):
            await host.transfer([1] * count)
            await Timer(rng.randrange(100, 900), "ns")
        assert str(dut.hspi_miso.value) == "Z"
        for pin in pins:
            pin.cancel()
        dut.uart_rx.value = 1
        await board.reset()
        assert await host.read("ID") == 0x4F523235
        assert board.chip.log[-1].kind == "write"


async def toggle(pin, seed: int) -> None:
    rng = random.Random(seed)
    while True:
        pin.value = rng.getrandbits(1)
        await Timer(rng.choice((rng.randint(10, 90), rng.randint(100, 9000))), "ns")


# ---- One long run ----


@cocotb.test()
async def long_run_without_a_reader(dut) -> None:
    """The things that need about 1000 frames, all at once: both FIFOs run full, a record that does
    not fit is missing as a whole, and the clock loop measures the ring. The clocks are the ones
    with the fewest cycles of clk_host for each frame."""
    rng = random.Random(60)
    ppm = 700.0
    crystal = -40.0
    capture_words, control_words = 1 << 14, 1 << 9
    async with Board(dut) as board:
        host, light = board.host, board.light
        board.host_period(HOST_SLOW)
        await host.write("CLOCK_CTRL", pack("CLOCK_CTRL", rate=1))
        await Timer(300, "us")
        await board.wait("CLOCK_STATUS", limit_us=6000, step_us=20, ready=1)
        await board.wait("CORE_STATUS", limit_us=100, pll_locked=1)
        board.chip.ppm = crystal
        await host.write("CLOCK_CTRL", pack("CLOCK_CTRL", rate=1, track=1))
        await host.write("CAPTURE_CTRL", pack("CAPTURE_CTRL", streaming=1, packet=1, control=1))
        await host.write("CONTROL_CTRL", pack("CONTROL_CTRL", enable=1))
        await host.write("CORE_CTRL", pack("CORE_CTRL", run=1))
        await events(board)
        light.set(ClockRate.FS_48K, ppm)
        frames = ring_frames(rng, 32, bds=(8,))
        uis = encode_frames(frames)
        await light.play(uis, again=0)
        await until_green(board, LOCK_FRAMES)

        # Records of 17 words, so 963 fit, and one more could with the places that need not be usable
        await light.frames(955)
        assert await events(board) == {"lock_gained", "control_dropped"}, "56 blocks are 896 frames"
        level = (await host.status("CAPTURE_LEVEL"))["words"]
        assert level % 17 == 0 and level // 17 >= 950
        await light.frames(14)
        assert "capture_dropped" in await events(board), "no event for a full FIFO"
        level = (await host.status("CAPTURE_LEVEL"))["words"]
        assert level % 17 == 0 and capture_words - 4 - 17 < level <= capture_words
        assert (await host.status("CLOCK_STATUS"))["state"] == ClockLoopState.MEASURE
        control = split_records(await host.read_fifo("CONTROL"))
        assert 9 * len(control) > control_words - 4 - 9

        # The slip count over 1024 frames corrects the frequency in one step
        status = await board.wait("CLOCK_STATUS", limit_us=70 * 21.0, step_us=30, state=ClockLoopState.FAST)
        trim = status["trim"] - (status["trim"] >> 16 << 17)
        assert abs(trim / 1e6 / 35.38944 * 1e6 - (ppm - crystal)) < 3, f"trim {trim}"
        await Timer(400, "us")
        assert abs(board.chip.frequency / (512 * 48_000 * (1 + ppm * 1e-6)) - 1) < 3e-6, "not the clock of the ring"

        # The first records are the frames that were sent, in the right order. To read all of them
        # takes as long as to fill the FIFO, and the tests of the FIFO do it. It was dark before.
        words = await host.read_words(REGISTERS["CAPTURE_DATA"].number, 17 * 70, same=True)
        capture = split_records(words)
        selected = CaptureFilter(streaming=True, packet=True, control=True)
        model = [capture_record(out, 0, selected) for out in Reception([0] + uis * 2).frames]
        first = next(k for k in range(3) if model[k][1:] == capture[0][1:])
        assert len(capture) == 70 and [record[0] & 0xFF for record in capture] == [*range(70)]
        for k, record in enumerate(capture):
            sent = model[(first + k) % 32]
            assert [record[0] & ~0xFF, *record[1:]] == sent, f"record {k}"
        order = [record[0] >> 16 & 0x3FF for record in control]
        assert order == [*range(len(order))]
        assert await host.counters() == NEVER_LOST | {
            "FRAME_ERRORS.low": 0, "FRAME_ERRORS.high": 0, "BLOCK_COUNT.high": 0,
            "BLOCK_COUNT.low": (await host.counters())["BLOCK_COUNT.low"],
        }
        board.host_period(HOST_NOMINAL)


def test_top_and_its_netlist() -> None:
    """One simulation for each group of tests, side by side. The synthesized design, which is several
    times slower, does two of them, because synthesis can change what a pin does and how a memory
    works."""
    with ThreadPoolExecutor() as pool:
        jobs = [
            pool.submit(lambda: run("or25_board", __file__, prefix=(
                "start_", "cold_", "receive_", "status_", "audio_", "short_", "clock_", "pins_", "long_",
            ))),
            pool.submit(lambda: run("or25_board", __file__, prefix=("start_without", "short_"), netlist="or25_top")),
        ]
    for job in jobs:
        job.result()

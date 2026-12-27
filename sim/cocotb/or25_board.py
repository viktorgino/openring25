# SPDX-License-Identifier: Apache-2.0
"""A board around or25_top, so that tests talk to pins only. HDL side: hdl/or25_board.sv.

    @cocotb.test()
    async def example(dut) -> None:                     # dut is or25_board
        async with Board(dut) as board:                 # registers at reset values, run = 0
            await board.host.write("CORE_CTRL", pack("CORE_CTRL", run=1))
            await board.light.play(encode_frames(ring_frames(rng, 32)), again=0)  # in the background
            await board.wait("CORE_STATUS", frame_locked=1)

    run("or25_board", __file__, parameters={"ALLOW_TX": 1})

The FPGA is configured once in each simulation, so only the first test sees its start. The parts:

chip    The Si5351A. It answers on the I2C lines and gives clk_ref with the frequency that its
        registers say, with every step of the trim.
host    SpiHost at the hspi_ pins, with the time of a status in one call.
light   The fibre at fot_rx and fot_rx_status, with the clock of the ring and not that of the node.
codec   An audio codec at the i2s_ pins, in both directions.
tx      What fot_tx sends.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from fractions import Fraction

from cocotb.handle import HierarchyObject
from cocotb.triggers import Timer
from cocotb.utils import get_sim_time
from or25_host import REGISTERS, SpiHost, unpack
from or25_si5351 import NS, US, Chip
from or25_sim import build_folder, run_folder

from or25_ref import FRAME_UIS, ClockRate

FS = {ClockRate.FS_44K1: 44_100, ClockRate.FS_48K: 48_000}
XTAL_HZ = 25_000_000
HOST_START_US = 10  # until the registers work: start of the oscillator and 128 cycles of reset
QUIET_US = 60  # without a change, the I2C bus is idle

HOST_FAST, HOST_NOMINAL, HOST_SLOW = 34.722, 41.666, 52.084  # period of clk_host in ns


def ui_ps(rate: ClockRate = ClockRate.FS_44K1, ppm: float = 0.0) -> float:
    """Length of a UI on a ring that is ppm faster than the nominal rate."""
    return 1e12 / (FRAME_UIS * FS[rate] * (1 + ppm * 1e-6))


def words_of(text: str, width: int = 32) -> list[int]:
    return [int(text[k : k + width], 2) for k in range(0, len(text), width)]


class BoardChip(Chip):
    """The chip of or25_si5351.py with its output. Each board keeps the registers from test to test.

    ppm: error of the crystal. absent: it does not answer, but its clock goes on. It can come back
    in a power-up only, as a real one. broken: the clock has stopped, whatever the registers say.
    """

    kept: dict[str, dict[int, int]] = {}

    def __init__(self, dut) -> None:
        self._ppm = 0.0
        self._broken = False
        self.absent = False
        super().__init__(dut)
        self.mode, self.bits, self.data = "off", [], bytearray()
        self.off_reason = "refused"
        self.wants_pull = False
        self.memory = self.kept.setdefault(dut._path, {})
        self._output()

    @property
    def ppm(self) -> float:
        return self._ppm

    @ppm.setter
    def ppm(self, value: float) -> None:
        self._ppm = value
        self._output()

    @property
    def broken(self) -> bool:
        return self._broken

    @broken.setter
    def broken(self, value: bool) -> None:
        self._broken = value
        self._output()

    def power_up(self, *, init_polls: int = 0, absent: bool = False) -> None:
        """The supply was off: the registers are lost, and the clock is off until the next set-up."""
        super().power_up()
        self.memory = self.kept[self.dut._path] = {}
        self.init_polls, self.absent = init_polls, absent
        self._output()

    def hold(self, name: str, low: bool) -> None:
        """Hold a line low, as a short circuit does. The times on the bus have no meaning then."""
        self.strict = False
        super().hold(name, low)

    @property
    def frequency(self) -> float:
        """Of CLK0 in Hz, 0 while it is off."""
        m = self.memory
        if m.get(3, 0xFF) & 1 or m.get(16, 0x80) & 0xAC != 0x0C or not {*range(26, 34), *range(42, 50)} <= m.keys():
            return 0.0
        feedback, output = self._divider(26), self._divider(42)
        assert 600e6 <= XTAL_HZ * feedback <= 900e6, "the VCO is out of its range"
        return float(XTAL_HZ * feedback / output) * (1 + self.ppm * 1e-6)

    def _divider(self, first: int) -> Fraction:
        r = [self.memory[first + k] for k in range(8)]
        p1 = (r[2] & 3) << 16 | r[3] << 8 | r[4]
        p2 = (r[5] & 15) << 16 | r[6] << 8 | r[7]
        p3 = (r[5] >> 4) << 16 | r[0] << 8 | r[1]
        return (p1 + 512 + Fraction(p2, p3)) / 128

    def _output(self) -> None:
        frequency = 0.0 if self._broken else self.frequency
        if frequency:
            self.dut.ref_half.value = 5e8 / frequency
        self.dut.ref_on.value = int(frequency > 0)

    # ---- What differs from the bench of the module ----
    def _show(self, line: dict[str, int]) -> None:
        self.dut.chip_scl_low.value = int(self.stuck["scl"])
        self.dut.chip_sda_low.value = int(self.stuck["sda"] or self.pull)

    def _in_reset(self) -> bool:
        return False

    def _start(self, now: int) -> None:
        if not (self.absent or any(self.stuck.values())):
            self.strict = True
        super()._start(now)

    def _acknowledges(self, byte: int) -> bool:
        if self.absent:
            self.strict = False
            return False
        if self.refuse == 0:
            self.strict = False
        return super()._acknowledges(byte)

    def _end_of_transfer(self, now: int) -> None:
        super()._end_of_transfer(now)
        self._output()

    @property
    def idle(self) -> bool:
        last = max(self.t_fall, self.t_rise, self.t_start, self.t_stop)
        return get_sim_time("ps") - last > QUIET_US * US and self.line == {"scl": 1, "sda": 1}


class PinHost(SpiHost):
    """SpiHost with the edges made in HDL. At most 512 words fit in one transfer."""

    MOST_BITS = 32 * 513

    def __init__(self, dut, *, sck_ps: int = 40_000) -> None:
        self.dut = dut
        super().__init__(dut.hspi_cs_n, dut.hspi_sck, dut.hspi_mosi, dut.hspi_miso, sck_ps=sck_ps)

    async def transfer(self, sent: Sequence[int]) -> list[int]:
        dut, count = self.dut, len(sent)
        assert count <= self.MOST_BITS
        text = "".join(map(str, sent))
        words = words_of(text.ljust(-(-count // 32) * 32, "0")) if count else []
        dut.spi_sent.value = sum(word << 32 * k for k, word in enumerate(words))
        dut.spi_bits.value = count
        half = self.sck_ps // 2
        dut.spi_half.value, dut.spi_lead.value = half / NS, self.lead_ps / NS
        dut.spi_trail.value = self.trail_ps / NS
        dut.spi_go.value = 1
        await Timer(self.lead_ps - half + 2 * half * count + self.trail_ps + self.gap_ps, "ps")
        assert not int(dut.spi_go.value)
        bad = int(dut.spi_bad.value)
        assert bad < 0, f"hspi_miso changes or is unknown in bit {bad} of {count}"
        whole = count // 32
        got = str(dut.spi_got.value)
        text = "".join(got[len(got) - 32 * (k + 1) : len(got) - 32 * k] for k in range(whole))
        rest = count % 32
        if rest:
            text += str(dut.spi_in.value)[-rest:]
        return [int(bit) for bit in text]

    async def read_words(self, number: int, count: int, *, same: bool = False) -> list[int]:
        words: list[int] = []
        while count > 0:
            part = min(count, 512)
            words += await super().read_words(number, part, same=same)
            count -= part
            number += 0 if same else part
        return words

    async def status(self, name: str) -> dict[str, int]:
        """The fields of a register."""
        return unpack(name, await self.read(name))

    async def counters(self) -> dict[str, int]:
        """All counters as LOCK_COUNT.low and so on, read in one transfer."""
        names = ("LOCK_COUNT", "FRAME_ERRORS", "BLOCK_COUNT")
        words = await self.read_words(REGISTERS[names[0]].number, len(names))
        return {
            f"{name}.{part}": value
            for name, word in zip(names, words)
            for part, value in unpack(name, word).items()
        }


class Light:
    """The fibre at the receiver. Everything goes on in the background.

    A list of UIs is a segment. It starts at once or, with queue, without a gap when the one that
    is playing ends. At its end comes the queued segment, else the same one again from position
    "again" on, else the dark. At such a joint the levels are inverted if that is needed for an
    edge, which every frame begins with.
    """

    WORDS = 8192

    def __init__(self, dut) -> None:
        self.dut = dut
        self._free = 0
        self._file = run_folder() / "light.txt"
        self.set()
        dut.rx_force.value = dut.status_force.value = dut.loop.value = 0

    def set(self, rate: ClockRate = ClockRate.FS_44K1, ppm: float = 0.0, *,
            dcd_ui: float = 0.0, jitter_pp: float = 0.0, unit_ps: float | None = None) -> None:
        """Clock of the ring and shape of the signal, from now on.

        dcd_ui: longer high pulses. jitter_pp: random shift of each edge, peak to peak, in UI. Half
        of both together must stay below 0.5. unit_ps: length of a UI, instead of rate and ppm.
        """
        assert (abs(dcd_ui) + jitter_pp) / 2 < 0.5
        self.ui_ps = unit_ps or ui_ps(rate, ppm)
        self.dut.ui_time.value = self.ui_ps / NS
        self.dut.light_dcd.value, self.dut.light_jitter.value = float(dcd_ui), float(jitter_pp)

    async def play(self, uis: Sequence[int], *, again: int | None = None, queue: bool = False) -> None:
        """Start a segment, or put it after the present one. It takes 2 ps, also for long ones."""
        dut, words = self.dut, -(-len(uis) // 1024)
        assert 0 < words <= self.WORDS // 2, "two segments must fit"
        first = self._free if self._free + words <= self.WORDS else 0
        self._free = first + words
        bits = "".join(map(str, uis)).ljust(1024 * words, "0")
        with open(self._file, "w", encoding="ascii", newline="\n") as file:
            file.writelines(f"{int(bits[k : k + 1024], 2):0256x}\n" for k in range(0, len(bits), 1024))
        dut.light_path.value = int.from_bytes(self._file.as_posix().encode(), "big")
        dut.load_first.value, dut.load_last.value = first, first + words - 1
        dut.load.value = 1
        if not queue:
            await self.stop()
        else:
            assert not int(dut.light_queued.value), "one segment is waiting already"
        dut.light_first.value, dut.light_end.value = 1024 * first, 1024 * first + len(uis)
        dut.light_again.value = -1 if again is None else 1024 * first + again
        await Timer(1, "ps")
        assert not int(dut.load.value)
        dut.light_queued.value = 1
        await Timer(1, "ps")

    async def stop(self) -> None:
        """Dark, at the next edge of the signal."""
        while int(self.dut.lit.value):
            self.dut.light_stop.value = 1
            self.dut.light_queued.value = 0
            await Timer(self.ui_ps / 2, "ps", round_mode="ceil")

    async def finished(self) -> None:
        """Until it is dark."""
        while int(self.dut.lit.value):
            await self.frames(0.25)

    async def frames(self, count: float) -> None:
        """Wait for the length of so many frames."""
        await Timer(count * FRAME_UIS * self.ui_ps, "ps", round_mode="ceil")

    def status(self, level: int | None) -> None:
        """Force fot_rx_status to a level. None: 0 while a segment plays."""
        self.dut.status_force.value = int(level is not None)
        self.dut.status_level.value = level or 0

    def force(self, level: int | None) -> None:
        """Force fot_rx to a level, or give it back."""
        self.dut.rx_force.value = int(level is not None)
        self.dut.rx_level.value = level or 0

    def loop(self, delay_ns: float | None) -> None:
        """Connect fot_tx to fot_rx with a delay of more than 0, as on a ring of one node."""
        self.dut.loop_time.value = delay_ns or 1.0
        self.dut.loop.value = int(delay_ns is not None)


class Codec:
    """The device at the I2S pins. start() before the clocks are used, then read()."""

    FRAMES = 8192

    def __init__(self, dut) -> None:
        self.dut = dut
        dut.i2s_on.value = 0
        dut.i2s_length.value = 0

    async def start(self, *, tdm: int = 0, send: Sequence[Sequence[int]] = (), delay_ns: float = 20.0) -> None:
        """Receive from now on. send: 8 words for each frame, which are sent again and again."""
        dut = self.dut
        self.slots = 8 if tdm else 2
        dut.i2s_on.value = 0
        await Timer(100, "ns")
        for k, words in enumerate(send):
            assert len(words) == 8 and len(send) <= self.FRAMES
            dut.i2s_send[k].value = sum(word << 32 * (7 - slot) for slot, word in enumerate(words))
        dut.i2s_length.value, dut.i2s_delay.value, dut.i2s_tdm.value = len(send), float(delay_ns), tdm
        await Timer(1, "ps")
        dut.i2s_on.value = 1
        await Timer(1, "ps")

    @property
    def count(self) -> int:
        """Whole frames received since start."""
        return int(self.dut.i2s_count.value)

    def read(self, first: int = 0, last: int | None = None) -> list[list[int]]:
        """The slot words of frames first to last - 1, 2 for each frame in I2S and 8 in TDM.

        Fails if a frame had a wrong length or a pin changed while the codec samples it.
        """
        dut = self.dut
        assert int(dut.i2s_short.value) == 0, "frames of a wrong length"
        assert int(dut.i2s_unstable.value) == 0, "i2s_sdout or i2s_lrclk changes while i2s_bclk is high"
        last = self.count if last is None else last
        assert last <= self.count and self.count <= self.FRAMES
        return [words_of(str(dut.i2s_got[k].value))[: self.slots] for k in range(first, last)]

    @property
    def mclks(self) -> int:
        """Rising edges of i2s_mclk in the last frame."""
        return int(self.dut.i2s_mclks.value)


class Transmitter:
    """The light of fot_tx, as levels in units of one UI. A dark or steady time of more than 256
    units is cut to 256."""

    WORDS = 8192

    def __init__(self, dut) -> None:
        self.dut = dut
        dut.tx_record.value = 0

    async def start(self, unit_ps: float) -> None:
        """Record from now on. unit_ps: ui_ps() of the node, or a quarter of it in the bypass."""
        self.dut.tx_unit.value = unit_ps / NS
        self.dut.tx_record.value = 0
        await Timer(1, "ps")
        self.dut.tx_record.value = 1
        await Timer(1, "ps")

    def read(self, first_word: int = 0) -> list[int]:
        """The levels up to the last edge, without those that do not fill a word of 1024 yet."""
        words = int(self.dut.tx_count.value) // 1024
        assert words < self.WORDS, "the memory is full"
        return [int(bit) for k in range(first_word, words) for bit in str(self.dut.tx_uis[k].value)]

    @property
    def worst(self) -> float:
        """Largest distance of an edge from a whole number of units after the one before."""
        return float(self.dut.tx_worst.value)

    @property
    def was_lit(self) -> bool:
        """fot_tx had a level other than 0 since the start of the simulation or since clear()."""
        return str(self.dut.tx_not_dark.value) != "0"

    async def clear(self) -> None:
        self.dut.tx_not_dark.value = 0
        await Timer(1, "ps")


# Registers that a host can write, in an order that works: CORE_CTRL first, which sets run = 0
WRITABLE = [
    "CORE_CTRL", "SCRATCH", "IRQ_ENABLE", "CAPTURE_CTRL", "CONTROL_CTRL", "AUDIO_CTRL",
    "RX_MAP.LOW", "RX_MAP.HIGH", "TX_MAP.LOW", "TX_MAP.HIGH", "LINE_PREAMBLE", "LINE_FORMAT",
    "CDR_LIMITS", "LOCK_LIMITS", "STABLE_LIMIT", "CRC_POLY", "CRC_FORMAT", "CLOCK_CTRL",
    "CLOCK_TRIM", "PHASE_LIMITS", "SETTLE_FRAMES",
]


class Board:
    """See the text at the top of this file.

    ready: wait until the clock chip is set up and the PLL is locked. The first test of a
    simulation can set chip.absent and so on before it leaves the first 1 us.
    dark: check at the end that fot_tx was a constant 0, as it must be with ALLOW_TX = 0.
    """

    def __init__(self, dut, *, ready: bool = True, dark: bool = True, sck_ps: int = 40_000) -> None:
        self.dut = dut
        self.ready, self.dark = ready, dark
        self.chip = BoardChip(dut)
        self.host = PinHost(dut, sck_ps=sck_ps)
        self.light = Light(dut)
        self.codec = Codec(dut)
        self.tx = Transmitter(dut)

    async def __aenter__(self) -> Board:
        await Timer(1, "ns")
        await self.light.stop()
        if get_sim_time("ps") < HOST_START_US * US:
            await Timer(HOST_START_US * US, "ps")
        if self.ready:
            await self.reset()
        return self

    async def __aexit__(self, kind, error, traceback) -> None:
        if error is not None:
            return
        await self.light.stop()
        await self.host.write("CORE_CTRL", 0)
        self.check_pins()
        while not self.chip.idle:
            await Timer(5, "us")

    def check_pins(self) -> None:
        dut = self.dut
        assert int(dut.i2c_high.value) == 0, "an I2C line was driven high or unknown"
        assert int(dut.miso_held.value) == 0, "hspi_miso was driven without hspi_cs_n"
        assert not int(dut.uart_moved.value), "uart_tx was not a constant 1"
        assert not (self.dark and self.tx.was_lit), "fot_tx was not a constant 0"

    async def reset(self) -> None:
        """All registers at their reset values, run = 0, no events, clock chip set up."""
        for name in WRITABLE:
            await self.host.write(name, REGISTERS[name].reset)
        await self.wait("CLOCK_STATUS", limit_us=60_000, ready=1)
        await self.wait("CORE_STATUS", limit_us=100, pll_locked=1)
        await self.host.write("IRQ_STATUS", 0xFFFF)

    async def wait(self, name: str, *, limit_us: float = 1000, step_us: float = 1, **fields: int) -> dict[str, int]:
        """Read a register until its fields have these values, and return all of its fields."""
        end = get_sim_time("ps") + limit_us * US
        while True:
            now = await self.host.status(name)
            if all(now[key] == value for key, value in fields.items()):
                return now
            assert get_sim_time("ps") < end, f"no {fields} in {name} within {limit_us} us: {now}"
            await Timer(step_us, "us")

    # ---- clk_host ----
    def host_period(self, period_ns: float) -> None:
        """Set the oscillator of the FPGA: clk_host has this period from now on."""
        handle = _oscillator(self.dut)
        handle.period.value = period_ns


def _oscillator(dut):
    """The SB_HFOSC of or25_top, in the RTL or in the netlist."""
    netlist = build_folder() / "netlist.v"
    if netlist.is_file():
        # Looking at every handle would take very long there
        (name,) = re.findall(r"^\s*SB_HFOSC [^;]*?\) \\?(\S+) \(", netlist.read_text(encoding="utf-8"), re.M)
        return dut.top[name]
    todo = [dut.top]
    while todo:
        for child in todo.pop(0):
            if isinstance(child, HierarchyObject):
                if hasattr(child, "CLKHF"):
                    return child
                todo.append(child)
    raise AssertionError("no SB_HFOSC in or25_top")

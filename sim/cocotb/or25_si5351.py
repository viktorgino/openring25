# SPDX-License-Identifier: Apache-2.0
"""A model of the Si5351A on its I2C lines, for the tests of or25_si5351 and of the top level.

It follows public data: the I2C specification UM10204 for fast mode, and AN619 and the data sheet
of the Si5351 for the registers.
"""

from __future__ import annotations

import random
from dataclasses import dataclass

import cocotb
import or25_sim  # noqa: F401  (puts or25_ref on the path)
from cocotb.triggers import Timer, ValueChange
from cocotb.utils import get_sim_time
from or25_host import from_bits

from or25_ref.clock import SI5351_ADDRESS

NS, US, MS = 1000, 1_000_000, 1_000_000_000  # in ps
LONG_AGO = -MS

# The first three limits are in the contract, the others are those of fast mode
PERIOD_MIN = 2500 * NS
LOW_MIN = 1300 * NS
HIGH_MIN = 600 * NS
START_SETUP_MIN = START_HOLD_MIN = STOP_SETUP_MIN = 600 * NS
BUS_FREE_MIN = 1300 * NS
DATA_SETUP_MIN = 100 * NS
DATA_HOLD_MIN = 300 * NS  # a sender has to bridge the falling edge of scl
CHIP_DELAY = (50 * NS, 900 * NS)  # from the falling edge of scl to the data of the chip

IN_INIT, INIT_DONE = 0xFF, 0x7F  # register 0. Only bit 7 matters.


@dataclass(frozen=True)
class Transfer:
    """clear: clock pulses without a start condition, then a stop condition. broken: stopped
    within a byte. refused: the chip did not acknowledge."""

    kind: str  # clear, read, write, broken or refused
    register: int  # number of pulses for clear
    data: bytes
    begin: int
    end: int


class Chip:
    """Both lines and the chip on them. It checks the timing, answers, and keeps registers.

    dut has scl_low and sda_low, which pull the lines low, and takes the lines as scl_in and
    sda_in. A subclass can connect it in another way.
    """

    def __init__(self, dut) -> None:
        self.dut = dut
        self.rng = random.Random(1)
        self.rise_ps = 0
        self.strict = True  # check the timing
        self.log: list[Transfer] = []
        self.memory: dict[int, int] = {}
        self.init_polls = 0  # answers with SYS_INIT that are still to come
        self.refuse = -1  # this many acknowledge bits come, then one is missing
        self.pull = False  # the chip pulls sda low
        self.stuck = {"scl": False, "sda": False}
        self.line = {"scl": 1, "sda": 1}
        self.own = {"scl": 0, "sda": 0}  # what the module pulls low
        self.pointer = self.first = 0  # register numbers: now, and at the start of the transfer
        self.forget()
        for name in self.line:
            cocotb.start_soon(self._watch(getattr(dut, f"{name}_low")))
        self.update()

    def forget(self) -> None:
        """At a reset or a fault of the module. The chip itself notices neither."""
        self.t_rise = self.t_fall = self.t_start = self.t_stop = self.t_data = LONG_AGO
        self.started = False
        self.free_clocks, self.t_free = 0, 0

    def power_up(self) -> None:
        self.memory = {}
        self.mode, self.bits, self.data = "off", [], bytearray()
        self.pull = self.wants_pull = False
        self.update()

    def leave_inside(self, mode: str, bits: int) -> None:
        """As if a transfer had stopped after some bits of a byte: listening or talking."""
        self.power_up()
        self.mode, self.bits, self.out = mode, [0] * bits, 0x00
        self.first_byte = True  # what it takes from the clock pulses is a register number
        self.pointer = 0
        self._answer(mode == "talk")

    def hold(self, name: str, low: bool) -> None:
        self.stuck[name] = low
        self.update()

    # ---- Lines ----
    async def _watch(self, handle) -> None:
        change = ValueChange(handle)
        while True:
            await change
            await Timer(1, "ps")  # so that a change of the other line is seen as well
            self.update()

    def _show(self, line: dict[str, int]) -> None:
        self.dut.scl_in.value, self.dut.sda_in.value = line["scl"], line["sda"]

    def _in_reset(self) -> bool:
        return bool(int(self.dut.rst.value))

    def update(self, risen: str = "") -> None:
        dut, now = self.dut, get_sim_time("ps")
        own = {name: int(getattr(dut, f"{name}_low").value) for name in self.line}
        moved = {name: own[name] != self.own[name] for name in own}
        self.own = own
        old = self.line
        new = {name: int(not (own[name] or self.stuck[name])) for name in own}
        new["sda"] &= not self.pull
        for name in new:
            if new[name] > old[name] and self.rise_ps and risen != name:
                new[name] = 0
                cocotb.start_soon(self._rise(name))
        self.line = new
        self._show(new)
        if self._in_reset():
            return
        assert not (self.strict and moved["scl"] and moved["sda"]), "both lines change together"
        if moved["sda"] and not (new["scl"] and old["scl"]):
            self._least("hold of data after scl went low", now - self.t_fall, DATA_HOLD_MIN)
            self.t_data = now
        if new["scl"] and old["scl"] and new["sda"] != old["sda"]:
            self._stop(now) if new["sda"] else self._start(now)
        elif new["scl"] > old["scl"]:
            self._scl_rises(now)
        elif new["scl"] < old["scl"]:
            self._scl_falls(now)

    async def _rise(self, name: str) -> None:
        await Timer(self.rise_ps, "ps")
        self.update(risen=name)

    def _least(self, what: str, time: int, limit: int) -> None:
        assert time >= limit or not self.strict, f"{what}: {time / NS:.0f} ns, needs {limit / NS:.0f} ns"

    def _scl_rises(self, now: int) -> None:
        self._least("low time of scl", now - self.t_fall, LOW_MIN)
        self._least("period of scl", now - self.t_rise, PERIOD_MIN)
        self._least("set-up of data", now - self.t_data, DATA_SETUP_MIN)
        self.t_rise = now
        if not self.own["sda"]:
            self.t_free = self.t_free if self.free_clocks else now
            self.free_clocks += 1
        self.bits.append(self.line["sda"])

    def _scl_falls(self, now: int) -> None:
        self._least("high time of scl", now - self.t_rise, HIGH_MIN)
        self._least("hold of a start condition", now - self.t_start, START_HOLD_MIN)
        self.t_fall = now
        self._next_bit()

    def _start(self, now: int) -> None:
        self._least("set-up of a start condition", now - self.t_rise, START_SETUP_MIN)
        self._least("time between stop and start", now - self.t_stop, BUS_FREE_MIN)
        if self.started:
            self._end_of_transfer(now)
        else:
            self.t_begin = now
        self.t_start = now
        self.started = True
        self.mode, self.bits, self.data, self.first_byte = "address", [], bytearray(), True

    def _stop(self, now: int) -> None:
        self._least("set-up of a stop condition", now - self.t_rise, STOP_SETUP_MIN)
        self.t_stop = now
        if self.started:
            self._end_of_transfer(now)
        else:
            self.log.append(Transfer("clear", self.free_clocks, b"", self.t_free, now))
        self.started = False
        self.free_clocks = 0
        self.mode, self.bits = "off", []

    def _end_of_transfer(self, now: int) -> None:
        """One bit was begun, by the clock pulse of the start or stop condition itself."""
        if self.mode == "off":
            kind = self.off_reason
        else:
            kind = "write" if self.mode == "listen" and len(self.bits) == 1 else "broken"
        if kind != "write" or self.data:
            register = self.pointer if kind == "read" else self.first
            self.log.append(Transfer(kind, register, bytes(self.data), self.t_begin, now))
            self.t_begin = now

    # ---- Bytes ----
    def _next_bit(self) -> None:
        """After each falling edge of scl."""
        count = len(self.bits)
        if self.mode == "off" or count == 0:
            self._answer(False)
        elif self.mode == "talk":
            if count == 9:
                if self.bits[8]:
                    self.mode, self.off_reason = "off", "read"
                    self._answer(False)
                    return
                self._load()
            self._answer(len(self.bits) < 8 and not self.out >> (7 - len(self.bits)) & 1)
        elif count == 8:
            self.acknowledged = self._acknowledges(from_bits(self.bits))
            self._answer(self.acknowledged)
        elif count == 9:
            self._answer(False)
            byte = from_bits(self.bits[:8])
            self.bits = []
            if not self.acknowledged:
                self.mode, self.off_reason = "off", "refused"
            elif self.mode == "address":
                self.mode = "talk" if byte & 1 else "listen"
                if byte & 1:
                    self._load()
                    self._answer(not self.out >> 7)
            elif self.first_byte:
                self.pointer = self.first = byte
                self.first_byte = False
            else:
                self.data.append(byte)
                self.memory[self.pointer] = byte
                self.pointer = (self.pointer + 1) % 256

    def _acknowledges(self, byte: int) -> bool:
        if self.mode == "address":
            assert byte >> 1 == SI5351_ADDRESS, f"address {byte >> 1:#x}"
        if self.refuse == 0:
            self.refuse = -1
            return False
        self.refuse -= self.refuse > 0
        return True

    def _load(self) -> None:
        assert self.pointer == 0, "only register 0 has to be read"
        self.out = IN_INIT if self.init_polls else INIT_DONE
        self.init_polls -= self.init_polls > 0
        self.bits = []
        self.data.append(self.out)

    def _answer(self, low: bool) -> None:
        self.wants_pull = low
        if low != self.pull:
            cocotb.start_soon(self._late(low))

    async def _late(self, low: bool) -> None:
        await Timer(self.rng.randrange(CHIP_DELAY[0], CHIP_DELAY[1] - self.rise_ps), "ps")
        if self.wants_pull == low:
            self.pull = low
            self.update()

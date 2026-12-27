# SPDX-License-Identifier: Apache-2.0
"""or25_si5351 with a model of the chip on the bus. specs/gateware.md section 7.1.

The model follows public data: the I2C specification UM10204 for fast mode, and AN619 and the
data sheet of the Si5351 for the registers.
"""

from __future__ import annotations

import random
from collections.abc import Callable
from dataclasses import dataclass

import cocotb
from cocotb.triggers import FallingEdge, RisingEdge, Timer, ValueChange
from cocotb.utils import get_sim_time
from or25_host import CLK_HOST_FAST_PS, CLK_HOST_SLOW_PS, from_bits, start_clock
from or25_sim import run

from or25_ref.clock import SI5351_ADDRESS, TRIM_LIMIT, ClockRate, feedback_registers, setup_writes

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

START_CYCLES = 100  # from a new trim on an idle bus to the start condition
READY_CYCLES = 100  # the contract gives no number for ready, this is a generous one
FAULT_LIMITS = (1 * MS, 10 * MS)  # of a line that stays low
RETRY_LIMITS = (2 * MS, 20 * MS)
CLEAR_CLOCKS = 9

FEEDBACK = 26  # first register of the feedback divider
IN_INIT, INIT_DONE = 0xFF, 0x7F  # register 0. Only bit 7 matters.
START_ACKS = 3 + sum(2 + len(data) for _, data in setup_writes(ClockRate.FS_48K))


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
    """Both lines and the chip on them. It checks the timing, answers, and keeps registers."""

    def __init__(self, dut) -> None:
        self.dut = dut
        self.rng = random.Random(1)
        self.rise_ps = 0
        self.log: list[Transfer] = []
        self.memory: dict[int, int] = {}
        self.init_polls = 0  # answers with SYS_INIT that are still to come
        self.refuse = -1  # this many acknowledge bits come, then one is missing
        self.pull = False  # the chip pulls sda low
        self.stuck = {"scl": False, "sda": False}
        self.line = {"scl": 1, "sda": 1}
        self.own = {"scl": 0, "sda": 0}  # what the module pulls low
        self.pointer = 0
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
        dut.scl_in.value, dut.sda_in.value = new["scl"], new["sda"]
        if int(dut.rst.value):
            return
        assert not (moved["scl"] and moved["sda"]), "both lines change together"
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

    @staticmethod
    def _least(what: str, time: int, limit: int) -> None:
        assert time >= limit, f"{what}: {time / NS:.0f} ns, needs {limit / NS:.0f} ns"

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


class Rig:
    def __init__(self, dut, seed: int) -> None:
        self.dut = dut
        self.rng = random.Random(seed)
        self.faults: list[int] = []
        self.ready: list[tuple[int, int]] = []
        self.settings: list[tuple[int, ClockRate, int]] = []  # since when

    async def start(self, rate: ClockRate, trim: int = 0, clk_ps: int = CLK_HOST_FAST_PS) -> None:
        dut = self.dut
        self.clk_ps = clk_ps
        dut.rst.value = 1
        dut.scl_in.value = dut.sda_in.value = 1
        self.set(rate, trim)
        start_clock(dut.clk, clk_ps)
        for _ in range(3):
            await FallingEdge(dut.clk)
        self.chip = Chip(dut)
        self.chip.power_up()
        cocotb.start_soon(self._watch_fault())
        cocotb.start_soon(self._watch_ready())
        await self.reset()

    async def reset(self) -> None:
        dut = self.dut
        await FallingEdge(dut.clk)
        dut.rst.value = 1
        for _ in range(3):
            await FallingEdge(dut.clk)
        for name in ("scl_low", "sda_low", "ready", "fault"):
            assert int(getattr(dut, name).value) == 0, f"{name} in reset"
        self.chip.log.clear()
        self.chip.forget()
        self.faults.clear()
        self.ready.clear()
        dut.rst.value = 0

    def set(self, rate: ClockRate | None = None, trim: int | None = None) -> None:
        now = get_sim_time("ps")
        rate = self.rate if rate is None else rate
        trim = self.trim if trim is None else trim
        self.rate, self.trim = rate, trim
        self.settings.append((now, rate, max(-TRIM_LIMIT, min(TRIM_LIMIT, trim))))
        self.dut.run_rate.value, self.dut.run_trim.value = int(rate), trim

    async def _watch_fault(self) -> None:
        while True:
            await RisingEdge(self.dut.fault)
            time = get_sim_time("ps")
            await Timer(1, "ps")
            if not int(self.dut.fault.value):  # two assignments at one clock edge
                continue
            self.faults.append(time)
            await FallingEdge(self.dut.clk)
            await FallingEdge(self.dut.clk)
            if not int(self.dut.rst.value):
                assert not int(self.dut.fault.value), "fault for more than one cycle"
                assert not int(self.dut.ready.value), "ready after a fault"
            self.chip.forget()

    async def _watch_ready(self) -> None:
        while True:
            await ValueChange(self.dut.ready)
            await Timer(1, "ps")
            level = int(self.dut.ready.value)
            if level != (self.ready[-1][1] if self.ready else 0):
                self.ready.append((get_sim_time("ps"), level))

    async def until(self, condition: Callable[[], object], limit_ps: int, what: str) -> None:
        end = get_sim_time("ps") + limit_ps
        while not condition():
            assert get_sim_time("ps") < end, f"no {what} within {limit_ps / US:.0f} us, log: {self.chip.log}"
            await Timer(3 * US, "ps")

    async def until_ready(self, limit_ps: int = 6 * MS) -> None:
        await self.until(lambda: int(self.dut.ready.value), limit_ps, "ready")
        await Timer(10 * US, "ps")  # the stop condition may come after it

    async def quiet(self) -> None:
        """Until nothing happens on the bus any more."""
        chip = self.chip
        await Timer((START_CYCLES + 1) * self.clk_ps, "ps")  # a change may not have begun yet
        await self.until(
            lambda: get_sim_time("ps") - max(chip.t_fall, chip.t_stop, chip.t_start) > 60 * US
            and int(self.dut.ready.value),
            20 * MS, "end of the transfers",
        )

    def check_start(self, polls: int = 1) -> None:
        """The log holds one whole start with the present settings, and nothing else."""
        log = self.chip.log
        assert (log[0].kind, log[0].register) == ("clear", CLEAR_CLOCKS), f"start with {log[0]}"
        reads, writes = log[1 : 1 + polls], log[1 + polls :]
        assert [(t.kind, t.register, len(t.data)) for t in reads] == [("read", 0, 1)] * polls
        self.check_setup(writes)

    def check_setup(self, writes: list[Transfer]) -> None:
        _, rate, trim = self.settings[-1]
        assert all(t.kind == "write" for t in writes), writes
        assert [(t.register, t.data) for t in writes] == setup_writes(rate, trim)
        assert self.ready[-1][1] == 1, "ready went away"
        late = self.ready[-1][0] - writes[-1].end
        # From the last acknowledge bit on, which is less than two periods before the stop
        assert -2 * PERIOD_MIN - US < late < READY_CYCLES * self.clk_ps, f"ready {late / NS} ns after the last write"
        self.check_memory()

    def check_memory(self) -> None:
        _, rate, trim = self.settings[-1]
        want = {}
        for first, data in setup_writes(rate, trim):
            want |= {first + k: value for k, value in enumerate(data)}
        assert self.chip.memory == want


@cocotb.test()
@cocotb.parametrize(
    case=(
        (ClockRate.FS_44K1, 0, CLK_HOST_FAST_PS, 0, "off", 0),
        (ClockRate.FS_48K, -60_000, CLK_HOST_SLOW_PS, 0, "talk", 0),
        (ClockRate.FS_48K, 31_415, CLK_HOST_FAST_PS, 300 * NS, "talk", 7),
        (ClockRate.FS_44K1, 65_535, CLK_HOST_FAST_PS, 250 * NS, "listen", 3),
    )
)
async def start_and_bus_timing(dut, case) -> None:
    """The whole start at both ends of clk, with slow edges, and with a chip that was left inside
    a transfer and pulls sda low. The model of the chip checks the times."""
    rate, trim, clk_ps, rise_ps, mode, bits = case
    rig = Rig(dut, 1)
    await rig.start(rate, trim, clk_ps)
    rig.chip.rise_ps = rise_ps
    if mode != "off":
        rig.chip.leave_inside(mode, bits)
        await Timer(US, "ps")
        await rig.reset()
    await rig.until_ready()
    rig.check_start()
    assert not rig.faults
    rig.chip.log.clear()
    await Timer(500 * US, "ps")
    assert not rig.chip.log and int(dut.ready.value) and len(rig.ready) == 1, "not quiet after the set-up"


@cocotb.test()
async def trims_over_the_whole_range(dut) -> None:
    """One change on an idle bus gives one write that begins in time. Values beyond the limit
    count as the limit."""
    rig = Rig(dut, 2)
    chip = None
    for rate in ClockRate:
        if chip is None:
            await rig.start(rate)
            chip = rig.chip
        else:
            rig.set(rate)
            await Timer(READY_CYCLES * rig.clk_ps, "ps")
        await rig.until_ready()
        trims = [1, 0, -1, 59_999, 60_000, -59_999, -60_000, 0, 65_535, 0, -65_536, 0, 60_001, 0, -60_001]
        trims += [rig.rng.randint(-TRIM_LIMIT, TRIM_LIMIT) for _ in range(8)]
        for trim in trims:
            chip.log.clear()
            await FallingEdge(dut.clk)
            rig.set(trim=trim)
            begin = get_sim_time("ps")
            await rig.until(lambda: chip.log, MS, "write of a new trim")
            await Timer(5 * US, "ps")
            (write,) = chip.log
            want = feedback_registers(rate, rig.settings[-1][2])
            assert (write.kind, write.register, write.data) == ("write", FEEDBACK, want), f"trim {trim}: {write}"
            assert write.begin - begin <= START_CYCLES * rig.clk_ps, "the write began too late"
        assert not rig.faults
        rig.check_memory()
    assert [level for _, level in rig.ready] == [1, 0, 1]


def check_walk(rig: Rig) -> None:
    """The log after changes at any time: only whole set-ups, set-ups that were given up for a
    new one, and trim writes after a whole set-up. Each feedback divider belongs to settings
    that were present at one moment."""
    writes = [t for t in rig.chip.log if t.kind != "clear" and t.kind != "read"]
    assert all(t.kind == "write" for t in writes), [t.kind for t in writes]
    steps = [(register, len(data)) for register, data in setup_writes(ClockRate.FS_48K)]
    fixed = dict(enumerate(setup_writes(ClockRate.FS_48K)))
    changes = [*rig.settings, (get_sim_time("ps"), rig.rate, 0)]

    def settings(begin: int, end: int) -> set[bytes]:
        pairs = zip(changes, changes[1:])
        return {feedback_registers(r, t) for (since, r, t), (until, _, _) in pairs if since <= end and until >= begin}

    step = len(steps)
    begin = 0
    for t in writes:
        if (t.register, t.data) == (3, b"\xff"):
            step, begin = 0, t.begin
        elif step == len(steps):
            assert t.register == FEEDBACK, f"{t} after a set-up"
            begin = t.begin - START_CYCLES * rig.clk_ps
        if t.register == FEEDBACK:
            assert t.data in settings(begin, t.end), f"trims mixed or too old: {t}"
        else:
            assert (t.register, t.data) == fixed[step], f"{t} is not step {step} of the set-up"
        if step < len(steps):
            assert t.register == steps[step][0]
            step += 1
    assert step == len(steps), "the last set-up is not complete"
    rig.check_memory()


@cocotb.test()
async def new_trims_at_any_time(dut) -> None:
    """During transfers and during the set-up. The last value wins."""
    rig = Rig(dut, 3)
    await rig.start(ClockRate.FS_48K, 1000)
    rng = rig.rng
    for _ in range(8):  # during the set-up
        await Timer(rng.randrange(1, 300 * US), "ps")
        rig.set(trim=rng.randint(-TRIM_LIMIT, TRIM_LIMIT))
    await rig.quiet()
    check_walk(rig)
    for _ in range(30):
        rig.chip.log.clear()
        for _ in range(rng.randrange(1, 5)):
            rig.set(trim=rng.choice((rng.randint(-TRIM_LIMIT, TRIM_LIMIT), rig.trim ^ 1, -rig.trim)))
            await Timer(rng.choice((1, rng.randrange(1, 5 * US), rng.randrange(1, 300 * US))), "ps")
        await rig.quiet()
        check_walk(rig)
    assert len(rig.ready) == 1 and not rig.faults


@cocotb.test()
async def new_rates_at_any_time(dut) -> None:
    """ready goes away at once and comes back after a whole set-up for the new rate."""
    rig = Rig(dut, 4)
    await rig.start(ClockRate.FS_44K1, -5000)
    rng = rig.rng
    # While idle, during a trim write, and during the set-up for the rate before
    for case in ("idle", "trim", "setup", "trim", "setup", "setup", "back"):
        if case in ("idle", "trim"):
            await rig.quiet()
            rig.chip.log.clear()
        if case == "trim":
            rig.set(trim=rng.randint(-TRIM_LIMIT, TRIM_LIMIT))
            await Timer(rng.randrange(1, 250 * US), "ps")
        elif case == "setup":
            await Timer(rng.randrange(1, 1200 * US), "ps")
        rig.set(ClockRate(1 - rig.rate))
        if case == "back":
            await Timer(5 * US, "ps")
            rig.set(ClockRate(1 - rig.rate))
        await Timer(READY_CYCLES * rig.clk_ps, "ps")
        assert not int(dut.ready.value), f"{case}: ready for the old rate"
    await rig.quiet()
    check_walk(rig)
    writes = [t for t in rig.chip.log if t.kind == "write"]
    rig.check_setup(writes[-len(setup_writes(rig.rate)) :])
    assert not rig.faults


@cocotb.test()
async def chip_still_starting(dut) -> None:
    """While bit 7 of register 0 is 1, nothing is written, however long it takes. This is no
    fault."""
    rig = Rig(dut, 5)
    await rig.start(ClockRate.FS_48K, 77)
    rig.chip.init_polls = 1 << 30
    await Timer(6 * MS, "ps")
    log = rig.chip.log
    assert {t.kind for t in log} == {"clear", "read"} and sum(t.kind == "read" for t in log) > 3
    assert not rig.faults and not rig.ready
    rig.chip.init_polls = 2
    await rig.until_ready()
    # The 9 clock pulses may come again before each look
    log[1:] = [t for t in log[1:] if t.kind != "clear"]
    rig.check_start(polls=sum(t.kind == "read" for t in log))
    assert [t.data[0] for t in rig.chip.log if t.kind == "read"][-2:] == [IN_INIT, INIT_DONE]


@cocotb.test()
async def no_acknowledge_at_each_byte(dut) -> None:
    """Each of the bytes of a start in turn. The module reports it once, lets go of the lines
    and is not ready."""
    rig = Rig(dut, 6)
    await rig.start(ClockRate.FS_48K, 1)
    chip = rig.chip
    for byte in range(START_ACKS):
        chip.power_up()
        chip.refuse = byte
        await rig.reset()
        await rig.until(lambda: rig.faults, 5 * MS, f"fault after byte {byte}")
        assert chip.refuse == -1, f"a fault before byte {byte}"
        await Timer(20 * US, "ps")
        assert chip.own == {"scl": 0, "sda": 0}, "the lines are not released"
        assert len(rig.faults) == 1 and not rig.ready
        whole = [(t.register, t.data) for t in chip.log if t.kind == "write"]
        assert whole == setup_writes(rig.rate, rig.trim)[: len(whole)]


async def expect_retry(rig: Rig) -> None:
    """After the last fault: the whole start again, at the right time, and then ready."""
    fault = rig.faults[-1]
    chip = rig.chip
    count = len(rig.faults)
    await rig.until(lambda: int(rig.dut.ready.value), RETRY_LIMITS[1] + 6 * MS, "ready after a fault")
    await Timer(10 * US, "ps")
    assert len(rig.faults) == count, "a fault without a reason"
    begin = next(k for k, t in enumerate(chip.log) if t.kind == "clear" and t.register and t.end > fault)
    wait = chip.log[begin].begin - fault
    assert RETRY_LIMITS[0] <= wait <= RETRY_LIMITS[1] + 10 * US, f"start again after {wait / MS:.2f} ms"
    del chip.log[:begin]
    rig.check_start()


@cocotb.test()
async def start_again_after_a_fault(dut) -> None:
    """A missing acknowledge in the set-up and in a trim write, and several faults in a row."""
    rig = Rig(dut, 7)
    await rig.start(ClockRate.FS_44K1, 500)
    rig.chip.refuse = 20
    await rig.until(lambda: rig.faults, 5 * MS, "fault")
    rig.chip.refuse = 0  # the next attempt fails too
    await rig.until(lambda: len(rig.faults) == 2, RETRY_LIMITS[1] + MS, "second fault")
    assert not rig.ready
    rig.set(trim=-600)  # the new start uses the new value
    await expect_retry(rig)
    rig.chip.refuse = rig.rng.randrange(10)
    rig.set(trim=700)
    await rig.until(lambda: len(rig.faults) == 3, MS, "fault in a trim write")
    await expect_retry(rig)
    assert [level for _, level in rig.ready] == [1, 0, 1]


@cocotb.test()
async def slow_clock_line(dut) -> None:
    """scl that stays low for less than 1 ms is waited for, at any bit."""
    rig = Rig(dut, 8)
    await rig.start(ClockRate.FS_48K, 42)
    for _ in range(6):
        await RisingEdge(dut.scl_low)
        await Timer(rig.rng.randrange(1, 200 * US), "ps")
        if not int(dut.scl_low.value):
            await RisingEdge(dut.scl_low)
        rig.chip.hold("scl", True)
        await Timer(rig.rng.choice((3 * US, 50 * US, 900 * US)), "ps")
        rig.chip.hold("scl", False)
    await rig.until_ready(8 * MS)
    assert not rig.faults
    rig.check_start()


@cocotb.test()
@cocotb.parametrize(case=(("scl", "start"), ("scl", "setup"), ("sda", "start"), ("sda", "trim")))
async def line_stuck_low(dut, case: tuple[str, str]) -> None:
    """A fault within the limits, never ready, and a start that works once the line is free."""
    line, moment = case
    rig = Rig(dut, 9)
    await rig.start(ClockRate.FS_48K, 42)
    chip = rig.chip
    if moment == "trim":
        await rig.until_ready()
        chip.log.clear()
        rig.set(trim=43)
    if moment != "start":
        await Timer(rig.rng.randrange(50 * US, 200 * US), "ps")
    own = getattr(dut, f"{line}_low")
    if (line, moment) != ("sda", "start") and not int(own.value):
        await RisingEdge(own)  # hold the line from when the module pulls it low
    chip.hold(line, True)
    begin = get_sim_time("ps")
    await rig.until(lambda: rig.faults, FAULT_LIMITS[1] + 200 * US, "fault")
    if line == "scl":
        assert rig.faults[0] - begin >= FAULT_LIMITS[0], "a fault too early"
    assert not int(dut.ready.value)
    await Timer(100 * US, "ps")
    chip.power_up()
    chip.hold(line, False)
    chip.forget()  # the rising edge that this made is not one of the 9 clock pulses
    await expect_retry(rig)


def test_si5351() -> None:
    run("or25_si5351", __file__)

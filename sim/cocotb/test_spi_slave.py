# SPDX-License-Identifier: Apache-2.0
"""or25_spi_slave. specs/gateware.md section 6.1 and specs/host_interface.md section 2."""

from __future__ import annotations

import random
from collections import deque
from collections.abc import Callable

import cocotb
from cocotb.triggers import FallingEdge, RisingEdge, Timer
from cocotb.utils import get_sim_time
from or25_host import (
    CLK_HOST_FAST_PS,
    CLK_HOST_SLOW_PS,
    READ,
    READ_SAME,
    SCK_MIN_PS,
    WRITE,
    WRITE_SAME,
    SpiHost,
    from_bits,
    start_clock,
    to_bits,
)
from or25_sim import run

CLOCKS_PS = (CLK_HOST_SLOW_PS, CLK_HOST_FAST_PS)
OUTPUTS = ("bus_rd", "bus_wr", "bus_addr", "bus_wdata", "bus_taken")
HEAD_BITS = 16  # command and register number
READ_START = 32  # first data bit of a read
WR_LIMIT = 6  # cycles after the last bit of a word
MIN_REFETCH = 4  # cycles from bus_taken to the next bus_rd
# bus_taken has no limit of its own. But it must come while the word it belongs to is being
# sent, because the next word has to be fetched after it.
TAKEN_LIMIT_PS = 32 * SCK_MIN_PS

Event = tuple[str, int, int]  # rd, wr or taken; register; data


class Bus:
    """The registers behind the port. It answers each bus_rd with a new random word, right before
    the edge that samples it, and has other values on bus_rdata at all other times."""

    def __init__(self, dut, seed: int, answer: Callable[[int], int] | None = None) -> None:
        self.dut = dut
        self.rng = random.Random(seed)
        self.answer = answer or (lambda number: self.rng.getrandbits(32))
        self.on_taken: Callable[[int], None] = lambda number: None
        self.events: list[Event] = []
        self.times: list[int] = []  # ps, of the clock edge that made the event
        self.clk_ps = 0
        self.last_taken = -(10**9)

    def start(self, clk_ps: int) -> None:
        self.clk_ps = clk_ps
        for name in ("bus_rd", "bus_wr", "bus_taken"):
            cocotb.start_soon(self._watch(name))

    async def _watch(self, name: str) -> None:
        dut, begin, middle = self.dut, RisingEdge(getattr(self.dut, name)), FallingEdge(self.dut.clk)
        while True:
            await begin
            time = get_sim_time("ps")
            await middle
            while int(getattr(dut, name).value):  # a second cycle would be a second request
                pulses = int(dut.bus_rd.value) + int(dut.bus_wr.value) + int(dut.bus_taken.value)
                assert pulses == 1, "bus_rd, bus_wr and bus_taken together"
                number = int(dut.bus_addr.value)
                self.times.append(time)
                time += self.clk_ps
                if name == "bus_wr":
                    self.events.append(("wr", number, int(dut.bus_wdata.value)))
                    await middle
                elif name == "bus_taken":
                    self.last_taken = self.times[-1]
                    self.events.append(("taken", number, 0))
                    self.on_taken(number)
                    await middle
                else:
                    cycles = (self.times[-1] - self.last_taken) / self.clk_ps
                    assert cycles > MIN_REFETCH - 0.5, "the next word is fetched too early"
                    await middle
                    word = self.answer(number)
                    dut.bus_rdata.value = word
                    self.events.append(("rd", number, word))
                    await middle
                    dut.bus_rdata.value = self.rng.getrandbits(32)

    def clear(self) -> None:
        self.events.clear()
        self.times.clear()


class Port:
    """The module with its bus, its clock and a host that knows what must happen."""

    def __init__(self, dut, clk_ps: int, seed: int, answer: Callable[[int], int] | None = None) -> None:
        self.dut, self.clk_ps = dut, clk_ps
        self.rng = random.Random(seed)
        self.bus = Bus(dut, seed + 1, answer)
        self.host = SpiHost(dut.spi_cs_n, dut.spi_sck, dut.spi_mosi, dut.spi_miso, sck_ps=SCK_MIN_PS)

    async def start(self) -> None:
        dut = self.dut
        dut.rst.value = 1
        dut.bus_rdata.value = 0
        await Timer(self.rng.randrange(1, self.clk_ps), "ps")
        start_clock(dut.clk, self.clk_ps)
        self.bus.start(self.clk_ps)
        await self.reset(4)

    async def reset(self, cycles: int) -> None:
        self.dut.rst.value = 1
        for _ in range(cycles):
            await FallingEdge(self.dut.clk)
        assert not any(int(getattr(self.dut, name).value) for name in OUTPUTS), "outputs in reset"
        self.dut.rst.value = 0

    async def cycles(self, count: int) -> None:
        await Timer(count * self.clk_ps, "ps")

    async def play(self, command: int, number: int, words: list[int], bits: int | None = None) -> list[int]:
        """Send a transfer, stop it after some bits, and check it. Returns the words that came
        back as a whole. A read uses words only for their number and as data that must not matter."""
        sent = to_bits(command, 8) + to_bits(number, 8)
        if command & ~READ_SAME == READ:
            sent += to_bits(self.rng.getrandbits(16), 16)
        for word in words:
            sent += to_bits(word, 32)
        sent = sent[:bits]
        self.bus.clear()
        received = await self.host.transfer(sent)
        self.check(command, number, sent, received, self.bus.events)
        return [from_bits(received[k : k + 32]) for k in range(READ_START, len(received) - 31, 32)]

    def check(self, command, number, sent, received, events) -> None:
        what = f"command {command:#04x}, register {number}, {len(sent)} bits: {events}"
        step = 0 if command & READ_SAME else 1
        if command in (WRITE, WRITE_SAME):
            words = [from_bits(sent[k : k + 32]) for k in range(HEAD_BITS, len(sent) - 31, 32)]
            assert events == [("wr", (number + step * n) % 256, w) for n, w in enumerate(words)], what
            assert not any(received), "MISO in a write"
        elif command in (READ, READ_SAME):
            taken = max(0, (len(sent) - READ_START + 31) // 32)
            want = [(kind, (number + step * n) % 256) for n in range(taken + 1) for kind in ("rd", "taken")]
            # The fetch of the word after the last one that was begun may be missing
            got = [event[:2] for event in events]
            assert got in (want[: 2 * taken], want[: 2 * taken + 1]), what
            assert taken or len(sent) >= HEAD_BITS or not got, what
            bits = [0] * READ_START
            for kind, _, data in events:
                bits += to_bits(data, 32) if kind == "rd" else []
            assert received == bits[: len(received)], f"{what}: received {received}"
        else:
            assert not events and not any(received), what

    def check_times(self, command: int, first_bit_ps: int) -> None:
        """For transfers at a constant sck. first_bit_ps: time of the first rising edge."""
        words = {"wr": 0, "taken": 0, "rd": 0}
        for (kind, _, _), time in zip(self.bus.events, self.bus.times, strict=True):
            n = words[kind]
            words[kind] += 1
            if kind == "wr":
                last = first_bit_ps + (HEAD_BITS + 32 * n + 31) * self.host.sck_ps
                assert last < time <= last + WR_LIMIT * self.clk_ps, "bus_wr is late"
            elif kind == "taken":
                begin = first_bit_ps + (READ_START + 32 * n) * self.host.sck_ps
                assert begin < time <= begin + TAKEN_LIMIT_PS, "bus_taken at the wrong time"
            else:
                bit = HEAD_BITS - 1 if n == 0 else READ_START + 32 * (n - 1)
                assert time > first_bit_ps + bit * self.host.sck_ps, "bus_rd before its time"


async def random_transfer(port: Port, longest: int, *, timed: bool = False) -> None:
    rng = port.rng
    command = rng.choice((READ, READ_SAME, WRITE, WRITE_SAME))
    number = rng.choice((rng.randrange(256), rng.randrange(250, 256)))
    words = [rng.getrandbits(32) for _ in range(rng.randrange(1, longest + 1))]
    start = get_sim_time("ps")
    await port.play(command, number, words)
    if timed:
        port.check_times(command, start + max(port.host.lead_ps, port.host.sck_ps // 2 + 1))


@cocotb.test()
async def all_commands(dut) -> None:
    """The four commands work, and the 252 others do nothing and read as 0."""
    port = Port(dut, CLK_HOST_FAST_PS, 1)
    await port.start()
    for command in range(256):
        await port.play(command, port.rng.randrange(256), [port.rng.getrandbits(32) | 1 << 31])
        if port.rng.random() < 0.1:
            await port.play(port.rng.choice((READ, WRITE)), 7, [port.rng.getrandbits(32)])


@cocotb.test()
@cocotb.parametrize(clk_ps=CLOCKS_PS)
async def fastest_transfers(dut, clk_ps: int) -> None:
    """25 MHz and all minimum times, against both ends of clk. The transfers have no fixed
    relation to clk, so the phases differ."""
    port = Port(dut, clk_ps, clk_ps)
    await port.start()
    phases = set()
    for _ in range(100):
        phases.add(get_sim_time("ps") % clk_ps * 8 // clk_ps)
        await random_transfer(port, 4, timed=True)
    assert len(phases) == 8


@cocotb.test()
async def bursts_past_register_255(dut) -> None:
    port = Port(dut, CLK_HOST_SLOW_PS, 3)
    await port.start()
    for command in (READ, WRITE, READ_SAME, WRITE_SAME):
        await port.play(command, 200, [port.rng.getrandbits(32) for _ in range(70)])


@cocotb.test()
@cocotb.parametrize(clk_ps=CLOCKS_PS)
async def uneven_clocks(dut, clk_ps: int) -> None:
    """All speeds down to 100 kHz, clocks with random low times, and long stops at any bit."""
    port = Port(dut, clk_ps, clk_ps + 1)
    await port.start()
    rng, host = port.rng, port.host

    async def random_low_time() -> None:
        longest = 2_000_000 if rng.random() < 0.03 else host.sck_ps
        await Timer(rng.randrange(SCK_MIN_PS // 2, longest), "ps")

    for round_number in range(40):
        host.sck_ps = 2 * int(SCK_MIN_PS // 2 * 2 ** rng.uniform(0, 4))
        host.low_time = random_low_time if round_number % 2 else None
        host.lead_ps = rng.randrange(100_000, 400_000)
        host.trail_ps = rng.randrange(20_000, 400_000)
        host.gap_ps = rng.randrange(500_000, 900_000)
        await random_transfer(port, 3, timed=round_number % 2 == 0)
    host.sck_ps, host.low_time = 10_000_000, None
    for command in (READ, WRITE):
        await port.play(command, 255, [rng.getrandbits(32)])


@cocotb.test()
@cocotb.parametrize(clk_ps=CLOCKS_PS)
async def stop_after_every_bit(dut, clk_ps: int) -> None:
    """Whole words count, the rest does not, and the next transfer works. No bit at all is a
    transfer too."""
    port = Port(dut, clk_ps, clk_ps + 2)
    await port.start()
    rng = port.rng
    for command in (READ, READ_SAME, WRITE, WRITE_SAME):
        for bits in range(READ_START + 32 + 3):
            await port.play(command, rng.randrange(256), [rng.getrandbits(32) for _ in range(2)], bits)
            if bits % 3 == 0:  # else the next stopped transfer is the check
                await port.play(rng.choice((READ, WRITE)), rng.randrange(256), [rng.getrandbits(32)])


@cocotb.test()
async def reset_at_any_time(dut) -> None:
    """A transfer during which rst is set or released is ignored from there on. The next one
    works. Only if rst is released before the first edge of spi_sck, the transfer may count."""
    port = Port(dut, CLK_HOST_FAST_PS, 6)
    await port.start()
    rng, host = port.rng, port.host
    before = after = 0
    for _ in range(100):
        command = rng.choice((READ, READ_SAME, WRITE, WRITE_SAME))
        number = rng.randrange(256)
        words = [rng.getrandbits(32) for _ in range(2)]
        sent = to_bits(command, 8) + to_bits(number, 8) + ([0] * 16 if command < WRITE else [])
        for word in words:
            sent += to_bits(word, 32)
        length_ps = host.lead_ps + len(sent) * host.sck_ps + host.trail_ps
        # Half of the resets begin before the transfer and end in it
        begin = rng.randrange(-300_000, length_ps - 200_000)
        end = rng.randrange(max(begin, 0) + 40_000, length_ps - 5 * port.clk_ps)
        port.bus.clear()
        first_edge = get_sim_time("ps") + 400_000 + host.lead_ps
        transfer = cocotb.start_soon(late_transfer(host, sent))
        await Timer(begin + 400_000, "ps")
        await FallingEdge(dut.clk)
        dut.rst.value = 1
        await FallingEdge(dut.clk)
        assert not any(int(getattr(dut, name).value) for name in OUTPUTS)
        await FallingEdge(dut.clk)  # Bus notes a bus_rd one cycle after it
        events = list(port.bus.events)
        port.bus.clear()
        await Timer(max(end - begin - 3 * port.clk_ps, 1), "ps")
        await FallingEdge(dut.clk)
        dut.rst.value = 0
        in_time = get_sim_time("ps") < first_edge
        await transfer
        want = [("wr", w) for w in words] if command >= WRITE else [("rd", 0), ("taken", 0)] * 3
        late = [(kind, data if kind == "wr" else 0) for kind, _, data in port.bus.events]
        assert not late or (in_time and late == want[: len(late)] and len(late) >= 2), (
            f"after a reset in the transfer: {port.bus.events}"
        )
        got = [(kind, data if kind == "wr" else 0) for kind, _, data in events]
        assert got == want[: len(got)]
        before += len(got)
        await random_transfer(port, 2)
        after += 1
    assert before > 25 and after == 100


async def late_transfer(host: SpiHost, sent: list[int]) -> None:
    await Timer(400_000, "ps")
    await host.transfer(sent)


@cocotb.test()
async def pins_between_transfers(dut) -> None:
    """The output enable follows spi_cs_n at once, also in reset. Traffic for another chip on
    the same bus changes nothing."""
    port = Port(dut, CLK_HOST_SLOW_PS, 7)
    dut.rst.value = 1
    for level in (0, 1, 0, 1):
        dut.spi_cs_n.value = level
        await Timer(1, "ns")
        assert int(dut.spi_miso_oe.value) == 1 - level, "spi_miso_oe before the first clock edge"
        await Timer(600, "ns")
    await port.start()
    rng = port.rng
    for _ in range(30):
        port.bus.clear()
        for _ in range(rng.randrange(1, 70)):
            dut.spi_mosi.value = rng.getrandbits(1)
            await Timer(SCK_MIN_PS // 2, "ps")
            dut.spi_sck.value = 1
            await Timer(SCK_MIN_PS // 2, "ps")
            dut.spi_sck.value = 0
            assert int(dut.spi_miso_oe.value) == 0
        await Timer(300, "ns")
        assert not port.bus.events
        transfer = cocotb.start_soon(random_transfer(port, 2))
        for _ in range(5):
            await Timer(150, "ns")
            assert int(dut.spi_miso_oe.value) == 1
        await transfer
        assert int(dut.spi_miso_oe.value) == 0


class Fifo:
    """A record port as seen from the bus: the next word is there 3 cycles after bus_taken, and
    anything before that."""

    NUMBER = 10

    def __init__(self, port: Port) -> None:
        self.words = deque(range(1, 2000))
        self.ready_ps = 0
        self.wait_ps = 3 * port.clk_ps
        port.bus.on_taken = self.taken

    def taken(self, number: int) -> None:
        if number == self.NUMBER:
            assert self.ready()
            self.words.popleft()
            self.ready_ps = get_sim_time("ps") + self.wait_ps

    def ready(self) -> bool:
        return get_sim_time("ps") >= self.ready_ps

    def answer(self, number: int) -> int:
        return self.words[0] if number == self.NUMBER and self.ready() else 0xDEAD0000 | number


@cocotb.test()
@cocotb.parametrize(clk_ps=CLOCKS_PS)
async def fifo_loses_and_repeats_nothing(dut, clk_ps: int) -> None:
    """The host stops at any bit. A word is gone when its first bit was clocked, and only then.
    Bursts over the registers next to the FIFO fetch its word but do not take it."""
    port = Port(dut, clk_ps, 8, answer=lambda number: fifo.answer(number))
    fifo = Fifo(port)
    await port.start()
    rng = port.rng
    next_word = 1
    for round_number in range(100):
        port.host.sck_ps = rng.choice((SCK_MIN_PS, SCK_MIN_PS, 62_500))
        if round_number % 4 == 3:
            begun = rng.randrange(1, 4)  # the last register before the FIFO, the FIFO, or beyond
            got = await port.play(READ, Fifo.NUMBER - 2, [0] * begun)
            assert got == [0xDEAD0008, 0xDEAD0009, next_word][:begun]
            next_word += begun == 3
            continue
        bits = READ_START + rng.choice((32 * rng.randrange(1, 6), rng.randrange(1, 32 * 5)))
        got = await port.play(READ_SAME, Fifo.NUMBER, [0] * 6, bits)
        assert got == list(range(next_word, next_word + len(got)))
        next_word += (bits - READ_START + 31) // 32
        assert fifo.words[0] == next_word


def test_spi_slave() -> None:
    run("or25_spi_slave", __file__)

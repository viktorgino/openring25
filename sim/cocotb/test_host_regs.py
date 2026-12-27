# SPDX-License-Identifier: Apache-2.0
"""or25_host_regs. specs/gateware.md section 6.4, specs/host_interface.md section 3 and
rdl/or25_regs.rdl."""

from __future__ import annotations

import random
import re

import cocotb
from cocotb.triggers import FallingEdge, RisingEdge, Timer
from or25_host import CLK_HOST_FAST_PS, REGISTERS, pack, start_clock
from or25_sim import REPO_ROOT, run

CLK_PS = CLK_HOST_FAST_PS
BY_NUMBER = {r.number: name for name, r in REGISTERS.items()}
EVENTS = tuple(name for name, f in REGISTERS["IRQ_STATUS"].fields.items() if f.lsb < 16)
EVENT_BITS = sum(REGISTERS["IRQ_STATUS"].fields[name].mask for name in EVENTS)

NO_PORTS = ("ID", "VERSION", "SCRATCH", "IRQ_STATUS", "IRQ_ENABLE")
STATUS = ("CORE_STATUS", "CAPTURE_LEVEL", "CAPTURE_DATA", "CONTROL_LEVEL", "CONTROL_DATA", "CLOCK_STATUS")
COUNTERS = ("LOCK_COUNT", "FRAME_ERRORS", "BLOCK_COUNT")
MAPS = ("RX_MAP.LOW", "RX_MAP.HIGH", "TX_MAP.LOW", "TX_MAP.HIGH")  # in the order of map_addr
READ_ONLY = ("ID", "VERSION", *STATUS, *COUNTERS)
SETTINGS = tuple(name for name in REGISTERS if name not in (*NO_PORTS, *STATUS, *COUNTERS))
# Used only inside the module, so it has no port either
INTERNAL = {("CAPTURE_CTRL", "threshold")}

RDL = (REPO_ROOT / "rdl" / "or25_regs.rdl").read_text(encoding="utf-8")
LOCKED = set(re.findall(r"^\s*(\w+)\.(\w+)->swwel = CORE_CTRL\.run;", RDL, re.M))

COUNT_PORTS = {(name, half): f"cnt_{name.lower()}_{half}" for name in COUNTERS for half in ("low", "high")}

# Cycles after a write or an event until ports and registers must show it. The SPI port leaves
# far more time between two accesses.
EFFECT = 4


def port_name(register: str, field: str) -> str:
    return f"{register.lower()}_{field}"


class Block:
    """The module and a copy of what its registers must hold."""

    def __init__(self, dut, seed: int) -> None:
        self.dut = dut
        self.rng = random.Random(seed)
        self.edge = FallingEdge(dut.clk)
        self.held = {name: r.reset for name, r in REGISTERS.items()}
        self.outputs = {
            (name, field): getattr(dut, port_name(name, field))
            for name in SETTINGS
            if name not in MAPS
            for field in REGISTERS[name].fields
            if (name, field) not in INTERNAL
        }
        self.inputs = {
            name: {field: getattr(dut, port_name(name, field)) for field in REGISTERS[name].fields}
            for name in STATUS
        }
        self.events = {name: getattr(dut, f"ev_{name}") for name in EVENTS}
        self.counts = {key: getattr(dut, port) for key, port in COUNT_PORTS.items()}
        self.maps = {name: 0 for name in MAPS}  # what or25_slot_map holds

    async def start(self, configured: bool = False) -> None:
        dut = self.dut
        for handle in (dut.bus_rd, dut.bus_wr, dut.bus_taken, dut.bus_addr, dut.bus_wdata):
            handle.value = 0
        for name in STATUS:
            self.set_status(name, 0)
        for handle in (*self.events.values(), *self.counts.values()):
            handle.value = 0
        dut.rst.value = 1
        start_clock(dut.clk, CLK_PS)
        await self.wait(3)
        assert int(dut.irq_n.value) == 1
        dut.rst.value = 0
        cocotb.start_soon(self.slot_map())
        if not configured:  # the block RAM still holds what the test before this one wrote
            for name in MAPS:
                await self.write(REGISTERS[name].number, 0)

    async def slot_map(self) -> None:
        """What or25_slot_map stores."""
        dut = self.dut
        while True:
            await RisingEdge(dut.clk)
            if int(dut.map_wr.value):
                self.maps[MAPS[int(dut.map_addr.value)]] = int(dut.bus_wdata.value)

    async def wait(self, cycles: int) -> None:
        for _ in range(cycles):
            await self.edge

    def set_status(self, name: str, value: int) -> None:
        for field, handle in self.inputs[name].items():
            handle.value = REGISTERS[name].fields[field].get(value)

    async def read(self, number: int) -> int:
        """The bus of or25_spi_slave: the answer is sampled two edges after bus_rd shows up."""
        dut = self.dut
        dut.bus_rd.value = 1
        dut.bus_addr.value = number
        await self.edge
        dut.bus_rd.value = 0
        dut.bus_addr.value = self.rng.randrange(256)
        await Timer(CLK_PS // 2 - 100, "ps")
        value = int(dut.bus_rdata.value)
        await self.edge
        return value

    async def write(self, number: int, value: int) -> None:
        """Write, and note what the registers must hold after it."""
        dut = self.dut
        dut.bus_wr.value = 1
        dut.bus_addr.value = number
        dut.bus_wdata.value = value
        await self.edge
        dut.bus_wr.value = 0
        dut.bus_addr.value = self.rng.randrange(256)
        dut.bus_wdata.value = self.rng.getrandbits(32)
        name = BY_NUMBER.get(number)
        if name == "IRQ_STATUS":
            self.held[name] &= ~value
        elif name and name not in READ_ONLY:
            running = self.held["CORE_CTRL"] & 1
            for field, f in REGISTERS[name].fields.items():
                if not (running and (name, field) in LOCKED):
                    self.held[name] = self.held[name] & ~f.mask | value & f.mask
        await self.wait(EFFECT)

    async def check_registers(self, what: object = "", numbers=None) -> None:
        for number in sorted(BY_NUMBER) if numbers is None else numbers:
            name = BY_NUMBER.get(number)
            want = self.held[name] if name else 0
            got = await self.read(number)
            assert got == want, f"{what}: register {number} ({name}) reads {got:#x}, not {want:#x}"

    def check_ports(self, what: object = "") -> None:
        for (name, field), handle in self.outputs.items():
            want = REGISTERS[name].fields[field].get(self.held[name])
            assert int(handle.value) == want, f"{what}: port of {name}.{field}"
        for name in MAPS:
            assert self.maps[name] == self.held[name], f"{what}: {name} in or25_slot_map"


@cocotb.test()
async def reset_values(dut) -> None:
    """After power-on, and again after everything was changed. All 256 numbers are read. The slot
    maps are in block RAM, which a reset does not change."""
    block = Block(dut, 1)
    await block.start(configured=True)
    block.check_ports("reset")
    await block.check_registers("reset", range(256))
    assert block.held["ID"] == int.from_bytes(b"OR25", "big") and block.held["VERSION"] >> 16 == 1
    for name in SETTINGS[::-1]:
        await block.write(REGISTERS[name].number, ~block.held[name] & 0xFFFFFFFF)
    for handle in (*block.events.values(), *block.counts.values()):
        handle.value = 1
    await block.wait(1)
    for handle in (*block.events.values(), *block.counts.values()):
        handle.value = 0
    dut.rst.value = 1
    await block.wait(2)
    dut.rst.value = 0
    block.held = {name: block.held[name] if name in MAPS else r.reset for name, r in REGISTERS.items()}
    block.check_ports("second reset")
    await block.check_registers("second reset")


@cocotb.test()
async def every_field(dut) -> None:
    """Each bit of each register alone, then random values. Writes change nothing else."""
    block = Block(dut, 2)
    await block.start()
    rng = block.rng
    writable = [name for name in REGISTERS if name not in READ_ONLY and name != "IRQ_STATUS"]
    for name in writable:
        number = REGISTERS[name].number
        for bit in range(32):
            if (name, bit) != ("CORE_CTRL", 0):  # that is run, and has a test of its own
                await block.write(number, 1 << bit)
                await block.check_registers(f"{name} bit {bit}", [number])
                block.check_ports(f"{name} bit {bit}")
        await block.write(number, REGISTERS[name].reset)
    for _ in range(4):
        for name in rng.sample(writable, len(writable)):
            await block.write(REGISTERS[name].number, rng.getrandbits(32) & ~(name == "CORE_CTRL"))
        block.check_ports("random values")
        await block.check_registers("random values")


@cocotb.test()
async def unused_numbers_and_read_only_registers(dut) -> None:
    """Writes there change nothing. Register 64 must not be register 0 again."""
    block = Block(dut, 3)
    await block.start()
    for name in SETTINGS:
        if name != "CORE_CTRL":
            await block.write(REGISTERS[name].number, block.rng.getrandbits(32))
    for number in range(256):
        name = BY_NUMBER.get(number)
        if name is None or name in READ_ONLY:
            await block.write(number, 0xFFFFFFFF)
    block.check_ports("unused numbers")
    await block.check_registers("unused numbers", range(256))


@cocotb.test()
async def write_lock(dut) -> None:
    """While run = 1 the cfg_ settings stay, and all others can change."""
    block = Block(dut, 4)
    await block.start()
    rng = block.rng
    assert len(LOCKED) == 24
    for _ in range(5):
        for name in SETTINGS:
            await block.write(REGISTERS[name].number, rng.getrandbits(32) & ~(name == "CORE_CTRL"))
        # The write that sets run also changes the other fields of its register
        await block.write(REGISTERS["CORE_CTRL"].number, rng.getrandbits(32) | 1)
        for name in rng.sample(SETTINGS, len(SETTINGS)):
            await block.write(REGISTERS[name].number, rng.getrandbits(32) | (name == "CORE_CTRL"))
        block.check_ports("run = 1")
        await block.check_registers("run = 1")
        await block.write(REGISTERS["CORE_CTRL"].number, rng.getrandbits(32) & ~1)
        block.check_ports("run = 0")


@cocotb.test()
async def status_inputs(dut) -> None:
    """Every input, one bit at a time, and values that change in each cycle: all fields of a
    register must come from the same cycle."""
    block = Block(dut, 5)
    await block.start()
    rng = block.rng
    for name in STATUS:
        register = REGISTERS[name]
        for bit in range(32):
            value = 1 << bit & register.mask
            block.set_status(name, value)
            await block.wait(1)
            assert await block.read(register.number) == value, f"{name} bit {bit}"
        for _ in range(25):
            recent = []
            for cycle in range(rng.randrange(3, 6)):
                recent.append(rng.getrandbits(32) & register.mask)
                block.set_status(name, recent[-1])
                await block.edge
            read = cocotb.start_soon(block.read(register.number))
            for cycle in range(2):
                recent.append(rng.getrandbits(32) & register.mask)
                block.set_status(name, recent[-1])
                await block.edge
            assert await read in recent[-3:], f"{name} is not the value of one cycle"
        block.set_status(name, 0)


@cocotb.test()
async def events_and_their_clearing(dut) -> None:
    """An event sets its bit alone. Writing a 1 clears it, unless an event comes in the same
    cycle or later."""
    block = Block(dut, 6)
    await block.start()
    rng = block.rng
    number = REGISTERS["IRQ_STATUS"].number
    fields = REGISTERS["IRQ_STATUS"].fields

    async def pulse(name: str) -> None:
        block.events[name].value = 1
        await block.edge
        block.events[name].value = 0
        block.held["IRQ_STATUS"] |= fields[name].mask

    for name in EVENTS:
        await pulse(name)
        await block.wait(EFFECT)
        await block.check_registers(name, [number])
    await block.write(number, 0)
    await block.check_registers("a write of 0", [number])
    for name in EVENTS:
        await block.write(number, fields[name].mask | 0xFFFFFF80)
        await block.check_registers(f"{name} cleared", [number])
    for _ in range(12):
        for name in rng.sample(EVENTS, 3):
            await pulse(name)
        await block.wait(EFFECT)
        await block.write(number, rng.getrandbits(32))
        await block.check_registers("random", [number])

    for name in EVENTS:
        mask = fields[name].mask
        # The last write clears all bits but this one. It must not hide the event either.
        for offset, value in ((-EFFECT, mask), (0, mask), (1, mask), (2, mask), (3, mask), (0, ~mask)):
            await pulse(name)
            await block.wait(EFFECT)
            if value != mask:
                await block.write(number, mask)
            write = cocotb.start_soon(_delayed(block, EFFECT, number, value & 0xFFFFFFFF))
            await block.wait(EFFECT + offset)
            await pulse(name)
            await write
            await block.wait(EFFECT)
            got = await block.read(number) & mask
            assert got == (mask if offset >= 0 else 0), (
                f"{name} {offset} cycles after a write of {value & EVENT_BITS:#x}"
            )
            block.held["IRQ_STATUS"] |= mask
            await block.write(number, mask)


async def _delayed(block: Block, cycles: int, number: int, value: int) -> None:
    await block.wait(cycles)
    await block.write(number, value)


@cocotb.test()
async def interrupt_and_conditions(dut) -> None:
    """Random levels, limits, events and enables. irq_n and the condition bits follow."""
    block = Block(dut, 7)
    await block.start()
    rng = block.rng
    fields = REGISTERS["IRQ_STATUS"].fields
    alone = set()  # bits that pulled irq_n low without another one
    for _ in range(250):
        threshold = rng.choice((0, 1, 5, 4096, 0x7FFF, rng.getrandbits(15)))
        level = rng.choice((0, 1, 0x7FFF, max(threshold - 1, 0), threshold, min(threshold + 1, 0x7FFF)))
        control = rng.choice((0, 0, 1, 512, rng.getrandbits(10)))
        await block.write(REGISTERS["CAPTURE_CTRL"].number, pack("CAPTURE_CTRL", threshold=threshold))
        block.set_status("CAPTURE_LEVEL", level)
        block.set_status("CONTROL_LEVEL", control)
        if rng.random() < 0.5:
            name = rng.choice(EVENTS)
            block.events[name].value = 1
            await block.edge
            block.events[name].value = 0
            block.held["IRQ_STATUS"] |= fields[name].mask
        clear = rng.getrandbits(32) & rng.getrandbits(32) & rng.getrandbits(32)
        await block.write(REGISTERS["IRQ_STATUS"].number, clear)
        single = rng.choice(tuple(fields.values())).mask
        enable = rng.choice((0, single, single, rng.getrandbits(18)))
        await block.write(REGISTERS["IRQ_ENABLE"].number, enable)
        await block.wait(EFFECT)
        block.held["IRQ_STATUS"] &= EVENT_BITS
        block.held["IRQ_STATUS"] |= fields["capture_ready"].mask * (level != 0 and level >= threshold)
        block.held["IRQ_STATUS"] |= fields["control_ready"].mask * (control != 0)
        reason = block.held["IRQ_STATUS"] & block.held["IRQ_ENABLE"]
        assert int(dut.irq_n.value) == (reason == 0), f"irq_n with {reason:#x}"
        block.held["CAPTURE_LEVEL"], block.held["CONTROL_LEVEL"] = level, control
        await block.check_registers("conditions", [REGISTERS["IRQ_STATUS"].number])
        alone |= {name for name, f in fields.items() if reason == f.mask}
    assert alone == set(fields), f"only {alone} were seen alone"


@cocotb.test()
async def each_bus_taken_is_passed_on(dut) -> None:
    """One pulse of the right port, one cycle later at most, because the FIFO behind it needs
    three more before the next bus_rd."""
    block = Block(dut, 8)
    await block.start()
    ports = {REGISTERS["CAPTURE_DATA"].number: dut.capture_taken, REGISTERS["CONTROL_DATA"].number: dut.control_taken}
    for number in [*range(256), *(block.rng.choice(tuple(ports)) for _ in range(20))]:
        dut.bus_taken.value = 1
        dut.bus_addr.value = number
        await Timer(1, "ns")
        pulses = {n: [int(p.value)] for n, p in ports.items()}  # at the edge that samples bus_taken
        await block.edge
        dut.bus_taken.value = 0
        for n, p in ports.items():
            pulses[n].append(int(p.value))
        for _ in range(3):
            await block.edge
            for n, p in ports.items():
                pulses[n].append(int(p.value))
        for n, row in pulses.items():
            assert row[2:] == [0, 0, 0] and sum(row[:2]) == (n == number), f"register {number}: {row}"


def storage_of(dut):
    """All registers of the generated block in one vector. Counting to 65536 pulse by pulse takes
    a minute, so the test of the counters sets their values here."""
    found = [child.field_storage for child in dut if hasattr(child, "field_storage")]
    assert len(found) == 1, "or25_host_regs must contain the generated block or25_regs"
    return found[0]


@cocotb.test()
async def counters_wrap_and_stay(dut) -> None:
    """Each pulse counts up one counter by 1, also past 65535, and run does not matter."""
    block = Block(dut, 9)
    await block.start()
    rng = block.rng
    storage = storage_of(dut)
    numbers = [REGISTERS[name].number for name in COUNTERS]

    async def pulse(key: tuple[str, str], times: int) -> None:
        name, half = key
        f = REGISTERS[name].fields[half]
        for _ in range(times):
            block.counts[key].value = 1
            await block.edge
            block.counts[key].value = 0
            await block.wait(rng.randrange(1, 3))
            count = (f.get(block.held[name]) + 1) % 65536
            block.held[name] = block.held[name] & ~f.mask | count << f.lsb

    position = {}  # of bit 0 of each counter in the vector
    for key in block.counts:
        before = storage.value.to_unsigned()
        await pulse(key, 1)
        await block.wait(EFFECT)
        change = before ^ storage.value.to_unsigned()
        assert change.bit_count() == 1
        position[key] = change.bit_length() - 1
        await block.check_registers(f"first pulse of {key}", numbers)

    for start in (0x00FE, 0x7FFF, 0xFFFD, 0xFFFF):
        for running in (1, 0):
            await block.write(REGISTERS["CORE_CTRL"].number, running)
            vector = storage.value.to_unsigned()
            for name, half in block.counts:
                f = REGISTERS[name].fields[half]
                vector &= ~(0xFFFF << position[name, half])
                vector |= start << position[name, half]
                block.held[name] = block.held[name] & ~f.mask | start << f.lsb
            storage.value = vector
            await block.edge
            await block.check_registers("before the pulses", numbers)
            for key in rng.sample(tuple(block.counts), len(block.counts)):
                await pulse(key, rng.randrange(1, 5))
                await block.wait(EFFECT)
                await block.check_registers(f"pulses of {key} from {start:#x}", numbers)
            for number in numbers:
                await block.write(number, rng.getrandbits(32))
            await block.write(REGISTERS["CORE_CTRL"].number, 1 - running)
            await block.check_registers("after a change of run")

    # All at once
    for handle in block.counts.values():
        handle.value = 1
    await block.edge
    for (name, half), handle in block.counts.items():
        handle.value = 0
        f = REGISTERS[name].fields[half]
        count = (f.get(block.held[name]) + 1) % 65536
        block.held[name] = block.held[name] & ~f.mask | count << f.lsb
    await block.wait(EFFECT)
    await block.check_registers("all at once")


def test_host_regs() -> None:
    run("or25_host_regs", __file__)

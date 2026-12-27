# SPDX-License-Identifier: Apache-2.0
"""The host side of the SPI port, specs/host_interface.md, for tests of single modules and of the
whole top level.

    host = SpiHost(dut.hspi_cs_n, dut.hspi_sck, dut.hspi_mosi, dut.hspi_miso)
    await host.write("CORE_CTRL", pack("CORE_CTRL", run=1, role=2))
    status = unpack("CORE_STATUS", await host.read("CORE_STATUS"))

Register numbers, fields and reset values come from the generated header of the drivers.
"""

from __future__ import annotations

import pathlib
import re
from collections.abc import Callable, Coroutine, Sequence
from dataclasses import dataclass, field, replace

from cocotb.clock import Clock
from cocotb.triggers import Timer

HEADER = pathlib.Path(__file__).resolve().parents[2] / "sw" / "include" / "openring25" / "regs.h"

# clk_host at both ends of its range, specs/host_interface.md section 1. Even, for cocotb's Clock.
CLK_HOST_SLOW_PS = 52_084  # 19.2 MHz
CLK_HOST_FAST_PS = 34_722  # 28.8 MHz

READ, READ_SAME, WRITE, WRITE_SAME = 0x00, 0x40, 0x80, 0xC0

# Limits of specs/host_interface.md section 2
SCK_MIN_PS = 40_000
LEAD_MIN_PS = 100_000
TRAIL_MIN_PS = 20_000
GAP_MIN_PS = 500_000


def start_clock(handle, period_ps: int) -> Clock:
    """The clock in C. It is several times faster than the one in Python, which is the default
    with Icarus Verilog. Inputs must change at other times than the rising edge."""
    clock = Clock(handle, period_ps, "ps", impl="gpi")
    clock.start()
    return clock


@dataclass(frozen=True)
class Field:
    lsb: int
    width: int
    reset: int

    @property
    def mask(self) -> int:
        return ((1 << self.width) - 1) << self.lsb

    def get(self, value: int) -> int:
        return (value & self.mask) >> self.lsb


@dataclass
class Register:
    number: int
    fields: dict[str, Field] = field(default_factory=dict)

    @property
    def mask(self) -> int:
        return sum(f.mask for f in self.fields.values())

    @property
    def reset(self) -> int:
        return sum(f.reset << f.lsb for f in self.fields.values())


def _registers(text: str) -> dict[str, Register]:
    """Read names like CORE_CTRL and RX_MAP.LOW, with lower-case field names."""
    structs = dict(
        (name, body) for body, name in re.findall(r"typedef struct[^{]*\{(.*?)\} (\w+);", text, re.S)
    )

    def walk(struct: str, prefix: str, address: int) -> int:
        for kind, name, size in re.findall(r"^\s*(\w+) (\w+)(?:\[(\w+)\])?;", structs[struct], re.M):
            if kind == "uint32_t":
                found[prefix + name] = Register(address // 4)
                address += 4
            elif kind == "uint8_t":
                address += int(size, 0)
            else:
                address = walk(kind, f"{prefix}{name}.", address)
        return address

    found: dict[str, Register] = {}
    size = walk("or25_regs_t", "", 0)
    assert f"sizeof(or25_regs_t) == {size:#x}" in text, "the layout was not understood"
    lines = re.findall(
        r"^// reg - or25_regs\.(\S+)$|^#define \w+__(\w+)_(bm|bp|bw|reset) (\w+)$", text, re.M
    )
    fields: dict[str, Field] = {}
    lsb = 0
    for name, field_name, what, value in lines:
        if name:
            fields = found[name].fields
        elif what == "bp":
            lsb = int(value, 0)
        elif what == "bw":
            fields[field_name.lower()] = Field(lsb, int(value, 0), 0)
        elif what == "reset":  # comes last, and is missing where hardware drives the field
            fields[field_name.lower()] = replace(fields[field_name.lower()], reset=int(value, 0))
    assert all(r.fields for r in found.values()), "a register without fields"
    return found


REGISTERS = _registers(HEADER.read_text(encoding="utf-8"))


def pack(name: str, **fields: int) -> int:
    """Value of a register. Fields that are not given have their reset value."""
    register = REGISTERS[name]
    value = register.reset
    for field_name, number in fields.items():
        f = register.fields[field_name]
        assert 0 <= number < 1 << f.width, f"{name}.{field_name} = {number}"
        value = value & ~f.mask | number << f.lsb
    return value


def unpack(name: str, value: int) -> dict[str, int]:
    return {field_name: f.get(value) for field_name, f in REGISTERS[name].fields.items()}


def to_bits(value: int, width: int) -> list[int]:
    """Bits in the order on the wire, the most significant one first."""
    return [value >> k & 1 for k in range(width - 1, -1, -1)]


def from_bits(bits: Sequence[int]) -> int:
    value = 0
    for bit in bits:
        value = value << 1 | bit
    return value


class SpiHost:
    """SPI mode 0. The times are in ps and can be changed between two transfers.

    It leaves the pins in the state between two transfers, with the minimum gap over.
    """

    def __init__(self, cs_n, sck, mosi, miso, *, sck_ps: int = 80_000) -> None:
        self.cs_n, self.sck, self.mosi, self.miso = cs_n, sck, mosi, miso
        self.sck_ps = sck_ps
        self.lead_ps, self.trail_ps, self.gap_ps = LEAD_MIN_PS, TRAIL_MIN_PS, GAP_MIN_PS
        # For an uneven clock: a coroutine function that waits while sck is low before a bit
        self.low_time: Callable[[], Coroutine[None, None, None]] | None = None
        cs_n.value = 1
        sck.value = 0
        mosi.value = 0

    async def transfer(self, sent: Sequence[int]) -> list[int]:
        """Send bits and return the bits received. Any number of bits, also none.

        MISO may change only with the falling edge of sck. So it must be the same right before
        both edges, and a host may sample at either time.
        """
        assert self.sck_ps >= SCK_MIN_PS and self.lead_ps >= LEAD_MIN_PS
        assert self.trail_ps >= TRAIL_MIN_PS and self.gap_ps >= GAP_MIN_PS
        received = []
        half = Timer(self.sck_ps // 2, "ps")
        level = None
        self.cs_n.value = 0
        await Timer(max(self.lead_ps - self.sck_ps // 2, 1), "ps")
        for bit in sent:
            if bit != level:
                self.mosi.value = level = bit
            await (self.low_time() if self.low_time else half)
            early = str(self.miso.value)
            self.sck.value = 1
            await half
            late = str(self.miso.value)
            assert early == late and late in "01", (
                f"MISO in bit {len(received)}: {early} at the rising edge, {late} at the falling edge"
            )
            received.append(int(late))
            self.sck.value = 0
        await Timer(self.trail_ps, "ps")
        self.cs_n.value = 1
        await Timer(self.gap_ps, "ps")
        return received

    async def read_words(self, number: int, count: int, *, same: bool = False) -> list[int]:
        """Read from register number on, or the same register again and again."""
        head = to_bits(READ_SAME if same else READ, 8) + to_bits(number, 8)
        bits = await self.transfer(head + [0] * (16 + 32 * count))
        assert not any(bits[:32]), "MISO is not 0 before the data"
        return [from_bits(bits[k : k + 32]) for k in range(32, len(bits), 32)]

    async def write_words(self, number: int, words: Sequence[int], *, same: bool = False) -> None:
        bits = to_bits(WRITE_SAME if same else WRITE, 8) + to_bits(number, 8)
        for word in words:
            bits += to_bits(word, 32)
        assert not any(await self.transfer(bits)), "MISO is not 0 in a write"

    async def read(self, name: str) -> int:
        return (await self.read_words(REGISTERS[name].number, 1))[0]

    async def write(self, name: str, value: int) -> None:
        await self.write_words(REGISTERS[name].number, [value])

    async def modify(self, name: str, **fields: int) -> None:
        """Change some fields of a register and keep the others."""
        await self.write(name, pack(name, **(unpack(name, await self.read(name)) | fields)))

    async def read_fifo(self, name: str) -> list[int]:
        """Read all words of CAPTURE or CONTROL that the level promises."""
        level = unpack(f"{name}_LEVEL", await self.read(f"{name}_LEVEL"))["words"]
        return await self.read_words(REGISTERS[f"{name}_DATA"].number, level, same=True) if level else []

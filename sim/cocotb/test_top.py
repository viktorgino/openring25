# SPDX-License-Identifier: Apache-2.0
"""or25_top at its pins, specs/gateware.md section 3, with the simulation model of the PLL."""

from __future__ import annotations

import random
from collections.abc import Iterable
from itertools import groupby

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import Timer, ValueChange
from or25_sim import run
from or25_stim import (
    PRE_ALT,
    PRE_BLOCK,
    PRE_FRAME,
    encode_frames,
    random_frame,
    received_samples,
)

from or25_ref import FRAME_UIS, bmc_encode_bits

# One sample is an eighth of the reference period (512 fs at 48 kHz), so 1 ps resolution fits
SAMPLE_PS = 5086
REF_PS = 8 * SAMPLE_PS
FRAME_PS = 4 * FRAME_UIS * SAMPLE_PS

# The contract gives no times for the LEDs. These limits are generous choices of this test.
GREEN_ON_FRAMES = 8
GREEN_OFF_FRAMES = 100

# Pins that never change until their parts of the gateware exist
CONSTANT = {
    "fot_tx": "0",
    "i2c_scl": "Z",
    "i2c_sda": "Z",
    "hspi_miso": "Z",
    "hspi_irq_n": "1",
    "uart_tx": "1",
    "i2s_mclk": "0",
    "i2s_bclk": "0",
    "i2s_lrclk": "0",
    "i2s_sdout": "0",
}
QUIET = {
    "fot_rx": 0,
    "fot_rx_status": 1,  # high: no light
    "hspi_cs_n": 1,
    "hspi_sck": 0,
    "hspi_mosi": 0,
    "i2s_sdin": 0,
    "uart_rx": 1,
}
ON, OFF = "0", "1"  # the LEDs light at 0


class Watch:
    """Notes every change of some pins, however short."""

    def __init__(self, dut, names: Iterable[str]) -> None:
        self.changes: list[str] = []
        self.tasks = [cocotb.start_soon(self._watch(name, getattr(dut, name))) for name in names]

    async def _watch(self, name: str, pin) -> None:
        edge = ValueChange(pin)
        while True:
            await edge
            self.changes.append(f"{name} = {pin.value}")

    def stop(self) -> None:
        for task in self.tasks:
            task.cancel()
        assert not self.changes, f"unexpected changes: {self.changes[:5]}"


async def start(dut, *, clock: bool = True, watch: Iterable[str] = CONSTANT) -> Watch:
    """Quiet inputs, and the reference clock unless clock is False. Checks the constant pins."""
    for name, value in QUIET.items():
        getattr(dut, name).value = value
    if clock:
        Clock(dut.clk_ref, REF_PS, "ps").start()
    else:
        dut.clk_ref.value = 0
    # Changes of fot_rx now lie in the middle between two samples
    await Timer(SAMPLE_PS // 2, "ps")
    levels = {name: str(getattr(dut, name).value) for name in CONSTANT}
    assert levels == CONSTANT
    return Watch(dut, watch)


async def light(dut, samples: Iterable[int]) -> None:
    """Play samples on the receiver pin."""
    dut.fot_rx_status.value = 0
    for level, group in groupby(samples):
        dut.fot_rx.value = level
        await Timer(SAMPLE_PS * len(list(group)), "ps")


async def dark(dut, frames: int) -> None:
    dut.fot_rx_status.value = 1
    dut.fot_rx.value = 0
    await Timer(frames * FRAME_PS, "ps")


def frame_samples(seed: int, frames: int, **signal: float) -> list[int]:
    quads = received_samples(random.Random(seed), frames, **signal)
    return [sample for quad in quads for sample in quad]


async def expect_green_on(dut, seed: int, **signal: float) -> None:
    """Play frames. The LED must go on soon and then stay on without a flicker."""
    await light(dut, frame_samples(seed, GREEN_ON_FRAMES, **signal))
    assert str(dut.led_green_n.value) == ON, "green LED is off while frames arrive"
    steady = Watch(dut, ["led_green_n"])
    await light(dut, frame_samples(seed + 1, 8, **signal))
    steady.stop()


async def expect_green_off(dut) -> None:
    for _ in range(GREEN_OFF_FRAMES):
        await dark(dut, 1)
        if str(dut.led_green_n.value) == OFF:
            return
    raise AssertionError("green LED stays on without preambles")


@cocotb.test()
async def dead_clock(dut) -> None:
    """Must run first: before the first clock edge, nothing may depend on a reset."""
    constant = await start(dut, clock=False)
    leds = Watch(dut, ["led_green_n", "led_red_n"])
    rng = random.Random(1)
    for _ in range(300):
        name = rng.choice(sorted(QUIET))
        getattr(dut, name).value = rng.getrandbits(1)
        await Timer(rng.randint(5, 100), "ns")
        assert (str(dut.led_green_n.value), str(dut.led_red_n.value)) == (OFF, OFF)
    leds.stop()
    constant.stop()


@cocotb.test()
async def reception(dut) -> None:
    """Dark, frames, dark, and signals that contain no preamble."""
    constant = await start(dut)
    green = Watch(dut, ["led_green_n"])
    await dark(dut, 4)
    assert str(dut.led_red_n.value) == ON, "red LED is off without light"
    # Valid data bits without a single preamble: light, but no frames
    bits = random.Random(2).choices((0, 1), k=8 * 512)
    uis, _ = bmc_encode_bits(bits, 0)
    await light(dut, [ui for ui in uis for _ in range(4)])
    assert str(dut.led_red_n.value) == OFF, "red LED is on with light"
    await light(dut, [1] * 4000)
    assert str(dut.led_green_n.value) == OFF
    green.stop()
    for seed, ppm in ((10, 0.0), (20, 1100.0), (30, -1100.0)):
        await expect_green_on(
            dut, seed, ppm_offset=ppm, initial_phase_ui=0.3, dcd_ui=0.1, jitter_pp=0.05
        )
        assert str(dut.led_red_n.value) == OFF
        if not ppm:
            await expect_green_off(dut)
            assert str(dut.led_red_n.value) == ON
    constant.stop()


@cocotb.test()
async def each_preamble_lights_the_green_led(dut) -> None:
    constant = await start(dut)
    rng = random.Random(5)
    for pre_type in (PRE_BLOCK, PRE_FRAME, PRE_ALT):
        uis = encode_frames([random_frame(rng, pre_type) for _ in range(GREEN_ON_FRAMES)])
        await light(dut, [ui for ui in uis for _ in range(4)])
        assert str(dut.led_green_n.value) == ON, f"off with preambles of type {pre_type}"
        await expect_green_off(dut)
    constant.stop()


@cocotb.test()
async def rx_test_repeats_the_samples(dut) -> None:
    constant = await start(dut)
    await dark(dut, 1)
    dut.fot_rx_status.value = 0
    rng = random.Random(3)
    # Single samples of both levels far apart as well, not only random ones
    sent = rng.choices((0, 1), k=3000) + ([0] * 37 + [1]) * 8 + ([1] * 37 + [0]) * 8
    got = []
    for level in sent:
        dut.fot_rx.value = level
        await Timer(SAMPLE_PS, "ps")
        got.append(str(dut.rx_test.value))
    longest = 32
    delays = [
        d for d in range(longest + 1)
        if got[longest:] == [str(level) for level in sent[longest - d : len(sent) - d]]
    ]
    assert len(delays) == 1, f"rx_test is not a delayed copy of fot_rx, delays that fit: {delays}"
    constant.stop()


@cocotb.test()
async def never_transmits(dut) -> None:
    """No activity on the inputs lights the transmitter or moves another unused pin."""
    constant = await start(dut, watch=set(CONSTANT) - {"i2c_scl", "i2c_sda"})

    async def toggle(name: str, levels: tuple, seed: int) -> None:
        rng = random.Random(seed)
        pin = getattr(dut, name)
        while True:
            longest = rng.choice((30, 300, 5000))
            for _ in range(rng.randint(1, 60)):
                pin.value = rng.choice(levels)
                await Timer(rng.randint(5, longest), "ns")

    # Another device may pull the released I2C lines low, so they are not watched here
    lines = ("i2c_scl", "i2c_sda")
    for seed, name in enumerate(sorted(set(QUIET) - {"fot_rx"})):
        cocotb.start_soon(toggle(name, (0, 1), seed))
    pulls = [cocotb.start_soon(toggle(name, (0, "Z"), 20 + k)) for k, name in enumerate(lines)]
    for seed in range(3):
        for level, group in groupby(frame_samples(40 + seed, 4, ppm_offset=500.0)):
            dut.fot_rx.value = level
            await Timer(SAMPLE_PS * len(list(group)), "ps")
        for level in random.Random(seed).choices((0, 1), k=8000):
            dut.fot_rx.value = level
            await Timer(SAMPLE_PS, "ps")
    constant.stop()
    for task, name in zip(pulls, lines):
        task.cancel()
        getattr(dut, name).value = "Z"
    await Timer(1, "ns")
    assert [str(getattr(dut, name).value) for name in lines] == ["Z", "Z"], "a line is held low"


@cocotb.test()
async def lost_reference(dut) -> None:
    """The reference stops and comes back. The reset must bring reception back every time."""
    constant = await start(dut, clock=False)
    for seed in (50, 60):
        clock = Clock(dut.clk_ref, REF_PS, "ps")
        clock.start()
        await expect_green_on(dut, seed, initial_phase_ui=0.6)
        clock.stop()
        await Timer(5, "us")
        assert str(dut.fot_tx.value) == "0"
    constant.stop()


@cocotb.test()
async def leds_go_off_without_a_reference(dut) -> None:
    """Both LEDs are on only under conditions that need a running PLL."""
    constant = await start(dut, clock=False)
    for with_light in (True, False):
        clock = Clock(dut.clk_ref, REF_PS, "ps")
        clock.start()
        if with_light:
            await expect_green_on(dut, 70)
        else:
            await expect_green_off(dut)
            assert str(dut.led_red_n.value) == ON
        clock.stop()
        await Timer(5, "us")
        assert (str(dut.led_green_n.value), str(dut.led_red_n.value)) == (OFF, OFF), (
            f"an LED is on without a clock, light was {'on' if with_light else 'off'} before"
        )
    constant.stop()


def test_top() -> None:
    run("or25_top", __file__)


def test_top_netlist() -> None:
    """The same tests on the synthesized design, because synthesis can change what a pin does."""
    run("or25_top", __file__, netlist=True)

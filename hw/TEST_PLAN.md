<!-- SPDX-License-Identifier: CERN-OHL-S-2.0 -->
# Test Plan for the First Boards

This plan leads from the bare board to a ring of two boards, and then to listening on a real ring. Do the parts in order, and go on only when a part has passed. Copy this file for each board and fill in the `Result` column.

Nobody has done these steps yet, because no board has been built. If a step does not work as written, correct this file.

## Safety

- **Never let a board send on a ring with other devices.** Use only the image `or25_tx0.bin` there. It has no transmitter at all.
- **Do not look into the transmitter or into the end of a lit fibre.** Hold white paper in front of it: the light is red and easy to see.
- **Never feed J2 pin 6** while the add-on is plugged into the iCESugar.
- **Plug the add-on in or out only with USB disconnected.**
- **If the computer crashes, a sending board goes on sending.** Run the check of step 3.2 to turn the light off, or disconnect USB.

## What You Need

| Item | For parts | Notes |
| :--- | :---: | :--- |
| iCESugar v1.5 with the add-on | 1 to 5, 7 | See [README.md](README.md) for the jumpers. A ring (part 6) needs two of each. |
| Raspberry Pi or another Linux computer with an SPI port at 3.3 V | 3 to 7 | Two chip selects for two boards |
| Multimeter | 1, 2 | |
| Oscilloscope with 4 channels and active or 10:1 probes of low capacitance | 2 to 6 | 500 MHz or more for pulse widths and edges. Jitter at SP1 needs at least 1 GHz and a noise floor well below 90 ps. |
| POF patch cord, 1 mm, with a plug that fits coding A, for example with TE 1418862 | 5 to 7 | At least 3 m for the loop. 3 m of fibre lose about 0.5 dB, and with less the transmitter can overload the receiver. |
| Optical power meter for 650 nm, and an attenuator | 5 | Optional |
| Stereo ADC and DAC with I2S inputs for all clocks | 6 | Optional, for the audio |
| Optical splitter for 1 mm POF | 7 | |

## Part 1: Before Power

| Step | Do | Pass limit | Result |
| :---: | :--- | :--- | :--- |
| 1.1 | Set the jumpers of the iCESugar as in [README.md](README.md) | J1 and the four jumpers on PMOD4 are removed | |
| 1.2 | iCESugar alone, no USB: measure from the FPGA pin to the PMOD2 contact for `fot_rx` (FPGA 46), `fot_tx` (37) and `clk_ref` (36) | Write down the values. About 33 ohm is expected. Stop above 100 ohm, because slow edges then use up the time limits. | |
| 1.3 | Add-on alone: compare all parts with [kicad/bom.csv](kicad/bom.csv) | U5, C8, C11, C12, R7 and R10 are not fitted. C14 has the right polarity. | |
| 1.4 | Add-on alone: resistance from J2 pin 6 to pin 2, and from C3, C5 and C10 to ground | No short circuit: above 50 ohm once the capacitors have charged | |

## Part 2: Load the FPGA and Switch On

### Build the images

In the Dev Container, or with OSS CAD Suite in the path:

```bash
python3 scripts/build_fpga.py
```

| Image | Transmitter | Use |
| :--- | :--- | :--- |
| `build/or25_tx0.bin` | Does not exist | Parts 2, 3 and 7. **The only one for a ring with other devices.** |
| `build/or25_tx1.bin` | Exists, dark until the host starts it | Parts 4 to 6 |

### Load an image

Connect one iCESugar only, by USB. The image goes into its flash and stays there without power. There are two ways:

- Copy the `.bin` file to the USB drive `iCELink` and wait some seconds.
- Or use `icesprog`, which is part of OSS CAD Suite. It can also read the image back:

```bash
icesprog -p                                                   # finds the board
icesprog -w build/or25_tx0.bin
icesprog -r -l $(stat -c %s build/or25_tx0.bin) readback.bin
cmp build/or25_tx0.bin readback.bin && echo right
```

On Linux `icesprog` may need `sudo`, because it uses the USB device directly. Neither way checks what it has written, so do the comparison. After loading, disconnect USB and connect it again. Step 3.2 shows which image is running.

### Steps

| Step | Do | Pass limit | Result |
| :---: | :--- | :--- | :--- |
| 2.1 | iCESugar **without** the add-on: load `or25_tx0.bin` | The comparison is right. The stored demo is gone now, so it cannot drive the pins of the add-on. | |
| 2.2 | Disconnect USB, plug the add-on in, put the scope on `clk_ref` (PMOD2 pin 10), connect USB | No part gets hot. Write down what `clk_ref` does before it runs steadily. | |
| 2.3 | Measure J2 pin 6 | 3.2 to 3.46 V | |
| 2.4 | Measure at C3 (transmitter) and C5 (receiver) | 3.14 to 3.46 V | |
| 2.5 | Measure at C10 (clock) | 3.0 to 3.46 V | |
| 2.6 | Measure `clk_ref` with a counter or the scope | 22.5792 MHz within 100 ppm (2.26 kHz) | |
| 2.7 | Look at the RGB LED | Red: the PLL is locked and there is no light | |
| 2.8 | Hold white paper in front of the transmitter, and measure TP1 | No light, below 0.4 V | |

If `clk_ref` stays silent, look at the I2C lines (PMOD2 pins 3 and 8) while USB is connected again. The FPGA writes to address 0x60 within the first milliseconds.

## Part 3: SPI Port

### Wiring

Connect short wires, at most 15 cm, with a ground wire next to them. The FPGA pin numbers are in [pins.pcf](pins.pcf). Supply the iCESugar from a USB port of the same computer, so that both are switched on together.

| Signal | FPGA pin | Raspberry Pi header |
| :--- | :---: | :--- |
| `hspi_sck` | 20 | 23 (SCLK) |
| `hspi_mosi` | 19 | 19 (MOSI) |
| `hspi_miso` | 18 | 21 (MISO) |
| `hspi_cs_n` | 21 | 24 (CE0) for the first board, 26 (CE1) for the second |
| Ground | | 25 |

Two boards share all wires but the chip select. Turn the SPI port on with `sudo raspi-config`, or with `dtparam=spi=on` in its `config.txt`. The devices are then `/dev/spidev0.0` and `/dev/spidev0.1`.

Build the programs on the Raspberry Pi:

```bash
cmake -B sw/build -S sw -DOR25_BUILD_TESTS=OFF && cmake --build sw/build
export PATH="$PWD/sw/build/tools:$PATH"
```

### Steps

| Step | Do | Pass limit | Result |
| :---: | :--- | :--- | :--- |
| 3.1 | `or25_bringup --check --listen /dev/spidev0.0 --speed 1000000` | `passed`, gateware `1.1, cannot send` | |
| 3.2 | The same without `--speed`, which means 10 MHz. Repeat it 20 times. | `passed` each time | |
| 3.3 | Scope on `hspi_cs_n` and `hspi_sck` during 3.2 | `hspi_cs_n` is low at least 100 ns before the first edge, and high at least 500 ns between transfers | |
| 3.4 | Measure `clk_ref` after 3.2 | 24.576 MHz within 100 ppm (2.46 kHz), and still there: the check has changed the rate to 48 kHz | |
| 3.5 | Two boards: check both in one call, `--listen /dev/spidev0.0 --listen /dev/spidev0.1` | `passed` | |

## Part 4: Transmitter Without a Ring

Load `or25_tx1.bin`. The board must not be connected to any other device.

| Step | Do | Pass limit | Result |
| :---: | :--- | :--- | :--- |
| 4.1 | Check as in 3.2 | `passed`, gateware `1.1, can send` | |
| 4.2 | White paper in front of the transmitter: connect USB again, then hold the S2 button for some seconds, which stops the FPGA, and let it go | No light at any time | |
| 4.3 | `or25_bringup --only-openring25 --master /dev/spidev0.0 --wait 60s` | Red light while the program waits. After a minute it says `no light arrives` and ends, and it is dark. | |

## Part 5: Loop

Connect the transmitter to the receiver of the same board with the patch cord. In a loop, everything runs from one clock. Trigger the scope on `clk_ref` of the same board to see an eye diagram. The jitter of `clk_ref` itself is not visible that way, so measure it separately.

### Steps

| Step | Do | Pass limit | Result |
| :---: | :--- | :--- | :--- |
| 5.1 | `or25_bringup --only-openring25 --master /dev/spidev0.0 --time 10m` | `passed`. The green LED is on. | |
| 5.2 | The same with `--rate 44.1` | `passed` | |
| 5.3 | The same with `--time 2m`. Pull the plug after a minute and put it back. | `failed`, with an interruption in the report, and `ready again` after the plug is back. This shows that the test sees errors. | |
| 5.4 | During a run of 1 h: measure TP1 against the limits of SP1 below, with the I2S pins open and with a load on them | All limits of SP1 | |
| 5.5 | During the same run: measure the receiver output (J2 pin 1) against SP4 below. Save a picture of the eye. | All limits of SP4 | |
| 5.6 | With a power meter: light at the end of a short fibre | -10 to -1.5 dBm | |
| 5.7 | With an attenuator: reduce the light at the receiver to -23 dBm and run 5.1 | `passed` | |
| 5.8 | Go on reducing until errors come | Write down the power. The transceiver is made for down to -24.5 dBm. | |
| 5.9 | `--time 8h --report loop.md` | `passed` | |

### Limits of the signals

From [specs/phy_layer.md](../specs/phy_layer.md) section 2.3, in ns, measured at 1.5 V. The limits for SP4 hold at the pin of the transceiver. J2 is behind the buffer U3, which changes the pulse widths a little. If a limit fails at J2, measure again at the transceiver end of R1, with a probe of less than 2 pF.

| Quantity | SP1, 48 kHz | SP1, 44.1 kHz | SP4, 48 kHz | SP4, 44.1 kHz |
| :--- | :---: | :---: | :---: | :---: |
| Length of 1 UI | 20.35 | 22.14 | 20.35 | 22.14 |
| Rise and fall time, 20 % to 80 %, at most | 3.66 | 3.98 | 6.91 | 7.52 |
| Rise and fall time, 10 % to 90 %, at most | 4.67 | 5.09 | 9.15 | 9.96 |
| Width of a high pulse of 1 UI | 19.44 to 21.26 | 21.15 to 23.14 | 15.12 to 28.48 | 16.46 to 31.00 |
| Average pulse width distortion | -0.46 to 0.46 | -0.50 to 0.50 | -3.05 to 6.42 | -3.32 to 6.99 |
| Data dependent jitter, at most | 0.20 | 0.22 | 3.05 | 3.32 |
| Uncorrelated jitter, standard deviation, at most | 0.091 | 0.099 | 0.91 | 0.99 |

If the jitter at SP1 is too large, see U5 in [README.md](README.md). If the pulse width distortion is too large, compare TP1 with `fot_tx` (PMOD2 pin 4): the difference comes from U4.

## Part 6: Ring of Two Boards

Both boards have `or25_tx1.bin` and have passed parts 1 to 5. Connect the transmitter of A to the receiver of B, and the transmitter of B to the receiver of A. A is the master on `/dev/spidev0.0`, and B is the slave on `/dev/spidev0.1`. The audio parts connect to PMOD3, see [pins.pcf](pins.pcf). The FPGA supplies all their clocks.

| Step | Do | Pass limit | Result |
| :---: | :--- | :--- | :--- |
| 6.1 | `or25_bringup --only-openring25 --master /dev/spidev0.0 --slave /dev/spidev0.1 --time 10m` | `passed`. Both nodes show the same frames per second. | |
| 6.2 | The same with `--rate 44.1` | `passed` | |
| 6.3 | Exchange the roles of A and B | `passed` | |
| 6.4 | 20 starts, see below | 20 times `too short`, never `failed` | |
| 6.5 | During a run: scope on `clk_ref` of both boards, triggered by the master | The clock of the slave stays near one place and moves smoothly. No jump above 2 ns (our choice, 0.1 UI). | |
| 6.6 | During a run: measure TP1 of the slave against SP1. Use the clock recovery of the scope, or `clk_ref` of the slave as trigger. | All limits of SP1 | |
| 6.7 | With `--audio`: ADC with music at the master, DAC at the slave, 10 minutes | `passed`, and no clicks or gaps to be heard | |
| 6.8 | The same with the ADC at the slave and the DAC at the master | As 6.7 | |
| 6.9 | `--audio --time 8h --report ring.md` | `passed` | |

For step 6.4, a measurement of 3 s is too short to prove the bit error rate, so `too short` is the right result:

```bash
for n in $(seq 20); do
    or25_bringup --only-openring25 --master /dev/spidev0.0 --slave /dev/spidev0.1 --time 3s 2>/dev/null | grep Result
done
```

Control messages cannot be tested yet, because the gateware does not send any ([specs/host_driver.md](../specs/host_driver.md) section 1). So this part covers only the audio half of the ring test in phase 5 of [plans/ORCHESTRATOR.md](../plans/ORCHESTRATOR.md).

## Part 7: Listening to a Real Ring

A test bench with used parts is better than a car. In a car, do this only while it is parked. A splitter takes light away from the ring, and while you connect it, the ring is open. Devices can store a fault then.

**Load `or25_tx0.bin` and compare it as in part 2.** Connect only the receiver of the board to the splitter, and leave the transmitter empty.

| Step | Do | Pass limit | Result |
| :---: | :--- | :--- | :--- |
| 7.1 | Check as in 3.2 | `passed`, gateware `1.1, cannot send`. **Stop if it says `can send`.** | |
| 7.2 | Connect the splitter and switch the ring on | The devices work as before | |
| 7.3 | Logic analyser on J2: recordings A and B of [specs/capture_analysis.md](../specs/capture_analysis.md) section 1, then decode them with `or25_decode` | The decoder finds frames. Its report tells which open questions are answered. | |
| 7.4 | `or25_bringup --listen /dev/spidev0.0 --time 10m` | `passed` | |
| 7.5 | `or25_sniff --time 60 ring.pcap`, and open the file in Wireshark | Control messages with addresses that make sense, and blocks with a right CRC | |

- Do 7.3 even if 7.4 fails. Some wire values are assumptions ([specs/SOURCES.md](../specs/SOURCES.md) section 3). If one is wrong, frames lock but show parity errors, or every block has a wrong CRC, although the board works. The decoder does not depend on these values.
- Recordings and pcap files can hold personal data. Keep them out of the repository. The report of `or25_bringup` holds none.

## If a Test Fails

| The report says | Look at |
| :--- | :--- |
| `no OpenRing25 board answers, ID reads as 0xFFFFFFFF` or `0x00000000` | Wiring, PMOD4 jumpers, chip select, image in the flash |
| `the SPI port makes errors` | Shorter wires, ground wire, lower `--speed` |
| `the clock chip of the board does not answer` | Supply at C10, I2C lines, U2, Y1 |
| `the clock of the board does not start` | `clk_ref` at PMOD2 pin 10, jumper J1 of the iCESugar |
| `the gateware was built without a transmitter` | `or25_tx0.bin` is loaded |
| `no light arrives` | Plug and direction of the fibre, light from the other end, `STATUS` at J2 pin 3 (low with light) |
| `light arrives, but no frames are found` | Frame rate, eye at J2 pin 1, too much light with a short fibre |
| `frames arrive, but its clock has not settled` | Frequency of `clk_ref` at both boards: both must be within 100 ppm of the nominal value |
| `the ring is not closed (boundary descriptor 4)` | The way back to the master |
| Line code errors at one node | The link into that node: eye, light power, bends below 25 mm radius |
| Parity errors only | A node before it in the ring reports the cause |
| `losses of the PLL lock` | Supply at C10, jitter of `clk_ref` |

## What This Completes

| Item of phase 5 in the roadmap | Complete after |
| :--- | :--- |
| Optical loop with eye diagram and no bit errors | Part 5 |
| Ring of two nodes | Part 6 for the audio. Control traffic needs a transmit path in the gateware. |
| Listening to a real ring | Part 7 |

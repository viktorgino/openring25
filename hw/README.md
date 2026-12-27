<!-- SPDX-License-Identifier: CERN-OHL-S-2.0 -->
# OpenRing25 PHY Add-on

A small board that plugs into PMOD2 of an [iCESugar](https://github.com/wuxx/icesugar) (iCE40UP5K-SG48). It carries the optical transceiver and the Si5351A clock. The host SPI and I2S ports use the iCESugar's own connectors.

Source IDs such as `OPHYAN` are listed in [specs/SOURCES.md](../specs/SOURCES.md).

| File | Content |
| :--- | :--- |
| [pins.pcf](pins.pcf) | FPGA pinout |
| [kicad/openring25.kicad_sch](kicad/openring25.kicad_sch) | Schematic, KiCad 9. Generated, do not edit. |
| [kicad/bom.csv](kicad/bom.csv) | Parts list. Generated, do not edit. |
| [kicad/or25.pretty](kicad/or25.pretty) | Footprints of the transceiver and the Pmod header. Generated, do not edit. |
| [kicad/openring25.kicad_pcb](kicad/openring25.kicad_pcb) | Board layout. Written by `layout.py` until somebody changes it by hand. |
| [kicad/gen/board.py](kicad/gen/board.py) | The circuit. Change this, run it, and commit the result. |
| [kicad/gen/footprint.py](kicad/gen/footprint.py) | The dimensions of these footprints |
| [kicad/gen/layout.py](kicad/gen/layout.py) | Positions of the parts, and the router |

## Status

| Item | State |
| :--- | :--- |
| Pinout | Done. Routed and met timing with a test design. The real gateware must confirm it in Phase 3. |
| Schematic | Done. Passes ERC and the netlist check. Not built or measured yet. |
| Transceiver footprint | Done, from TE customer drawing C-2141577 revision B2 (`TECD`). Not tried with a real part yet. |
| Board layout | Routed. Passes DRC and matches the schematic. `[HUMAN_REVIEW_REQUIRED]` before ordering. |

## What to buy

- **iCESugar**, the plain version. The iCESugar-nano and iCESugar-pro have other FPGAs and do not work. The pinout follows the v1.5 schematic.
- **TE 2-2141577-1**, the transceiver. The fibre connector is built in, so no separate fibre assembly is needed. It has coding A, so check that this fits the plug on your MOST cable. TE names 1418862 as an example of a matching plug (`TECD` note 14). The drawing also shows 0-2141577-1, the older version with another shield and nearly the same hole pattern. It does not show a 1-2141577-1.

## Setting up the iCESugar

| Jumper | Setting | Reason |
| :--- | :--- | :--- |
| J1 | Remove | It feeds 12 MHz to pin 35, whose I/O cell belongs to the PLL |
| Four jumpers on PMOD4 | Remove | They connect the host SPI pins to the DIP switches |
| J5 | Keep | USB serial port |
| J6 | Keep | RGB LED |

## Pinout decisions

- **The clock enters on pin 36, not on the PLL's own pin 35.** Pin 35 is not on any PMOD connector. The gateware must therefore use `SB_PLL40_2F_CORE`. `SB_PLL40_2F_PAD` cannot be used.
- **`fot_tx` is on pin 37.** The PLL with two outputs takes over the input side of pin 37, so it can only be an output.
- **`fot_rx` is alone in its I/O tile.** Pins that share a tile also share their input clock.
- **The FPGA starts on its internal oscillator.** `clk_ref` does not exist until the FPGA has set up the Si5351A over I2C.

## Circuit decisions

- **Gain resistor R8 goes to the filtered transmitter supply**, as in `OPHYAN` Fig. 3-1 and `FOTREC` p. 24. 13.5 kOhm gives at least -9 dBm at SP2 (`TE108` p. 4 and 5). The resistor must stay between 13.5 and 33 kOhm (`AFBR` p. 3), so R8 is 13.7 kOhm 1%, whose lowest value is 13.56 kOhm.
- **R5 keeps the light off** until the FPGA drives `fot_tx`. The FPGA's pull-ups give at most 128 uA before configuration, which makes 0.28 V across 2.2 kOhm. U4 reads anything below 0.8 V as low, so it holds the transmitter input low.
- **U4 buffers the transmitter data.** The iCESugar has series resistors on its PMOD signals. Its schematic gives no value; on a photo of a v1.3 board they are marked 330, which is 33 Ohm. With 200 Ohm and 12 pF the edges would take about 5.3 ns, more than the 0.23 UI (4.7 ns at 48 kHz) that SP1 allows. U4 may delay rising and falling edges differently, and its data sheet gives no limit for that. SP1 allows 0.47 ns of average pulse width distortion, so this must be measured.
- **U3 buffers the receiver data.** The receiver output may see at most 10 pF (`AFBR` p. 7), and the connector and wiring to the FPGA would exceed that.
- **U5 is an unfitted option.** SP1 allows 92 ps RMS jitter at 48 kHz. By its data sheet limit (0.05 UI peak-to-peak, `ICE40UP` Table 4.22), the FPGA's PLL alone may use about 68 ps, if `fot_tx` is registered on `clk_fast`. On `clk_sys` it would be about 137 ps. The Si5351A adds to this. If a measurement shows too much jitter, U5 can retime the data with the clock straight from the Si5351A. If that clock stops, U5 can leave the light on, so it must not be used on a ring until that is solved.
- **J2 allows a capture without an FPGA.** The names printed next to it are `RX` (data), `STA` (`STATUS`), `TST` (`rx_test` from the FPGA), `GND` and `3V3`. Connect ground to pin 2, the supply to pin 6, and a logic analyser to pin 1 (data) and pin 3 (`STATUS`). Then switch the supply on: 3.2 to 3.46 V, current limit 150 mA. The transmitter stays dark in this case. Never supply pin 6 while the board is plugged in.
- **C14, R13 and the resistance of L1 and L2 damp the supply filters.** Without them, connecting a live 3.3 V supply could push the clock supply to between 4.4 and 5.5 V in a simulation, and the Si5351A tolerates 3.8 V (`SI5351` Table 13). With the parts in the BOM the simulated peak is at most 3.78 V. That holds for a 3.3 V supply; at 3.46 V it can reach 3.96 V. So this is only a safety net: plug the board in with USB disconnected, and switch a bench supply on only after connecting it.

The pin table comes from TE's specification (`TE114` p. 6). The electrical values come from Avago's data sheet (`AFBR`), because the drawing says that this part contains the AFBR-1012 and AFBR-2012 (`TECD` note 13).

### Transceiver footprint

- The drawing shows the pins from the solder side. The footprint is the view from the top.
- The drawing gives the size and position of the pins, not of the holes, except for the 1.8 mm boardlock holes. The other holes are our choice. The largest allowed pin or shield post still fits when it is 0.2 mm off in both directions. TE allows 0.25 mm in each direction, so a part at both limits at once needs a slightly bent pin.
- The four shield posts and the two boardlocks are one piece of metal. All six are plated and grounded, pad name `SH`.
- The line on the `Dwgs.User` layer is the board edge. The front of the connector stands 0.5 mm over it.

### Board layout

- **Size:** 60.2 x 27 mm, four layers. All parts are on the top side.
- **Layers:** signals with ground around them; an unbroken ground plane; 3.3 V, which becomes ground from 28 mm beyond J1, so that no unfiltered supply runs under the transceiver; ground with a few signals. These are slow, except `CLK1` and `CLK_RETIME`: 0.2 mm wide, next to the 3.3 V plane, and only used if U5 is fitted.
- **Stack-up to order:** 1.6 mm, with about 0.2 mm between the top layer and the ground plane. The 0.33 mm data and clock lines are then about 50 Ohm. This is a calculation, so compare it with the board house's own impedance calculator.
- **Limits used:** tracks and gaps 0.15 mm, vias 0.6 mm with a 0.3 mm hole.
- **H1** takes an M3 screw and a standoff, because the add-on otherwise hangs on the Pmod header while the fibre pulls at the other end. The standoff's length has to be measured on the real iCESugar. On both outer layers, only ground comes closer than 4 mm to the middle of the hole, so a 7 mm washer fits on both sides.
- **C3 and C5 are about 5 mm from the pins they serve**, not 3 mm, because the shield is in the way. A wide copper area joins them to the pins.
- **C11 and C12 stay empty.** A 100 nF capacitor on C11 would stop the crystal, so do not mix it up with C10 next to it.

### Supply budget at 3.3 V

| Block | Current, at most | Basis |
| :--- | ---: | :--- |
| Transmitter | 25 mA | `AFBR` p. 3 |
| Receiver | 15 mA | `AFBR` p. 6 |
| Si5351A | 52 mA | `SI5351` Table 4, three outputs on |
| Pull-ups and buffers | 10 mA | Estimate |
| **Total** | **102 mA** | |

The Pmod guideline is about 100 mA for one module. The iCESugar feeds the connector from its AMS1117 regulator, so the board should cope, but check its temperature on the first build.

## Power and ground isolation guidelines

The aim is to keep the transmitter's switching current and the digital noise out of the receiver, which works with microamps from its photodiode.

**Ground**

1. Use a four-layer board: signals, ground, 3.3 V (ground under the transceiver), signals.
2. Use one ground plane without slots or splits. Do not separate the transmitter ground from the receiver ground. The planes under both must be connected, and their bypass capacitors must connect at that same place (`OPHYAN` p. 8).
3. Keep the ground plane solid under the transmitter, the receiver and both data lines (`OPHYAN` p. 8).
4. Solder every shield post of the transceiver to the ground plane (`OPHYAN` p. 8). Give each its own vias.

**Supplies**

5. The transmitter, the receiver and the clock each have their own filter (L1, L2, FB1). Never share a filtered supply or join two of them.
6. Place C3 and C5 as close to their supply pin as the shield allows, about 5 mm, on the same side, with their own ground vias. The 10 uF capacitors go right behind them.
7. Keep L1 and L2 at least 10 mm apart or at right angles to each other, so that they do not couple.
8. Route the filtered supplies as short, wide copper areas on the top layer. Do not run them under the receiver data line.

**Signals**

9. Keep the transmitter and receiver data lines as far apart as possible, with a grounded copper area and a row of vias between them (`OPHYAN` p. 8).
10. Place R1 and U3 next to the receiver output. Keep that trace under 10 mm, because the 10 pF limit includes it. Place U4 and R6 so that the trace to the transmitter is short.
11. Put each series resistor at the part that drives the line (`OPHYAN` p. 8).
12. Route data and clock lines as 50 Ohm traces above solid ground.
13. Place Y1 close to U2, with crystal traces shorter than 9 mm and no clock or fast signal nearby (`AN551` section 2.2). Keep the whole clock block away from the receiver.

**Mechanics**

14. Keep other parts and exposed copper away from the metal shield, because it can touch the board. Ground vias under it are fine if solder mask covers them.
15. The connector faces the board edge. Leave room for the plug and for the bend of the fibre, at least 25 mm radius ([specs/phy_layer.md](../specs/phy_layer.md) section 2.1).
16. Solder the transceiver last, with its dust cap on. **Do not reflow it.** Dip soldering is limited to 260 °C for 10 s. This part has a polycarbonate fibre (`TECD` parts list), which must stay below 110 °C (`TE114` p. 8). Hand solder it pin by pin with pauses. The ground pins and shield posts connect to copper on all four layers and draw a lot of heat, so use a strong, temperature-controlled iron with a large tip. If the part has been out of its bag for more than two weeks, bake it first, 24 h at 100 °C (`TE114` p. 11). Do not wash the board afterwards, because cleaning liquids damage the optical surfaces (`TE108` p. 4).

**Width**

17. On the side of PMOD3, keep the board within 10.15 mm of the middle of J1, half the width of a Pmod module (`PMOD` p. 3), because the I2S port is there. The board reaches 7.6 mm on that side. On the side of PMOD1 it reaches 19.4 mm, so check that PMOD1 stays accessible (`hspi_irq_n` is on its pin 10). From photos, PMOD2 and PMOD3 are about 23 mm apart on v1.5 and only 18 mm on v1.3. Measure this on the real iCESugar first.

**Before ordering boards**

18. Print the footprint 1:1 and put a real transceiver on it.
19. The pads of J1 carry the Pmod pin numbers, for a right-angle header on the top side. Hold a 1:1 print against the iCESugar and check that pads 6 and 12 meet its 3.3 V pins.

## Checks on the first board

Do these in order, before connecting to any ring.

1. Load an empty design into the iCESugar's flash before the board is plugged in for the first time. Otherwise a stored demo may drive the PMOD2 pins.
2. Measure the iCESugar's series resistors on `fot_rx`, `fot_tx` and `clk_ref`. Their value is not in its schematic.
3. Check for shorts between supplies and ground, then measure all four supplies.
4. Hold the iCESugar's S2 button, which keeps the FPGA unconfigured, and confirm that no light leaves the transmitter.
5. Read the Si5351A over I2C, set its crystal load to 8 pF (register 183), set it up, and measure CLK0. Check what it outputs before setup, because its data sheet does not say.
6. Loop the transmitter back to the receiver through at least 0.5 dB of loss. With less, the transmitter can overload the receiver.
7. At TP1, measure edge times, pulse widths, average pulse width distortion and jitter against all SP1 limits in [specs/phy_layer.md](../specs/phy_layer.md) section 2.3, with and without the I2S outputs running.
8. Change the Si5351A frequency in small steps while watching CLK0 for phase jumps.

Transmitting on a real ring stays blocked until the ring capture in Phase 2 is done (see [plans/ORCHESTRATOR.md](../plans/ORCHESTRATOR.md)).

## Checking the design

```bash
python3 hw/kicad/gen/board.py          # write the files
python3 hw/kicad/gen/board.py --check --footprints /usr/share/kicad/footprints  # files, pins.pcf and footprint pads
kicad-cli sch erc --severity-all --exit-code-violations hw/kicad/openring25.kicad_sch
kicad-cli sch export netlist -o build/openring25.net hw/kicad/openring25.kicad_sch
python3 hw/kicad/gen/board.py --netlist build/openring25.net
kicad-cli pcb drc --schematic-parity --severity-all --exit-code-violations hw/kicad/openring25.kicad_pcb
```

`layout.py` places and routes the board again, in about a minute. It needs KiCad 9's own Python and KiCad's footprint folder. It replaces the board file, and the design rules and net classes in `openring25.kicad_pro`. So do not run it once somebody has changed the board or its rules in KiCad. From then on, `Update PCB from Schematic` in KiCad carries over changes to the circuit.

```bash
"C:/Program Files/KiCad/9.0/bin/python.exe" hw/kicad/gen/layout.py FOOTPRINT_DIR
```

The board holds the footprints of the KiCad 9.0.9 library, the version that CI uses. KiCad changes its library between releases. With another version, DRC reports `lib_footprint_mismatch` for most parts and nothing else. Then use KiCad 9.0.9, or a copy of its [footprint library](https://gitlab.com/kicad/libraries/kicad-footprints/-/tree/9.0.9): give that folder to `layout.py` and `board.py`, and set `KICAD9_FOOTPRINT_DIR` to it for `kicad-cli`.

ERC cannot see swapped signals or wrong values. The netlist check only proves that the drawing equals `board.py`. The tests in [scripts/tests/test_hw.py](../scripts/tests/test_hw.py) hold a second list of the connections, so a change to `board.py` needs a change there too. A person still has to compare both with the data sheets.

The project file `openring25.kicad_pro` is only written by `board.py` when it is missing, because KiCad keeps the board's design rules in it. The check fails if a rule in it is switched off that KiCad does not switch off itself, or if a limit is below the ones in `board.py`. It also fails if there is a file with custom rules (`.kicad_dru`), if a copper area is not filled, or if In1 holds anything but one ground area over the whole board, because DRC does not notice that. After moving anything in KiCad, press `B` to fill the areas again before saving.

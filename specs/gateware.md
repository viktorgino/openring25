<!-- SPDX-License-Identifier: MIT -->
# OpenRing25 Gateware Module Contracts

**Document ID:** `OR25-SPEC-GW-001`  
**Revision:** `1.5.1`  

This document defines the ports and the timing of each gateware module, so that tests and RTL can be written independently. What a module computes is defined by the other documents in `/specs` and by the reference model in `ref_model/or25_ref`. If this document and the model disagree, neither is right by default: stop and ask.

Everything here is `ORIGINAL` unless marked otherwise. Status labels are defined in [SOURCES.md](SOURCES.md).

## 1. Rules for All Modules

1. **Clock and reset.** `clk` is `clk_sys` unless a module says otherwise. `rst` is synchronous and active high. After a clock edge with `rst = 1`, all state is at its start value and all outputs have their idle value.
2. **Cycles.** "Cycle $k$" ends with rising clock edge $k$. Inputs of cycle $k$ are the values that edge $k$ samples. An output with **latency $L$** shows the result for cycle $k$ just after edge $k + L - 1$, so $L = 1$ is an ordinary registered output.
3. **Cycle 0** is the first cycle with `rst = 0`. It corresponds to the first step of a newly created model object.
4. All outputs are registered. Latencies are constant. Where only an upper limit is given, the implementation chooses the value, and tests must measure it once after reset.
5. **`cfg_` inputs** are settings. They change only while `rst = 1`. **`run_` inputs** are settings that may change at any time. A change takes effect within 2 frames, and until then each frame may use the old or the new value of each bit.
6. Every wire-level value that is `ASSUMED` in `/specs` is a `cfg_` input. No module may contain such a value as a constant, except as a default in `rtl/or25_pkg.sv`.
7. Modules use plain `logic` vectors as ports: no interfaces, structs, enums or unpacked arrays. The code must pass Yosys, Verilator with `-Wall`, and Icarus Verilog 12.
8. A serial value written as a vector has the **first** bit on the wire in the most significant position, as in `phy_layer.md`. The one exception is `ui[1:0]`, where `ui[0]` comes first, as in the model's output list.

**Preamble type** on all ports, 2 bits (`or25_pkg`):

**Source:** `ORIGINAL`

| Value | Name | Meaning |
| :---: | :--- | :--- |
| 0 | `PRE_NONE` | No known preamble |
| 1 | `PRE_BLOCK` | Block preamble |
| 2 | `PRE_FRAME` | Frame preamble |
| 3 | `PRE_ALT` | Alternative preamble (its waveform is `ASSUMED`) |

## 2. Physical Layer, `rtl/phy`

### 2.1 `or25_cdr`

Clock and data recovery, `clocking_cdr.md` sections 3.1 and 3.2. Model: `Or25QuadCdr`, initial phase 2.

**Source:** `ORIGINAL`

| Port | Direction | Width | Meaning |
| :--- | :---: | :---: | :--- |
| `clk`, `rst` | in | 1 | |
| `rx_q` | in | 4 | Samples $\{s_0, s_1, s_2, s_3\}$. `rx_q[3]` is $s_0$, the oldest. A new set arrives in every cycle. |
| `cfg_n_cdr` | in | 5 | $N_{\text{cdr}}$: 4, 8 or 16 |
| `cfg_n_viol` | in | 5 | $N_{\text{viol}}$: 8 to 31 |
| `ui_n` | out | 2 | Number of recovered UIs in this cycle: 0, 1 or 2 |
| `ui` | out | 2 | The recovered UIs, `ui[0]` first. Unused bits are 0. |
| `early` | out | 1 | The model's `early_step_count` went up in this cycle |
| `late` | out | 1 | The model's `late_step_count` went up in this cycle |
| `jog` | out | 1 | The model's `jog_count` went up in this cycle |

- Latency: at most 3, equal for all outputs. Idle value of all outputs: 0. The first cycle always recovers one UI, so the first cycle with `ui_n` not 0 marks the latency.
- The sequence of all outputs is equal to that of the model, cycle by cycle, for any input, not only for valid signals.

### 2.2 `or25_preamble`

Finds preambles in the recovered UIs, `phy_layer.md` section 5. Model: `match_preamble` applied to the last 9 UIs, as `Or25FrameLockFsm` does.

**Source:** `ORIGINAL`. The waveforms are settings, see `phy_layer.md` section 5 for their status.

| Port | Direction | Width | Meaning |
| :--- | :---: | :---: | :--- |
| `clk`, `rst` | in | 1 | |
| `in_n`, `in_ui` | in | 2, 2 | `ui_n` and `ui` of `or25_cdr`. `in_n` is never 3 and unused bits of `in_ui` are 0. |
| `cfg_pre_block`, `cfg_pre_frame`, `cfg_pre_alt` | in | 8 each | The 8 UIs of each preamble when the UI before it is 0, first UI in bit 7. After a 1, all 8 UIs are inverted. |
| `out_n`, `out_ui` | out | 2, 2 | `in_n` and `in_ui`, delayed |
| `out_pre0` | out | 2 | Preamble type that ends with `out_ui[0]` |
| `out_pre1` | out | 2 | Preamble type that ends with `out_ui[1]` |

- Latency: at most 4, equal for all outputs. Idle value: 0.
- A match needs 9 UIs since reset: the 8 UIs of the preamble and the one before it.
- `out_pre0` is 0 unless `out_n >= 1`, and `out_pre1` is 0 unless `out_n = 2`. Unused bits of `out_ui` are 0.
- If two settings are equal, the first match in the order block, frame, alternative wins.

### 2.3 `or25_bmc_tx`

Line encoder, `phy_layer.md` sections 4 and 5. Model: `bmc_encode_bits` and `encode_preamble`.

**Source:** `ORIGINAL`

| Port | Direction | Width | Meaning |
| :--- | :---: | :---: | :--- |
| `clk`, `rst` | in | 1 | |
| `sym_valid` | in | 1 | A symbol of 2 UIs is present. Not set in two cycles in a row, except as below. |
| `sym_raw` | in | 1 | 0: data bit. 1: two UIs of a preamble. |
| `sym_first` | in | 1 | With `sym_raw`: the first of the four symbols of a preamble |
| `sym` | in | 2 | Data bit in `sym[0]`. Or two UIs, `sym[1]` first, as they are sent after a 0. |
| `tx_ui` | out | 1 | Level sent to the transmitter, one UI per cycle, 1 = light |

- Latency: 1. The first UI of the symbol of cycle $k$ has latency 1 and the second one follows in the next cycle.
- Data bit: the first UI is the inverse of the last UI sent. The second UI differs from the first one if and only if the bit is 1.
- Preamble: if the last UI sent before the symbol with `sym_first` was 1, all 8 UIs are inverted.
- If no symbol follows two cycles after the last one, `tx_ui` goes to 0 (dark) and stays there. The next symbol then starts after a 0. The same holds after reset.
- If a symbol does follow in the next cycle, it replaces the second UI of the symbol before it. `or25_tx_frame` needs this after a jump of its counter.

### 2.4 `or25_tx_frame`

Frame generator, `frame_format.yaml` and `phy_layer.md`. Model: `Or25Frame.encode_uis` with a `FrameWireProfile`. Contains one `or25_bmc_tx`.

**Source:** `ORIGINAL`. Bit order and parity coverage are `ASSUMED` and therefore settings.

| Port | Direction | Width | Meaning |
| :--- | :---: | :---: | :--- |
| `clk`, `rst` | in | 1 | |
| `en` | in | 1 | Send frames. Looked at only in cycles with `ui_cnt = 0`. |
| `ui_cnt` | in | 10 | Local frame counter, `local_cnt` of `or25_pfd`. Counts up by 1 per cycle, 1023 is followed by 0. |
| `ui_start` | in | 1 | `ui_cnt` is 0. From a register, `local_start` of `or25_pfd`, because decoding 10 bits takes too long. |
| `cfg_pre_block`, `cfg_pre_frame`, `cfg_pre_alt` | in | 8 each | As in section 2.2 |
| `cfg_msb_first` | in | 1 | `FrameWireProfile.msb_first` |
| `cfg_parity_bd` | in | 1 | `FrameWireProfile.parity_covers_bd` |
| `pre_type` | in | 2 | Preamble type of the frame. `PRE_NONE` is sent as a frame preamble. |
| `bd` | in | 4 | Boundary descriptor of the frame |
| `status` | in | 7 | Status field of the frame, as `FrameControlStatus.to_u7` |
| `byte_req` | out | 1 | Set for one cycle to ask for one byte |
| `byte_idx` | out | 6 | Number of the byte asked for, 1 to 62, as in `frame_format.yaml`. Valid with `byte_req`, else 0. |
| `byte_data` | in | 8 | The byte |
| `tx_ui` | out | 1 | As in section 2.3 |

- In the cycle with `ui_cnt = 0` the module looks at `en`. If it is 1, the module sends one whole frame. UI number $n$ of the frame is the result for the cycle with `ui_cnt = n`. Latency of `tx_ui`: at most 4.
- `pre_type`, `bd` and `status` are sampled in the same cycle with `ui_cnt = 0`. Later changes affect the next frame only.
- If `byte_req` is visible after edge $k$, `byte_data` is sampled by edge $k + 2$. A synchronous RAM with `byte_idx` as its read address fits. `byte_data` may have any value in other cycles.
- Each frame asks for bytes 1 to 62, in this order, once each. The request for byte $b$ is visible after the edge that samples `ui_cnt` $= 16b - 16$ or a later one, so that data passed through the node need not wait. The module computes the parity bit.
- With `en = 0` in the cycle with `ui_cnt = 0`, there is no light for this frame and no request. If a jump of `ui_cnt` leads into this frame, the frame before is cut off at once.
- While `en = 1`, consecutive frames follow each other without a gap, and the level before each preamble is the last UI of the frame before.
- A jump of `ui_cnt` spoils the frame in progress. From the next `ui_cnt = 0` on, the frames are correct again. This includes a jump that leads to 0 itself. Requests that belong to the spoiled frame may still come in the first 4 cycles after a jump.

### 2.5 `or25_pfd`

Phase and frequency detector, `clocking_cdr.md` section 5.1. Model: `Or25PhaseDetector`.

**Source:** `ORIGINAL`

| Port | Direction | Width | Meaning |
| :--- | :---: | :---: | :--- |
| `clk`, `rst` | in | 1 | |
| `locked`, `checkpoint`, `early`, `late`, `align` | in | 1 | Inputs of the model's `step` |
| `cfg_target_offset` | in | 10 | 0 to 1023 |
| `cfg_settle_limit` | in | 9 | 1 to 511 |
| `cfg_settle_frames` | in | 12 | 1 to 4095 |
| `cfg_slip_frames` | in | 12 | 1 to 4095 |
| `local_cnt` | out | 10 | Local frame counter |
| `local_start` | out | 1 | `local_cnt` is 0, also in reset |
| `phase_err` | out | 10 | Signed. Keeps its last value between results. |
| `phase_valid` | out | 1 | Set for one cycle with a new `phase_err` |
| `slip` | out | 16 | Signed. Only the result saturates at $\pm 32767$, not the running count. Keeps its last value between results. |
| `slip_valid` | out | 1 | Set for one cycle with a new `slip` |
| `settled` | out | 1 | The model's `settled` |

- `local_cnt` is the counter register itself: during cycle $k$ it shows the model's `local_cnt` of step $k$. It is 0 in cycle 0. An alignment takes effect in the cycle after the checkpoint, as in the model.
- As in the model, an `align` request stays pending until the next checkpoint while locked, also through a loss of lock. Checkpoints may come in any cycle, and `early` and `late` may both be set (they cancel).
- Latency of the other outputs: at most 3 and equal for all of them. Idle value: 0.

### 2.6 I/O Modules

These modules contain iCE40 primitives. `clk_fast` and `clk_sys` come from the same PLL, `clk_sys` at half the rate and with aligned edges (`clocking_cdr.md` section 2.1). None of them has a reset, so no register in the way to the transmitter pin may start as X in simulation: it must be provably dark from time 0.

**Source:** `ORIGINAL`

| Module | Ports | Function |
| :--- | :--- | :--- |
| `or25_rx_io` | in `clk_fast`, `clk_sys`; inout `pin_rx` (only read, the port of the cell is an inout); out `rx_q[3:0]`, `fast_rise`, `fast_fall`, `pin_test` | Samples the receiver pin on both edges of `clk_fast`. `rx_q` changes with `clk_sys` and holds 4 samples in a row, the oldest in `rx_q[3]`. No sample is lost or repeated. `pin_test` repeats the samples at the full rate, with a constant delay. All delays are at most 8 UIs. `fast_rise` and `fast_fall` are the same samples as pairs that change with `clk_fast`, `fast_rise` being the older one. They are for the bypass. |
| `or25_tx_io` | in `clk_fast`, `clk_sys`, `mode[1:0]`, `tx_ui`, `fast_rise`, `fast_fall`; out `pin_tx` | Drives the transmitter pin as section 2.7 says |
| `or25_clk` | in `clk_ref`; out `clk_fast`, `clk_sys`, `pll_lock` | The PLL with the settings of `clocking_cdr.md` section 2.2 for a reference of $512 \cdot f_s$ |

### 2.7 Transmitter Pin and Ring Bypass, `or25_tx_io`

**Source:** `ORIGINAL`

| `mode` | Pin |
| :---: | :--- |
| 0, 3 | Dark (0) |
| 1 | Bypass: repeats the samples of the receiver pin, 4 per UI, `phy_layer.md` section 6.2 |
| 2 | `tx_ui`, 1 UI per `clk_sys` cycle |

- `mode` and `tx_ui` change with `clk_sys`, `fast_rise` and `fast_fall` with `clk_fast`. The last register is in the I/O cell and runs on `clk_fast`, with DDR output.
- **Bypass delay:** constant, at most 4 UIs from the receiver pin to the transmitter pin. This includes `or25_rx_io`.
- **Delay of `tx_ui`:** constant, at most 4 UIs. A UI lasts exactly two periods of `clk_fast` on the pin.
- A change of `mode` takes effect within 4 UIs and no light comes from a source that neither the old nor the new mode selects. Pulses may be cut at that moment.
- The pin is dark from time 0 in simulation, even if `tx_ui`, `fast_rise` and `fast_fall` are X while `mode` is 0. The internal copy of `mode` starts as 0.

The cells take or give the second value of a pair at the falling edge of `clk_fast`. These paths have half a period, 5.09 ns at 48 kHz if the duty cycle is 50 %, so their registers have fixed places next to the pins. With them, `nextpnr-ice40` gives 4.0 ns for the receiver pin and 4.08 ns for the transmitter and the test pin, and no other place or cell gives less. The duty cycle of `clk_fast` may therefore go down to 40.1 % at the slow corner. Measure it on the board if samples or pulses look uneven.

## 3. Top Level, `or25_top`

The ports have the names in `hw/pins.pcf`. What the host sees is in `host_interface.md`. This section says how the parts are connected and what the pins do.

**Source:** `ORIGINAL`

| Parameter | Default | Meaning |
| :--- | :---: | :--- |
| `ALLOW_TX` | 0 | 0: the transmitter and everything that only it needs do not exist, and `fot_tx` is a constant 0. 1: they exist. Rule 4 in `SOURCES.md` section 1 says when a build with 1 may be used. |

### 3.1 Clocks and Resets

**Source:** `ORIGINAL`, frequencies from `clocking_cdr.md` section 2 and `host_interface.md` section 1

| Clock | Drives | Reset |
| :--- | :--- | :--- |
| `clk_host` | Host port, clock control, LEDs | On for the first 128 cycles after configuration, never again |
| `clk_sys` | Everything else but the I/O cells | On while the PLL is not locked or `CORE_CTRL.run = 0`. It starts at once, even if `clk_sys` has stopped, lasts at least 16 cycles, and ends in step with `clk_sys`. |
| `clk_fast` | The I/O cells of `fot_rx`, `fot_tx` and `rx_test` | None |

- `pll_lock` may drop for less than a cycle of `clk_host`. That resets `clk_sys` all the same, so the `clk_host` side of each crossing takes its reset from the reset of `clk_sys` and not from `pll_lock`. `CORE_STATUS.pll_locked` goes to 0 for at least one cycle.
- After configuration the gateware sets up the `Si5351A` without help from the host. `clk_ref` then starts, the PLL locks, and the host sets `run`.
- While `clk_ref` is missing, the registers work, and only the `clk_sys` side stands still. When it comes back, reception starts again without the host. The counters keep their values, the records are lost.
- If the `Si5351A` loses its registers, for example after a dip of its supply, `clk_ref` stops and `pll_locked` goes to 0. The gateware itself notices the chip only at its next trim, and then sets `IRQ_STATUS.clock_fault` if the chip does not answer. To set up the chip at once, the host can write the other `CLOCK_CTRL.rate`, wait for `CLOCK_STATUS.ready = 1`, and write the old one.
- A new `CLOCK_CTRL.rate` sets up the chip again. `CORE_STATUS.pll_locked` goes to 0 in between if `clk_ref` stops. The host may do this with `run = 1`.

### 3.2 Crossings Between the Clocks

All crossings are in `or25_top`, except those inside `or25_spi_slave`, `or25_record_port` and `or25_slot_map`.

**Source:** `ORIGINAL`

| Signals | Way |
| :--- | :--- |
| `cfg_` settings | None. They change only while `clk_sys` is in reset. |
| `run_` settings | `or25_sync_bits`. The role counts as 0 (off) while `CLOCK_STATUS.ready = 0`, because `clk_ref` may stop at any moment then. |
| Slot maps | `or25_slot_map` |
| Status in `CORE_STATUS` | `or25_sync_snapshot`, held at 0 while the PLL is not locked or `run = 0`. `pll_locked` and `light` do not come from `clk_sys` and are always right. |
| Events and counters | `or25_sync_pulse`, one for each |
| Phase sum and slip count for `or25_clock_loop` | Together, so that a pair from the same frame arrives in the same cycle |
| `align` from `or25_clock_loop` | `or25_sync_pulse` |
| Records | `or25_record_port`, 16384 words for `CAPTURE_DATA` and 512 for `CONTROL_DATA` |

**Source:** `ORIGINAL`

| Register field | Counts or shows |
| :--- | :--- |
| `IRQ_STATUS.lock_gained`, `lock_lost`, `LOCK_COUNT.low` | `locked` of `or25_frame_lock` going to 1; its `lost`, for the event and for the counter |
| `LOCK_COUNT.high` | `block_locked` of `or25_block_sync` going to 0 |
| `FRAME_ERRORS.low`, `.high` | `frame_end` with `frame_bmc_ok = 0`; with `frame_bmc_ok = 1` and `frame_parity_ok = 0` |
| `BLOCK_COUNT.low`, `.high` | `blk_valid`; `blk_valid` with `blk_crc_ok = 0` |
| `IRQ_STATUS.ring_changed` | Each change of `CORE_STATUS.ring_closed`, also when a stop of `clk_sys` or `run = 0` sets it to 0 |
| `IRQ_STATUS.pll_lost` | `CORE_STATUS.pll_locked` going to 0 |

- A reset of the `clk_sys` side is not a loss of lock: it gives no `lock_lost` and counts nothing.

### 3.3 Pins

**Source:** `ORIGINAL`

| Pin | Function |
| :--- | :--- |
| `fot_rx`, `fot_rx_status` | Receiver. `fot_rx_status` is 0 while there is light. |
| `rx_test` | Repeats the samples of `fot_rx` whenever the PLL runs |
| `fot_tx` | Section 2.7, with the role from `CORE_CTRL` through section 8.1. Dark while `rst = 1` and while the clock chip is not set up. |
| `i2c_scl`, `i2c_sda` | Section 7.1. Open drain: pulled low or released, never driven high. |
| `hspi_*` | `host_interface.md`. `hspi_miso` is driven only while `hspi_cs_n = 0`. |
| `i2s_*` | Section 5.3. 0 while `rst = 1`; without `clk_sys` they keep their level. `i2s_sdin` passes one register before `or25_i2s`. |
| `led_green_n` | 0 (on) while `CORE_STATUS.frame_locked = 1` |
| `led_red_n` | 0 (on) while the PLL is locked and there is no light |
| `uart_tx` | 1. `uart_rx` is not used. |

- Both LEDs are off (1) while the PLL is not locked. The LED pins are open drain in hardware, so 1 means released. `nextpnr-ice40` has no `SB_IO_OD` cell, so they are plain outputs.
- **Known limit:** the output cell of `fot_tx` belongs to `clk_fast`. If `clk_ref` stops while the node sends, the pin keeps its last level, which can be light, until the clock is back. A broken `Si5351A` or oscillator is the only cause, because a planned stop turns the transmitter off first. A steady level carries no signal, so the next node sees a dark or a stuck input and not wrong frames.

### 3.4 Synthesis

**Source:** `ORIGINAL`, measured on UP5K-SG48 with the tool versions of CI

- `synth_ice40 -dsp -device u`. Without `-device u` Yosys counts with the delays of another iCE40.
- Yosys saves area on every path that is shorter than the longest one it works on at the same time. `clk_host` has twice the period, so its logic would make the paths of `clk_sys` longer. The large modules on `clk_host` and `or25_cdr` therefore have the attribute `keep_hierarchy`.

### 3.5 Time to Work

With a signal that keeps the limits of `phy_layer.md`, and the start values of all settings:

**Source:** `ORIGINAL`

| From | To | At most |
| :--- | :--- | :--- |
| End of configuration | `CLOCK_STATUS.ready = 1`, if the chip answers | 20 ms |
| PLL locked and `run = 1`, with frames arriving | `CORE_STATUS.frame_locked = 1` | 32 frames |
| Frame lock | First audio samples and first capture record with the data of a received frame | 8 frames |
| Frame lock | Block lock | 48 frames |
| Frame lock, with role slave and `CLOCK_CTRL.track = 1` | `CORE_STATUS.tx_mode = 2`, on a ring up to 1100 ppm off the nominal rate | 60 ms |

## 4. Framing, `rtl/framing`

`clk` is `clk_sys`. A loss of the PLL lock resets all modules, so the model's `pll_locked = False` has no input here.

### 4.1 `or25_frame_lock`

Finds the frames and decodes them, `clocking_cdr.md` section 4. Model: `Or25FrameLockFsm` with a `FrameWireProfile`. In each cycle the model takes the UIs of that cycle, `in_ui[0]` first.

**Source:** `ORIGINAL`

| Port | Direction | Width | Meaning |
| :--- | :---: | :---: | :--- |
| `clk`, `rst` | in | 1 | |
| `in_n`, `in_ui`, `in_pre0`, `in_pre1` | in | 2 each | Outputs of `or25_preamble` |
| `cfg_k_lock`, `cfg_k_loss` | in | 4 each | 1 to 15. Default 3. |
| `cfg_los_timeout` | in | 8 | 2 to 255. Default 64. Preambles have 3 equal UIs in a row, so a lock needs at least 3. |
| `cfg_msb_first`, `cfg_parity_bd` | in | 1 each | `FrameWireProfile` |
| `state` | out | 2 | `FrameLockState` after this cycle |
| `locked` | out | 1 | The model's `frame_locked` after this cycle |
| `checkpoint` | out | 1 | A UI of this cycle had `ui_cnt = 7`, and the model was locked after it. For `or25_pfd`. |
| `lost` | out | 1 | The model gave the result for leaving `LOCKED` |
| `pos_n` | out | 2 | Number of UIs of this cycle after which the model was locked |
| `pos_ui` | out | 2 | These UIs, `pos_ui[0]` first. Unused bits are 0. |
| `pos_cnt` | out | 10 | Position in the frame (`ui_cnt`) of `pos_ui[0]`. 0 if `pos_n` is 0. |
| `byte_valid` | out | 1 | A byte of a frame is complete |
| `byte_idx` | out | 6 | Its number, 0 to 63, else 0 |
| `byte_data` | out | 8 | Its value, else 0. Byte 0 is the boundary descriptor in bits 3 to 0, bits 7 to 4 are 0. Byte 63 is the status field in bits 7 to 1 and the parity bit in bit 0. The bit order setting is already applied. |
| `frame_end` | out | 1 | The model gave the result for a completed frame |
| `frame_pre` | out | 2 | Preamble type of this frame, `PRE_NONE` if it was not recognised |
| `frame_bmc_ok`, `frame_parity_ok` | out | 1 each | `bmc_ok` and `parity_ok` of the result |
| `frame_bd` | out | 4 | Boundary descriptor of this frame |

- Latency: at most 3, equal for all outputs. Idle value: 0. `state` starts as `UNLOCKED`, which is 0.
- Byte $b$ is reported with the UI at position $16b + 15$, only while locked. Byte 63 comes together with `frame_end`.
- After a line code error, the bytes from there to the end of the frame and `frame_bd` may have any value. `byte_valid` and `byte_idx` go on as usual.
- `frame_pre`, `frame_bmc_ok`, `frame_parity_ok` and `frame_bd` are valid with `frame_end`. In other cycles they are 0.
- Two UIs in one cycle can cause two events. The first one can complete a lock that the second one ends: then `lost` is set, but `locked` is not. If `lost` comes together with `byte_valid` or `frame_end`, the byte or frame was completed first.

### 4.2 `or25_ring_monitor`

Decides whether the lock is stable and the ring closed, `phy_layer.md` section 6.4. Model: `Or25RingMonitor`.

**Source:** `ORIGINAL`

| Port | Direction | Width | Meaning |
| :--- | :---: | :---: | :--- |
| `clk`, `rst` | in | 1 | |
| `frame_end`, `lost`, `frame_pre`, `frame_bmc_ok`, `frame_parity_ok`, `frame_bd` | in | 1, 1, 2, 1, 1, 4 | From `or25_frame_lock` |
| `cfg_n_stable` | in | 14 | 1 to 16383. Default 4096. |
| `lock_stable` | out | 1 | The model's `lock_stable` |
| `bd_valid`, `bd` | out | 1, 4 | The model's `boundary_descriptor`. `bd_valid = 0` stands for `None`, and `bd` is then 0. |
| `ring_closed` | out | 1 | The model's `ring_closed` |

- Latency: at most 2, equal for all outputs. Idle value: 0.
- If `frame_end` and `lost` come together, the frame counts first.

### 4.3 `or25_block_sync`

Collects 16 frames into a control block, `control_channel.md` sections 3 and 5. Model: `Or25BlockSyncFsm` with a `ControlWireProfile`. `frame_err` of the model is a missing `frame_bmc_ok` or `frame_parity_ok`.

**Source:** `ORIGINAL`. The CRC parameters are `ASSUMED` and therefore settings.

| Port | Direction | Width | Meaning |
| :--- | :---: | :---: | :--- |
| `clk`, `rst` | in | 1 | |
| `byte_valid`, `byte_idx`, `byte_data`, `frame_end`, `lost`, `frame_pre`, `frame_bmc_ok`, `frame_parity_ok` | in | 1, 6, 8, 1, 1, 2, 1, 1 | From `or25_frame_lock` |
| `cfg_k_miss` | in | 4 | 1 to 15. Default 3. |
| `cfg_crc_poly`, `cfg_crc_init`, `cfg_crc_xorout` | in | 16 each | `Crc16Params` |
| `cfg_crc_refin`, `cfg_crc_refout` | in | 1 each | `Crc16Params` |
| `cfg_crc_first`, `cfg_crc_last` | in | 5 each | First and last covered byte, 0 to 25, first not above last |
| `block_locked` | out | 1 | The model's `block_locked` |
| `frame_index` | out | 4 | The model's `frame_index` |
| `wr_valid`, `wr_idx`, `wr_data` | out | 1, 5, 8 | One byte of the block, to be stored at `wr_idx` |
| `blk_valid` | out | 1 | A block is complete: the model returned a block |
| `blk_err_mask` | out | 16 | `last_block_frame_err_mask`, valid with `blk_valid` |
| `blk_crc_ok` | out | 1 | The CRC fits, valid with `blk_valid` |
| `align_err`, `block_err`, `start_miss` | out | 1 each | Pulse when the model's counter of that name goes up |

- The content of the block is what the last write to each of the 32 places before `blk_valid` stored. Writes for the next block come after `blk_valid`, never in the same cycle. Bytes that will not become part of a block may also be written.
- All outputs that belong to a frame come within 64 cycles after its `frame_end`, and frames are at least 512 cycles apart. Within that time `block_locked` and `frame_index` may change in any order. Afterwards they equal the model's. The pulses come once per event. Idle value of all outputs: 0. While their valid signal is 0, `wr_idx`, `wr_data`, `blk_err_mask` and `blk_crc_ok` have no meaning, but they are never X.
- `lost` is handled after a `frame_end` of the same cycle or of the 64 cycles before it, with the results of that frame still delivered. It takes effect within 64 cycles.

### 4.4 `or25_forward`

Regenerates the received frames with the local clock, `phy_layer.md` section 6.2 and `clocking_cdr.md` section 6.2. Contains the elastic buffer of 32 UIs and one `or25_bmc_tx`. Model: `forward_frame` and `filler_frame`.

The buffer has one place for each position modulo 32. The receive side writes the UI at position $p$ to place $p \bmod 32$, and the transmit side reads by `ui_cnt`. The distance between both is set by `cfg_target_offset` of `or25_pfd`, and the clock loop keeps it.

**Source:** `ORIGINAL`

| Port | Direction | Width | Meaning |
| :--- | :---: | :---: | :--- |
| `clk`, `rst` | in | 1 | |
| `en` | in | 1 | Send frames. Looked at only in cycles with `ui_cnt = 0`, as in `or25_tx_frame`. |
| `ui_cnt`, `ui_start` | in | 10, 1 | Local frame counter, as in `or25_tx_frame` |
| `locked`, `pos_n`, `pos_ui`, `pos_cnt` | in | 1, 2, 2, 10 | From `or25_frame_lock` |
| `cfg_pre_frame` | in | 8 | Preamble of filler frames, as in section 2.2 |
| `cfg_msb_first`, `cfg_parity_bd` | in | 1 each | `FrameWireProfile` |
| `ins_req` | out | 1 | Set for one cycle to ask whether a byte is to be changed |
| `ins_idx` | out | 6 | Number of the byte, 1 to 62. Valid with `ins_req`, else 0. |
| `ins_mask`, `ins_data` | in | 8 each | Bits set in `ins_mask` are replaced by the bits of `ins_data` |
| `forwarding` | out | 1 | The frame being sent is a received one, not a filler frame |
| `tx_ui` | out | 1 | As in section 2.3 |

- **Lag:** if UI $p$ comes in cycle $k$ on `pos_ui`, the cycle with `ui_cnt` $= p$ is cycle $k + g$. The module works for every lag $g$ from 3 to 27, also when it changes within a frame. With a phase error of 0 the lag is $7 - \text{target\_offset}$ modulo 1024, so 1015 gives the nominal lag of 16.
- UI number $n$ of the sent frame is the result for the cycle with `ui_cnt = n`. Latency of `tx_ui`: at most 4.
- A frame is forwarded if `locked` was 1 in every cycle from the one that delivered its UI 0 to the one with `ui_cnt = 0`. Otherwise a filler frame is sent. In both cases `prev_tx` is the last UI sent.
- If `locked` goes to 0 while a frame is being forwarded, in or before the cycle with `ui_cnt = 1020`, the frame goes on with valid line code and arbitrary bits, and its parity bit is wrong for the bits sent. If this happens in the preamble, the rest of the preamble is arbitrary too. The requests go on, and `forwarding` stays 1 until the frame ends. If `locked` goes to 0 later in the frame, the parity bit may be right or wrong.
- `ins_req` follows the rules of `byte_req` in `or25_tx_frame`: visible after edge $k$ means that `ins_mask` and `ins_data` are sampled by edge $k + 2$. The request for byte $b$ is visible after the edge that samples `ui_cnt` $= 16b - 16$ or a later one. Each forwarded frame asks for bytes 1 to 62 once each, in this order. Filler frames ask for nothing.
- The bit order setting applies to `ins_mask` and `ins_data`, as in the model.
- `en`, dark frames and jumps of `ui_cnt` work as in `or25_tx_frame`.
- `forwarding` changes at most 4 cycles after the cycle with `ui_cnt = 0`. It is 0 while dark.

## 5. Channels, `rtl/channels`

`clk` is `clk_sys` unless marked otherwise.

A **tick** is a cycle with `ui_cnt = 0`, where `ui_cnt` is `local_cnt` of `or25_pfd`. It starts a local frame.

Inputs named `byte_*`, `frame_*` and `lost` come from `or25_frame_lock`, and `bd_valid` and `bd` from `or25_ring_monitor`. The ring monitor answers up to 2 cycles after `frame_end`. A module that needs the held boundary descriptor after a frame must therefore look at it 4 cycles after `frame_end`, where it is stable.

### 5.1 `or25_frame_buffer`

Payload of the last received frames, read with the local frame counter. Used for the audio output, and by a TimingMaster to pass on the payload that has gone round the ring. Model: `Or25FrameBuffer`.

**Source:** `ORIGINAL`

| Port | Direction | Width | Meaning |
| :--- | :---: | :---: | :--- |
| `clk`, `rst` | in | 1 | |
| `byte_valid`, `byte_idx`, `byte_data`, `frame_end`, `frame_bmc_ok`, `frame_parity_ok`, `lost` | in | 1, 6, 8, 1, 1, 1, 1 | A frame without both flags is pushed as `None` |
| `bd_valid`, `bd` | in | 1, 4 | `bd_valid = 0` stands for `None` |
| `ui_start` | in | 1 | `ui_cnt` is 0: a tick. From `or25_pfd`. |
| `rd_idx` | in | 6 | Frame byte 1 to 60 to read from the frame chosen by the last tick |
| `rd_data` | out | 8 | The byte. Latency 2 from `rd_idx`. 0 for other numbers and while the model's `tick` gave `None`. |
| `rd2_idx`, `rd2_data` | in, out | 6, 8 | The same for a second reader |
| `rd_active` | out | 1 | The last `tick` gave a frame |
| `underflow`, `overflow` | out | 1 each | Pulse when the model's counter of that name goes up |

- `push_frame` takes effect at most 8 cycles after `frame_end`, `tick` at most 8 cycles after the tick. `rd_data` belongs to the new frame from 8 cycles after the tick on, until the next tick.
- If a `frame_end` and a tick are at most 8 cycles apart, either order is allowed.
- `lost` clears the held boundary descriptor in `or25_ring_monitor`, which stops the buffer at the next push or tick. No other action is needed.

### 5.2 `or25_slot_rx`

Takes the samples for the audio slots out of the frame buffer. Model: `extract_slots`.

**Source:** `ORIGINAL`. The byte order is `ASSUMED` and therefore a setting.

| Port | Direction | Width | Meaning |
| :--- | :---: | :---: | :--- |
| `clk`, `rst` | in | 1 | |
| `ui_start` | in | 1 | `ui_cnt` is 0: a tick. From `or25_pfd`. |
| `bd_valid`, `bd` | in | 1, 4 | Looked at once per frame, within 8 cycles after the tick |
| `map_slot`, `map_entry` | out, in | 3, 8 | To `or25_slot_map`. The entry of a slot is `size - 1` in bits 7 to 6 and `first_byte` in bits 5 to 0. |
| `run_lsb_first` | in | 1 | `SlotMap.lsb_first` of all slots |
| `rd_idx`, `rd_data`, `rd_active` | out, in, in | 6, 8, 1 | To `or25_frame_buffer` |
| `slot_valid`, `slot_idx`, `slot_word` | out | 1, 3, 32 | One result per slot and frame |

- All 8 slots come once per frame, in the order 0 to 7, between 8 and 500 cycles after the tick.
- A sample is made with one value of its entry, never with a mix.

### 5.3 `or25_i2s`

Serial audio port, `clocking_cdr.md` section 6.1. It always sends clocks.

**Source:** `ORIGINAL`

| Port | Direction | Width | Meaning |
| :--- | :---: | :---: | :--- |
| `clk`, `rst` | in | 1 | |
| `ui_cnt`, `ui_start` | in | 10, 1 | Local frame counter, as in `or25_tx_frame` |
| `cfg_tdm` | in | 1 | 0: I2S with 2 slots. 1: TDM with 8 slots. |
| `cfg_mclk_512` | in | 1 | Master clock $512 \cdot f_s$ instead of $256 \cdot f_s$ |
| `slot_valid`, `slot_idx`, `slot_word` | in | 1, 3, 32 | Words for the next frame |
| `cap_valid`, `cap_idx`, `cap_word` | out | 1, 3, 32 | Received words |
| `i2s_mclk`, `i2s_bclk`, `i2s_lrclk`, `i2s_sdout` | out | 1 each | To the pins, registered, all with the same latency of 1 |
| `i2s_sdin` | in | 1 | From the pin, already synchronised by one register in the I/O cell |

- With latency 1, each pin shows the value for the cycle with counter `ui_cnt`:

| Signal | I2S (`cfg_tdm = 0`) | TDM (`cfg_tdm = 1`) | Source |
| :--- | :--- | :--- | :--- |
| `i2s_mclk` | `ui_cnt[1]`, or `ui_cnt[0]` with `cfg_mclk_512` | The same | `ORIGINAL` |
| `i2s_bclk` | `ui_cnt[3]` | `ui_cnt[1]` | `ORIGINAL` |
| Bit number $m$ | `ui_cnt[9:4]`, 0 to 63 | `ui_cnt[9:2]`, 0 to 255 | `ORIGINAL` |
| `i2s_lrclk` | `ui_cnt[9]`: 0 for the left channel, slot 0 | 1 while $m = 0$, else 0 | `ORIGINAL` |
| `i2s_sdout` | Bit $m - 1$ of the frame | The same | `ORIGINAL` |

- Bit $j$ of a frame is bit $31 - (j \bmod 32)$ of the word of slot $\lfloor j / 32 \rfloor$. So data starts one bit clock after the change of `i2s_lrclk`, the most significant bit comes first, and data changes with the falling edge of `i2s_bclk`. The last bit of a frame is sent with $m = 0$ of the next one. In I2S mode slots 2 to 7 are not sent.
- The words that arrive between two ticks are sent in the frame that starts with the second one. A slot that got no word is sent as 0.
- `i2s_sdin` carries bits in the same positions. The module samples it once per bit, in one of the two cycles before the pins' next falling edge of `i2s_bclk` for TDM, and in one of the last 6 for I2S. The words of a frame come on `cap_*` once per slot in the order of the slots, at most 64 cycles after their last bit. In I2S mode slots 2 to 7 are not reported.

### 5.4 `or25_slot_tx`

Puts captured words into the frames that are sent. Model: `place_slots`.

**Source:** `ORIGINAL`

| Port | Direction | Width | Meaning |
| :--- | :---: | :---: | :--- |
| `clk`, `rst` | in | 1 | |
| `ui_cnt`, `ui_start` | in | 10, 1 | Local frame counter, as in `or25_tx_frame` |
| `run_en` | in | 1 | Allow changes to the frame |
| `bd_valid`, `bd` | in | 1, 4 | |
| `map_slot`, `map_entry`, `run_lsb_first` | out, in, in | 3, 8, 1 | As in section 5.2, for the direction to the ring |
| `cap_valid`, `cap_idx`, `cap_word` | in | 1, 3, 32 | From `or25_i2s` |
| `ins_req`, `ins_idx` | in | 1, 6 | From `or25_forward` or `or25_tx_frame` |
| `ins_mask`, `ins_data` | out | 8 each | Answer with latency 1: `ins_req` visible after edge $k$ is answered by a value that edge $k + 2$ can sample. The mask is `0xFF` for bytes that a slot fills, else `0x00`, and the data is then 0. |

- Words captured from the I2S frame that began with tick $n$ are used in the ring frame that begins with tick $n + 2$. A slot without a word counts as 0.
- `run_en`, `bd_valid` and `bd` are looked at within 64 cycles before a tick, for the frame that begins with it. Without `run_en`, or if the model's `bd` would be `None` or below 6, the whole frame has mask 0. A frame never mixes words from two I2S frames.

### 5.5 `or25_record_fifo`

FIFO for records of 32-bit words. A record becomes readable only when it is complete.

**Source:** `ORIGINAL`

| Port or parameter | Direction | Width | Meaning |
| :--- | :---: | :---: | :--- |
| `ADDR_BITS` | parameter | | Depth is $2^{\text{ADDR\_BITS}}$ words |
| `USE_SPRAM` | parameter | | 0: block RAM. 1: two `SB_SPRAM256KA` side by side, only with `ADDR_BITS = 14`. |
| `clk`, `rst` | in | 1 | |
| `wr_valid`, `wr_data` | in | 1, 32 | One word of the body of the current record |
| `wr_commit`, `wr_header` | in | 1, 32 | End of the record. The header is placed before its body. Not together with `wr_valid`. |
| `wr_abort` | in | 1 | Forget the current record. Not together with the other two. |
| `dropped` | out | 1 | Pulse: a record did not fit and was thrown away |
| `rd_valid`, `rd_data`, `rd_ready` | out, out, in | 1, 32, 1 | Words in order. A word is taken in each cycle with `rd_valid` and `rd_ready`. `rd_data` stays the same while `rd_valid = 1` and `rd_ready = 0`. |
| `level` | out | `ADDR_BITS + 1` | Words of complete records not yet taken, at most 8 cycles old |
| `total` | out | `ADDR_BITS + 1` | Words of all complete records since the reset, modulo $2^{\text{ADDR\_BITS} + 1}$ |

- `wr_valid`, `wr_commit` and `wr_abort` come at least 8 cycles apart from each other.
- `or25_record_writer` is the write side: it says where each word goes and which records are thrown away. `or25_record_port` uses it too.
- A record of $n$ body words needs $n + 1$ places. At least $2^{\text{ADDR\_BITS}} - 4$ places are usable. A record that does not fit when one of its words or its header arrives is dropped as a whole, with one `dropped` pulse at its `wr_commit`. The records before it stay intact, and the next record starts afresh.
- A committed record can be read at most 16 cycles later. With `rd_ready = 1`, at least one word comes every 4 cycles.

### 5.6 `or25_block_recorder` and `or25_capture`

They turn control blocks and frames into records for `or25_record_fifo`. Models: `block_record` and `capture_record`.

**Source:** `ORIGINAL`

| Module | Input | Setting | Record |
| :--- | :--- | :--- | :--- |
| `or25_block_recorder` | `wr_valid`, `wr_idx`, `wr_data`, `blk_valid`, `blk_err_mask`, `blk_crc_ok` of `or25_block_sync` | `run_en` | `block_record`, one for each `blk_valid` |
| `or25_capture` | All `byte_*` and `frame_*` outputs of `or25_frame_lock` and `lost` | `run_streaming`, `run_packet`, `run_control` | `capture_record`, one for each `frame_end` |

- Outputs of both: `rec_valid`, `rec_data`, `rec_commit`, `rec_header`, `rec_abort`, with the names and rules of the write side of `or25_record_fifo`.
- The sequence number starts at 0 after reset and goes up by 1 with each `blk_valid` or `frame_end`, also if nothing is recorded, so gaps show lost records.
- In `or25_capture` the settings are looked at once per frame, at `byte_idx = 0`, so that a record is never a mix. After a line code error the record has the header only. Body words that are already written must then be given up with `rec_abort`. A module that writes a record only after its frame is complete has no use for `rec_abort`.
- A record is complete at most 500 cycles after its `blk_valid` or `frame_end`. Writes for the next block may come right after `blk_valid`, so `or25_block_recorder` needs room for two blocks.
- Frames that began before a reset or before the lock was gained give no record. `lost` gives up the current frame.

### 5.7 `or25_async_fifo`

Small FIFO between two clocks.

**Source:** `ORIGINAL`

| Port or parameter | Direction | Width | Meaning |
| :--- | :---: | :---: | :--- |
| `WIDTH`, `ADDR_BITS` | parameter | | Depth is $2^{\text{ADDR\_BITS}}$ words |
| `wr_clk`, `wr_rst` | in | 1 | Write side |
| `wr_valid`, `wr_data`, `wr_ready` | in, in, out | 1, `WIDTH`, 1 | A word is stored in each cycle with `wr_valid` and `wr_ready` |
| `rd_clk`, `rd_rst` | in | 1 | Read side |
| `rd_valid`, `rd_data`, `rd_ready` | out, out, in | 1, `WIDTH`, 1 | As in section 5.5 |

- The clocks have no fixed relation. Pointers cross as Gray code through two registers.
- A reset of either side empties the whole FIFO: each side's reset is held inside the module until the other side has seen it. While a side is in reset, its `wr_ready` or `rd_valid` is 0. The reset ends only if both clocks run. A word offered in the first cycle of a reset may be read or lost. While one side alone is in reset, the other side may stop too. Both go on at most 12 cycles of both clocks after the last reset ends.
- `sim/formal/fifo_proof.sby` proves for `or25_async_fifo` and `or25_record_fifo` that no word is lost, repeated or changed, and that records stay whole.

### 5.8 `or25_slot_map`

Slot settings between the host and the audio modules. Two block RAMs hold the entries and are the crossing between the clocks, because flip-flops for 128 bits and two more for the crossing of each bit take a tenth of the FPGA.

**Source:** `ORIGINAL`

| Port | Direction | Width | Meaning |
| :--- | :---: | :---: | :--- |
| `wr_clk`, `wr`, `wr_addr`, `wr_data` | in | 1, 1, 2, 32 | `clk_host` side. One word of `RX_MAP` or `TX_MAP`; `wr_addr` is 0 and 1 for `RX_MAP`, 2 and 3 for `TX_MAP`. |
| `clk` | in | 1 | `clk_sys` side |
| `rx_slot`, `rx_entry` | in, out | 3, 8 | The entry of the slot that was asked for one cycle before (latency 1) |
| `tx_slot`, `tx_entry` | in, out | 3, 8 | The same for the direction to the ring |

- There is no reset. All entries are 0 when the FPGA has been configured.
- An entry that is read while it is written may have any value once. The entries are `run_` settings, so this is allowed for the frame of the change.

## 6. Host Port, `rtl/host`

Function and protocol: `host_interface.md`. The registers are generated from `rdl/or25_regs.rdl` into `rtl/host/generated`; never edit those files.

`clk` is `clk_host` in this section, except in modules that name both clocks. `clk_host` can be anywhere from 19.2 to 28.8 MHz and must meet timing at 28.8 MHz.

### 6.1 `or25_spi_slave`

SPI port to a simple register bus. Its shift registers run on `spi_sck`, everything else on `clk`.

**Source:** `ORIGINAL`

| Port | Direction | Width | Meaning |
| :--- | :---: | :---: | :--- |
| `clk`, `rst` | in | 1 | |
| `spi_cs_n`, `spi_sck`, `spi_mosi` | in | 1 each | From the pins |
| `spi_miso`, `spi_miso_oe` | out | 1 each | To the pin's cell. `spi_miso_oe = 1` drives the pin and depends only on `spi_cs_n`. |
| `bus_rd` | out | 1 | Set for one cycle to ask for the word of register `bus_addr` |
| `bus_wr` | out | 1 | Set for one cycle to write `bus_wdata` to register `bus_addr` |
| `bus_addr` | out | 8 | Register number. Valid with `bus_rd`, `bus_wr` and `bus_taken`. |
| `bus_wdata` | out | 32 | Valid with `bus_wr` |
| `bus_rdata` | in | 32 | If `bus_rd` is visible after edge $k$, sampled by edge $k + 2$ |
| `bus_taken` | out | 1 | Set for one cycle when the host has clocked the first bit of a word. `bus_addr` is its register. |

- At most one of `bus_rd`, `bus_wr` and `bus_taken` is set in a cycle.
- For each word: `bus_rd` comes first, and `bus_taken` when the host reads it. After a `bus_taken`, the `bus_rd` for the next word comes at least 4 cycles later, so that a FIFO can move on.
- `bus_wr` comes at most 6 cycles after the last bit of the word.
- A transfer that is aborted at any bit leaves no trace: the next transfer works, provided `host_interface.md` section 2 is met. Words that were complete before the abort have been written or taken.
- `rst` may be released at any time, also during a transfer. That transfer is ignored. If `rst` is released before the first edge of `spi_sck`, it is either ignored or carried out as a whole.
- No `spi_sck` edge is needed between transfers.

### 6.2 Clock Crossings

**Source:** `ORIGINAL`

| Module | Ports and parameters | Function |
| :--- | :--- | :--- |
| `or25_sync_bits` | `WIDTH`; in `clk`, `d`; out `q` | Two registers for each bit. The bits are independent of each other. No reset; starts as 0. |
| `or25_sync_pulse` | in `src_clk`, `src_rst`, `src_pulse`, `dst_clk`, `dst_rst`; out `dst_pulse` | One pulse of 1 cycle for each `src_pulse`, if these are at least 4 cycles of the slower clock apart. A reset on either side gives no pulse. |
| `or25_sync_snapshot` | `WIDTH`; in `src_clk`, `src_rst`, `src_data`, `dst_clk`, `dst_rst`; out `dst_data` | `dst_data` always equals a value that `src_data` had in a single `src_clk` cycle, at most 1 µs before, in the order they had. It is 0 while `dst_rst` is set and until the first value has arrived. It goes on after a reset of one side alone, without a mixed value. |
| `or25_sync_word` | `WIDTH`; in `src_clk`, `src_rst`, `src_valid`, `src_data`, `dst_clk`, `dst_rst`; out `dst_valid`, `dst_data` | `or25_sync_pulse` with a word. `dst_data` is the word of the pulse in the cycle with `dst_valid`, and any value otherwise. |

### 6.3 `or25_record_port`

Brings the records of section 5.6 to the host. With `USE_SPRAM = 1` it contains one `or25_record_fifo` and one `or25_async_fifo`, because an SPRAM has one port and one clock. Otherwise a block RAM is written on one clock and read on the other.

**Source:** `ORIGINAL`

| Port or parameter | Direction | Width | Meaning |
| :--- | :---: | :---: | :--- |
| `ADDR_BITS`, `USE_SPRAM` | parameter | | As in `or25_record_fifo` |
| `src_clk`, `src_rst` | in | 1 | `clk_sys` side |
| `rec_valid`, `rec_data`, `rec_commit`, `rec_header`, `rec_abort` | in | 1, 32, 1, 32, 1 | As in section 5.6 |
| `clk`, `rst` | in | 1 | `clk_host` side |
| `word` | out | 32 | The next word, or 0 if there is none |
| `taken` | in | 1 | Go on to the next word. Ignored if there is none. |
| `level` | out | `ADDR_BITS + 1` | Words that the host can read |
| `dropped` | out | 1 | Pulse on `clk` for each record that did not fit |

- Records are at least 16 cycles of `src_clk` apart, from one `rec_commit` to the next.
- `level` is never larger than the number of words the host can take without waiting, provided that it takes no more than one word per 1 µs and starts at least 1 µs after `level` was read. It reaches the true number within 2 µs.
- After `taken`, `word` is the next word 3 cycles later at the latest, if `level` said there was one.
- Both resets are applied together, as in section 5.7. They empty the port.

### 6.4 `or25_host_regs`

The generated register block with flat ports, the interrupt, and the write lock.

**Source:** `ORIGINAL`

| Ports | Meaning |
| :--- | :--- |
| `clk`, `rst`, `bus_*` | From `or25_spi_slave`. `bus_rdata` has the timing of section 6.1. |
| One output for each field that other modules read | Named after register and field in lower case, for example `core_ctrl_run` or `line_preamble_block`. `CAPTURE_CTRL.threshold`, `IRQ_ENABLE` and the events of `IRQ_STATUS` are used only here and have no output. |
| `map_wr`, `map_addr` | To `or25_slot_map`, together with `bus_wdata`: a word of `RX_MAP` or `TX_MAP` is written |
| One input for each field that the hardware writes | Named the same way, for example `core_status_light` |
| One input `ev_*` for each event bit of `IRQ_STATUS`, and `cnt_*` for each counter | A pulse of 1 cycle sets the bit or counts up by 1. The counters are named after register and field, for example `cnt_lock_count_low`. |
| `capture_taken`, `control_taken` | Pulse for `bus_taken` with the number of `CAPTURE_DATA` or `CONTROL_DATA` |
| `irq_n` | Registered, for the pin `hspi_irq_n` |

- The slot maps are in block RAM. They start as 0 when the FPGA has been configured and keep their value during `rst`.
- `IRQ_STATUS.capture_ready` and `control_ready` are made here from the levels. `capture_ready` is 0 while the level is 0.

## 7. Clock Control, `rtl/clock`

Function and model: `clocking_cdr.md` section 5.3 and `clock.py`. `clk` is `clk_host` unless marked otherwise, because `clk_sys` does not exist before the `Si5351A` runs.

### 7.1 `or25_si5351`

Sets up the `Si5351A` over I2C and keeps its frequency at the trim.

**Source:** `ORIGINAL`

| Port | Direction | Width | Meaning |
| :--- | :---: | :---: | :--- |
| `clk`, `rst` | in | 1 | |
| `run_rate` | in | 1 | `ClockRate`: 0 for 44.1 kHz, 1 for 48 kHz |
| `run_trim` | in | 17 | Signed trim. Values beyond the limit count as the limit. |
| `scl_low`, `sda_low` | out | 1 each | 1 pulls the line low |
| `scl_in`, `sda_in` | in | 1 each | Lines, not yet synchronised |
| `ready` | out | 1 | The chip was set up for the present rate |
| `fault` | out | 1 | Pulse: a transfer was not acknowledged, or a line stayed low |

- **Start:** 9 clock pulses and a stop condition, in case the chip was left inside a transfer. Then register 0 is read until its bit 7 is 0 (`clocking_cdr.md` section 5.3), if needed with the 9 clock pulses before each read. A chip that is still starting is not a fault. Then `setup_writes` for the present rate and trim.
- **New trim:** after set-up, each change of `run_trim` leads to a write of `feedback_registers`. If the trim changes during a transfer, the last value is written after it. A transfer never mixes two trims. The write begins at most 100 cycles after the change if the bus is idle.
- **New rate:** `ready` goes to 0 and the whole set-up runs again.
- **After a fault:** `ready` goes to 0, and the start is repeated after 2 to 20 ms, as often as needed.
- Each register block of `setup_writes` is one transfer that begins at its first register. The clock on `scl` is at most 400 kHz at `clk` $= 28.8$ MHz, low for at least 1.3 µs and high for at least 0.6 µs, and data changes only while it is low. The other limits are those of the fast mode in the I2C specification.
- If `scl_in` stays low while it is released, the module waits for it, and reports a fault after 1 to 10 ms.
- `ready` goes to 1 after the last write of the set-up.

### 7.2 `or25_phase_sum`

On `clk_sys`. Sums the phase error for the loop.

**Source:** `ORIGINAL`

| Port | Direction | Width | Meaning |
| :--- | :---: | :---: | :--- |
| `clk`, `rst` | in | 1 | |
| `locked` | in | 1 | From `or25_frame_lock` |
| `phase_valid`, `phase_err` | in | 1, 10 | From `or25_pfd` |
| `sum_valid`, `sum` | out | 1, 17 | Pulse with the signed sum of 128 results in a row. `sum` keeps its value until the next one. |

- A cycle with `locked = 0` starts a new sum. Results in such a cycle do not count. Latency: at most 2.

### 7.3 `or25_clock_loop`

The loop filter. Model: `Or25ClockLoop`.

**Source:** `ORIGINAL`

| Port | Direction | Width | Meaning |
| :--- | :---: | :---: | :--- |
| `clk`, `rst` | in | 1 | |
| `run_rate` | in | 1 | |
| `run_manual`, `run_manual_trim` | in | 1, 17 | Model inputs of the same names |
| `run_fast_kp`, `run_fast_ki`, `run_narrow_kp`, `run_narrow_ki` | in | 4 each | `LoopGains`. `kp` is at most 8. |
| `locked` | in | 1 | Frame lock |
| `sum_valid`, `sum` | in | 1, 17 | `err_sum` of the model |
| `slip_valid`, `slip` | in | 1, 16 | `slip` of the model |
| `trim` | out | 17 | |
| `align` | out | 1 | Pulse for each step of the model with `align` |
| `state` | out | 3 | `ClockLoopState` |
| `ready` | out | 1 | The model is in `FAST` or `TRACK`, and `align` has been carried out: 1 from the second `sum_valid` after the slip count that led to `FAST` |

- The model takes one step whenever `sum_valid` or `slip_valid` is set, or `locked` or `run_manual` changes, or `run_manual_trim` changes while `run_manual = 1`. `fast_updates`, `fast_limit` and `reacquire_limit` have the model's defaults.
- Such events are at least 64 cycles apart, except that `sum_valid` and `slip_valid` may come together and then are one step. The outputs show the result at most 64 cycles after the event.
- `rst` gives the state of a new model object.
- A change of `run_rate` affects the next slip count only.

## 8. Node Control, `rtl/node`

On `clk_sys`.

### 8.1 `or25_node_ctl`

Decides what the transmitter does, `phy_layer.md` section 6.2.

**Source:** `ORIGINAL`

| Port or parameter | Direction | Width | Meaning |
| :--- | :---: | :---: | :--- |
| `ALLOW_TX` | parameter | | 0: `tx_mode` is the constant 0 |
| `clk`, `rst` | in | 1 | |
| `run_role` | in | 2 | 0 off, 1 bypass, 2 slave, 3 master |
| `run_wake` | in | 1 | A slave sends although it gets no light |
| `light` | in | 1 | From `fot_rx_status`, already synchronised |
| `settled` | in | 1 | From `or25_pfd` |
| `loop_ready` | in | 1 | `ready` of `or25_clock_loop`. A slave must not send before the alignment, because that makes the local frame counter jump. |
| `ui_start` | in | 1 | `local_start` of `or25_pfd` |
| `tx_mode` | out | 2 | `mode` of `or25_tx_io` |
| `forward_en`, `master_en` | out | 1 each | `en` of `or25_forward` and of `or25_tx_frame` |

| Role | State | `tx_mode` | Next state | Source |
| :--- | :--- | :---: | :--- | :--- |
| Off | Dark | 0 | | `ORIGINAL` |
| Bypass | Dark while there is no light, else bypass | 0, 1 | | `ORIGINAL` |
| Slave | Dark | 0 | Bypass with light. Forward with `run_wake`. | `phy_layer.md` section 6.2, `ORIGINAL` |
| Slave | Bypass | 1 | Forward once `settled` and `loop_ready`, or with `run_wake`. Dark without light. | `phy_layer.md` section 6.2, `ORIGINAL` |
| Slave | Forward | 2 | Dark without light, unless `run_wake`. Not back to bypass after a loss of lock. | `phy_layer.md` section 6.2, `ORIGINAL` |
| Master | Send | 2 | | `phy_layer.md` section 6.1, `ORIGINAL` |

- `light` counts as lost after 16 frames without it, and as present after 2 frames with it, so that single pulses of the status pin change nothing.
- A change to `tx_mode = 2` happens at the start of a frame, so that the first thing sent is a whole frame. `forward_en` and `master_en` are never both 1, and both are 0 unless `tx_mode` is 2 or about to be 2 for the next frame.
- A change away from `tx_mode = 2` may cut a frame. After any change of `run_role`, the state is that of the new role within 2 frames.
- `tx_mode` is 0 while `rst = 1` and with `ALLOW_TX = 0`.

### 8.2 `or25_master_source`

What a TimingMaster puts into its frames: the payload that has gone round the ring, with the node's own audio slots, through `or25_tx_frame`.

**Source:** `ORIGINAL`

| Port | Direction | Width | Meaning |
| :--- | :---: | :---: | :--- |
| `clk`, `rst` | in | 1 | |
| `en`, `ui_cnt`, `ui_start` | in | 1, 10, 1 | As for `or25_tx_frame` |
| `run_bd` | in | 4 | Boundary descriptor to send on a closed ring. Values below 6 count as 4. |
| `run_pattern` | in | 1 | Send the test pattern, not the payload from the ring |
| `lock_stable` | in | 1 | From `or25_ring_monitor` |
| `byte_req`, `byte_idx` | in | 1, 6 | From `or25_tx_frame` |
| `rd_idx`, `rd_data` | out, in | 6, 8 | To an `or25_frame_buffer` of its own |
| `ins_mask`, `ins_data` | in | 8 each | From `or25_slot_tx`, which gets `byte_req` and `byte_idx` as its request |
| `pre_type`, `bd`, `status`, `byte_data` | out | 2, 4, 7, 8 | To `or25_tx_frame`, with the timing of section 2.4 |

- Frames come in groups of 16. The first has `PRE_BLOCK`, the others `PRE_FRAME`. The count starts when `en` becomes 1.
- `byte_data` follows `ins_mask` and `ins_data` without a register, because these come just in time for the timing of section 2.4. This is an exception to rule 4 of section 1. `spi_miso_oe` in section 6.1 is another one.
- `bd` is `run_bd` while `lock_stable = 1`, else 4 (`phy_layer.md` section 6.4). `status` is 0.
- Bytes 1 to 60 come from the frame buffer, with the bits in `ins_mask` replaced by `ins_data`. The buffer gives 0 while it has nothing. With `run_pattern = 1` the test pattern takes the place of the buffer, and `ins_mask` works as before. Bytes 61 and 62 are 0: this gateware does not send on the control channel, because the check sum is `ASSUMED`.
- **Test pattern.** A closed ring without audio carries only zeros, which is the easiest signal for the optical parts. The pattern has all runs of up to 14 equal bits. Each bit is the XOR of the bits 14 and 15 places before it, and it repeats after 32767 bits. This is the well-known polynomial $x^{15} + x^{14} + 1$, not inverted. Bit 7 of byte 1 comes first, and byte 1 of a frame follows byte 60 of the frame before. The 15 bits before the first one count as 1. The pattern starts when `en` becomes 1 and goes on in every frame, also while `run_pattern = 0`. A frame in which `run_pattern` changes can have some bytes from both sources. Model: `Or25TestPattern`.
- **Not done yet:** the check that the received frames are the node's own, which `phy_layer.md` section 6.4 asks for before a valid boundary descriptor. The host must not set `run_bd` to 6 or more on a ring with another TimingMaster.

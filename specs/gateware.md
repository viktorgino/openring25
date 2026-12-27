<!-- SPDX-License-Identifier: MIT -->
# OpenRing25 Gateware Module Contracts

**Document ID:** `OR25-SPEC-GW-001`  
**Revision:** `1.2.0`  

This document defines the ports and the timing of each gateware module, so that tests and RTL can be written independently. What a module computes is defined by the other documents in `/specs` and by the reference model in `ref_model/or25_ref`. If this document and the model disagree, neither is right by default: stop and ask.

Everything here is `ORIGINAL` unless marked otherwise. Status labels are defined in [SOURCES.md](SOURCES.md).

## 1. Rules for All Modules

1. **Clock and reset.** `clk` is `clk_sys` unless a module says otherwise. `rst` is synchronous and active high. After a clock edge with `rst = 1`, all state is at its start value and all outputs have their idle value.
2. **Cycles.** "Cycle $k$" ends with rising clock edge $k$. Inputs of cycle $k$ are the values that edge $k$ samples. An output with **latency $L$** shows the result for cycle $k$ just after edge $k + L - 1$, so $L = 1$ is an ordinary registered output.
3. **Cycle 0** is the first cycle with `rst = 0`. It corresponds to the first step of a newly created model object.
4. All outputs are registered. Latencies are constant. Where only an upper limit is given, the implementation chooses the value, and tests must measure it once after reset.
5. **`cfg_` inputs** are settings. They change only while `rst = 1`.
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
| `phase_err` | out | 10 | Signed. Keeps its last value between results. |
| `phase_valid` | out | 1 | Set for one cycle with a new `phase_err` |
| `slip` | out | 16 | Signed. Only the result saturates at $\pm 32767$, not the running count. Keeps its last value between results. |
| `slip_valid` | out | 1 | Set for one cycle with a new `slip` |
| `settled` | out | 1 | The model's `settled` |

- `local_cnt` is the counter register itself: during cycle $k$ it shows the model's `local_cnt` of step $k$. It is 0 in cycle 0. An alignment takes effect in the cycle after the checkpoint, as in the model.
- As in the model, an `align` request stays pending until the next checkpoint while locked, also through a loss of lock. Checkpoints may come in any cycle, and `early` and `late` may both be set (they cancel).
- Latency of the other outputs: at most 3 and equal for all of them. Idle value: 0.

### 2.6 I/O Modules

These modules contain iCE40 primitives. `clk_fast` and `clk_sys` come from the same PLL, `clk_sys` at half the rate and with aligned edges (`clocking_cdr.md` section 2.1). None of them has a reset, so no register in the way to a pin may start as X in simulation: the transmitter must be provably dark from time 0.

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

## 3. Top Level, `or25_top`

The ports have the names in `hw/pins.pcf`. The top level grows with the gateware. Until the parts exist:

- `fot_tx` stays dark. There is no way to switch it on, because of rule 4 in `SOURCES.md` section 1.
- `i2c_scl` and `i2c_sda` are released, `hspi_miso` is not driven, `hspi_irq_n` and `uart_tx` are 1, and the I2S outputs are 0.
- `rx_test` repeats the received samples.
- `led_green_n` is on (0) while preambles are being received: it goes on within 8 frames, stays on without flicker, and goes off within 100 frames after the last preamble. Noise can also light it, because there is no frame lock yet.
- `led_red_n` is on while the PLL is locked and `fot_rx_status` reports no light.
- Both LEDs are off (1) while the PLL is not locked, also if `clk_sys` has stopped. The LED pins are open drain in hardware, so 1 means released. `nextpnr-ice40` has no `SB_IO_OD` cell, so they are plain outputs.
- The reset for `clk_sys` is held while the PLL is not locked, and released in step with `clk_sys`.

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
| `cfg_los_timeout` | in | 8 | 2 to 255. Default 64. |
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
- Two UIs in one cycle can cause two events. If `lost` comes together with `byte_valid` or `frame_end`, the byte or frame was completed first.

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
- All outputs that belong to a frame come within 64 cycles after its `frame_end`, and frames are at least 512 cycles apart. Within that time `block_locked` and `frame_index` may change in any order. Afterwards they equal the model's. The pulses come once per event. Idle value of all outputs: 0.
- `lost` is handled after a `frame_end` of the same cycle or of the 64 cycles before it, with the results of that frame still delivered.

### 4.4 `or25_forward`

Regenerates the received frames with the local clock, `phy_layer.md` section 6.2 and `clocking_cdr.md` section 6.2. Contains the elastic buffer of 32 UIs and one `or25_bmc_tx`. Model: `forward_frame` and `filler_frame`.

The buffer has one place for each position modulo 32. The receive side writes the UI at position $p$ to place $p \bmod 32$, and the transmit side reads by `ui_cnt`. The distance between both is set by `cfg_target_offset` of `or25_pfd`, and the clock loop keeps it.

**Source:** `ORIGINAL`

| Port | Direction | Width | Meaning |
| :--- | :---: | :---: | :--- |
| `clk`, `rst` | in | 1 | |
| `en` | in | 1 | Send frames. Looked at only in cycles with `ui_cnt = 0`, as in `or25_tx_frame`. |
| `ui_cnt` | in | 10 | Local frame counter, as in `or25_tx_frame` |
| `locked`, `pos_n`, `pos_ui`, `pos_cnt` | in | 1, 2, 2, 10 | From `or25_frame_lock` |
| `cfg_pre_frame` | in | 8 | Preamble of filler frames, as in section 2.2 |
| `cfg_msb_first`, `cfg_parity_bd` | in | 1 each | `FrameWireProfile` |
| `ins_req` | out | 1 | Set for one cycle to ask whether a byte is to be changed |
| `ins_idx` | out | 6 | Number of the byte, 1 to 62. Valid with `ins_req`, else 0. |
| `ins_mask`, `ins_data` | in | 8 each | Bits set in `ins_mask` are replaced by the bits of `ins_data` |
| `forwarding` | out | 1 | The frame being sent is a received one, not a filler frame |
| `tx_ui` | out | 1 | As in section 2.3 |

- **Lag:** if UI $p$ comes in cycle $k$ on `pos_ui`, the cycle with `ui_cnt` $= p$ is cycle $k + g$. The module works for every lag $g$ from 3 to 27, also when it changes within a frame.
- UI number $n$ of the sent frame is the result for the cycle with `ui_cnt = n`. Latency of `tx_ui`: at most 4.
- A frame is forwarded if `locked` was 1 in every cycle from the one that delivered its UI 0 to the one with `ui_cnt = 0`. Otherwise a filler frame is sent. In both cases `prev_tx` is the last UI sent.
- If `locked` goes to 0 while a frame is being forwarded, in or before the cycle with `ui_cnt = 1020`, the frame goes on with valid line code and arbitrary bits, and its parity bit is wrong for the bits sent. If `locked` goes to 0 later in the frame, the parity bit may be right or wrong.
- `ins_req` follows the rules of `byte_req` in `or25_tx_frame`: visible after edge $k$ means that `ins_mask` and `ins_data` are sampled by edge $k + 2$. The request for byte $b$ is visible after the edge that samples `ui_cnt` $= 16b - 16$ or a later one. Each forwarded frame asks for bytes 1 to 62 once each, in this order. Filler frames ask for nothing.
- The bit order setting applies to `ins_mask` and `ins_data`, as in the model.
- `en`, dark frames and jumps of `ui_cnt` work as in `or25_tx_frame`.
- `forwarding` changes at most 4 cycles after the cycle with `ui_cnt = 0`. It is 0 while dark.

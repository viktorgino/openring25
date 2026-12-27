<!-- SPDX-License-Identifier: MIT -->
# OpenRing25 Clocking, Digital CDR, and Timing Recovery Specification (`or25_cdr`)

**Document ID:** `OR25-SPEC-CDR-001`  
**Revision:** `1.10.0`  
**Status:** Baseline Clean-Room Specification  

## 1. Scope and Compatibility

OpenRing25 defines an open-source optical ring transceiver architecture compatible with the MOST25 physical and link layers (*MOST* is a registered trademark of the MOST Cooperation). This document specifies the FPGA clocking hierarchy for Lattice `iCE40UP5K-SG48` and `iCE40HX4K-TQ144`, the $4\times$-per-UI DDR oversampling digital Clock and Data Recovery (CDR) algorithm, the Frame Lock finite state machine (FSM), Timing Slave phase/frequency synthesis via external VCXO or `Si5351A`, synchronous I2S/TDM audio clock generation, and elastic FIFO sizing.

Status labels (`SOURCED`, `DERIVED`, `ORIGINAL`, `ASSUMED`, `CONFLICT`) and source IDs are defined in [SOURCES.md](SOURCES.md).

This document describes how OpenRing25 recovers and generates clocks. Unless marked otherwise, its parameters are `ORIGINAL`. Limits taken from `phy_layer.md` (jitter, frequency accuracy, acquisition range) keep the status they have there.

---

## 2. iCE40 Clock Architecture and Frequency Plan

### 2.1 Dual-Domain IO-Gearbox Strategy (`clk_fast` + `clk_sys`)

Lattice `iCE40UP5K-SG48` fabric logic closes timing reliably at $\ge 49.152\ \text{MHz}$ (`nextpnr-ice40 --freq 49.152`), whereas running full CDR and framing logic at $196.608\ \text{MHz}$ ($4\times$ UI rate) is infeasible on iCE40 fabric. OpenRing25 achieves **$4\times$ oversampling per UI ($8\times$ per data bit)** while keeping 100% of core logic in the **$1\times$ UI fabric clock domain (`clk_sys` = $49.152\ \text{MHz}$ max)** by combining the iCE40 internal PLL with the hardware Double-Data-Rate (DDR) `SB_IO` input flip-flops:

1. **Reference Input (`clk_ref`):** $512 \cdot f_s$ ($24.5760\ \text{MHz}$ at $48.0\ \text{kHz}$; $22.5792\ \text{MHz}$ at $44.1\ \text{kHz}$) — or $256 \cdot f_s$ ($12.2880\ \text{MHz}$ / $11.2896\ \text{MHz}$) — supplied by a local crystal (Timing Master / Sniffer), pullable VCXO, or `Si5351A` clock synthesizer (Timing Slave).
2. **PLL High-Speed DDR IO Clock (`clk_fast` = $2048 \cdot f_s$):** $98.3040\ \text{MHz}$ ($48.0\ \text{kHz}$) or $90.3168\ \text{MHz}$ ($44.1\ \text{kHz}$). Drives **only** the I/O part: the DDR cells of `fot_rx`, `fot_tx` and the test copy `rx_test`, the 1:2 gearbox registers behind `fot_rx`, and the few registers in front of the two outputs.
3. **DDR Pin Sampling ($4096 \cdot f_s$ effective sample rate):** `SB_IO` configured in DDR registered input mode (`PIN_TYPE = 6'b000000`) captures `D_IN_0` on the rising edge and `D_IN_1` on the falling edge of `clk_fast`, yielding $2 \times 98.3040\ \text{MHz} = 196.6080\ \text{MSa/s}$ ($0.25\ \text{UI} = 5.086\ \text{ns}$ resolution).
4. **Main Fabric Clock (`clk_sys` = $1024 \cdot f_s = \text{clk\_fast} / 2$):** $49.1520\ \text{MHz}$ ($48.0\ \text{kHz}$) or $45.1584\ \text{MHz}$ ($44.1\ \text{kHz}$), phase-aligned to `clk_fast` via `SB_PLL40_2F_CORE`/`PAD` (`PLLOUT_SELECT_PORTA = "GENCLK"`, `PLLOUT_SELECT_PORTB = "GENCLK_HALF"`) or `SB_PLL40_CORE` + synchronous $\div 2$ FF routed onto a dedicated `SB_GB` global clock buffer. Every `clk_sys` cycle delivers a chronologically ordered 4-sample vector `rx_q[3:0] = {s0, s1, s2, s3}` to the fabric CDR.

**On the Phase 2 board** (`ORIGINAL`, pinout in `hw/pins.pcf`):

- `clk_ref` enters on pin 36, which is not the PLL's own input pin. The gateware must use `SB_PLL40_2F_CORE`; `SB_PLL40_2F_PAD` does not fit this pinout.
- `clk_ref` is missing until the `Si5351A` has been set up. The I2C start-up logic must run from the internal oscillator `SB_HFOSC`.
- Fix the gearbox register that takes the falling-edge sample (`D_IN_1`) next to its pin with a `BEL` attribute. In test runs with `nextpnr-ice40`, 8 of 20 seeds missed timing without it and none of 20 did with it.
- Register `fot_tx` in its I/O cell on `clk_fast`, not on `clk_sys`. By the PLL's data sheet limit (0.05 UI peak-to-peak, `ICE40UP` Table 4.22), its jitter is about 68 ps RMS on `clk_fast` and about 137 ps on `clk_sys`. SP1 allows 92 ps at 48 kHz.

```mermaid
flowchart LR
    REF["VCXO / Si5351A / XO\nclk_ref = 512*fs\n(24.576 / 22.5792 MHz)"]
    PLL["iCE40 SB_PLL40_2F\nVCO = 786.432 / 722.5344 MHz"]
    IO["FOT_RX SB_IO (DDR)\nRising + Falling Edges\n196.608 / 180.6336 MSa/s"]
    GBX["1:2 IO Gearbox\n(few FFs only)"]
    CDR["4x Oversampling CDR,\nFrame Lock & Link Logic\n(clk_sys: 49.152 / 45.1584 MHz)"]

    REF --> PLL
    PLL -- "clk_fast (98.304 / 90.3168 MHz)" --> IO
    PLL -- "clk_fast" --> GBX
    PLL -- "clk_sys (49.152 / 45.1584 MHz)" --> GBX
    PLL -- "clk_sys (Global SB_GB)" --> CDR
    IO -- "{D_IN_0, D_IN_1}" --> GBX
    GBX -- "rx_q[3:0] = {s0,s1,s2,s3}" --> CDR
```

### 2.2 Exact `SB_PLL40` Parameterization (`FEEDBACK_PATH = "SIMPLE"`)

Using the iCE40 VCO relation $f_{\text{VCO}} = f_{\text{REF}} \cdot \frac{\text{DIVF} + 1}{\text{DIVR} + 1} \in [533, 1066]\ \text{MHz}$ and $f_{\text{OUT,A}} = \frac{f_{\text{VCO}}}{2^{\text{DIVQ}}}$:

**Source:** `ORIGINAL` divider choice, `DERIVED` frequencies. PLL input and VCO limits are `SOURCED` `ICE40UP` Table 4.22.

| Parameter | $44.1\ \text{kHz}$ ($512 f_s$ Ref) | $48.0\ \text{kHz}$ ($512 f_s$ Ref) | $44.1\ \text{kHz}$ ($256 f_s$ Ref) | $48.0\ \text{kHz}$ ($256 f_s$ Ref) | Unit |
| :--- | :---: | :---: | :---: | :---: | :--- |
| `clk_ref` ($f_{\text{REF}}$) | `22.579200` | `24.576000` | `11.289600` | `12.288000` | MHz |
| `DIVR` | `0` ($\div 1$) | `0` ($\div 1$) | `0` ($\div 1$) | `0` ($\div 1$) | — |
| `DIVF` | `31` ($\times 32$) | `31` ($\times 32$) | `63` ($\times 64$) | `63` ($\times 64$) | — |
| `DIVQ` (for `clk_fast`) | `3` ($\div 8$) | `3` ($\div 8$) | `3` ($\div 8$) | `3` ($\div 8$) | — |
| `FILTER_RANGE` | `3'b010` | `3'b010` | `3'b001` | `3'b001` | — |
| $f_{\text{PFD}}$ | `22.579200` | `24.576000` | `11.289600` | `12.288000` | MHz |
| $f_{\text{VCO}}$ | `722.534400` | `786.432000` | `722.534400` | `786.432000` | MHz |
| `clk_fast` ($2048 \cdot f_s$) | `90.316800` | `98.304000` | `90.316800` | `98.304000` | MHz |
| `clk_sys` ($1024 \cdot f_s$) | `45.158400` | `49.152000` | `45.158400` | `49.152000` | MHz |
| Effective DDR RX Rate ($4096 \cdot f_s$) | `180.633600` | `196.608000` | `180.633600` | `196.608000` | MSa/s |

---

## 3. $4\times$ Oversampling Digital CDR Algorithm

On every `clk_sys` cycle $c$, the CDR receives 4 quarter-UI samples $\{s_0, s_1, s_2, s_3\}$ and retains $s_{\text{prev3}}$ (sample $s_3$ from cycle $c - 1$), forming a 5-sample contiguous window $\{s_{\text{prev3}}, s_0, s_1, s_2, s_3\}$ spanning $1.25\ \text{UI}$.

### 3.1 Quarter-UI Edge Detection and Phase Error Accumulator

1. **Transition Vector (`e[0..3]`):**
   $$e_0 = s_{\text{prev3}} \oplus s_0, \quad e_1 = s_0 \oplus s_1, \quad e_2 = s_1 \oplus s_2, \quad e_3 = s_2 \oplus s_3$$
   Nominally at most one optical edge occurs per UI ($T_{\text{min\_pulse}} = 1.0\ \text{UI} = 4$ samples); if DCD/jitter narrows a 1-UI pulse so two outer edges appear in the 5-sample window, both edges participate directly in the closed-form difference voter below so symmetric pulse-width narrowing cancels out.
2. **Mid-UI Sampling Phase Pointer ($p \in \{0, 1, 2, 3\}$) and Symmetric Deadband Voter:**
   $p$ selects sample $s_p$ as the current mid-UI decision strobe:
   - Edge slot $e_p$ lies immediately **before** $s_p$ ($-0.125\ \text{UI}$ from $s_p$): a transition here arrived **late** (incoming UI clock slower than `clk_sys`, or $p$ leading eye center) and votes **$+1$**.
   - Edge slot $e_{(p + 1) \bmod 4}$ lies immediately **after** $s_p$ ($+0.125\ \text{UI}$ from $s_p$): a transition here arrived **early** (incoming UI clock faster than `clk_sys`, or $p$ lagging eye center) and votes **$-1$**.
   - Edge slots $e_{(p - 1) \bmod 4}$ and $e_{(p - 2) \bmod 4}$ lie $\ge 0.375\ \text{UI}$ away from $s_p$ inside the optimal eye-open **deadband** and vote **$0$**, preventing steady-state phase chatter at $0\ \text{ppm}$.
   - **Closed-Form Per-Cycle Phase Vote:**
     $$v = e_p - e_{(p + 1) \bmod 4} \in \{-1, 0, +1\}$$
3. **Random-Walk / Integrating Phase Filter (`err_acc`):**
   - Signed saturating counter `err_acc` with threshold $N_{\text{cdr}} = 8$ (programmable $\{4, 8, 16\}$):
     $$\text{err\_acc}' = \text{ err\_acc} + v$$
   - When `hold_after_skip == 1` (set for 1 cycle following a `0-UI` late-wrap cycle), `step` is forced to `4` (nominal) and `hold_after_skip` clears to `0`.
   - Otherwise:
     - If $\text{err\_acc}' \le -N_{\text{cdr}}$: command **early advance** (`step = 3` quarter-UIs $= 0.75\ \text{UI}$), reset `err_acc = 0`.
     - If $\text{err\_acc}' \ge +N_{\text{cdr}}$: command **late retard** (`step = 5` quarter-UIs $= 1.25\ \text{UI}$), reset `err_acc = 0`.
     - Else: command **nominal step** (`step = 4` quarter-UIs $= 1.00\ \text{UI}$), retain `err_acc = err_acc'`.
4. **Wrong-Phase Detector (`viol_cnt`, `ORIGINAL`):**
   - **Why it is needed:** pulse width distortion moves rising and falling edges apart. If $s_p$ lies between the two groups of edges, their votes cancel, or $p$ steps back and forth between two wrong positions. At $0\ \text{ppm}$ the filter above never leaves such a state. The edge slots alone cannot always tell it from a correct one, but the recovered data can: valid data has 3-UI runs only in preambles, at most two per frame, while a wrong phase stretches runs all the time.
   - A recovered UI is a **violation** if it is at least the third equal UI in a row and one of the last 4 `clk_sys` cycles, including the current one, had an edge. The second condition ignores loss of signal.
   - `viol_cnt` counts violations. It clears after 64 recovered UIs in a row without one, so preambles never add up.
   - When `viol_cnt` reaches $N_{\text{viol}} = 16$ (programmable, 8 to 31), it clears, `err_acc` clears, and the CDR makes **two late steps** (`step = 5`), in the next two cycles that are not held by `hold_after_skip`. This moves $s_p$ by half a UI, to the other side of the edges.

### 3.2 Exact Elastic UI Output & Wraparound Table (`0`, `1`, or `2` UIs per `clk_sys`)

Because an active frequency offset (up to $\pm 1000\ \text{ppm}$ plus the local reference error, prior to slave VCXO lock, or permanently on an asynchronous Passive Optical Sniffer) causes `p` to wrap across `0 <-> 3`, the CDR emits `ui_count` $\in \{0, 1, 2\}$ recovered UIs per `clk_sys` cycle according to the following exact state table:

**Source:** `ORIGINAL`

| Current Phase `p` | Commanded `step` | Next Phase `p_next` | `hold_after_skip_next` | `ui_count` | Emitted UI(s) (`ui_out[0]`, `ui_out[1]`) | Physical Step Spacing |
| :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| `0, 1, 2, 3` | `4` (Nominal) | `p` | `0` | `1` | `s[p]` | $+1.00\ \text{UI}$ ($4$ samples) |
| `3` | `3` (Early / Fast RX) | `2` | `0` | `1` | `s[2]` | $+0.75\ \text{UI}$ ($3$ samples) |
| `2` | `3` (Early / Fast RX) | `1` | `0` | `1` | `s[1]` | $+0.75\ \text{UI}$ ($3$ samples) |
| `1` | `3` (Early / Fast RX) | `0` | `0` | `1` | `s[0]` | $+0.75\ \text{UI}$ ($3$ samples) |
| `0` | `3` (Early Wrap `0->3`) | `3` | `0` | `2` | `s_prev3`, then `s[3]` | $+0.75\ \text{UI}$, then $+1.00\ \text{UI}$ |
| `0` | `5` (Late / Slow RX) | `1` | `0` | `1` | `s[1]` | $+1.25\ \text{UI}$ ($5$ samples) |
| `1` | `5` (Late / Slow RX) | `2` | `0` | `1` | `s[2]` | $+1.25\ \text{UI}$ ($5$ samples) |
| `2` | `5` (Late / Slow RX) | `3` | `0` | `1` | `s[3]` | $+1.25\ \text{UI}$ ($5$ samples) |
| `3` | `5` (Late Wrap `3->0`) | `0` | `1` | `0` | *(none in cycle $c$; `s_next[0]` emitted in $c+1$)* | $+1.25\ \text{UI}$ ($5$ samples across $c \to c+1$) |

### 3.3 Jitter and Frequency-Offset Tolerance Verification

- **Static Sampling Granularity:** $0.25\ \text{UI}$. The ideal eye-center strobe lies within $\pm 0.125\ \text{UI}$ of the true midpoint.
- **Jitter and distortion tolerance (simulated, `DERIVED`):** the reference model locks and decodes every frame after lock at the receiver output limits (SP4, `SOURCED` `OPHY25` Table 2-4, p. 22). This was checked at average distortions of $0$, $+0.316$ and $-0.15\ \text{UI}$, with and without the edge jitter that the pulse limits still allow ($0.084$ and $0.107\ \text{UI}_{\text{pp}}$), at 32 starting phases and at offsets from $-1100$ to $+1100\ \text{ppm}$. The wrong-phase detector acted at most once per run, within the first 150 UIs.
- **Beyond those limits:** $0.50\ \text{UI}_{\text{pp}}$ jitter together with $\pm 0.25\ \text{UI}$ distortion is **not** tolerated. In simulation about half of the frames are lost at $0\ \text{ppm}$, and all of them at $+300\ \text{ppm}$.
- **Frequency-Offset Tracking Capacity:** In BMC data, transitions occur at every bit boundary ($0.50$ transitions/UI minimum, $0.75$ transitions/UI average). With $N_{\text{cdr}} = 8$, the maximum trackable frequency offset is:
  $$\Delta f_{\text{max}} = \frac{0.25\ \text{UI} \times 0.50\ \text{edges/UI}}{N_{\text{cdr}}} = \frac{0.125}{8} = 15,625\ \text{ppm}$$
  This is about **14 times** the worst-case offset of $\pm 1100\ \text{ppm}$ ($\pm 1000\ \text{ppm}$ ring tolerance, `SOURCED` `OPHY25` p. 10, plus $\pm 100\ \text{ppm}$ local reference error) while filtering high-frequency random jitter via the $N_{\text{cdr}} = 8$ random-walk filter.

### 3.4 Jitter Test Method (Planned)

Later MOST documents split phase variation above 10 Hz into two kinds (`SOURCED` `PHYBASIC` p. 11). The approach is meant for any MOST network, while models and limits are set for each speed (`SOURCED` `PHYBASIC` p. 7). None exist for MOST25. OpenRing25 will use the approach in simulation and bench tests, with its own limits, which are not defined yet. The limits in `phy_layer.md` section 2.3 do not fit these tests: `OPHY25` (p. 13 and 14) divides jitter into data dependent and uncorrelated jitter and measures them in another way. It also draws the line between wander and jitter at 1 Hz, not 10 Hz.

| Measurement | Method | Filter corner on faster rings | Source |
| :--- | :--- | :--- | :--- |
| Alignment jitter: disturbs data recovery | Eye diagram against a clock recovered by a reference PLL ("golden PLL") | 125 kHz (MOST150), 62.5 kHz (MOST50) | `SOURCED` `OPHY150` Table 5-1, p. 13; `BPHY50` Table 5-1, p. 13 |
| Transferred jitter: adds up around the ring | RMS value after a low-pass jitter filter | 200 kHz (MOST150), 100 kHz (MOST50) | `SOURCED` `OPHY150` Table 5-2, p. 14; `BPHY50` Table 5-2, p. 14 |

- **No filter corner is published for MOST25.** The values for faster rings show the order of magnitude only. A test must state which value it used.
- Both filters fall by 20 dB per decade above the corner, like a single pole. The reference PLL uses rising edges (`SOURCED` `OPHY150` p. 13; `BPHY50` p. 13). The OpenRing25 CDR uses both edges, so report pulse width distortion separately.

---

## 4. Frame Lock Finite State Machine

Downstream of the CDR, recovered UIs (`0`, `1`, or `2` per `clk_sys` cycle) shift sequentially into a 9-UI shift register `sr[8:0]` (`sr[0]` = newest UI, `sr[7:0]` = candidate 8-UI preamble window, `sr[8]` = preceding trailing UI `prev_ui`).

A candidate window `sr[8:0]` satisfies `preamble_match == 1` if and only if:
- `sr[8] == 0` and `sr[7:0]` $\in \{\text{11101000}, \text{11100010}, \text{11100100}\}$, **OR**
- `sr[8] == 1` and `sr[7:0]` $\in \{\text{00010111}, \text{00011101}, \text{00011011}\}$.

### 4.1 Frame Lock Parameters

- **Lock Confirmation Threshold:** $K_{\text{lock}} = 3$ consecutive 1024-UI frames verified after initial preamble acquisition.
- **Loss-of-Lock Flywheel Threshold:** $K_{\text{loss}} = 3$ consecutive missed 1024-UI frame preambles.
- **Signal-Loss Watchdog (`los_timeout`):** $64$ consecutive UIs (or $64$ `clk_sys` cycles) with zero detected input transitions asserts `signal_lost = 1`.

```mermaid
stateDiagram-v2
    [*] --> UNLOCKED
    UNLOCKED --> PREAMBLE_HUNT : pll_locked == 1 and signal_lost == 0
    PREAMBLE_HUNT --> UNLOCKED : signal_lost == 1 or pll_locked == 0
    PREAMBLE_HUNT --> TENTATIVE_LOCK : preamble_match == 1\n(ui_cnt = 7, lock_cnt = 0, loss_cnt = 0)
    TENTATIVE_LOCK --> UNLOCKED : signal_lost == 1 or pll_locked == 0
    TENTATIVE_LOCK --> PREAMBLE_HUNT : ui_cnt == 7 and preamble_match == 0\n(false candidate / bit slip)
    TENTATIVE_LOCK --> TENTATIVE_LOCK : ui_cnt == 7 and preamble_match == 1\nand (lock_cnt + 1) < K_lock\n(lock_cnt++)
    TENTATIVE_LOCK --> LOCKED : ui_cnt == 7 and preamble_match == 1\nand (lock_cnt + 1) == K_lock [3]\n(frame_locked = 1, lock_cnt = 3)
    LOCKED --> UNLOCKED : signal_lost == 1 or pll_locked == 0\n(frame_locked = 0)
    LOCKED --> LOCKED : ui_cnt == 7 and preamble_match == 1\n(loss_cnt = 0)
    LOCKED --> LOCKED : ui_cnt == 7 and preamble_match == 0\nand (loss_cnt + 1) < K_loss\n(loss_cnt++, preamble_ok = 0)
    LOCKED --> PREAMBLE_HUNT : ui_cnt == 7 and preamble_match == 0\nand (loss_cnt + 1) == K_loss [3]\n(frame_locked = 0, loss_cnt = 0)
```

### 4.2 Frame Lock State Behavior Summary

**Source:** `ORIGINAL`

| State | `frame_locked` | Counter Behavior per Recovered UI | Transition Criterion at Frame Checkpoint (`ui_cnt == 7`) |
| :--- | :---: | :--- | :--- |
| `UNLOCKED` | `0` | Wait for `pll_locked && !signal_lost` | Immediately enter `PREAMBLE_HUNT` when optical transitions resume |
| `PREAMBLE_HUNT` | `0` | Evaluate `preamble_match` on every UI | On `preamble_match`: set `ui_cnt = 7`, `lock_cnt = 0`, `loss_cnt = 0`, enter `TENTATIVE_LOCK` |
| `TENTATIVE_LOCK` | `0` | `ui_cnt = (ui_cnt + 1) mod 1024` | At `ui_cnt == 7`: if `!preamble_match` $\rightarrow$ `PREAMBLE_HUNT`; else if `lock_cnt + 1 == 3` ($K_{\text{lock}}$) $\rightarrow$ `LOCKED`; else `lock_cnt++` |
| `LOCKED` | `1` | `ui_cnt = (ui_cnt + 1) mod 1024`; decode BMC on `ui_cnt in 8..1023` | At `ui_cnt == 7`: if `preamble_match` $\rightarrow$ `loss_cnt = 0`; else if `loss_cnt + 1 == 3` ($K_{\text{loss}}$) $\rightarrow$ `PREAMBLE_HUNT` (`frame_locked = 0`); else `loss_cnt++` and decode the frame as usual (flywheel) |

### 4.3 Frame Results and Loss-of-Lock Reporting

Frame lock reports one result per completed frame while `LOCKED`, and exactly one result each time it leaves `LOCKED`. In the results for completed frames:

**Source:** `ORIGINAL`

| Received frame | Preamble type | `preamble_ok` | Frame content | `bmc_ok` | `parity_ok` |
| :--- | :--- | :---: | :--- | :---: | :---: |
| No error | As received | `1` | Decoded | `1` | `1` |
| Wrong parity | As received | `1` | Decoded | `1` | `0` |
| Line code error | As received | `1` | None | `0` | `0` |
| Preamble not recognised | None | `0` | As in the rows above | As above | As above |

An unrecognised preamble does not make a frame invalid. It may be a super block or wakeup preamble whose waveform is unknown (`phy_layer.md` section 5.1). Frame lock keeps the frame position, so the streaming, packet and control bytes are still read correctly. After a slip of the bit stream the position is wrong. The rest of the current frame and up to $K_{\text{loss}} - 1$ further frames then have wrong content, so up to $K_{\text{loss}}$ wrong frames can be reported before lock is lost. The first of them still has `preamble_ok = 1`. Parity and the line code check catch only some of them. The result on leaving `LOCKED` tells control block sync to discard its partial block. Without it, frames from before and after a gap would be joined into one 32-byte block, and that block can still pass its CRC check.

**Source:** `ORIGINAL`

| Exit from `LOCKED` | Reported on | New state |
| :--- | :--- | :--- |
| `pll_locked == 0` | The first UI with `pll_locked == 0` | `UNLOCKED` |
| `signal_lost == 1` | The UI that reaches `los_timeout` | `UNLOCKED` |
| $K_{\text{loss}}$ consecutive missed preambles | The `ui_cnt == 7` checkpoint of the last miss | `PREAMBLE_HUNT` |

- The loss result has `frame_locked = 0` and the new state. It carries no frame and no preamble type, and its preamble, line code and parity flags are all `0`.
- The frame in progress is discarded and gets no result of its own.
- No result is given while `UNLOCKED`, `PREAMBLE_HUNT` or `TENTATIVE_LOCK`, so a long outage gives one loss result, not one per UI.
- Consumers must pass the loss result on to control block sync, which then enters `BLOCK_UNLOCKED` (see `control_channel.md`).

These results report every loss at once. The receiver itself decides when the lock is stable (`phy_layer.md` section 6.4). The host times critical unlocks: an accumulated unlocked time of 60 to 100 ms counts as a critical unlock (`SOURCED` `SPEC25` p. 199).

---

## 5. Timing Slave Clock Synthesis (Digital PFD + PI Loop Filter)

In `OR25_ROLE_TIMING_SLAVE`, the local reference clock (`clk_ref`) must be steered to match the incoming ring frame rate $f_s$ with **zero steady-state frequency error ($0\ \text{ppm}$)** and **low jitter-transfer bandwidth** to prevent jitter accumulation around multi-node rings.

```mermaid
flowchart LR
    RX["Recovered Frame Strobe\n(f_rx = fs, from Frame Lock)"]
    FB["Local Frame Counter\n(clk_sys / 1024)"]
    PFD["Digital PFD &\nCDR Slip Integrator\ne_phi[n] (at fs)"]
    PI["Discrete PI Loop Filter\nKp, Ki (fc <= 150 Hz)"]
    ACTA["Option A: 16-bit Sigma-Delta DAC\n+ 2-Pole RC LPF -> Analog VCXO"]
    ACTB["Option B: 400 kHz I2C Master\n-> Si5351A fractional feedback divider"]
    PLL2["iCE40 SB_PLL40\n-> clk_sys (1024*fs)"]

    RX --> PFD
    FB --> PFD
    PFD --> PI
    PI --> ACTA
    PI --> ACTB
    ACTA -.-> PLL2
    ACTB -.-> PLL2
    PLL2 --> FB
```

### 5.1 Digital Phase-Frequency Detector (PFD) and PI Equations

1. **Combined Frequency-Aided Phase Error ($e_\phi[n]$):**
   - A local free-running modulo-1024 reference counter `local_ui_cnt` increments once per `clk_sys` cycle.
   - Whenever the RX Frame Lock FSM hits `ui_cnt == 7` while locked (once per recovered frame $n$ at rate $f_s$), the phase detector captures the signed phase difference, wrapped to $[-512, +511]$ UIs:
     $$e_\phi[n] = \text{wrap}_{[-512, +511]}(\text{target\_offset} - \text{local\_ui\_cnt}[n])$$
     A positive value means that the ring is ahead of the local clock or faster, so the local clock must speed up.
   - **Slip count.** The wrapped phase error alone is ambiguous while the clocks are far apart. The detector therefore also reports the net number of quarter-UI steps of the CDR, `count(step == 3) - count(step == 5)`, over a window of `slip_frames` recovered frames. The two late steps of the wrong-phase detector (section 3.1, item 4) are not counted, because they do not come from a frequency offset. The offset of the ring from the local clock is $\text{slip} \cdot 0.25 / (1024 \cdot \text{slip\_frames})$. With the default of 1024 frames (about $21\ \text{ms}$ at $48\ \text{kHz}$) one step is $0.24\ \text{ppm}$, and $1100\ \text{ppm}$ gives about $4600$ steps. The result is a signed 16-bit value that saturates at $\pm 32767$.
   - The first `ui_cnt == 7` after frame lock opens the first window. Loss of frame lock discards the running window.
   - **Align.** On request, the detector moves `local_ui_cnt` at the next `ui_cnt == 7` so that the phase error becomes 0. A TimingSlave uses this once, after it has corrected the frequency and before it opens its bypass (section 6.2).
   - **Settled.** The output is set while $|e_\phi|$ has stayed below `settle_limit` for at least `settle_frames` frames in a row (defaults in section 6.2). Loss of frame lock clears it.
   - `target_offset` centers the local TX frame launch point at the midpoint of the RX-to-TX elastic buffer.
2. **Discrete-Time PI Controller (Updated at $f_s$, $48.0\ \text{kHz}$ or $44.1\ \text{kHz}$):**
   $$I[n] = \text{clamp}\!\left(I[n - 1] + K_i \cdot e_\phi[n],\ I_{\min},\ I_{\max}\right)$$
   $$u[n] = \text{clamp}\!\left(U_{\text{mid}} + K_p \cdot e_\phi[n] + I[n],\ U_{\min},\ U_{\max}\right)$$
   - Holdover behavior: when `frame_locked == 0`, freeze integrator $I[n] = I[n-1]$ (or smoothly ramp toward $U_{\text{mid}}$ on prolonged `UNLOCKED` $> 10\ \text{ms}$) so brief single-frame errors do not perturb the local audio clock.
   - Recommended loop dynamics: closed-loop $-3\ \text{dB}$ corner $f_c \in [20\ \text{Hz}, 150\ \text{Hz}]$, damping factor $\zeta \ge 0.85$, jitter peaking $\le 0.1\ \text{dB}$.

### 5.2 Supported Clock Actuator Front-Ends

**Decision:** Option B (`Si5351A`) is the main clock option for a TimingSlave. A ring may run up to $\pm 1000$ ppm away from its nominal frame rate (`SOURCED` `OPHY25` p. 10), and Option A, with the pull range of $\pm 150$ ppm of an ordinary VCXO, cannot follow every such ring. VCXOs with a pull range of $\pm 1600$ ppm exist but are hard to buy. Option A remains possible for rings known to stay within its range.

**To check before the hardware design is final:** Option A was planned for its lower jitter. Measure the jitter of the `Si5351A` clock against the transmitter input limits (SP1, `phy_layer.md` section 2.3) and for the audio clocks.

**Source:** `ORIGINAL`. Component figures are `ASSUMED` until checked against the data sheets of the chosen parts.

| Attribute | Option A: Sigma-Delta / PWM DAC + VCXO (Low Jitter, Narrow Range) | Option B: I2C Fractional PLL (`Si5351A`) (Main Option, Multi-Rate) |
| :--- | :--- | :--- |
| **External Hardware** | $24.576\ \text{MHz}$ (or $22.5792\ \text{MHz}$) $3.3\ \text{V}$ CMOS VCXO ($\ge \pm 150\ \text{ppm}$ pull range) + 2-pole passive RC LPF ($f_{\text{RC}} \approx 1.5\ \text{kHz}$) | `Si5351A-B-GT` + fixed $25\ \text{MHz}$ or $27\ \text{MHz}$ crystal |
| **FPGA Interface** | 1 GPIO pin driven by 16-bit 1st/2nd-order error-feedback $\Sigma\Delta$ modulator clocked at `clk_sys` ($49.152\ \text{MHz}$) | 2 GPIO pins (`I2C_SCL`, `I2C_SDA` at $400\ \text{kHz}$ Fast-Mode) |
| **Tuning Resolution** | $300\ \text{ppm} / 2^{16} \approx 0.0046\ \text{ppm/LSB}$ | Fractional feedback divider $a + b/c$ ($c \le 2^{20}-1$): about $0.03\ \text{ppm/LSB}$ |
| **Update Rate & Loop $f_c$** | Updated every frame ($48\ \text{kHz}$); $f_c \approx 50\text{--}150\ \text{Hz}$ | Decimated to $250\ \text{Hz}$ writes of the feedback divider (`MSNA`). Whether they cause phase jumps must be measured on the board; $f_c \approx 10\text{--}25\ \text{Hz}$ |
| **Dual $44.1 / 48\ \text{kHz}$ Support** | Requires switchable dual VCXO or $48\ \text{kHz}$ / $44.1\ \text{kHz}$ BOM variant | Software-selectable between $44.1\ \text{kHz}$ and $48.0\ \text{kHz}$ with one crystal |

**Frequency plan of the `Si5351A`** with a 25 MHz crystal. Both rates are exact, and only the feedback divider differs, so tracking changes that divider alone. The chip starts with a crystal load of 10 pF, and the board's crystal needs 8 pF (`AN619` register 183; `AN551` Table 1).

**Source:** `ORIGINAL` choice, `DERIVED` frequencies. The VCO range of 600 to 900 MHz and the divider rules are `SOURCED` `AN619` p. 2 and 3.

| Parameter | $44.1\ \text{kHz}$ | $48.0\ \text{kHz}$ |
| :--- | :---: | :---: |
| Feedback divider $a + b/c$, with $c = 1\,000\,000$ | $32 + 514048/c$ | $35 + 389440/c$ |
| VCO | $812.8512\ \text{MHz}$ | $884.736\ \text{MHz}$ |
| Output divider for `clk_ref` ($512 \cdot f_s$) | $36$ | $36$ |
| Output divider for $1024 \cdot f_s$ (optional second output) | $18$ | $18$ |
| Internal crystal load, register 183 | 8 pF, set by firmware | 8 pF, set by firmware |
| Tuning step, one count of $b$ | $0.0308\ \text{ppm}$ | $0.0283\ \text{ppm}$ |

### 5.3 Set-Up of the `Si5351A` and Loop of a TimingSlave

Model: `ref_model/or25_ref/clock.py`. All arithmetic is on integers, so the gateware gives the same numbers. The control value is the **trim**: a signed number of counts of $b$, positive for a faster clock, at most $\pm 60\,000$ (about 1700 ppm at 48 kHz).

**Set-up.** The chip's I2C address is `0x60` (`SOURCED` `SI5351` Fig. 6). After power-on, read register 0 until bit 7 is 0 (`SOURCED` `AN619` p. 13). Then write in this order, which follows the published procedure:

| Register | Value | Meaning | Source |
| :---: | :--- | :--- | :--- |
| 3 | `0xFF` | All outputs off | `SOURCED` `SI5351` Fig. 10 |
| 16 to 23 | `0x80` each | Output drivers off | `SOURCED` `SI5351` Fig. 10 |
| 15 | `0x00` | Both PLLs use the crystal | `SOURCED` `AN619` p. 18 |
| 183 | `0x92` | Crystal load 8 pF | `SOURCED` `AN619` p. 60 |
| 149 | `0x00` | No spread spectrum | `SOURCED` `AN619` p. 53 |
| 26 to 33 | From the feedback divider and the trim | PLL A | `SOURCED` `AN619` p. 3 (equations) |
| 42 to 49 | $P_1 = 4096$, $P_2 = 0$, $P_3 = 1$ | Output divider 36 | `DERIVED` `AN619` p. 5 |
| 16 | `0x4F` | `CLK0` from PLL A, integer divider, 8 mA | `ORIGINAL` choice from `AN619` p. 19 |
| 177 | `0xAC` | Reset both PLLs | `SOURCED` `SI5351` Fig. 10 |
| 3 | `0xFE` | `CLK0` on | `SOURCED` `AN619` p. 17 |

A new trim writes registers 26 to 33 in one transfer, without a PLL reset. **To check on the board:** whether this causes phase jumps.

**Loop.** It takes the slip count with `slip_frames` $= 1024$, and the sum of $e_\phi$ over 128 frames, which gives an update rate of 345 Hz at 44.1 kHz and 375 Hz at 48 kHz.

**Source:** `ORIGINAL`

| State | Meaning | Next state |
| :--- | :--- | :--- |
| `MANUAL` | The host sets the trim | `MEASURE`, once the loop is switched on and there is frame lock |
| `HOLD` | No frame lock. The trim stays. | `MEASURE` at frame lock |
| `MEASURE` | Trim frozen, waiting for a slip count from a window that lies completely in this state | `FAST`, after the trim was corrected by the slip count |
| `FAST` | First wait one update for the new clock, request an alignment, and skip one more update. Then wide loop. | `TRACK` after 16 updates in a row below 4 UIs |
| `TRACK` | Narrow loop | `FAST` from a mean error of 4 UIs on |

- `FAST` and `TRACK` go back to `MEASURE` when the mean error reaches 10 UIs, which is still inside the range of the forwarding buffer (`gateware.md` section 4.4).
- With $\Sigma e$ the sum over 128 frames: $I \mathrel{+}= \Sigma e \cdot 2^{k_i - 15}$ and $\text{trim} = I + \Sigma e \cdot 2^{k_p - 7}$, both limited to the trim range.
- One slip step is $8640 / 1024$ counts of trim at 48 kHz and $7938 / 1024$ at 44.1 kHz.

**Source:** `ORIGINAL` gains, `DERIVED` results from a simulation of the model

| Setting | Wide loop | Narrow loop |
| :--- | :---: | :---: |
| $k_p$, $k_i$ | 7, 10 | 6, 5 |
| $-3\ \text{dB}$ corner | about 30 Hz | 20 Hz |
| Peaking of the jitter transfer | Not relevant, used for a short time | 0.06 dB |

Results of the simulation: from frame lock to `settled` it takes 34 ms at 48 kHz for every offset up to 1100 ppm, and at most 50 ms at 44.1 kHz, well below $t_{\text{WaitNodes}}$. A sudden change of the ring frequency by up to 30 ppm moves the phase by at most 10 UIs. These figures replace the estimates for a narrow loop alone in section 6.2. The simulation has no jitter of the `Si5351A` and no phase jumps from its registers.

---

## 6. Synchronous I2S / TDM Clock Generation and Elastic FIFO Sizing

### 6.1 Coherent I2S / TDM Clock Dividers

All local synchronous audio clocks are generated by synchronous integer division of `clk_sys` ($1024 \cdot f_s$), guaranteeing exact phase coherence ($0\ \text{ppm}$ drift) with the ring frame rate $f_s$:

**Source:** `ORIGINAL` clock selection, `DERIVED` frequencies

| Audio Clock Signal | Ratio to $f_s$ | Divider from `clk_sys` | Frequency @ $44.1\ \text{kHz}$ | Frequency @ $48.0\ \text{kHz}$ | Usage |
| :--- | :---: | :---: | :---: | :---: | :--- |
| `I2S_MCLK_512` | $512 \cdot f_s$ | $\div 2$ | $22.579200\ \text{MHz}$ | $24.576000\ \text{MHz}$ | High-rate DAC/ADC master clock |
| `I2S_MCLK_256` | $256 \cdot f_s$ | $\div 4$ | $11.289600\ \text{MHz}$ | $12.288000\ \text{MHz}$ | Standard $256 f_s$ codec `MCLK` |
| `TDM_BCLK_256` | $256 \cdot f_s$ | $\div 4$ | $11.289600\ \text{MHz}$ | $12.288000\ \text{MHz}$ | 8-channel $\times$ 32-bit TDM bit clock |
| `I2S_BCLK_64` | $64 \cdot f_s$ | $\div 16$ | $2.822400\ \text{MHz}$ | $3.072000\ \text{MHz}$ | Stereo $2 \times 32$-bit I2S bit clock |
| `I2S_LRCLK` / `FSYNC` | $1 \cdot f_s$ | $\div 1024$ | $44.100000\ \text{kHz}$ | $48.000000\ \text{kHz}$ | Word select / TDM frame sync |

### 6.2 Elastic FIFO Sizing Requirements

1. **PHY RX-to-Local TX Cut-Through Elastic Buffer (Timing Slave Active Regeneration):**
   - Absorbs instantaneous phase wander between incoming recovered UIs (`ui_count` $\in \{0, 1, 2\}$) and outgoing `clk_sys` UIs ($1\ \text{UI/cycle}$) while the PFD/PI loop tracks low-frequency ring wander.
   - **Minimum Capacity:** `32 UIs` ($16\ \text{bits}$). The PFD/PI loop holds it half full, at `16 UIs`, so the wander margin is $\pm 16\ \text{UIs}$ ($\pm 325.5\ \text{ns}$ at $48\ \text{kHz}$).
   - **Cut-Through Node Delay:** $16\ \text{UIs}$ buffer level $+ \le 16\ \text{UIs}$ BMC/preamble/parity pipeline $= \le 32\ \text{UIs}$: $709\ \text{ns}$ at $44.1\ \text{kHz}$, $651\ \text{ns}$ at $48\ \text{kHz}$ (`DERIVED`). Wander can add up to $16\ \text{UIs}$ for a time. The $16$ UIs for the pipeline are a design target that RTL has to prove.
   - **Why 32 UIs:** no delay limit is published for a MOST25 node. A MOST50 node must stay below $1\ \mu\text{s}$ (`SOURCED` `SPEC25` p. 187). The $48\ \text{UIs}$ of earlier revisions would take $1063\ \text{ns}$ at $44.1\ \text{kHz}$ (`DERIVED`). They came from a buffer level of $32\ \text{UIs}$, twice what the stated wander margin needs.
   - **Limits of the margin (simulated, `DERIVED`):** with updates at $250\ \text{Hz}$, a sudden change of the ring frequency uses up $16\ \text{UIs}$ at about $20\ \text{ppm}$ with a loop corner of $10\ \text{Hz}$, and at about $40\ \text{ppm}$ with $25\ \text{Hz}$. One update of delay in the loop lowers this to about $15$ and $25\ \text{ppm}$. At the full offset of $1100\ \text{ppm}$ before the loop has settled, the margin lasts only 14 frames.
   - **Bypass until the loop has settled (`ORIGINAL`):** a slave woken by light keeps its bypass closed until then. A slave that wakes the ring and a temporary TimingMaster do not wait (`phy_layer.md` section 6.2). "Settled" means that $|e_\phi|$ stayed below a programmable limit for a programmable number of frames. Defaults are $4\ \text{UIs}$ and $480$ frames (about $10\ \text{ms}$), to be confirmed in Phase 2. The condition applies once, at wake-up. A later loss of frame lock does not close the bypass by itself: the node goes on with the clock in holdover (section 5.1).
   - **Fast acquisition is required (`ORIGINAL`):** the bypass must open within $t_{\text{WaitNodes}}$, at most $100\ \text{ms}$ after light at the input (`SOURCED` `SPEC25` p. 197). The narrow loop alone is too slow. From $1100\ \text{ppm}$ it needs about $220\ \text{ms}$ at a corner of $10\ \text{Hz}$ and about $100\ \text{ms}$ at $25\ \text{Hz}$ to come within $16\ \text{UIs}$, both with a damping of $0.85$. The higher damping that $0.1\ \text{dB}$ peaking needs makes it take seconds (simulated, `DERIVED`). The slave must therefore first measure the frequency offset, for example from the CDR slip count over about $20\ \text{ms}$, load it into the integrator, centre the local frame counter, and only then switch to the narrow loop. **To check in Phase 2:** the whole sequence on real hardware.
2. **Timing Master Ring-Closure Elastic Buffer:**
   - Absorbs total optical propagation delay ($4.97\ \text{ns/m}$ in PMMA POF, `SOURCED` `POFAN` p. 9) plus $N$ slave forwarding delays modulo $1024\ \text{UIs}$.
   - **Capacity:** `2048 UIs` ($2\ \text{frames} = 128\ \text{bytes}$, fits in a single `iCE40` `SB_RAM40_4K` 4-Kb EBR block) to align returning frames cleanly onto the next outgoing master frame boundary without fractional-frame truncation.
3. **Synchronous I2S/TDM Audio Slot Buffer:**
   - Decouples burst extraction of `sync_payload` (`24..60 bytes/frame`, or none with a boundary descriptor below 6) from continuous serial I2S/TDM shifting.
   - **Capacity:** `4 frames` ($4 \times 60 = 240\ \text{bytes}$, 1 EBR block), nominal fill level `2 frames` ($41.7\ \mu\text{s}$ latency at $48\ \text{kHz}$).
   - While the held boundary descriptor (`phy_layer.md` section 6.4) is below 6 or unknown, which includes loss of frame lock, the I2S/TDM clocks keep running and the data output is 0. The buffer is emptied, and filled to 2 frames again before output resumes.
4. **Host SPI/QSPI Asynchronous & Sniffer Packet FIFOs (`iCE40UP5K` SPRAM):**
   - In `OR25_ROLE_PASSIVE_SNIFFER` or high-throughput async mode, `iCE40UP5K` provides four $256\text{-Kb}$ (`32 KB`) `SB_SPRAM256KA` blocks ($128\ \text{KB}$ total).
   - Two of them side by side hold the capture records of `gateware.md` section 5.6: `64 KB`, or `963` complete frames of 17 words. That covers $20\ \text{ms}$ of delay in the host at $48.0\ \text{kHz}$ (`DERIVED`). A host that wants every byte of every frame must read $26.1\ \text{Mbit/s}$ (`DERIVED`), which is more than a single-bit SPI at 25 MHz can carry. It must leave out a part of the frame, or read with more data lines.

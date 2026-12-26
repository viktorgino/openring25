<!-- SPDX-License-Identifier: MIT -->
# OpenRing25 Physical Layer Specification (`or25_phy`)

**Document ID:** `OR25-SPEC-PHY-001`  
**Revision:** `1.0.0`  
**Status:** Baseline Clean-Room Specification  

## 1. Scope and Compatibility

OpenRing25 defines an open-source optical ring transceiver architecture compatible with the MOST25 physical and link layers (*MOST* is a registered trademark of the MOST Cooperation). This document specifies the optical medium parameters, electrical-to-optical Fiber Optic Transceiver (FOT) interface, line rates, Biphase-Mark Coding (BMC) rules, DC-balanced 8-UI preamble coding violations, and ring node operating topologies.

---

## 2. Optical Medium and Link Power Budget (650 nm PMMA POF)

OpenRing25 operates over 1 mm core step-index Polymethyl-Methacrylate (PMMA) Plastic Optical Fiber (POF) using a 650 nm red Resonant-Cavity Light-Emitting Diode (RCLED) transmitter and a PIN photodiode receiver with integrated transimpedance amplifier (TIA) and limiting comparator (such as the Melexis MLX75608 or an equivalent 3.3 V LVTTL/LVDS digital FOT).

### 2.1 Fiber and Optical Wavelength Parameters

| Parameter | Symbol | Min | Typ | Max | Unit | Notes |
| :--- | :--- | :---: | :---: | :---: | :---: | :--- |
| Peak Emission Wavelength | $\lambda_p$ | 630 | 650 | 670 | nm | Matches 650 nm PMMA attenuation window |
| Spectral Width (FWHM) | $\Delta\lambda$ | — | 20 | 30 | nm | RCLED optical spectrum at $+25\ ^\circ\text{C}$ |
| Fiber Core / Cladding Diameter | $d_{\text{core}} / d_{\text{clad}}$ | — | 980 / 1000 | — | $\mu\text{m}$ | Step-index PMMA POF (2.2 mm jacket) |
| Numerical Aperture | $\text{NA}$ | 0.47 | 0.50 | 0.53 | — | Acceptance cone half-angle $\approx 30^\circ$ |
| Static Minimum Bend Radius | $R_{\text{min}}$ | 25 | — | — | mm | $\le 0.5\ \text{dB}$ additional macro-bend loss |
| Fiber Attenuation ($+25\ ^\circ\text{C}$) | $\alpha_{25}$ | — | 0.18 | 0.25 | dB/m | At $\lambda = 650\ \text{nm}$ |
| Fiber Attenuation (Full Temp / Aged) | $\alpha_{\text{max}}$ | — | 0.22 | 0.30 | dB/m | $-40\ ^\circ\text{C}$ to $+85\ ^\circ\text{C}$ |

### 2.2 Optical Power Budget and Dynamic Range

All optical power figures are referenced to optical launch/receive power coupled into or out of 1 mm $\text{NA} = 0.50$ PMMA POF at $\text{BER} \le 10^{-10}$ (at $49.152\ \text{MUI/s}$).

| Parameter | Symbol | Min | Typ | Max | Unit | Notes |
| :--- | :--- | :---: | :---: | :---: | :---: | :--- |
| Launched Optical Power (Logic HIGH) | $P_{\text{TX,H}}$ | $-7.5$ | $-4.0$ | $-1.5$ | dBm | Coupled into 1 m reference POF |
| Extinction Ratio / Logic LOW Power | $P_{\text{TX,L}}$ | — | — | $-30.0$ | dBm | Optical OFF state ($> 20\ \text{dB}$ extinction) |
| Receiver Sensitivity ($\text{BER} \le 10^{-10}$) | $P_{\text{RX,min}}$ | — | $-25.0$ | $-23.0$ | dBm | Guaranteed sensitivity $\le -23.0\ \text{dBm}$ |
| Receiver Overload / Saturation | $P_{\text{RX,max}}$ | $-1.5$ | $0.0$ | — | dBm | Zero zero-crossing clipping up to $-1.5\ \text{dBm}$ |
| Optical Receiver Dynamic Range | $\text{DR}_{\text{RX}}$ | $21.5$ | $25.0$ | — | dB | $P_{\text{RX,max}} - P_{\text{RX,min}}$ |
| Guaranteed Link Power Budget | $B_{\text{link}}$ | $15.5$ | $21.0$ | — | dB | $P_{\text{TX,H,min}} - P_{\text{RX,min,max}}$ |
| In-Line Optical Connector Loss | $L_{\text{conn}}$ | — | $1.5$ | $2.0$ | dB | Per mated POF inline connector pair |
| Bend + Coupling Loss Allowance | $L_{\text{bend}}$ | — | $1.0$ | $1.5$ | dB | Harness routing allowance per hop |
| System Aging & Thermal Margin | $M_{\text{sys}}$ | $3.5$ | $4.5$ | — | dB | Covers LED thermal droop and aging |
| Point-to-Point Hop Length (2 splices) | $L_{\text{hop,2c}}$ | $0.3$ | — | $20.0$ | m | $20\ \text{m} \times 0.30 + 2 \times 2.0 + 1.5 + 4.0 = 15.5\ \text{dB}$ |
| Point-to-Point Hop Length (0 splices) | $L_{\text{hop,0c}}$ | $0.3$ | — | $33.0$ | m | Direct transceiver-to-transceiver harness |

### 2.3 Electrical Interface, Duty-Cycle Distortion, and Jitter Budget

1. **Logical-to-Optical Polarity Convention:**
   - Wire UI value `1` corresponds to FOT electrical HIGH (`3.3 V LVCMOS` or positive differential `LVDS`) and active optical emission (light ON).
   - Wire UI value `0` corresponds to FOT electrical LOW (`0 V LVCMOS` or negative differential `LVDS`) and optical extinction (light OFF).
   - Because Biphase-Mark Coding encodes data in transitions and preambles appear in symmetric complementary pairs, the receiver detects and tracks both trailing polarities unambiguously.
2. **Rise/Fall Time, Pulse-Width Distortion (PWD), and Jitter Budget:**
   - Unit Interval duration $T_{\text{UI}} = \frac{1}{1024 \cdot f_s}$ ($20.345\ \text{ns}$ at $f_s = 48.0\ \text{kHz}$; $22.144\ \text{ns}$ at $f_s = 44.1\ \text{kHz}$).

| Timing / Jitter Parameter | Symbol | Max Limit | Unit (`UI`) | Unit (`ns` @ 48 kHz) | Notes |
| :--- | :--- | :---: | :---: | :---: | :--- |
| Optical Rise / Fall Time ($10\%\text{--}90\%$) | $t_r, t_f$ | $0.30$ | UI | $6.10$ | At FOT optical port |
| TX Electrical + Optical PWD / DCD | $\text{DCD}_{\text{TX}}$ | $\pm 0.10$ | UI | $\pm 2.03$ | $|T_{\text{HIGH}} - T_{\text{LOW}}|$ on 1-UI square wave |
| Channel + RX Comparator Slicing PWD | $\text{DCD}_{\text{RX}}$ | $\pm 0.15$ | UI | $\pm 3.05$ | Across $-23.0\ \text{dBm}$ to $-1.5\ \text{dBm}$ input |
| Total End-to-End Deterministic DCD + ISI | $\text{DJ}_{\text{tot}}$ | $0.28$ | $\text{UI}_{\text{pp}}$ | $5.70$ | Peak-to-peak deterministic edge shift |
| TX Total Jitter ($\text{BER} = 10^{-10}$) | $\text{TJ}_{\text{TX}}$ | $0.15$ | $\text{UI}_{\text{pp}}$ | $3.05$ | $\text{RJ}_{\text{rms}} \le 0.012\ \text{UI}$, $\text{DJ} \le 0.07\ \text{UI}_{\text{pp}}$ |
| Total Jitter at FPGA RX Input Pin | $\text{TJ}_{\text{RX}}$ | $0.45$ | $\text{UI}_{\text{pp}}$ | $9.16$ | Worst-case accumulated hop jitter |
| Minimum Horizontal Eye Opening at FPGA | $W_{\text{eye,min}}$ | $0.55$ | UI | $11.19$ | Exceeds $0.50\ \text{UI}$ target for $4\times$ oversampling CDR |

---

## 3. Sample Rates and Line Rates

The OpenRing25 physical layer transports exactly one 512-bit (64-byte) frame per synchronous audio sampling period $T_{\text{frame}} = 1 / f_s$. Each logical bit spans 2 Unit Intervals (UIs), yielding 1024 UIs per frame:

$$R_{\text{bit}} = 512 \cdot f_s, \qquad R_{\text{UI}} = 1024 \cdot f_s, \qquad T_{\text{bit}} = \frac{1}{512 \cdot f_s} = 2 \cdot T_{\text{UI}}$$

| Parameter | Symbol | $f_s = 44.1\ \text{kHz}$ Mode | $f_s = 48.0\ \text{kHz}$ Mode | Unit |
| :--- | :--- | :---: | :---: | :--- |
| Frame / Audio Sample Rate | $f_s$ | $44,100$ | $48,000$ | Hz |
| Frame Period | $T_{\text{frame}}$ | $22.675737$ | $20.833333$ | $\mu\text{s}$ |
| Net Line Bit Rate ($512 \cdot f_s$) | $R_{\text{bit}}$ | $22.579200$ | $24.576000$ | Mbps |
| Bit Period | $T_{\text{bit}}$ | $44.288549$ | $40.690104$ | ns |
| UI / Half-Bit Symbol Rate ($1024 \cdot f_s$) | $R_{\text{UI}}$ | $45.158400$ | $49.152000$ | MHz (MUI/s) |
| Unit Interval Duration | $T_{\text{UI}}$ | $22.144274$ | $20.345052$ | ns |
| Timing Master Frequency Accuracy | $\Delta f_{\text{master}}$ | $\pm 100$ ($\pm 50$ rec.) | $\pm 100$ ($\pm 50$ rec.) | ppm |
| Timing Slave Acquisition Range | $\Delta f_{\text{slave}}$ | $\pm 200$ | $\pm 200$ | ppm |

---

## 4. Biphase-Mark Coding (BMC)

All 508 non-preamble bits of an OpenRing25 frame (`wire_bits[4..511]`) are line-coded using Biphase-Mark Coding (BMC).

### 4.1 Bit Ordering

Every byte (`Byte 0` through `Byte 63`) is serialized **MSB-first** (`bit 7` transmitted first on the medium, descending to `bit 0` transmitted last). For byte index $B \in \{0, \dots, 63\}$ and bit position $k \in \{7, 6, \dots, 0\}$ within byte $B$:

$$\text{wire\_bit\_index}(B, k) = 8B + (7 - k)$$

Each wire bit index $i \in \{0, \dots, 511\}$ occupies two consecutive Unit Intervals: $\text{wire\_ui}[2i]$ (`UI[0]`, first half-bit) and $\text{wire\_ui}[2i + 1]$ (`UI[1]`, second half-bit).

### 4.2 BMC Encoding Rules

Let $\text{prev\_ui} \in \{0, 1\}$ denote the physical UI level immediately preceding the current bit boundary, and let $b \in \{0, 1\}$ denote the data bit to encode:

1. **Mandatory Start-of-Bit Transition:** Every BMC bit begins with a level transition relative to $\text{prev\_ui}$:
   $$\text{UI}[0] = 1 - \text{prev\_ui}$$
2. **Data-Dependent Mid-Bit Transition:**
   - **Data Bit $b = 0$ (No mid-bit transition):**
     $$\text{UI}[1] = \text{UI}[0] = 1 - \text{prev\_ui}$$
     This forms a single **2-UI run** (`11` when $\text{prev\_ui} = 0$; `00` when $\text{prev\_ui} = 1$) and **inverts** the trailing polarity ($\text{next\_prev\_ui} = 1 - \text{prev\_ui}$).
   - **Data Bit $b = 1$ (Mid-bit transition present):**
     $$\text{UI}[1] = 1 - \text{UI}[0] = \text{prev\_ui}$$
     This forms two consecutive **1-UI runs** (`10` when $\text{prev\_ui} = 0$; `01` when $\text{prev\_ui} = 1$) and **preserves** the trailing polarity ($\text{next\_prev\_ui} = \text{prev\_ui}$).
3. **Closed-Form Encoding Relation:**
   $$\text{UI}[0] = 1 - \text{prev\_ui}, \qquad \text{UI}[1] = \text{UI}[0] \oplus b = (1 - \text{prev\_ui}) \oplus b$$

| Preceding Level (`prev_ui`) | Data Bit (`b`) | Encoded UI Pair (`UI[0] UI[1]`) | Run Lengths | Trailing Level (`next_prev_ui`) | Trailing Polarity Effect | Net Disparity (`#1 - #0`) |
| :---: | :---: | :---: | :---: | :---: | :--- | :---: |
| `0` | `0` | `11` | `2` | `1` | Inverted | $+2$ |
| `0` | `1` | `10` | `1, 1` | `0` | Preserved | $0$ |
| `1` | `0` | `00` | `2` | `0` | Inverted | $-2$ |
| `1` | `1` | `01` | `1, 1` | `1` | Preserved | $0$ |

### 4.3 BMC Decoding and Run-Length Invariant

Given a bit-aligned UI pair $(\text{UI}[0], \text{UI}[1])$ and preceding trailing level $\text{prev\_ui}$:

- **Boundary Validity Check:** $\text{UI}[0] \oplus \text{prev\_ui} = 1$. If $\text{UI}[0] = \text{prev\_ui}$, a BMC start-of-bit coding violation has occurred.
- **Decoded Logical Bit:** $b = \text{UI}[0] \oplus \text{UI}[1]$.
- **BMC Run-Length Invariant:** Valid BMC bitstreams contain **only 1-UI and 2-UI run lengths**. Consecutive identical UI runs of length $\ge 3$ never occur anywhere within valid BMC-encoded data, nor across transitions into or out of a valid preamble.

### 4.4 Worked Byte Encoding Test Vector (`0xA5`)

For input byte `0xA5` (`0b1010_0101`, MSB-first bit sequence `1, 0, 1, 0, 0, 1, 0, 1`):

- Starting from `prev_ui = 0`: `10 11 01 00 11 01 00 10` (`1011010011010010`), ending with `next_prev_ui = 0` (8 ones, 8 zeros).
- Starting from `prev_ui = 1`: `01 00 10 11 00 10 11 01` (`0100101100101101`), ending with `next_prev_ui = 1` (8 ones, 8 zeros).

---

## 5. Preamble Violation Waveforms

The first 4 logical bit times of every OpenRing25 frame (`Byte 0, bits [7:4]`, corresponding to `wire_bits[0..3]` and `wire_uis[0..7]`) are not BMC-encoded. Instead, they are transmitted on the optical medium as an **8-UI Preamble Violation Waveform** containing intentional **3-UI run-length violations** (`111` or `000`) that uniquely identify the frame boundary and frame type.

### 5.1 Preamble Waveform Lookup Table

Each preamble is defined in complementary polarity pairs selected by `prev_ui` (the final UI `wire_ui[1023]` of the immediately preceding frame).

| Preamble Identifier | Canonical Logical Nibble (`Byte 0[7:4]`) | Wire UIs (`UI[0..7]`) after `prev_ui = 0` | Wire UIs (`UI[0..7]`) after `prev_ui = 1` | Ones / Zeros | Trailing `UI[7]` | Protocol Role |
| :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| `OR25_PREAMBLE_BLOCK` | `0xB` (`0b1011`) | `11101000` (`0xE8`) | `00010111` (`0x17`) | `4 / 4` | `== prev_ui` | Frame `0` of 16-frame Control Block |
| `OR25_PREAMBLE_FRAME` | `0xD` (`0b1101`) | `11100010` (`0xE2`) | `00011101` (`0x1D`) | `4 / 4` | `== prev_ui` | Normal frames `1..15` of Control Block |
| `OR25_PREAMBLE_ALT` | `0xE` (`0b1110`) | `11100100` (`0xE4`) | `00011011` (`0x1B`) | `4 / 4` | `== prev_ui` | Secondary / ring-init / diagnostic marker |

### 5.2 Structural Properties and Comma-Free Uniqueness

Every valid OpenRing25 preamble satisfies five mathematical invariants:

1. **Sharp Frame-Start Transition:** `UI[0] = 1 - prev_ui` for all three preambles, providing a deterministic timing edge at `wire_ui[0]` of every frame.
2. **Intentional 3-UI BMC Violation:** `UI[0..2]` is always `111` (when `prev_ui = 0`) or `000` (when `prev_ui = 1`), exceeding the 2-UI maximum run length of BMC data. Because `UI[0] = 1 - prev_ui` and the subsequent BMC bit (`wire_bit[4]`) begins with `wire_ui[8] = 1 - UI[7]`, run lengths across the entire stream are bounded to $\{1, 2, 3\}$ (never $\ge 4$).
3. **Exact DC Balance:** Each 8-UI preamble contains exactly 4 ones and 4 zeros (zero DC disparity).
4. **Trailing Polarity Preservation:** `UI[7] == prev_ui` for every preamble waveform.
5. **Comma-Free Self-Synchronization & Frame Polarity Invariance:**
   - None of the six 8-UI preamble patterns can ever appear at any shifted UI offset $s \in \{1, \dots, 1023\}$ of an error-free OpenRing25 stream for any payload or `boundary_descriptor`.
   - Because `wire_bits[4..511]` comprises $508$ bits (an even count) and `wire_bit[511]` (`frame_parity`) enforces even parity ($\bigoplus_{i=4}^{511} \text{wire\_bit}[i] = 0$), every valid frame contains an even number of `1` bits and an even number of `0` bits. Consequently, `0`-bit polarity inversions cancel in `11`/`00` pairs, guaranteeing **exact 512 ones and 512 zeros per 1024-UI frame** and **invariant frame-to-frame trailing UI polarity** ($\text{wire\_ui}[1023] = \text{prev\_ui}$).

---

## 6. Ring Topology Operating Modes

OpenRing25 nodes connect in a unidirectional point-to-point optical daisy-chain forming a closed ring (`TX_0 -> RX_1`, `TX_1 -> RX_2`, ..., `TX_{N-1} -> RX_0`, up to $N = 64$ nodes). Three node roles are supported:

```mermaid
flowchart LR
    TM["Timing Master\n(Generates fs & Preambles,\nElastic Ring-Closure Buffer)"]
    TS1["Timing Slave 1\n(CDR + VCXO/PLL,\nActive Regen / Soft Bypass)"]
    TS2["Timing Slave 2\n(CDR + VCXO/PLL,\nActive Regen / Soft Bypass)"]
    TAP["Passive Optical Sniffer\n(RX-Only Optical Tap,\nFOT TX Disabled)"]

    TM -- "650 nm POF" --> TS1
    TS1 -- "650 nm POF" --> TS2
    TS2 -- "650 nm POF" --> TM
    TS1 -. "Optical Y-Tap" .-> TAP
```

### 6.1 Timing Master (`OR25_ROLE_TIMING_MASTER`)

- Exactly one active Timing Master governs a closed ring.
- Synthesizes the reference UI clock ($1024 \cdot f_s$) and frame rate ($f_s \in \{44.1\ \text{kHz}, 48.0\ \text{kHz}\}$) from a local crystal or clock generator.
- Generates the 16-frame control block cadence (`OR25_PREAMBLE_BLOCK` on `frame_index = 0`, `OR25_PREAMBLE_FRAME` on `frame_index = 1..15`, or `OR25_PREAMBLE_ALT` during ring initialization and diagnostics).
- Absorbs total round-trip optical fiber and slave-node forwarding delay through an **elastic ring-closure buffer**, aligning returning frames to the next outgoing master frame boundary while stripping completed ring control/async transmissions and resetting sticky `rx_err_flag` status bits after logging.

### 6.2 Timing Slave (`OR25_ROLE_TIMING_SLAVE`)

- Recovers symbol timing and frame rate $f_s$ from its optical RX port and frequency-locks its local VCXO or fractional PLL (`Si5351A`) so its outgoing TX UI clock has zero long-term frequency slip ($0\ \text{ppm}$) relative to the Timing Master.
- Supports two TX forwarding paths:
  1. **Active Regeneration Mode:** Decodes incoming frames, extracts/inserts synchronous TDM audio slots, asynchronous packets, and control-channel slices (including in-flight `tx_rx_status` updates on `frame_index = 15`), regenerates jitter-attenuated 8-UI preambles and BMC waveforms, and recomputes `frame_parity` (`Byte 63[0]`) with a deterministic node forwarding pipeline latency ($\le 32\ \text{UIs}$ in cut-through mode, or $1024\ \text{UIs}$ in store-and-forward mode).
  2. **Deterministic Ring Bypass Mode (Logical Soft Bypass):** When asserted during startup, unconfigured standby, or fault recovery (`bypass_en = 1` or prior to `frame_locked = 1`), routes the sampled/retimed incoming optical RX bit-level stream directly to the FOT TX output with minimal fixed repeater latency ($\le 4\ \text{UIs}$) without modifying any frame bits, maintaining physical ring continuity whenever 3.3 V power and FPGA configuration are present.

### 6.3 Passive Optical Sniffer (`OR25_ROLE_PASSIVE_SNIFFER`)

- Non-intrusive RX-only monitoring mode connected via a 1 mm POF optical Y-splitter or inline monitor tap with the local FOT optical transmitter disabled (`fot_tx_en = 0`).
- Executes full CDR, preamble/block lock, BMC decoding, `frame_parity` verification, and Control Block CRC-16 verification, streaming timestamped synchronous, asynchronous, and control channel traffic to the host without transmitting onto the ring or modifying `tx_rx_status`.

<!-- SPDX-License-Identifier: MIT -->
# OpenRing25 Physical Layer Specification (`or25_phy`)

**Document ID:** `OR25-SPEC-PHY-001`  
**Revision:** `1.6.0`  
**Status:** Baseline Clean-Room Specification  

## 1. Scope and Compatibility

OpenRing25 defines an open-source optical ring transceiver architecture compatible with the MOST25 physical and link layers (*MOST* is a registered trademark of the MOST Cooperation). This document specifies the optical medium parameters, electrical-to-optical Fiber Optic Transceiver (FOT) interface, line rates, Biphase-Mark Coding (BMC) rules, DC-balanced 8-UI preamble coding violations, and ring node operating topologies.

Status labels (`SOURCED`, `DERIVED`, `ORIGINAL`, `ASSUMED`, `CONFLICT`) and source IDs are defined in [SOURCES.md](SOURCES.md).

---

## 2. Optical Medium and Link Power Budget (650 nm PMMA POF)

OpenRing25 operates over 1 mm core step-index Polymethyl-Methacrylate (PMMA) Plastic Optical Fiber (POF) using a 650 nm red Resonant-Cavity Light-Emitting Diode (RCLED) transmitter and a PIN photodiode receiver with integrated transimpedance amplifier (TIA) and limiting comparator with a 3.3 V LVTTL data output. The Phase 2 board uses the TE 2-2141577-1 (section 2.5).

### 2.1 Fiber and Optical Wavelength Parameters

| Parameter | Symbol | Min | Typ | Max | Unit | Notes | Source |
| :--- | :--- | :---: | :---: | :---: | :---: | :--- | :--- |
| Peak Emission Wavelength | $\lambda_p$ | 630 | 650 | 685 | nm | For emitters with a Gaussian spectrum | `SOURCED` `OPHY25` Table 2-2, p. 19; `OPHY25A` p. 7 |
| Spectral Width (FWHM) | $\Delta\lambda$ | — | — | 30 | nm | For emitters with a Gaussian spectrum | `SOURCED` `OPHY25` Table 2-2, p. 19; `OPHY25A` p. 7 |
| Centre Wavelength | $\lambda_c$ | 635 | 650 | 675 | nm | For emitters with any other spectrum | `SOURCED` `OPHY25A` p. 7 |
| Spectral Width (RMS) | $\sigma_\lambda$ | — | — | 17 | nm | For emitters with any other spectrum | `SOURCED` `OPHY25A` p. 7 |
| Fiber Core / Cladding Diameter | $d_{\text{core}} / d_{\text{clad}}$ | — | 980 / 1000 | — | $\mu\text{m}$ | Step-index PMMA POF (2.2 mm jacket) | `SOURCED` `BOOK` p. 125 (diameters), `ASSUMED` (jacket) |
| Numerical Aperture | $\text{NA}$ | 0.47 | 0.50 | 0.53 | — | Acceptance cone half-angle $\approx 30^\circ$ | `SOURCED` `BOOK` p. 123 (typ), `ASSUMED` (min, max) |
| Core Refractive Index | $n_1$ | — | 1.49 | — | — | | `SOURCED` `POFAN` p. 9 |
| Propagation Delay | $t_C$ | — | 4.97 | — | ns/m | | `SOURCED` `POFAN` p. 9 |
| Electrical 3 dB Bandwidth | $B_{3\text{dB}}$ | — | $1009 \cdot L^{-0.8747}$ | — | MHz | $L$ in m. Fitted to one fibre type, 8 to 20 m, light launched at $\text{NA} = 0.5$ | `SOURCED` `POFAN` p. 10 |
| Rise Time of the Fibre at 13.3 m, 20% to 80% | $t_{20-80}$ | — | 2.1 | — | ns | $0.222 / B_{3\text{dB}}$ with $B_{3\text{dB}} = 105\ \text{MHz}$, about 0.1 UI | `DERIVED` from `POFAN` p. 9 and 10 |
| Continuous Temperature of the Fibre | $T_{\text{fib}}$ | — | — | $+85$ | $^\circ\text{C}$ | Also applies at SP2 and SP3, whatever the transceiver is rated for | `SOURCED` `FOTREC` p. 41 |
| Static Minimum Bend Radius | $R_{\text{min}}$ | 25 | — | — | mm | $\le 0.5\ \text{dB}$ additional macro-bend loss | `SOURCED` `BOOK` p. 127 (radius; it gives virtually no loss above 25 mm and more than 0.5 dB below 10 mm) |
| Fiber Attenuation ($+25\ ^\circ\text{C}$) | $\alpha_{25}$ | — | 0.18 | 0.25 | dB/m | At $\lambda = 650\ \text{nm}$ | `CONFLICT` `BOOK` p. 126 (0.14 dB/m at the 650 nm minimum) |
| Fiber Attenuation (Full Temp / Aged) | $\alpha_{\text{max}}$ | — | 0.22 | 0.30 | dB/m | $-40\ ^\circ\text{C}$ to $+85\ ^\circ\text{C}$ | `CONFLICT` `BOOK` p. 144 (up to 0.4 dB/m with an LED source and ageing) |

### 2.2 Optical Power Budget and Dynamic Range

**Bit error rate target:** better than $10^{-9}$. `OPHY25` requires this for the timing limits in section 2.3 (`SOURCED` `OPHY25` p. 11). Using it for the whole link is `ORIGINAL`.

Optical power is the average power of the modulated signal, within a far field angle of $30^\circ$ ($\text{NA} = 0.5$) and a diameter of 1.0 mm (`SOURCED` `OPHY25` Table 2-2, p. 19). `SP2` is the light leaving the transmitter side of a device connector, and `SP3` is the light entering the receiver side of the next one.

| Parameter | Symbol | Min | Typ | Max | Unit | Notes | Source |
| :--- | :--- | :---: | :---: | :---: | :---: | :--- | :--- |
| Transmitted optical power at SP2 | $P_{\text{opt2}}$ | $-10$ | — | $-1.5$ | dBm | Average, modulated | `SOURCED` `OPHY25` Table 2-2, p. 19 |
| Transmitted power, light off | $P_{\text{OFF2}}$ | — | — | $-50$ | dBm | Ring off | `SOURCED` `OPHY25` Table 2-2, p. 19 |
| Extinction ratio at SP2 and SP3 | $r_e$ | $10$ | — | — | dB | Between the two light levels of a modulated signal | `SOURCED` `OPHY25` Tables 2-2 and 2-3, p. 19 and 21 |
| Receivable optical power at SP3 | $P_{\text{opt3}}$ | $-23$ | — | $-2$ | dBm | Data recovery | `SOURCED` `OPHY25` Table 2-3, p. 21 |
| Receiver switches to "light off" | $P_{\text{OFF3}}$ | $-40$ | — | $-23$ | dBm | The threshold lies in this range | `SOURCED` `OPHY25` Table 2-3, p. 21 |
| Link power budget, SP2 to SP3 | $B_{\text{link}}$ | $13$ | — | — | dB | $P_{\text{opt2,min}} - P_{\text{opt3,min}}$ | `SOURCED` `OPHYAN` p. 11 |
| Least loss between SP2 and SP3 | $L_{\text{min}}$ | $0.5$ | — | — | dB | With less, the strongest allowed transmitter can overload a receiver, for example in a loopback test | `SOURCED` `OPHY25` Table 2-3, p. 21, note 10 |
| Loss at each device connector | $L_{\text{dev}}$ | — | — | $2.5$ | dB | Two per link, both count against the 13 dB | `SOURCED` `OPHY25` p. 27; `OPHYAN` p. 11 |
| In-line connector loss | $L_{\text{conn}}$ | — | — | $2.0$ | dB | Per mated pair | `SOURCED` `OPHYAN` p. 11 |
| Allowance for fibre ageing and tolerances | $M_{\text{fib}}$ | — | — | $4$ | dB | Worst-case example, set by the vehicle maker | `SOURCED` `OPHYAN` p. 11 |
| Fibre loss used for length | $\alpha$ | — | — | $0.3$ | dB/m | Worst case for typical products, includes the effect of the light spectrum. `BOOK` p. 144 gives up to 0.4 dB/m. | `SOURCED` `OPHYAN` p. 11 |
| Hop length without in-line connector | $L_{\text{hop,0c}}$ | — | — | $13.3$ | m | $(13 - 2 \times 2.5 - 4) / 0.3$ | `DERIVED` |
| Hop length with one in-line connector | $L_{\text{hop,1c}}$ | — | — | $6.6$ | m | $(13 - 2 \times 2.5 - 4 - 2) / 0.3$, rounded down | `DERIVED` |
| Hop length with two in-line connectors | $L_{\text{hop,2c}}$ | — | — | $0$ | m | The worst-case budget is used up. Such a hop needs better parts or a smaller allowance. | `DERIVED` |

Bend loss is not included in these lengths.

### 2.3 Electrical Interface, Duty-Cycle Distortion, and Jitter Budget

1. **Logical-to-Optical Polarity Convention (`ASSUMED`):**
   - Wire UI value `1` corresponds to FOT electrical HIGH (`3.3 V LVCMOS`) and active optical emission (light ON).
   - Wire UI value `0` corresponds to FOT electrical LOW (`0 V LVCMOS`) and optical extinction (light OFF).
   - Because Biphase-Mark Coding encodes data in transitions and preambles appear in symmetric complementary pairs, the receiver detects and tracks both trailing polarities unambiguously.
2. **Timing Limits:** `SP1` is the electrical input of the transmitter and `SP4` the electrical output of the receiver. The path from SP4 to the FPGA pin is not covered and can make the signal worse (`SOURCED` `OPHY25` p. 10). Unit Interval duration $T_{\text{UI}} = \frac{1}{1024 \cdot f_s}$ is $20.345\ \text{ns}$ at $f_s = 48.0\ \text{kHz}$ and $22.144\ \text{ns}$ at $f_s = 44.1\ \text{kHz}$.

All limits are in UI and apply over the full automotive temperature and supply range. They are measured at 1.5 V at SP1 and SP4, with a load of 50 kOhm and 10 pF at SP4, and at 50% of the amplitude at SP2 and SP3 (`SOURCED` `OPHY25` Tables 2-1 to 2-4, p. 18 to 22). An FPGA input with another threshold sees other pulse widths, because edges are slow.

| Parameter | SP1 | SP2 | SP3 | SP4 | Source |
| :--- | :---: | :---: | :---: | :---: | :--- |
| Rise and fall time, 10% to 90%, max | $0.23$ | — | — | $0.45$ | `SOURCED` `OPHY25` Tables 2-1 and 2-4, p. 18 and 22 |
| Rise and fall time, 20% to 80%, max | $0.18$ | $0.27$ | $0.31$ | $0.34$ | `SOURCED` `OPHY25` Tables 2-1 to 2-4, p. 18 to 22 |
| Width of a 1-UI high pulse, min | $0.955$ | $0.903$ | $0.903$ | $0.743$ | `SOURCED` `OPHY25` Tables 2-1 to 2-4, p. 18 to 22 |
| Width of a 1-UI high pulse, max | $1.045$ | $1.097$ | $1.097$ | $1.40$ | `SOURCED` `OPHY25` Tables 2-1 to 2-4, p. 18 to 22 |
| Average pulse width distortion, min | $-0.023$ | $-0.063$ | $-0.063$ | $-0.15$ | `SOURCED` `OPHY25` Tables 2-1 to 2-4, p. 18 to 22 |
| Average pulse width distortion, max | $+0.023$ | $+0.063$ | $+0.063$ | $+0.316$ | `SOURCED` `OPHY25` Tables 2-1 to 2-4, p. 18 to 22 |
| Data dependent link jitter, max (distance between two mean edge positions) | $0.01$ | $0.035$ | $0.035$ | $0.15$ | `SOURCED` `OPHY25` Tables 2-1 to 2-4, p. 18 to 22 |
| Uncorrelated link jitter, max (standard deviation) | $0.0045$ | $0.015$ | $0.015$ | $0.045$ | `SOURCED` `OPHY25` Tables 2-1 to 2-4, p. 18 to 22 |
| Output low level, max | — | — | — | 0.4 V | `SOURCED` `OPHY25` Table 2-4, p. 22 |
| Output high level, min | — | — | — | 2.5 V | `SOURCED` `OPHY25` Table 2-4, p. 22 |
| Input low level, max | 0.8 V | — | — | — | `SOURCED` `OPHY25` Table 2-1, p. 18 |
| Input high level, min | 2.0 V | — | — | — | `SOURCED` `OPHY25` Table 2-1, p. 18 |

- The jitter definitions are from `OPHY25` p. 14. The document is not consistent: p. 24 calls the same jitter values peak-to-peak. $\pm 6$ standard deviations of $0.045$ UI would be $0.54$ UI, more than the pulse width limits allow.
- The limits for one signal apply together. Average distortion, jitter and pulse width must all stay within their rows.
- Pulses of 2 and 3 UI may deviate from their nominal width by the same amounts as a 1-UI pulse (`SOURCED` `OPHY25` p. 12).
- The document history of `OPHY25` (p. 7) gives $1.47$ for the widest pulse at SP4. Table 2-4 and `OCT25` p. 16 (31 ns at 44.1 kHz) both give $1.40$.
- Shape of the light pulse at SP2 and SP3, relative to its amplitude: overshoot $-20\%$ to $+40\%$ in the first 2/3 UI after a rising edge, then ripple within $\pm 10\%$ until 1/4 UI before the end of the pulse (`SOURCED` `OPHY25B` p. 7). Negative overshoot is $-10\%$ to $+20\%$ (`SOURCED` `OPHY25` Tables 2-2 and 2-3, p. 19 and 21).
- Low-frequency jitter and temperature drift add up around the ring, because each slave PLL follows them. The TimingMaster must tolerate the sum (`SOURCED` `OPHY25` p. 23).

### 2.4 Transceiver and Connector Behaviour

| Item | Value | Source |
| :--- | :--- | :--- |
| `STATUS` output of a receiver | Low while light is received, high otherwise | `SOURCED` `FOTREC` p. 24 |
| Data output of a MOST25 receiver while `STATUS` is high | Static low. MOST150 receivers switch it to high impedance instead. | `SOURCED` `FOTREC` p. 24 |
| Test levels for a MOST25 receiver, used to characterise a part before release | At $-40$ dBm: asleep, `STATUS` high. At $-24$ dBm: working, `STATUS` low. | `SOURCED` `FOTREC` p. 36 |
| Supply current, at most | Transmitter 50 mA, receiver 30 mA, sleeping MOST25 receiver 30 µA. Guide values; the exact ones are agreed with the supplier. | `SOURCED` `FOTREC` p. 8 |
| Reduced light for ring diagnosis (optional, depends on the vehicle maker) | 13.5 kOhm between supply and the transmitter's gain pin for at least $-10$ dBm at SP2, 27 kOhm for 3 dB less, within $\pm 0.5$ dB | `SOURCED` `FOTREC` p. 24 |
| Transmitter without transitions at its input | Must switch its light off. Stated for MOST150 only. | `SOURCED` `OPHY150` p. 17, note 3 |
| OpenRing25 transmitter pin in reset, without a clock, or when disabled | Static low, with a pull-down for the time before the FPGA is configured | `ORIGINAL` |

Table headers combine the two optical contacts of a node in one connector (`SOURCED` `OPHY25C` Table 2-1, p. 8). `T` is where the light of the node leaves, `R` is where light enters it.

| Header | Position of `T` and `R` | Source |
| :--- | :--- | :--- |
| 2+4, 2+12, 2+20 | `R` is next to the electrical pins, `T` is the outer contact | `SOURCED` `HDR25` drawing MOST-CON-2-4-AD-C, MOST-CON-2-12-AD-C and MOST-CON-2-20-AD-C, section A-A |
| 4+40 | Contacts 1 and 3 are `R`, contacts 2 and 4 are `T` | `SOURCED` `HDR25` drawing MOST-CON-4-40 |

Take footprints from the drawing of the header that is used, not from this table.

### 2.5 Transceiver of the Phase 2 Board

The board uses the TE Connectivity 2-2141577-1, a "Micropigtail 90°" made for MOST25. Transmitter, receiver and fibre connector are one shielded part, and the plug enters parallel to the board.

| Item | Value | Source |
| :--- | :--- | :--- |
| Transceiver choice | TE 2-2141577-1 | `ORIGINAL` |
| Pins | 1 transmitter data, 2 transmitter ground, 3 transmitter supply, 4 transmitter gain (`CONT`), 5 receiver supply, 6 receiver ground, 7 `STATUS` (`MODEout`), 8 receiver data | `SOURCED` `TE114` p. 6 |
| Parts inside | Transmitter AFBR-1012, receiver AFBR-2012 | `SOURCED` `TECD` drawing sheet 2, note 13 |
| Connector | 2+0 header, coding A. TE names 1418862 as an example of a matching plug. | `SOURCED` `TECD` drawing sheet 2, notes 12 and 14 |
| Supply | 3.3 V or 5 V, each within 5% | `SOURCED` `TE108` p. 4 (voltages), `AFBR` p. 2 (tolerance) |
| Light power at SP2 with a 13.5 kOhm gain resistor | At least $-9$ dBm | `SOURCED` `TE108` p. 4 and 5 |
| Receivable power at SP3 | $-24.5$ to $-2$ dBm | `SOURCED` `TE108` p. 4 |
| Where the gain resistor goes | From the gain pin to the filtered transmitter supply | `SOURCED` `OPHYAN` Fig. 3-1, p. 7; `FOTREC` p. 24 |
| Allowed gain resistor | 13.5 to 33 kOhm | `SOURCED` `AFBR` p. 3 |
| Load at the receiver outputs | At most 10 pF, at least 50 kOhm | `SOURCED` `AFBR` p. 6 and 7 |
| Transmitter enters its low power mode after the data input stays low. The light is already off by then. | Within 1 ms | `SOURCED` `AFBR` p. 3 |
| Light returns after data starts again | Within 6 ms | `SOURCED` `AFBR` p. 3 |

A steady high level at the data input is not covered by these documents. The gateware must never stop with `fot_tx` high.

---

## 3. Sample Rates and Line Rates

The OpenRing25 physical layer transports exactly one 512-bit (64-byte) frame per synchronous audio sampling period $T_{\text{frame}} = 1 / f_s$. Each logical bit spans 2 Unit Intervals (UIs), yielding 1024 UIs per frame:

$$R_{\text{bit}} = 512 \cdot f_s, \qquad R_{\text{UI}} = 1024 \cdot f_s, \qquad T_{\text{bit}} = \frac{1}{512 \cdot f_s} = 2 \cdot T_{\text{UI}}$$

| Parameter | Symbol | $f_s = 44.1\ \text{kHz}$ Mode | $f_s = 48.0\ \text{kHz}$ Mode | Unit | Source |
| :--- | :--- | :---: | :---: | :--- | :--- |
| Frame / Audio Sample Rate | $f_s$ | $44,100$ | $48,000$ | Hz | `SOURCED` `BOOK` p. 87 |
| Frame Period | $T_{\text{frame}}$ | $22.675737$ | $20.833333$ | $\mu\text{s}$ | `DERIVED` |
| Net Line Bit Rate ($512 \cdot f_s$) | $R_{\text{bit}}$ | $22.579200$ | $24.576000$ | Mbps | `SOURCED` `BOOK` p. 36 (44.1 kHz), `DERIVED` (48 kHz) |
| Bit Period | $T_{\text{bit}}$ | $44.288549$ | $40.690104$ | ns | `DERIVED` |
| UI / Half-Bit Symbol Rate ($1024 \cdot f_s$) | $R_{\text{UI}}$ | $45.158400$ | $49.152000$ | MHz (MUI/s) | `DERIVED` from 1024 units per frame, `SOURCED` `US8311174` Fig. 9 |
| Unit Interval Duration | $T_{\text{UI}}$ | $22.144274$ | $20.345052$ | ns | `DERIVED` |
| Frame rate tolerance of a ring | $\Delta f_{\text{ring}}$ | $\pm 1000$ | $\pm 1000$ | ppm | `SOURCED` `OPHY25` p. 10 |
| OpenRing25 Timing Master accuracy | $\Delta f_{\text{master}}$ | $\pm 100$ ($\pm 50$ rec.) | $\pm 100$ ($\pm 50$ rec.) | ppm | `ORIGINAL`, stricter than the ring tolerance |
| Timing Slave acquisition range, at least | $\Delta f_{\text{slave}}$ | $\pm 1000$ | $\pm 1000$ | ppm | `DERIVED` from the ring tolerance. Add the error of the local reference. |

---

## 4. Biphase-Mark Coding (BMC)

All 508 non-preamble bits of an OpenRing25 frame (`wire_bits[4..511]`) are line-coded using Biphase-Mark Coding (BMC).

### 4.1 Bit Ordering

**Source:** `ASSUMED`. `BOOK` Table 5.1 numbers the frame bits but does not say which bit of a byte is sent first.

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

**Source:** `SOURCED` `US8311174` Figs. 2 to 5 and `BOOK` p. 318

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

The `BLOCK` and `FRAME` waveforms match a published oscilloscope picture of a MOST25 ring (section 5.3). They are also the S/PDIF preambles.

> **Unverified:** `ALT` is only assumed. The real waveforms of the super block and wakeup preambles (`SOURCED` `US8154989` Fig. 8) are unknown. RTL must keep the table configurable.

Published facts: the preamble is 4 bits long (`SOURCED` `SPEC25` Table 3-1, p. 108). Only pulses of 1, 2 and 3 UI occur (`SOURCED` `OPHY25` p. 10), and only preambles contain 3-UI pulses (`SOURCED` `OCT25` p. 55). The first frame of a block has its own pattern (`SOURCED` `BOOK` p. 100).

Each preamble is defined in complementary polarity pairs selected by `prev_ui` (the final UI `wire_ui[1023]` of the immediately preceding frame).

| Preamble Identifier | Canonical Logical Nibble (`Byte 0[7:4]`) | Wire UIs (`UI[0..7]`) after `prev_ui = 0` | Wire UIs (`UI[0..7]`) after `prev_ui = 1` | Ones / Zeros | Trailing `UI[7]` | Protocol Role | Source |
| :--- | :---: | :---: | :---: | :---: | :---: | :--- | :--- |
| `OR25_PREAMBLE_BLOCK` | `0xB` (`0b1011`) | `11101000` (`0xE8`) | `00010111` (`0x17`) | `4 / 4` | `== prev_ui` | Frame `0` of 16-frame Control Block | `SOURCED` `OCT25` Fig. 3-2, p. 55 (after `prev_ui = 0`), `DERIVED` (after `prev_ui = 1`). Nibble `ORIGINAL`. Equals `AES3` preamble Z/B. |
| `OR25_PREAMBLE_FRAME` | `0xD` (`0b1101`) | `11100010` (`0xE2`) | `00011101` (`0x1D`) | `4 / 4` | `== prev_ui` | Normal frames `1..15` of Control Block | `SOURCED` `OCT25` Fig. 3-2, p. 55 (after `prev_ui = 0`), `DERIVED` (after `prev_ui = 1`). Nibble `ORIGINAL`. Equals `AES3` preamble X/M. |
| `OR25_PREAMBLE_ALT` | `0xE` (`0b1110`) | `11100100` (`0xE4`) | `00011011` (`0x1B`) | `4 / 4` | `== prev_ui` | Secondary marker; may replace `BLOCK`, for example at a super block | `ASSUMED`, equals `AES3` preamble Y/W. Its use for a super block is a guess. |

### 5.2 Structural Properties and Comma-Free Uniqueness

Every valid OpenRing25 preamble satisfies five mathematical invariants:

1. **Sharp Frame-Start Transition:** `UI[0] = 1 - prev_ui` for all three preambles, providing a deterministic timing edge at `wire_ui[0]` of every frame.
2. **Intentional 3-UI BMC Violation:** `UI[0..2]` is always `111` (when `prev_ui = 0`) or `000` (when `prev_ui = 1`), exceeding the 2-UI maximum run length of BMC data. Because `UI[0] = 1 - prev_ui` and the subsequent BMC bit (`wire_bit[4]`) begins with `wire_ui[8] = 1 - UI[7]`, run lengths across the entire stream are bounded to $\{1, 2, 3\}$ (never $\ge 4$).
3. **Exact DC Balance:** Each 8-UI preamble contains exactly 4 ones and 4 zeros (zero DC disparity).
4. **Trailing Polarity Preservation:** `UI[7] == prev_ui` for every preamble waveform.
5. **Comma-Free Self-Synchronization & Frame Polarity Invariance:**
   - None of the six 8-UI preamble patterns can ever appear at any shifted UI offset $s \in \{1, \dots, 1023\}$ of an error-free OpenRing25 stream for any payload or `boundary_descriptor`.
   - Because `wire_bits[4..511]` comprises $508$ bits (an even count) and `wire_bit[511]` (`frame_parity`) enforces even parity ($\bigoplus_{i=4}^{511} \text{wire\_bit}[i] = 0$), every valid frame contains an even number of `1` bits and an even number of `0` bits. Consequently, `0`-bit polarity inversions cancel in `11`/`00` pairs, guaranteeing **exact 512 ones and 512 zeros per 1024-UI frame** and **invariant frame-to-frame trailing UI polarity** ($\text{wire\_ui}[1023] = \text{prev\_ui}$).

### 5.3 Evidence from a Published Waveform

`OCT25` Fig. 3-2 (p. 55) and Fig. 3-3 (p. 56) show the signal at the output (Tx) and input (Rx) of a TimingMaster. The scope triggers on the end of a 3-UI low pulse and overlays many frames at 44.1 kHz. Colour shows how often a level occurs. At 200 ns per division, the level of each UI can be read. `|` marks the trigger, and both figures give the same readings:

```text
Common trace, Tx:                                      00111000|10101010101100110011001100
Common trace, Rx:   0110011001100110011001011001100110010111000|10101010101100110011001100
Rarer trace, Tx:                                       11101000|10101010110011001100110011
```

| Reading | Conclusion | Source |
| :--- | :--- | :--- |
| Common trace: `111000`, trigger, `10`, then `10101010` and only 2-UI pulses | Preamble `11100010`, boundary descriptor `1111`, then data bits `0` | `SOURCED` `OCT25` Fig. 3-2, p. 55 (reading), `DERIVED` (conclusion) |
| Rarer trace: `11101000`, trigger, `10101010`, then only 2-UI pulses | Preamble `11101000`, boundary descriptor `1111`, then data bits `0` | `SOURCED` `OCT25` Fig. 3-2, p. 55 (reading), `DERIVED` (conclusion) |
| `11100010` is common and `11101000` is rarer | The first is `FRAME` (15 of 16 frames), the second is very likely `BLOCK` (1 of 16) | `DERIVED`. The picture does not give the exact ratio. |
| No 3-UI high pulse follows the trigger, so preamble polarity stays the same from frame to frame. A third, faint trace on Rx shows that control bits (wire bits 494 to 502) do change between frames. | Wire bits 4 to 511 always contain an even number of ones, although the data changes: parity is even. With odd parity, or if parity left out the control bits, many preambles would appear inverted. | `DERIVED` from the BMC rules in section 4.2 |
| Rx, last byte: wire bits 504 to 511 are `1000 0001` | With even parity, bit 504 set alone needs parity bit 1, as seen. Parity covers bit 504. | `SOURCED` `OCT25` Fig. 3-2, p. 55 (reading), `DERIVED` (conclusion) |
| Tx, last bit: wire bit 511 is `0`, but it is `1` at Rx | Wire bits 4 to 510 contain an even number of ones at Tx and an odd number at Rx. An odd number of bits changed on the way round the ring, probably bit 504 alone. | `DERIVED` |

What the picture does not settle:

- **Preambles without a 3-UI low pulse:** the scope does not trigger on them. `ALT` is one. If the real block preamble were another one, it would be invisible, and `11101000` would have to be a special preamble such as the super block one. That is unlikely, because the rarer trace is clearly visible.
- **Parity over the boundary descriptor:** `1111` has an even number of ones, so parity is the same with or without it.
- **Bit order:** `1111` also reads the same both ways. There is only a hint. `US8154989` (trailer field 840) puts a 6-bit position value in wire bits 504 to 509. If each node adds one, `100000` means 1 when read LSB first and 32 when read MSB first. The measured ring delay of 812 ns does not fit 32 nodes. The rarer traces of Tx and Rx also line up, so the true delay could only be longer by whole blocks of 16 frames.
  - A hint for the other order: the published MOST50 stress pattern (`SOURCED` `BPHY50` Table 5-3, p. 15) holds frames whose bytes count `00 01 02 ...` when read MSB first, and make no sense when read LSB first (`DERIVED` by decoding the file). This is made-up data for a faster ring, so it shows its author's convention and little more.
  - **How to settle it:** capture a ring while it starts. The boundary descriptor is then `0x04` (section 6.4), so wire bits 4 to 7 are `0100` if sent MSB first and `0010` if sent LSB first (`DERIVED`). This settles the order in the boundary descriptor. Other bytes follow if the frame uses one order throughout. The same capture settles whether parity covers the boundary descriptor, because `0x04` has an odd number of ones.

After a loss of lock, a receiver must accept both polarities, because the level at the start of the stream is arbitrary (`DERIVED` from section 4.2).

`OPHY25` p. 24 says that the 3-UI element appears only once per frame. The picture shows one high and one low 3-UI pulse per preamble. `OCT25` p. 24 counts one 3-UI high pulse per frame, which agrees with the picture.

`ref_model/tests/test_published_waveform.py` checks that the model reproduces all three readings.

---

## 6. Ring Topology Operating Modes

OpenRing25 nodes connect in a unidirectional point-to-point optical daisy-chain forming a closed ring (`TX_0 -> RX_1`, `TX_1 -> RX_2`, ..., `TX_{N-1} -> RX_0`, up to $N = 64$ nodes). Three node roles are supported. The ring, the single TimingMaster and the limit of 64 nodes are `SOURCED` (`BOOK` p. 88 and 110). Unless marked otherwise, the operating modes and latencies below are `ORIGINAL`. The frame status bits, including `rx_err_flag`, are `CONFLICT` `US8154989` Fig. 8 (trailer field 840); see `frame_format.yaml`.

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
- Generates the 16-frame control block cadence (`OR25_PREAMBLE_BLOCK` on `frame_index = 0`, `OR25_PREAMBLE_FRAME` on `frame_index = 1..15`, or `OR25_PREAMBLE_ALT` in the role given in section 5.1).
- Controls the boundary descriptor, which also tells the slaves whether the ring is closed (section 6.4).
- Absorbs total round-trip optical fiber and slave-node forwarding delay through an **elastic ring-closure buffer**, aligning returning frames to the next outgoing master frame boundary while stripping completed ring control/async transmissions and resetting sticky `rx_err_flag` status bits after logging.

### 6.2 Timing Slave (`OR25_ROLE_TIMING_SLAVE`)

- Recovers symbol timing and frame rate $f_s$ from its optical RX port and frequency-locks its local VCXO or fractional PLL (`Si5351A`) so its outgoing TX UI clock has zero long-term frequency slip ($0\ \text{ppm}$) relative to the Timing Master.
- Supports two TX forwarding paths:
  1. **Active Regeneration Mode:** Decodes incoming frames, extracts/inserts synchronous TDM audio slots and asynchronous packets (only with a valid boundary descriptor, section 6.4) and control-channel slices (including in-flight `ack` updates on `frame_index = 14`), regenerates jitter-attenuated 8-UI preambles and BMC waveforms, and recomputes `frame_parity` (`Byte 63[0]`). The node delay is at most $32\ \text{UIs}$ in cut-through mode, measured with the elastic buffer at its nominal level (`clocking_cdr.md` section 6.2), or $1024\ \text{UIs}$ in store-and-forward mode. A preamble that the node does not recognise is forwarded UI by UI, inverted as a whole if the node's output level before it differs from the input level. Replacing it would remove super block and wakeup markers from the ring.
     - **Errors stay visible.** A node re-encodes the line code, which would hide a line code or parity error from the next nodes. If a received frame has such an error, the node sends the wrong parity bit on purpose.
     - **Nothing to forward.** If the node had no frame lock at the start of a frame, it sends a filler frame: the `FRAME` preamble, all bits 0, and a wrong parity bit. If it loses frame lock during a frame, the rest of that frame has valid line code, arbitrary bits and a wrong parity bit. The next nodes keep their clock and frame lock, and no receiver uses the content. Model: `forward_frame` and `filler_frame`.
  2. **Deterministic Ring Bypass Mode (Logical Soft Bypass):** When asserted during startup, unconfigured standby, or fault recovery (`bypass_en = 1`, or in a slave that was woken by light, until `frame_locked = 1` and its clock loop has settled, see `clocking_cdr.md` section 6.2), routes the sampled/retimed incoming optical RX bit-level stream directly to the FOT TX output with minimal fixed repeater latency ($\le 4\ \text{UIs}$) without modifying any frame bits, maintaining physical ring continuity whenever 3.3 V power, FPGA configuration and the local clocks are present.
     - **Known limits.** The bypass repeats the 4 samples per UI, so it moves each edge by up to $0.25\ \text{UI}$ ($5.1\ \text{ns}$ at $48\ \text{kHz}$, `DERIVED`). This jitter adds up over nodes in bypass and is far above the transmitter limits of section 2.3. The bypass also needs a locked PLL, so there is no light until the `Si5351A` runs. An unclocked path through the FPGA would avoid both, but it needs the unregistered input of the receiver pin, and then one of the two sampling edges must use a register outside the I/O cell. Decide this with measurements on the board, before any use in a ring with real devices.
- Published behaviour of an optical node: its bypass is closed while its controller is in reset. It then forwards the signal, is invisible to the network and is not counted (`SOURCED` `SPEC25` p. 106). A slave woken by light opens its bypass as soon as it has a short lock. The TimingMaster and a slave that wakes the ring open it at once and send light (`SOURCED` `SPEC25` p. 124). A slave woken by light deliberately waits longer than this short lock, until its clock loop has settled, but no longer than $t_{\text{WaitNodes}}$ allows (`ORIGINAL`). For the others OpenRing25 follows the published rule: a TimingMaster, a temporary TimingMaster (section 6.4) and a slave that wakes the ring do not wait for lock and send from their local clock.
- An active MOST25 node delays streaming data by 2 frames, and since Rev. 2.5 all nodes are assumed to be active (`SOURCED` `SPEC25` p. 9). OpenRing25 has not decided on its own streaming delay. A device that corrects for ring delay expects 2 frames per node.

### 6.3 Passive Optical Sniffer (`OR25_ROLE_PASSIVE_SNIFFER`)

- Non-intrusive RX-only monitoring mode connected via a 1 mm POF optical Y-splitter or inline monitor tap with the local FOT optical transmitter disabled (`fot_tx_en = 0`).
- Executes full CDR, preamble/block lock, BMC decoding, `frame_parity` verification, and control block CRC verification, streaming timestamped synchronous, asynchronous, and control channel traffic to the host without transmitting onto the ring or modifying `ack`.

### 6.4 Ring Start-Up and the Boundary Descriptor

MOST25 has no System Lock flag (`SOURCED` `SPEC25` p. 14). The boundary descriptor (BD) does that job: a value of 5 or less means that the ring is not closed yet.

| Rule | Source |
| :--- | :--- |
| At start-up the TimingMaster sends BD `0x04`. Once it sees a stable lock, it changes to a valid value, 6 to 15. | `SOURCED` `SPEC25` p. 123 |
| A slave treats the ring as closed when its lock is stable and the BD is valid | `SOURCED` `SPEC25` Fig. 3-8, p. 127, and p. 131 |
| A lock is stable after 75 to 115 ms without lock errors, or 250 to 260 ms during a ring break diagnosis | `SOURCED` `SPEC25` p. 199 and 201 |
| OpenRing25 calls the lock stable after 4096 frames in a row with frame lock: 92.9 ms at 44.1 kHz, 85.3 ms at 48 kHz. The count is programmable up to at least 12480, because no single count fits the diagnosis time at both frame rates. | `ORIGINAL` (count), `DERIVED` (times) |
| Only a loss of frame lock restarts the count. A preamble, line code or parity error does not. Otherwise an unknown super block preamble, about every 1024 frames, would keep the lock from ever becoming stable. | `ORIGINAL` |
| Only a good frame, with a good preamble, line code and parity, changes the held BD and the ring-closed state. After other frames both stay as they are. Loss of frame lock clears both. | `ORIGINAL` |
| During a ring break diagnosis, a slave that receives no light becomes a temporary TimingMaster and sends an invalid BD. Which value is not stated. | `SOURCED` `SPEC25` Fig. 3-12, p. 133 |
| The TimingMaster checks that the frames it receives are the ones it sent, so that it does not lock to another node. Only the specification for newer rings states this. | `SOURCED` `SPEC30` Fig. 3-4, p. 124 |
| An OpenRing25 TimingMaster makes the same check before it sends a valid BD. The method is not defined yet. | `ORIGINAL` |
| An OpenRing25 TimingMaster sends no BD other than `0x04` and 6 to 15 | `ORIGINAL` |
| A receiver accepts all BD values. With BD 0 to 5 it keeps frame lock, checks line code and parity, and passes the control bytes on as usual. | `ORIGINAL` |
| With BD 0 to 5 there is no split into streaming and packet data. The receiver reports bytes 1 to 60 as one unsplit field and outputs no streaming or packet data from them. | `ORIGINAL` |
| With BD 0 to 5 an active slave forwards bytes 1 to 60 unchanged and inserts no streaming or packet data | `ORIGINAL` |
| A slave never changes the BD while it forwards frames. Only the TimingMaster sets it. | `SOURCED` `SPEC25` p. 110 (the TimingMaster manages it), `ORIGINAL` (forwarding rule) |

`Or25RingMonitor` in the reference model implements the decision. It takes one frame lock result (`clocking_cdr.md` section 4.3) at a time:

**Source:** `ORIGINAL`

| Result | Lock count | Held BD | Ring closed |
| :--- | :--- | :--- | :--- |
| Loss of frame lock | 0 | None | No |
| Good frame | +1, stops at the programmed count | BD of this frame | Yes, if the count including this frame is reached and this BD is 6 to 15. Otherwise no. |
| Any other frame | +1, stops at the programmed count | Unchanged | Unchanged |

`SPEC25` Fig. 3-8 calls the ring closed as soon as the BD is valid and checks the stable lock separately. OpenRing25 joins both conditions in one state.

The held BD decides whether streaming output is muted and whether a slave may insert data, so one damaged frame changes neither. The reference model divides each frame by the frame's own BD. With a parity error that BD may be wrong, so tests must not compare the division of such a frame. After a short unlock in a running ring, the state is "not closed" until the lock is stable again. The host must not take that alone as a shutdown; it times critical unlocks itself (`clocking_cdr.md` section 4.3).

An invalid BD is therefore not a line code or frame error. A ring can send such frames for up to 2 seconds at start-up, and for longer during a ring break diagnosis.

Reading the BD depends on two `ASSUMED` values: the bit order, and whether parity covers the BD (`SOURCES.md` section 3, questions 2 and 3). RTL must keep both configurable. If a running ring always shows a BD of 1, 3 or 5, the bit order is probably wrong. If only start-up frames fail parity, the coverage is probably wrong.

| Timer | Min | Typ | Max | Meaning | Source |
| :--- | :---: | :---: | :---: | :--- | :--- |
| $t_{\text{WakeUp}}$ | — | 6 ms | 25 ms | From light at the input to light at the output of a node | `SOURCED` `SPEC25` p. 197 |
| $t_{\text{WaitNodes}}$ | — | — | 100 ms | From light at the input until the node opens its bypass, at start-up only | `SOURCED` `SPEC25` p. 197 |
| $t_{\text{Boundary}}$ | — | — | 20 ms | Until a waiting node must have noticed a change of the BD | `SOURCED` `SPEC25` p. 197 |
| $t_{\text{Config}}$ | 1975 ms | 2000 ms | 2015 ms | Limit for the whole start-up | `SOURCED` `SPEC25` p. 197 |
| $t_{\text{Bypass}}$ | 50 ms | 70 ms | 100 ms | Shortest time a bypass stays closed when a node leaves a running ring | `SOURCED` `SPEC25` p. 199 |

The stable lock time is in the rule table above. The critical unlock time is in `clocking_cdr.md` section 4.3.

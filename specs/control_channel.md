<!-- SPDX-License-Identifier: MIT -->
# OpenRing25 Control Channel Specification (`or25_ctrl`)

**Document ID:** `OR25-SPEC-CTRL-001`  
**Revision:** `1.0.0`  
**Status:** Baseline Clean-Room Specification  

## 1. Scope and Compatibility

OpenRing25 defines an open-source optical ring transceiver architecture compatible with the MOST25 physical and link layers (*MOST* is a registered trademark of the MOST Cooperation). This document specifies the 16-frame Control Block assembly and synchronization finite state machine (FSM), the 32-byte Control Block message structure, CRC-16/CCITT-FALSE integrity protection, in-flight recipient status signaling, and worked hexadecimal test vectors.

---

## 2. Control Slice Multiplexing and 16-Frame Block Synchronization

Each 64-byte OpenRing25 frame carries a 2-byte `control_slice` at `Byte 61` (`C0`) and `Byte 62` (`C1`). Across 16 consecutive frames indexed by `frame_index` $k \in \{0, 1, \dots, 15\}$, these 2-byte slices assemble one **32-byte Control Block** (`block_bytes[0..31]`):

$$\text{block\_bytes}[2k] = \text{Frame}[k].\text{Byte}[61] \ (\text{C0}), \qquad \text{block\_bytes}[2k + 1] = \text{Frame}[k].\text{Byte}[62] \ (\text{C1})$$

- At $f_s = 48.0\ \text{kHz}$: one 32-byte Control Block completes every $16 / 48,000\ \text{s} = 333.333\ \mu\text{s}$ ($3,000\ \text{blocks/s}$, raw channel capacity $768\ \text{kbps}$, user payload $528\ \text{kbps}$).
- At $f_s = 44.1\ \text{kHz}$: one 32-byte Control Block completes every $16 / 44,100\ \text{s} = 362.812\ \mu\text{s}$ ($2,756.25\ \text{blocks/s}$, raw channel capacity $705.6\ \text{kbps}$, user payload $485.1\ \text{kbps}$).

### 2.1 Block Synchronization FSM

Block synchronization operates directly above PHY Frame Lock (`frame_locked == 1`) and anchors `frame_index = 0` on `OR25_PREAMBLE_BLOCK` (logical nibble `0xB`). Normal constituent frames `1..15` carry `OR25_PREAMBLE_FRAME` (`0xD`), or `OR25_PREAMBLE_ALT` (`0xE`) during diagnostic/administrative signaling.

```mermaid
stateDiagram-v2
    [*] --> BLOCK_UNLOCKED
    BLOCK_UNLOCKED --> BLOCK_SYNCING : frame_locked == 1 and preamble == 0xB\n(frame_index = 0, capture bytes[0..1])
    BLOCK_SYNCING --> BLOCK_SYNCING : expected 1..15 and preamble in {0xD, 0xE}\n(advance frame_index, capture slice)
    BLOCK_SYNCING --> BLOCK_SYNCING : expected 1..15 and preamble == 0xB\n(early 0xB -> resync frame_index = 0, align_err++)
    BLOCK_SYNCING --> BLOCK_UNLOCKED : frame_locked == 0 or\n(expected == 0 and preamble != 0xB)
    BLOCK_SYNCING --> BLOCK_LOCKED : expected == 0 and preamble == 0xB\n(confirm 16-frame period, emit buffered block,\nblock_locked = 1, frame_index = 0)
    BLOCK_LOCKED --> BLOCK_LOCKED : (expected 1..15 and preamble in {0xD, 0xE}) or\n(expected == 0 and preamble == 0xB)\n[emit block immediately upon frame_index == 15]
    BLOCK_LOCKED --> BLOCK_SYNCING : expected 1..15 and preamble == 0xB\n(unexpected 0xB -> block_locked = 0,\nresync frame_index = 0, block_err++)
    BLOCK_LOCKED --> BLOCK_UNLOCKED : frame_locked == 0 or\n(expected == 0 and preamble != 0xB)
```

### 2.2 Block Synchronization Transition Table

| Current State | `block_locked` | Condition on Incoming Validated Frame | Next State | Actions |
| :--- | :---: | :--- | :--- | :--- |
| Any State | `0` | `frame_locked == 0` | `BLOCK_UNLOCKED` | Clear `frame_index = 0`, discard partial block buffer |
| `BLOCK_UNLOCKED` | `0` | `frame_locked == 1` and `preamble != 0xB` | `BLOCK_UNLOCKED` | Wait for `OR25_PREAMBLE_BLOCK` (`0xB`) |
| `BLOCK_UNLOCKED` | `0` | `frame_locked == 1` and `preamble == 0xB` | `BLOCK_SYNCING` | Set `frame_index = 0`, write `C0, C1` to `buf[0..1]` |
| `BLOCK_SYNCING` | `0` | `expected_idx in 1..15` and `preamble in {0xD, 0xE}` | `BLOCK_SYNCING` | Set `frame_index = expected_idx`, write `C0, C1` to `buf[2k..2k+1]` |
| `BLOCK_SYNCING` | `0` | `expected_idx in 1..15` and `preamble == 0xB` | `BLOCK_SYNCING` | Increment `block_align_err_cnt`, re-anchor `frame_index = 0`, write `buf[0..1]` |
| `BLOCK_SYNCING` | `0` | `expected_idx == 0` (after `15`) and `preamble == 0xB` | `BLOCK_LOCKED` | Emit completed 32-byte `buf[0..31]`, assert `block_locked = 1`, set `frame_index = 0`, write new `buf[0..1]` |
| `BLOCK_SYNCING` | `0` | `expected_idx == 0` (after `15`) and `preamble != 0xB` | `BLOCK_UNLOCKED` | Increment `block_align_err_cnt`, discard candidate buffer |
| `BLOCK_LOCKED` | `1` | `expected_idx in 1..14` and `preamble in {0xD, 0xE}` | `BLOCK_LOCKED` | Set `frame_index = expected_idx`, write `buf[2k..2k+1]` |
| `BLOCK_LOCKED` | `1` | `expected_idx == 15` and `preamble in {0xD, 0xE}` | `BLOCK_LOCKED` | Set `frame_index = 15`, write `buf[30..31]`, immediately emit 32-byte `buf[0..31]` |
| `BLOCK_LOCKED` | `1` | `expected_idx == 0` and `preamble == 0xB` | `BLOCK_LOCKED` | Set `frame_index = 0`, write `buf[0..1]` |
| `BLOCK_LOCKED` | `1` | `expected_idx in 1..15` and `preamble == 0xB` | `BLOCK_SYNCING` | Increment `block_err_cnt`, clear `block_locked = 0`, re-anchor `frame_index = 0`, write `buf[0..1]` |
| `BLOCK_LOCKED` | `1` | `expected_idx == 0` and `preamble != 0xB` | `BLOCK_UNLOCKED` | Increment `block_err_cnt`, clear `block_locked = 0` |

> **Frame Parity Interaction:** If constituent frame $k \in \{0..15\}$ fails PHY `frame_parity` or BMC decoding while `frame_locked == 1`, `frame_index` advances normally via the frame flywheel, and an internal `block_frame_err_mask[k]` bit is recorded alongside the assembled block.

---

## 3. 32-Byte Control Block Layout

All multi-byte integers in the Control Block use **big-endian** (network) byte order (most significant byte transmitted at the lower byte offset).

| Block Byte Offset(s) | Constituent Frame(s) (`frame_index`) | Width (Bytes) | Field Identifier | Type | Description |
| :---: | :---: | :---: | :--- | :---: | :--- |
| `0` | Frame `0` (`C0`) | `1` | `arbitration_prio` | `uint8` | Slot claim & ring priority (`0x00` = free/idle slot; `0x01..0xFF` = active priority) |
| `1` | Frame `0` (`C1`) | `1` | `msg_type_flags` | `uint8` | Message category (`bits [7:4]`), ACK/broadcast flags (`bits [3:2]`), sequence ID (`bits [1:0]`) |
| `2..3` | Frame `1` (`C0..C1`) | `2` | `target_addr` | `uint16` BE | Destination node address (`0x0000..0xFFFE` unicast/group; `0xFFFF` = all-nodes broadcast) |
| `4..5` | Frame `2` (`C0..C1`) | `2` | `source_addr` | `uint16` BE | Originating node logical/physical address (`0x0000..0xFFFE`) |
| `6..27` | Frames `3..13` (`C0..C1`) | `22` | `payload` | `uint8[22]` | Fixed 22-byte control message payload (unused trailing bytes zero-padded to `0x00`) |
| `28..29` | Frame `14` (`C0..C1`) | `2` | `crc16` | `uint16` BE | **CRC-16/CCITT-FALSE** computed strictly over `bytes 0..27` |
| `30..31` | Frame `15` (`C0..C1`) | `2` | `tx_rx_status` | `uint16` BE | In-flight ring recipient status (`ACK`/`NAK`/`CRC-err`/`addr-match`), excluded from `crc16` |

### 3.1 Field Bit-Level Definitions

#### 3.1.1 `byte 0` — `arbitration_prio`

| Bits | Subfield | Description |
| :---: | :--- | :--- |
| `[7]` | `slot_busy` | `1` = Control Block actively claims the current 16-frame slot; `0` = idle/free (`0x00`). |
| `[6:4]` | `prio_class` | Priority tier (`7` = ring administration / emergency, `4` = normal command/status, `1` = bulk telemetry, `0` = lowest). |
| `[3:0]` | `sub_prio` | Tie-breaker / aging / hop backoff (`0..15`); incremented on lost arbitration up to `15` to prevent starvation. |

During ring contention at `frame_index = 0`, nodes compare their queued outbound `arbitration_prio` byte as an unsigned 8-bit integer against the incoming `Frame[0].Byte[61]`. A node may supersede an incoming block at `frame_index = 0` only when the incoming block is idle (`0x00`) or when preemption is enabled and local `arbitration_prio > incoming_arbitration_prio`.

#### 3.1.2 `byte 1` — `msg_type_flags`

| Bits | Subfield | Values / Encoding |
| :---: | :--- | :--- |
| `[7:4]` | `msg_type` | `0x0` = `IDLE`, `0x1` = `CMD_SET`, `0x2` = `CMD_GET`, `0x3` = `STATUS_REPORT`, `0x4` = `EVENT_NOTIFY`, `0x5` = `FRAG_START`, `0x6` = `FRAG_CONT`, `0x7` = `FRAG_END`, `0x8` = `RING_ADMIN`, `0x9..0xF` = Reserved |
| `[3]` | `ack_req` | `1` = Target recipient(s) must update `tx_rx_status` (`bytes 30..31`) in-flight; `0` = no in-flight ACK required |
| `[2]` | `bcast_flag` | `1` = Broadcast or group target (`target_addr == 0xFFFF` or multicast group); `0` = single unicast recipient |
| `[1:0]` | `seq_id` | Modulo-4 rolling message sequence counter (`0..3`) per `(source_addr, target_addr)` pair for retry deduplication |

#### 3.1.3 `bytes 30..31` — `tx_rx_status` (In-Flight Recipient Status)

`bytes 30..31` are transmitted during `Frame 15` — **one full frame ($1024\ \text{UIs}$) after `crc16` (`bytes 28..29` in `Frame 14`)**. This ordering ensures every downstream Timing Slave finishes computing and verifying `crc16` at the end of `Frame 14` and can assert delivery status bits directly into `Frame 15` `Bytes 61..62` in-flight (recomputing `Frame 15`'s `frame_parity` bit `Byte 63[0]`) on the very same ring rotation.

The originating node initializes `bytes 30..31` to `0x0000`. Downstream matching recipient(s) update `byte 30` using bitwise-OR accumulation and `byte 31` using completion/saturating-count rules:

| Byte | Bits | Subfield | Update Rule by Matching Recipient (`target_addr == local_addr` or `target_addr == 0xFFFF`) |
| :---: | :---: | :--- | :--- |
| `30` | `[7]` | `addr_match` | Bitwise-OR `1` when destination address matches local node or broadcast (`0xFFFF`). |
| `30` | `[6]` | `crc_err` | Bitwise-OR `1` if computed CRC-16 over `bytes 0..27` does not equal `bytes 28..29`. |
| `30` | `[5]` | `ack` | Bitwise-OR `1` if `addr_match`, `crc16` valid, no frame parity error in `0..14`, and message queued to host RX FIFO. |
| `30` | `[4]` | `nak_busy` | Bitwise-OR `1` if `addr_match` and `crc16` valid, but local RX Control FIFO is full (sender should retry). |
| `30` | `[3]` | `nak_reject` | Bitwise-OR `1` if `addr_match` and `crc16` valid, but `msg_type` is unsupported or rejected in hardware. |
| `30` | `[2]` | `phy_err_seen` | Bitwise-OR `1` if any frame `0..14` in the current block arrived with `rx_err_flag == 1` or local parity/BMC error. |
| `30` | `[1:0]` | `reserved` | Reserved (`00`); preserved untouched by transit nodes if unrecognized. |
| `31` | `[7:4]` | `result_code` | `0x0` = untouched (`NO_TARGET`), `0x1` = `OK_ACK`, `0x2` = `ERR_CRC`, `0x3` = `ERR_BUSY`, `0x4` = `ERR_REJECT`, `0xF` = `BCAST_PARTIAL` (set if broadcast sees mixed `ack` and `crc_err`/`nak_busy`). |
| `31` | `[3:0]` | `rx_acc_count` | 4-bit saturating acceptance counter (`min(15, prev_count + 1)`), incremented by each node asserting `ack = 1` (`1` for unicast ACK; `1..15` for broadcast). |

When the block completes its rotation back to `source_addr`, the originator inspects `bytes 30..31` on `Frame 15` RX to retire or retry its TX queue entry and clears the outgoing slot (`arbitration_prio = 0x00`) on the next block boundary.

---

## 4. CRC-16 Specification (`CRC-16/CCITT-FALSE`)

Integrity of `bytes 0..27` (28 bytes = 224 bits) is protected by `crc16` at `bytes 28..29` using standard **CRC-16/CCITT-FALSE**:

| Parameter | Value | Description |
| :--- | :--- | :--- |
| **Algorithm Name** | `CRC-16/CCITT-FALSE` | Non-reflected CCITT-FALSE parameterization |
| **Width** | `16` bits | Generator degree 16 |
| **Generator Polynomial** | `0x1021` | $G(x) = x^{16} + x^{12} + x^5 + 1$ |
| **Initial Value (`init`)** | `0xFFFF` | Remainder register preset to all ones |
| **Reflect Input (`refin`)** | `false` | MSB (`bit 7`) of each byte shifted into MSB (`bit 15`) of CRC first |
| **Reflect Output (`refout`)** | `false` | Remainder bits not reversed |
| **Final XOR (`xorout`)** | `0x0000` | No final inversion |
| **Protected Byte Span** | `bytes 0..27` | 28 bytes (`arbitration_prio` through `payload[21]`) |
| **Wire Serialization** | Big-endian | `byte 28 = (crc16 >> 8) & 0xFF`, `byte 29 = crc16 & 0xFF` |
| **Standard Check Value** | `0x29B1` | Over 9-byte ASCII string `"123456789"` (`31 32 33 34 35 36 37 38 39`) |
| **30-Byte Residue (`0..29`)** | `0x0000` | Evaluating CRC-16/CCITT-FALSE over `bytes 0..29` yields `0x0000` iff valid |

### 4.1 Bit-Serial Mathematical Recurrence

Let $R_0 = \text{0xFFFF}$. Processing bytes $B_0, B_1, \dots, B_{27}$ in ascending index order, and bits $j = 7, 6, \dots, 0$ (MSB-first) within each byte $B_m$ ($224$ total bit steps $t = 0, \dots, 223$, where $d_t = (B_{\lfloor t/8 \rfloor} \gg (7 - (t \bmod 8))) \ \& \ 1$):

$$f_t = ((R_t \gg 15) \ \& \ 1) \oplus d_t$$

$$R_{t+1} = \begin{cases} ((R_t \ll 1) \ \& \ \text{0xFFFF}) \oplus \text{0x1021} & \text{if } f_t = 1 \\ (R_t \ll 1) \ \& \ \text{0xFFFF} & \text{if } f_t = 0 \end{cases}$$

After 224 bit steps, $\text{crc16} = R_{224}$.

---

## 5. Worked Hexadecimal Test Vectors

### 5.1 Vector A — Standard Algorithm Check (`"123456789"`)

- **Input (9 ASCII bytes):** `31 32 33 34 35 36 37 38 39`
- **Computed `CRC-16/CCITT-FALSE`:** `0x29B1` (`byte_hi = 0x29`, `byte_lo = 0xB1`)
- **Residue over `31 32 33 34 35 36 37 38 39 29 B1`:** `0x0000`

### 5.2 Vector B — Idle / Empty 28-Byte Control Header + Payload

- **Input `bytes 0..27` (28 zero bytes):**  
  `00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00`
- **Computed `crc16` (`bytes 28..29`):** `0xAC9F` (`AC 9F`)
- **Initial `tx_rx_status` (`bytes 30..31`):** `00 00`

### 5.3 Vector C — Unicast `CMD_SET` Control Block (Originator & Post-ACK Return)

Scenario: Node `0x0100` sends a priority-4 acknowledged unicast `CMD_SET` (`seq_id = 1`) to Node `0x0102` with an 8-byte register-write command (`10 20 00 0C DE AD BE EF`) padded to 22 bytes.

| Offset | Hex Value | Field Breakdown |
| :---: | :--- | :--- |
| `0` | `C1` | `arbitration_prio`: `slot_busy = 1`, `prio_class = 4`, `sub_prio = 1` |
| `1` | `19` | `msg_type_flags`: `msg_type = 0x1` (`CMD_SET`), `ack_req = 1`, `bcast_flag = 0`, `seq_id = 1` |
| `2..3` | `01 02` | `target_addr = 0x0102` |
| `4..5` | `01 00` | `source_addr = 0x0100` |
| `6..13` | `10 20 00 0C DE AD BE EF` | `payload[0..7]` (active command parameters) |
| `14..27` | `00 00 00 00 00 00 00 00 00 00 00 00 00 00` | `payload[8..21]` (zero padding, 14 bytes) |
| `28..29` | `C3 98` | `crc16 = 0xC398` over `bytes 0..27` (30-byte residue over `bytes 0..29` = `0x0000`) |
| `30..31` (TX) | `00 00` | `tx_rx_status` transmitted by `0x0100` (`untouched`) |
| `30..31` (RX) | `A0 11` | `tx_rx_status` updated in-flight by `0x0102`: `addr_match = 1`, `ack = 1` (`0xA0`); `result_code = 0x1` (`OK_ACK`), `rx_acc_count = 1` (`0x11`) |

Complete 32-byte block on wire **before** recipient (`0x0100 -> 0x0102`):  
`C1 19 01 02 01 00 10 20 00 0C DE AD BE EF 00 00 00 00 00 00 00 00 00 00 00 00 00 00 C3 98 00 00`

Complete 32-byte block on wire **after** recipient (`0x0102 -> 0x0100`):  
`C1 19 01 02 01 00 10 20 00 0C DE AD BE EF 00 00 00 00 00 00 00 00 00 00 00 00 00 00 C3 98 A0 11`

### 5.4 Vector D — Broadcast `RING_ADMIN` Control Block (3 Slave Recipients)

Scenario: Timing Master `0x0001` broadcasts a priority-7 `RING_ADMIN` block (`BD = 10`, `48,000 Hz` = `0xBB80`, `4` total ring nodes) to `0xFFFF`, acknowledged in-flight by 3 Timing Slaves.

- **Bytes `0..27`:**  
  `F0 8C FF FF 00 01 01 0A BB 80 00 04 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00`
- **Computed `crc16` (`bytes 28..29`):** `9E 24` (`0x9E24`, 30-byte residue = `0x0000`)
- **Originator `tx_rx_status` (`bytes 30..31`):** `00 00`
- **Returned `tx_rx_status` after 3 Timing Slaves (`bytes 30..31`):** `A0 13` (`addr_match = 1`, `ack = 1`; `result_code = 0x1`, `rx_acc_count = 3`)
- **Complete 32-byte returned block:**  
  `F0 8C FF FF 00 01 01 0A BB 80 00 04 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 9E 24 A0 13`

<!-- SPDX-License-Identifier: MIT -->
# OpenRing25 Control Channel Specification (`or25_ctrl`)

**Document ID:** `OR25-SPEC-CTRL-001`  
**Revision:** `2.3.0`  
**Status:** Receive path specified. Transmit path blocked, see section 8.  

Revision `2.0.0` replaces the OpenRing25 control block of revision `1.0.0` with the published MOST25 control message. The two layouts are not compatible.

## 1. Scope

This document specifies how 16 frames form one 32-byte control block, how a receiver synchronises to blocks, the control message layout, addressing, the CRC and the acknowledgement. OpenRing25 aims to be compatible with the MOST25 physical and link layers (*MOST* is a registered trademark of the MOST Cooperation).

Status labels (`SOURCED`, `DERIVED`, `ORIGINAL`, `ASSUMED`, `CONFLICT`) and source IDs are defined in [SOURCES.md](SOURCES.md).

---

## 2. Control Blocks

Each frame carries two control bytes, `Byte 61` (`C0`) and `Byte 62` (`C1`). Sixteen consecutive frames, `frame_index` $k = 0 \dots 15$, form one 32-byte block:

$$\text{block}[2k] = \text{Frame}[k].\text{Byte}[61], \qquad \text{block}[2k + 1] = \text{Frame}[k].\text{Byte}[62]$$

| Property | Value | Source |
| :--- | :--- | :--- |
| Control bytes per frame | `2`, at frame bytes 61 and 62 | `SOURCED` `BOOK` Table 5.1, p. 87; `SPEC25` Table 3-1, p. 108 |
| Frames per block | `16` | `SOURCED` `BOOK` p. 100; `SPEC25` p. 113 |
| Bytes per block | `32`, constant | `SOURCED` `BOOK` p. 100 |
| Block marker | The first frame of a block has its own preamble pattern | `SOURCED` `BOOK` p. 100 |
| Block duration at 44.1 kHz | $362.81\ \mu\text{s}$ | `SOURCED` `BOOK` Fig. 5.12, p. 100 |
| Block duration at 48 kHz | $333.33\ \mu\text{s}$ | `DERIVED` |
| Blocks per super block | `64` | `SOURCED` `US8154989` Fig. 8 (preamble 810) |
| Blocks usable for messages | `62` of `64`; two distribute the channel allocation table around the ring | `SOURCED` `BOOK` p. 103; `SPEC25` p. 119 and 215 |
| Message rate at 44.1 kHz | about $2670$ per second | `SOURCED` `BOOK` Eq. 5.4, p. 103 |
| Message rate at 48 kHz | $62/64 \times 48000/16 = 2906.25$ per second | `DERIVED` |
| Position and layout of the two administration blocks | Unknown | `ASSUMED` |

A **super block preamble** can replace the block preamble at the start of a super block, and a **wakeup preamble** can replace the super block preamble (`SOURCED` `US8154989` Fig. 8, preamble 810). Their waveforms are unknown. A receiver must therefore expect that about once every 64 blocks, frame 0 has a preamble it does not recognise as a block preamble.

---

## 3. Block Synchronisation

The state machine is OpenRing25's own design. It advances once per frame. `expected` is `(frame_index + 1) mod 16`. Preamble names are defined in `phy_layer.md` section 5; `none` means the waveform was not recognised.

**Source:** `ORIGINAL`

| Preamble at `expected == 0` | Reading |
| :--- | :--- |
| `BLOCK` | Normal block start |
| `ALT` | Block start with another preamble type, for example a super block |
| `none` | Block start missed because of a bit error, or an unknown preamble type |
| `FRAME` | Not a block start: alignment is wrong |

**Source:** `ORIGINAL`

| State | Condition | Next state | Actions |
| :--- | :--- | :--- | :--- |
| any | `frame_locked == 0` | `BLOCK_UNLOCKED` | Clear `frame_index`, buffer and error mask |
| `BLOCK_UNLOCKED` | not `BLOCK` | `BLOCK_UNLOCKED` | Wait |
| `BLOCK_UNLOCKED` | `BLOCK` | `BLOCK_SYNCING` | Start a block |
| `BLOCK_SYNCING` | `expected` 1 to 15, not `BLOCK` | `BLOCK_SYNCING` | Store the two bytes |
| `BLOCK_SYNCING` | `expected` 1 to 15, `BLOCK` | `BLOCK_SYNCING` | `align_err_count++`, start a new block |
| `BLOCK_SYNCING` | `expected == 0`, `BLOCK` or `ALT` | `BLOCK_LOCKED` | Emit the stored block, start a block |
| `BLOCK_SYNCING` | `expected == 0`, `FRAME` or `none` | `BLOCK_UNLOCKED` | `align_err_count++`, discard |
| `BLOCK_LOCKED` | `expected` 1 to 15, not `BLOCK` | `BLOCK_LOCKED` | Store the two bytes; at 15, emit the block |
| `BLOCK_LOCKED` | `expected` 1 to 15, `BLOCK` | `BLOCK_SYNCING` | `block_err_count++`, start a new block |
| `BLOCK_LOCKED` | `expected == 0`, `BLOCK` or `ALT` | `BLOCK_LOCKED` | Clear the miss counter, start a block |
| `BLOCK_LOCKED` | `expected == 0`, `none`, fewer than `K_miss` misses in a row | `BLOCK_LOCKED` | `start_miss_count++`, start a block |
| `BLOCK_LOCKED` | `expected == 0`, `none`, `K_miss`-th miss in a row | `BLOCK_UNLOCKED` | `start_miss_count++`, `block_err_count++` |
| `BLOCK_LOCKED` | `expected == 0`, `FRAME` | `BLOCK_UNLOCKED` | `block_err_count++` |

`K_miss` is 3 by default. "Start a block" sets `frame_index = 0`, stores the two bytes at `block[0..1]` and clears the error mask.

If frame $k$ fails its parity check or its line code check, bit $k$ of `block_frame_err_mask` is set. The mask is reported with the block. An unrecognised preamble alone does not set the bit: the control bytes may be intact, and the CRC still protects them.

Frame lock therefore decodes a frame with an unrecognised preamble as usual (`clocking_cdr.md` section 4.3). In `BLOCK_LOCKED`, a block that starts with an unknown super block preamble loses no data, as long as there are fewer than `K_miss` such starts in a row. In `BLOCK_SYNCING`, both the stored block and the block that starts there are lost, as the table says.

The two bytes stored for a frame with a line code error are undefined. If it is one of frames 0 to 13, the CRC result of the block is undefined too. Tests must not compare undefined values (`ORIGINAL`).

---

## 4. Control Message Layout

| Block bytes | Frames | Size | Field | Content | Source |
| :---: | :---: | :---: | :--- | :--- | :--- |
| `0..3` | 0, 1 | 4 | `arbitration` | Channel access data, encoding unknown | `SOURCED` `BOOK` Fig. 5.11 and p. 100 (field), `ASSUMED` (encoding) |
| `4..5` | 2 | 2 | `target_addr` | Destination address | `SOURCED` `BOOK` p. 101 |
| `6..7` | 3 | 2 | `source_addr` | Sender address | `SOURCED` `BOOK` p. 101 |
| `8` | 4 (`C0`) | 1 | `msg_type` | Message type, section 4.1 | `SOURCED` `BOOK` p. 101 |
| `9..25` | 4 (`C1`) to 12 | 17 | `data` | Message data, section 4.2 | `SOURCED` `BOOK` Fig. 5.11 and p. 101 |
| `26..27` | 13 | 2 | `crc` | Error check, section 5 | `SOURCED` `BOOK` Fig. 5.11 (field and position), `ASSUMED` (algorithm) |
| `28..29` | 14 | 2 | `ack` | Acknowledgement flag, section 6 | `SOURCED` `BOOK` p. 102 |
| `30..31` | 15 | 2 | `reserved` | Pass through unchanged | `SOURCED` `BOOK` Fig. 5.11 |

`SPEC25` Table 3-6, p. 116, gives the same positions for every field.

The figure gives field sizes. Positions that the text does not state follow from adding the sizes, and they agree with the positions the text does state (bytes 4, 5, 8, 28 and 29).

`target_addr`, `source_addr` and `crc` are read big-endian: the first byte on the wire is the most significant (`ASSUMED`).

### 4.1 Message Types

| Value | Name | Meaning | Source |
| :---: | :--- | :--- | :--- |
| `0x00` | `NORMAL` | Application message to one node, a group or all nodes | `SOURCED` `BOOK` p. 101 |
| `0x01` | `REMOTE_READ` | Debug access to another controller | `SOURCED` `BOOK` p. 101 |
| `0x02` | `REMOTE_WRITE` | Debug access to another controller | `SOURCED` `BOOK` p. 101 |
| `0x03` | `RESOURCE_ALLOCATE` | Request streaming channels; evaluated only by the TimingMaster | `SOURCED` `BOOK` p. 101 |
| `0x04` | `RESOURCE_DEALLOCATE` | Release streaming channels; evaluated only by the TimingMaster | `SOURCED` `BOOK` p. 101 |
| `0x05` | `REMOTE_GET_SOURCE` | Find the source of a streaming channel | `SOURCED` `BOOK` p. 101 and 102 |
| `0x06..0xFF` | — | Not described. Report to the host as received. | `ORIGINAL` |

An OpenRing25 node reports `REMOTE_READ` and `REMOTE_WRITE` to the host but never acts on them (`ORIGINAL`). The layout of `data` for types `0x01` to `0x05` is not specified here.

### 4.2 Data Field of a Normal Message

The link layer carries `data` as 17 opaque bytes. Host software may split it as follows.

| Field | Size | Meaning | Source |
| :--- | :---: | :--- | :--- |
| `FBlockID` | 8 bits | Function block | `SOURCED` `BOOK` Fig. 5.11 |
| `InstID` | 8 bits | Instance | `SOURCED` `BOOK` Fig. 5.11 |
| `FktID` | 12 bits | Function | `SOURCED` `BOOK` Fig. 5.11 |
| `OPType` | 4 bits | Operation | `SOURCED` `BOOK` Fig. 5.11 |
| `TelID` | 4 bits | `0` single message, `1` first segment, `2` middle segment, `3` last segment | `SOURCED` `BOOK` Fig. 5.11 and p. 103 |
| `TelLen` | 4 bits | Number of bytes in this telegram; always 12 for `TelID` 1 and 2 | `SOURCED` `BOOK` Fig. 5.11 and p. 103 |
| `Data` | 12 bytes | Parameters. In segmented messages the first byte is a counter. | `SOURCED` `BOOK` Fig. 5.11 and p. 103 |

Parameters inside `Data` are sent MSB first (`SOURCED` `SPEC25` p. 46). This is a rule for applications. It fits big-endian addresses and CRC, but does not prove them, and it says nothing about the bit order on the fibre.

---

## 5. CRC

A receiver uses the two CRC bytes to detect transmission errors (`SOURCED` `BOOK` p. 102). No public source gives the algorithm. The model therefore takes all parameters from a `ControlWireProfile`, and the RTL must keep them configurable too.

| Parameter | Default | Source |
| :--- | :--- | :--- |
| Covered bytes | `0..25`, everything before the CRC | `ASSUMED` |
| Polynomial | `0x1021` | `ASSUMED` |
| Initial value | `0xFFFF` | `ASSUMED` |
| Reflect input and output | No | `ASSUMED` |
| Final XOR | `0x0000` | `ASSUMED` |

These defaults are CRC-16/CCITT-FALSE. Its standard check value over the ASCII string `123456789` is `0x29B1`. That value shows the code implements the algorithm. It does not show that MOST25 uses it.

A block with a wrong CRC is still reported to the host, marked as failed. This is needed to find the real parameters from captured traffic.

---

## 6. Acknowledgement

| Rule | Source |
| :--- | :--- |
| The receiver reports one of three states: message received, buffer blocked, CRC error | `SOURCED` `BOOK` p. 102 |
| A receiver can set the flag but cannot reset it | `SOURCED` `BOOK` p. 102 |
| For group and broadcast messages the sender learns that at least one receiver failed, but not which one | `SOURCED` `BOOK` p. 102 |
| Bit positions of the three states | `ASSUMED` |
| A receiver that saw a parity or line code error in frames 0 to 13 reports CRC error, even if the CRC matches | `ORIGINAL` |
| CRC error has priority over buffer blocked | `ORIGINAL` |
| A node does not acknowledge a message that carries its own source address | `ORIGINAL` |

Because the CRC is complete at the end of frame 13 and the acknowledgement travels in frame 14, a receiver can check the message before it writes the flag (`DERIVED`). It must then recompute the parity bit of frame 14.

The default profile maps the states to placeholder bits. Several receivers combine by bitwise OR.

| State | Bit in `ack` (big-endian 16-bit value) | Source |
| :--- | :---: | :--- |
| `RECEIVED` | `0x0001` | `ASSUMED` |
| `BUFFER_BLOCKED` | `0x0002` | `ASSUMED` |
| `CRC_ERROR` | `0x0004` | `ASSUMED` |

A sender reads the returned flag as follows.

| Returned states | Result | Source |
| :--- | :--- | :--- |
| None | No node accepted the address | `ORIGINAL` |
| Only `RECEIVED` | Delivered to every receiver that matched | `ORIGINAL` |
| `BUFFER_BLOCKED` or `CRC_ERROR`, with or without `RECEIVED` | At least one receiver failed | `ORIGINAL` |

---

## 7. Addressing

Addresses are 16 bits. The four uppermost bits are not in use (`SOURCED` `BOOK` p. 109). `BOOK` takes this table from MOST Specification 3.0. `SPEC25` Table 3-7, p. 118, has the same ranges, but does not split `0x0300..0x03FF` any further. It names `0x03C8` as a broadcast address (p. 28) and does not call `0x03FF` one.

| Range | Use | Accepted by an OpenRing25 receiver when | Source |
| :--- | :--- | :--- | :--- |
| `0x0000` | Internal communication. On newer rings also messages between controllers, for example to release a blocking broadcast (section 8). | Never | `SOURCED` `BOOK` Table 5.7, p. 109; `SPEC30` Table 3-17, p. 176 |
| `0x0001..0x000F` | Internal communication within a node | Never | `SOURCED` `BOOK` Table 5.7, p. 109 |
| `0x0010..0x00FF` | Static addresses | It equals the logical address | `SOURCED` `BOOK` Table 5.7, p. 109 |
| `0x0100..0x013F` | Dynamic logical addresses, `0x0100 + POS` | It equals the logical address | `SOURCED` `BOOK` Table 5.7, p. 109 and 110 |
| `0x0140..0x02FF` | Static logical addresses | It equals the logical address | `SOURCED` `BOOK` Table 5.7, p. 109 |
| `0x0300..0x03C7` | Group addresses | It equals the group address | `SOURCED` `BOOK` Table 5.7, p. 109 |
| `0x03C8` | Blocking broadcast | Always | `SOURCED` `BOOK` Table 5.7, p. 109 and 111 |
| `0x03C9..0x03FE` | Group addresses | It equals the group address | `SOURCED` `BOOK` Table 5.7, p. 109 |
| `0x03FF` | Unblocking broadcast | Always | `SOURCED` `BOOK` Table 5.7, p. 109 and 111 |
| `0x0400..0x043F` | Node position, `0x0400 + POS` | It equals the node position address | `SOURCED` `BOOK` Table 5.7, p. 109 and 110 |
| `0x0440..0x04FF` | Reserved | Never | `SOURCED` `BOOK` Table 5.7, p. 109 |
| `0x0500..0x0FEF` | Static logical addresses | It equals the logical address | `SOURCED` `BOOK` Table 5.7, p. 109 |
| `0x0FF0` | Optional debug address | Never | `SOURCED` `BOOK` Table 5.7, p. 109 |
| `0x0FF1..0x0FFD` | Reserved | Never | `SOURCED` `BOOK` Table 5.7, p. 109 |
| `0x0FFE..0x0FFF` | Initial addresses of network service and controller | Never | `SOURCED` `BOOK` Table 5.7, p. 109 |
| `0x1000..0xFFFE` | Reserved for future use | Never | `SOURCED` `BOOK` Table 5.7, p. 109 |
| `0xFFFF` | Uninitialised logical address | Never | `SOURCED` `BOOK` Table 5.7, p. 109 and 110 |

The source column covers the ranges and their use. The "accepted when" column is `ORIGINAL`. This includes the use of `0x0010..0x00FF` as a logical address: `BOOK` p. 111 names only `0x0140..0x02FF` and `0x0500..0x0FEF` for static assignment.

* The TimingMaster has node position 0. A ring has at most 64 nodes (`SOURCED` `BOOK` p. 110).
* The default group address is `0x0300 + FBlockID` of the node's main function block (`SOURCED` `BOOK` p. 111).
* An all-zero block has target address `0x0000`, so no node acknowledges it. The reverse does not hold: a block to `0x0000` can be a real message between controllers. A receiver must not take the address alone as a sign of an idle block, and a sniffer reports such a block like any other.

---

## 8. Transmit Path (Blocked)

Published behaviour:

| Behaviour | Source |
| :--- | :--- |
| Channel access uses CSMA on the first four bytes of the block | `SOURCED` `BOOK` p. 100 |
| Access is fair under high load, because priority does not depend on ring position | `SOURCED` `BOOK` p. 100 |
| After a successful message, a node pauses for two messages. One node can therefore use at most every third block, 890 messages per second at 44.1 kHz. | `SOURCED` `BOOK` p. 104; `SPEC25` p. 215 |
| A failed message is repeated a configurable number of times, after a configurable delay | `SOURCED` `BOOK` p. 102 and 103 |
| A blocking broadcast delays all other control messages until every node has acknowledged it | `SOURCED` `BOOK` p. 111; `SPEC25` p. 118 |
| The sender of a blocking broadcast ends the block with a "free-up" message to address `0x0000`, which controllers do not pass to the application. Only the specification for newer rings states this, so it is likely but not proven for MOST25. | `SOURCED` `SPEC30` p. 176 |
| Each message has a priority from `0x00` (lowest) to `0x0F`. Where it sits in the arbitration bytes is not stated. | `SOURCED` `SPEC25` p. 175 |
| The delay between retries must be the same in all nodes of a ring | `SOURCED` `SPEC25` p. 116 |

The following must be known before a node can send a control message to real devices:

1. The encoding of the arbitration bytes, and how to recognise a free block.
2. The CRC parameters and the acknowledgement bits.
3. How the TimingMaster forwards a block that arrives after its own block boundary, and who removes a finished message.
4. The content of the free-up message. Without it, a node that sends a blocking broadcast could stop the control channel for all others.

This revision defines no substitute for them. The priority, preemption and acceptance-count rules of revision `1.0.0` are withdrawn. A node passes blocks that it does not acknowledge through unchanged.

---

## 9. Test Vectors

**Source:** `ORIGINAL` message content in the layout of section 4. CRC and acknowledgement bytes use the `ASSUMED` default profile, so these vectors test the model and RTL against each other, not against real MOST25 traffic.

| Vector | Content |
| :--- | :--- |
| A | CRC over ASCII `123456789` = `0x29B1` |
| B | CRC over 26 zero bytes = `0x304E` |
| C | Normal message from `0x0100` to `0x0101`, data `22 00 10 02 08 10 20 00 0C DE AD BE EF` and four zero bytes |
| D | Normal message from `0x0100` to all nodes (`0x03C8`), data `02 01 A0 0C 01 01` and eleven zero bytes |

Vector C as sent:  
`00 00 00 00 01 01 01 00 00 22 00 10 02 08 10 20 00 0C DE AD BE EF 00 00 00 00 99 36 00 00 00 00`

Vector C after node `0x0101` has received it:  
`00 00 00 00 01 01 01 00 00 22 00 10 02 08 10 20 00 0C DE AD BE EF 00 00 00 00 99 36 00 01 00 00`

Vector D after three nodes have received it:  
`00 00 00 00 03 C8 01 00 00 02 01 A0 0C 01 01 00 00 00 00 00 00 00 00 00 00 00 41 47 00 01 00 00`

Both messages carry `00 00 00 00` in the arbitration bytes, because their encoding is unknown.

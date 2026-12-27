<!-- SPDX-License-Identifier: MIT -->
# OpenRing25 Recording and Analysis of a Real Ring

**Document ID:** `OR25-SPEC-CAP-001`  
**Revision:** `1.0.0`  

This document defines how to record a ring with a logic analyser, and what the decoder `or25_decode` in `ref_model` makes of the recording. The aim is to answer the open questions in [SOURCES.md](SOURCES.md) section 3, so the decoder must not depend on the values that are in question.

Everything here is `ORIGINAL` unless marked otherwise. Status labels are defined in [SOURCES.md](SOURCES.md).

## 1. The Recording

Record the data output of the receiver, `RX` on J2 of the PHY add-on (`hw/README.md`). The transmitter must stay dark.

**Source:** `ORIGINAL`

| Property | Requirement | Reason |
| :--- | :--- | :--- |
| Sample rate | At least 200 MHz, better 400 MHz or more | One UI is 20.3 ns at 48 kHz. The receiver shifts edges by several ns, and each sample adds its own period of uncertainty. |
| Recording A | From dark, triggered by the first edge, at least 50 ms. As long as possible, up to 2 s, to see the change of the boundary descriptor. | Questions 2 and 3 |
| Recording B | Normal operation, at least 50 ms (2048 frames), better 500 ms, while the devices are in use | Questions 1 and 4 to 8, and 11 |

A recording of a real car or device can hold personal data, such as phone numbers and audio. Do not commit it to the repository or publish it.

## 2. File Formats

The signal can be inverted and can be on any channel.

**Source:** `ORIGINAL`

| File | Written by | Content |
| :--- | :--- | :--- |
| `.sr` | sigrok, PulseView, DSView (export) | Samples |
| `.vcd` | Most programs | Changes |
| `.csv` | Saleae Logic 2 and others | A line for each change: time in seconds, then the level of each channel. The first line has the names. |
| `.bin` | Saleae Logic 2, export of one digital channel | Times of the edges, version 0 of the format |
| `.raw` | sigrok `binary` export | One byte for each sample, channel 0 in bit 0. The sample rate must be given. |

## 3. From Edges to Frames

1. **Frame rate.** The one of 44.1 and 48 kHz whose UI fits the distances between edges of the same direction better. Such distances do not depend on pulse width distortion.
2. **UIs.** A loop follows the UI grid from edge to edge. It has one offset for rising and one for falling edges. A pulse gets the nearest whole number of UIs. A pulse that would get 0 UIs is a glitch: it is left out and counted.
3. **Loss of signal.** More than 8 UIs without an edge end the frames. Everything starts anew with the next edge.
4. **Start of a frame.** A run of exactly 3 UIs with no other such run in the 7 UIs before it, and the same again 1024 and 2048 UIs later. So the decoder needs no table of preambles and also finds unknown ones.
5. **Following frames.** Every 1024 UIs. If no 3-UI run is there, the frame counts as one without a preamble. After 3 in a row the search starts anew. If there is one up to 4 UIs away, and again 1024 UIs later, the frame grid moves there. The last two frames before the end of the signal are left out.
6. **Bits.** Wire bits 4 to 511 of each frame, as in `phy_layer.md` section 4.3. A frame with a line code violation is damaged and takes no part in the analysis.

A block starts at every 16th frame. The decoder takes the phase at which most preambles differ from the most common one, separately after each start of the search.

## 4. Answers

The decoder gives each question one of three results. It says "settled" only by the rules below, otherwise "hint" or "open", and always shows the numbers.

| Question in `SOURCES.md` | Settled if | Source |
| :---: | :--- | :--- |
| 1, preambles | Never. The report lists every 8-UI pattern, how often it came, and at which distance in frames. | `ORIGINAL` |
| 2, bit order | The recording starts with at least 16 frames whose wire bits 4 to 7 are `0100` (most significant bit first) or `0010` (least first). Or: in at least 8 different blocks and 90 % of them, the source is a dynamic address or a node position, the target is one of these, a group or a broadcast, and the message type is 0 to 5, as in `control_channel.md`, for one combination of bit and byte order, and in less than 10 % for each other one. Only blocks with the right CRC count, once question 4 is settled. | `ORIGINAL`, with BD `0x04` from `SPEC25` p. 123 |
| 2, byte order | The second of these rules | `ORIGINAL` |
| 3, parity over the BD | There are at least 16 frames with an odd number of ones in the BD, and 99 % of them are right with one rule | `ORIGINAL` |
| 4, CRC | Section 5 finds one polynomial, and it is right for at least 16 different blocks and for more than half of all different ones. A wrong one fits a block by chance once in 65536 times. The other blocks may be no messages, like those of question 7. | `ORIGINAL` |
| 5, 6, arbitration and acknowledgement | Never. The report lists the values and how often they came. | `ORIGINAL` |
| 7, 8, super block and status bits | Never. The report shows which blocks out of 64 stay the same, and how often each status bit is 1 and changes. | `ORIGINAL` |

A person decides whether a specification changes. A settled result from one ring is good evidence, but the rings of other makers may differ.

## 5. Search for the CRC

For messages of one length, the difference (XOR) of two messages with their CRC is divisible by the polynomial, whatever the initial value and the final XOR are (`DERIVED` from the definition of a CRC). So the greatest common divisor of several differences is the polynomial itself, without trying polynomials.

1. The search runs for each first covered byte from 0 to 9, for both bit orders of the data, and for the four orders of the CRC bits. The last covered byte is always 25.
2. A result counts if its degree is 16, its constant term is 1, and it fits at least two blocks more than the 6 it comes from.
3. The initial value and the final XOR cannot be told apart, because all messages have the same length. The decoder names the common pairs that fit (`0x0000` or `0xFFFF` for each). If none fits, it gives the initial value for a final XOR of 0.
4. If the first covered bytes never change in the recording, several first bytes fit. The report names all of them.
5. Some blocks may be damaged or carry no message. The search therefore starts from 40 groups of 6 blocks and takes the result that fits most of all blocks.

## 6. Output

- A report as text, with the measured frame rate, pulse width distortion, jitter and errors, and the answers of section 4.
- On request a pcap file in the format of `host_driver.md` section 10, with the bit order and CRC that were found. Its times count from the start of the recording.
- A profile (`FrameWireProfile`, `ControlWireProfile`) with the settled values, for use with the reference model.

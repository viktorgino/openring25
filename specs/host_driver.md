<!-- SPDX-License-Identifier: MIT -->
# OpenRing25 Host Driver

**Document ID:** `OR25-SPEC-DRV-001`  
**Revision:** `1.0.0`  

This document defines what the C++20 driver `libopenring25` does, and how it is tested against the gateware. The SPI protocol and the behaviour of the registers are in [host_interface.md](host_interface.md). The registers themselves are defined only in `rdl/or25_regs.rdl`.

Everything here is `ORIGINAL` unless marked otherwise. Status labels are defined in [SOURCES.md](SOURCES.md).

## 1. Scope

**Source:** `ORIGINAL`

| Subject | In this revision |
| :--- | :--- |
| Reading and writing registers over SPI | Yes |
| Setting up the node as listener, bypass, TimingSlave or TimingMaster | Yes. Everything but the listener can send light and needs a permit, section 5. |
| Frame records and control block records | Yes |
| Audio slots of this node | Yes, section 7 |
| Finding other nodes | Only by listening, section 8 |
| Sending control messages, answering them, asking other nodes for anything | **No.** The gateware does not send on the control channel, because `control_channel.md` section 8 lists values that no public source gives. |
| Agreeing with the TimingMaster on streaming channels | **No**, for the same reason: it needs `RESOURCE_ALLOCATE` messages |
| Packet data | Only as raw quadlets in frame records |

## 2. Rules for the Code

- The core is C++20 in the namespace `openring25`. It compiles without warnings with `-Wall -Wextra -Wpedantic -Werror -fno-exceptions -fno-rtti`.
- The core does not allocate memory, does not sleep, starts no thread, and has no global variables that change. Buffers belong to the object or come from the caller as `std::span`.
- The core knows the time only from the caller, in milliseconds, as a 32-bit number that may wrap around. All waiting is done by calling `poll` again.
- Register numbers, field positions and reset values come from the generated `regs.h`. No other file repeats them. A field can be used only with its own register; anything else does not compile.
- Tools and tests for a PC are separate from the core and may use the whole standard library.
- One object must not be used by two threads at the same time.

## 3. SPI Transport

The caller gives the driver an object with one function. It makes one transfer with `hspi_cs_n` low from start to end: it sends the bytes of `out`, then reads as many bytes as `in` has room for and sends 0 meanwhile. It returns `false` if the transfer failed. The SPI mode and all time limits are in `host_interface.md` section 2.

**Source:** `ORIGINAL`

| Access | `out` | `in` |
| :--- | :--- | :--- |
| Read $n$ registers in a row | `0x00`, register number, 0, 0 | $4n$ bytes |
| Read $n$ words of a FIFO | `0x40`, register number, 0, 0 | $4n$ bytes |
| Write $n$ registers in a row | `0x80`, register number, $4n$ bytes | Empty |

The driver never makes a transfer with more than 64 data words.

## 4. Errors

Each function that can fail returns one of these. After an error the driver changes nothing more on its own.

**Source:** `ORIGINAL`

| Error | Meaning |
| :--- | :--- |
| `bus` | The transport reported a failure |
| `wrong_device` | `ID` has another value. This also covers a missing board, which reads as all 0 or all 1. |
| `wrong_version` | `VERSION.major` is not 1, or the test pattern is wanted and `minor` is 0. A higher `minor` is accepted. |
| `bad_argument` | A setting is out of its range. Nothing was written. |
| `not_accepted` | A register did not read back as it was written |
| `wrong_state` | The call does not fit the state of the node, for example a change of the slots while it is stopped. Nothing was written. |
| `no_transmitter` | The role needs a transmitter, and `CORE_STATUS.tx_allowed` is 0 |
| `not_permitted` | The role can send, and the caller gave no permit, section 5 |
| `clock_fault` | The clock chip did not answer |
| `timeout` | The clock was not ready in time, section 6 |
| `out_of_step` | The words of a FIFO do not form records, section 9 |

## 5. Permit to Send

Rule 4 in [SOURCES.md](SOURCES.md) section 1 forbids sending on a ring with real devices as long as wire values are unconfirmed. The gateware's `ALLOW_TX` is the first lock. The driver adds a second one, so that a program does not send by accident:

- `start` with a role other than listener needs the value `TxPermit::only_openring25_nodes` in its settings. The default is `TxPermit::none`.
- The name says what the caller confirms: every node on the ring is an OpenRing25 node.
- `start` checks the permit before it writes any register.
- The driver never sets `CORE_CTRL.wake` unless the caller asks for it.

## 6. Starting and Watching the Node

`start` does this in order:

1. Check the settings and the permit.
2. Check `ID`, `VERSION` and, for roles that send, `CORE_STATUS.tx_allowed`.
3. Write `CORE_CTRL = 0`. This empties the FIFOs and allows changes to the line format.
4. Write all settings and clear both slot maps. The events in `IRQ_STATUS` are cleared before `CLOCK_CTRL`, which comes last, because a new frame rate sets up the clock chip and that can fail.
5. Read all settings back.

Then `poll` leads the node through these states. It must be called at least every 10 ms while the node is not in `ring_closed`.

**Source:** `ORIGINAL`

| State | Meaning | Next |
| :--- | :--- | :--- |
| `stopped` | `run = 0` | `clock` after `start` |
| `clock` | The clock chip is being set up | `searching` once `CLOCK_STATUS.ready` and `CORE_STATUS.pll_locked` are 1. The driver then writes `run = 1` with the role. |
| `searching` | No frame lock | `locked` with `frame_locked` |
| `locked` | Frame lock, but the ring is not closed or the lock is not stable yet | `ring_closed` with `ring_closed`, `searching` without `frame_locked` |
| `ring_closed` | Normal operation | `locked` or `searching`, as above |
| `failed` | An error of section 4. The driver has written `CORE_CTRL = 0`, if the bus works. | `clock` after a new `start` |

- If `pll_locked` goes to 0 in any later state, the state is `clock` again. `run` stays 1, because the gateware restarts by itself.
- A loss of the clock empties the FIFOs. With the event `pll_lost`, `poll` forgets a record that has begun. The next record starts a new count of lost records.
- The clock has 100 ms to get ready, at the start and after a loss. The gateware needs at most 20 ms after its configuration (`gateware.md` section 3.5).
- `clock_fault` counts as an error only in the state `clock`. Later it is reported as an event.
- `ring_closed` in one `poll` and not in the next does not mean a shutdown. `phy_layer.md` section 6.4 leaves the timing of critical unlocks to the host, and the driver leaves it to its caller.
- `poll` returns the status, the state and the events since the last call. It clears exactly the events that it has read, so none is lost. It reads status and events in one transfer, the events second. So a change that the status shows has its event in the same report or in one before it.
- Counters are given as differences since the last call.

### 6.1 Roles

**Source:** `ORIGINAL`

| Role | `CORE_CTRL.role` | `CLOCK_CTRL.track` | Notes |
| :--- | :---: | :---: | :--- |
| Listener | 0 | 1 | Never sends light. The role for a tap, `phy_layer.md` section 6.3. |
| Bypass | 1 | 1 | |
| Slave | 2 | 1 | |
| Master | 3 | 0 | The trim is `CLOCK_TRIM` |

- **Frame rate.** The caller gives 44.1 or 48 kHz. A listener can also use `automatic`: if there is light but no frame lock for 50 ms after the clock is ready, the driver changes to the other rate and waits again. It keeps a rate once frame lock was reached, until the next `start`.
- **Closing the ring as master.** `start` always sets `master_bd` to 4, which means "not closed" (`phy_layer.md` section 6.4). The caller sets a valid value with `close_ring`, which takes 6 to 15 and is refused unless `lock_stable` is 1 in a role of master. The gateware cannot check yet that the frames it gets back are its own (`gateware.md` section 8.2), so the caller must know that there is no other TimingMaster.
- **Test pattern.** A master can send the pattern of `gateware.md` section 8.2 in place of the payload that comes back from the ring. Other roles refuse the setting with `bad_argument`.

## 7. Audio Slots

A slot has a first frame byte and a size in bytes. The gateware has 8 slots for each direction; without TDM only slots 0 and 1 reach the pins (`gateware.md` section 5).

A slot is valid if its size is 1 to 4, its first byte is at least 1, and its last byte is at most $4 \cdot BD$ for the boundary descriptor that the caller names. The driver refuses a set of slots with one that is not valid. If the ring later has a smaller BD, the gateware leaves out the slots that no longer fit.

**Source:** `ORIGINAL`

| Direction | Two slots may share a frame byte | Reason |
| :--- | :---: | :--- |
| From the ring | Yes | Two outputs can play the same channel |
| To the ring | No | The higher slot would overwrite the other |

- `find_free` gives the lowest place for a new slot of a size among the streaming bytes that are not in use. The caller must name the bytes that **other** nodes use. The driver cannot know them: the ring distributes that table in blocks whose layout is unknown (`control_channel.md` section 2).
- To change the slots to the ring, the driver turns `AUDIO_CTRL.tx_enable` off, writes the map, and turns it on again, with at least 2 ms between the steps. A setting may take 2 frames to take effect (`host_interface.md` section 3), so without the pauses a frame could carry samples at the old places. `poll` makes these steps.
- **Known limit.** The bytes that a slot leaves keep their last samples, because the TimingMaster passes on what has gone round the ring. They go round until some node writes there. Before a node gives up a slot, all listeners should have left it, and its source should send silence.

## 8. Finding Nodes by Listening

The driver keeps a table of the addresses that appear as the source of control messages. It is a list of nodes that were heard, **not** a list of all nodes: a node that sends nothing is missing, and nothing shows that a node has left except the time since its last message.

A control block counts if its frame error mask is 0 for frames 0 to 13 and its CRC is correct. The CRC parameters are `ASSUMED`. If they are wrong for a ring, every block fails and the table stays empty. The caller can therefore turn the CRC check off, and the driver counts the blocks that failed it.

**Source:** `ORIGINAL`, with the ranges of `control_channel.md` section 7

| Source address | Entry |
| :--- | :--- |
| `0x0100` to `0x013F` | Node with a dynamic address. Its position is the address minus `0x0100`. |
| `0x0400` to `0x043F` | Node known by its position, the address minus `0x0400` |
| `0x0010` to `0x00FF`, `0x0140` to `0x02FF`, `0x0500` to `0x0FEF` | Node with a static address. Its position is unknown. |
| Any other | None. The block counts as one without a valid source. |

- An entry has the address, the number of messages, and the time of the last one. One node can have two entries, one for each kind of address, because nothing in a message links them.
- The caller gives the memory for the table. If it is full, a new address is counted as missed and changes nothing.

## 9. Records

The FIFOs are read as `host_interface.md` section 4 says. The formats are those of `capture_record` and `block_record` in the reference model.

**Source:** `ORIGINAL`

| Bits of the header | Frame record | Control block record |
| :---: | :--- | :--- |
| 31 to 27 | Number of words that follow, 0 to 16 | 8 |
| 26 | Line code is right | CRC is right |
| 25 | Parity is right | Sequence number, bits 25 to 16 |
| 23 to 22 | Preamble: 0 unknown, 1 block, 2 frame, 3 alternative | |
| 19 to 16 | Boundary descriptor | |
| 15 to 9 | Status field | Frame error mask, bits 15 to 0 |
| 7 to 0 | Sequence number | |

- A record may be split between two reads. The driver puts it together.
- A step of more than 1 in the sequence numbers gives the number of lost records, modulo 256 for frames and 1024 for blocks.
- A frame record whose length does not fit the capture settings and its BD, or a block record with a length other than 8, gives `out_of_step`. There is no way to find the next header, so the caller must call `start` again.
- What a frame record contains follows from the capture settings and the BD. The driver splits it into control bytes, streaming bytes and packet bytes. With a BD below 6 it reports one unsplit field, as `phy_layer.md` section 6.4 says.

## 10. Recording for Wireshark

The sniffer tool `or25_sniff` in `sw/tools` writes a pcap file with the link type `LINKTYPE_USER0` (147), which is kept free for private use. The Lua dissector `sw/wireshark/openring25.lua` shows the contents. All numbers are big-endian, and the file has times in microseconds.

**Source:** `ORIGINAL`

| Byte | Content |
| :---: | :--- |
| 0 | Version of this format: 1 |
| 1 | 1: frame record. 2: control block record. |
| 2 | Bits 0 to 2: `streaming`, `packet` and `control` of `CAPTURE_CTRL`. 0 for a control block. |
| 3 | 0 |
| 4 and up | The record, header first |

- The time of a record is an estimate: the time of the read for the newest record, and one frame or block less for each sequence number before it. If records were dropped since the last read, the newest one can be much older than the read. Then the times go on from those of the last read instead. No record gets an earlier time than the one before it in the file.
- The sniffer is always a listener. It has no option to send.
- It starts the node again after `out_of_step`. Any other error ends it. The file is complete up to then.
- With `hspi_sck` at 12.5 MHz the SPI port carries about 8 words in the time of a frame at 48 kHz. The control blocks take less than 1 of them, and a frame record takes its header, 1 word for the control bytes, BD words for the streaming bytes and 15 - BD words for the packet bytes. So the streaming bytes do not fit, and with a small BD the packet bytes do not either. Then records are missing. The sniffer counts them and says so at the end.
- The dissector shows what the driver would: the parts of a frame, the fields of a control message, and those of section 4.2 of `control_channel.md` for a normal message. It marks line code, parity and CRC errors. It does not judge a CRC itself, because its parameters are `ASSUMED`; it shows the result of the gateware.

## 11. Tests against the Gateware

- The unit tests run the driver against `or25_top`, compiled with Verilator, through its SPI pins. A stand-in for the clock chip answers on I2C and makes `clk_ref`. Nothing in the test reaches into the gateware to change it.
- The transport of the simulation keeps to the time limits of `host_interface.md` section 2, at their shortest values.
- What the ring sends to `fot_rx` comes from the reference model, so the driver is not tested against its own idea of a frame.
- The program for real boards, [bring_up.md](bring_up.md), runs on a simulated loop and on a simulated ring of two boards. Light with errors and missing fibres must show up in its report.
- The sniffer records the simulated ring, and its file is compared with the frames of the reference model. The dissector is tested with `tshark` on records of the reference model.
- Failures of the bus, a wrong device and full or damaged FIFOs are tested with a transport made for the test, because the gateware does not produce them.

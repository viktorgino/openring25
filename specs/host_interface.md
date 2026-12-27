<!-- SPDX-License-Identifier: MIT -->
# OpenRing25 Host Interface

**Document ID:** `OR25-SPEC-HOST-001`  
**Revision:** `1.0.0`  

This document defines how a host talks to the gateware: the SPI protocol, how registers behave, and how settings and status cross between the clocks. The registers themselves are defined only in `rdl/or25_regs.rdl`. The gateware modules are in `gateware.md` section 6.

Everything here is `ORIGINAL` unless marked otherwise. Status labels are defined in [SOURCES.md](SOURCES.md).

## 1. Clocks

| Clock | Comes from | Runs | Used for | Source |
| :--- | :--- | :--- | :--- | :--- |
| `clk_host` | `SB_HFOSC`, divided to 24 MHz nominal, 19.2 to 28.8 MHz | Always, from configuration on | Registers, SPI commands, interrupt, set-up of the `Si5351A` | `SOURCED` `ICE40UP` Table 4.11 (48 MHz, $\pm 20\ \%$ at -40 to 100 °C), `ORIGINAL` divider |
| `hspi_sck` | Host | Only during a transfer | Shift registers of the SPI port | `ORIGINAL` |
| `clk_sys` | PLL from `clk_ref` | Only while the PLL is locked | Everything that belongs to the ring | `ORIGINAL`, `clocking_cdr.md` section 2.1 |

The registers must work without `clk_ref`, because the host has to see why it is missing.

## 2. SPI Protocol

SPI mode 0: `hspi_sck` is low while idle, both sides sample on its rising edge, and data changes with its falling edge. The most significant bit comes first. All registers have 32 bits.

A transfer lasts as long as `hspi_cs_n` is low:

**Source:** `ORIGINAL`

| Byte | Host sends | Device sends |
| :---: | :--- | :--- |
| 0 | Command | 0 |
| 1 | Register number: byte address divided by 4 | 0 |
| 2 and up, write | Data words, most significant byte first | 0 |
| 2 and 3, read | Anything. This time is needed to fetch the first word. | 0 |
| 4 and up, read | Anything | Data words, most significant byte first |

| Command | Meaning | Source |
| :---: | :--- | :--- |
| `0x00` | Read. The register number goes up by 1 after each word, and 255 is followed by 0. | `ORIGINAL` |
| `0x40` | Read the same register again for each word. For FIFOs. | `ORIGINAL` |
| `0x80` | Write. The register number goes up by 1 after each word. | `ORIGINAL` |
| `0xC0` | Write the same register again for each word | `ORIGINAL` |
| Other | The transfer is ignored and reads as 0 | `ORIGINAL` |

- A data line that is stuck at 0 gives a harmless read, and one stuck at 1 an ignored command.
- A word that is written takes effect when its 32nd bit has arrived. An incomplete word is ignored. The next transfer sees the effect.
- The device fetches the next word while it sends the one before. So a word can be up to one word time old. Fetching has no side effect. A FIFO gives up a word when the host clocks its **first** bit, and only then, so a host may stop after any complete word. If it stops within a word, that word is lost.
- `hspi_miso` is driven only while `hspi_cs_n` is low.

Reading above 12.5 MHz is **to check on the board**.

**Source:** `ORIGINAL`

| Limit | Value |
| :--- | :--- |
| `hspi_sck` | At most 25 MHz. For reads above 12.5 MHz the host must sample later than on the rising edge, because the signals need up to a full half period through the chip. |
| `hspi_cs_n` low before the first rising edge of `hspi_sck` | At least 100 ns |
| `hspi_cs_n` high between transfers | At least 500 ns |
| Last falling edge of `hspi_sck` to `hspi_cs_n` high | At least 20 ns |

## 3. Register Behaviour

- **Unused** register numbers and bits read as 0. Writing them has no effect.
- **`run`** in `CORE_CTRL` holds everything in the `clk_sys` domain in reset while it is 0. It starts as 0.
- **Settings of the line format** (the `cfg_` inputs in `gateware.md`) can be written only while `run = 0`. Writes at other times are ignored. The host reads them back to be sure.
- **Other settings** (the `run_` inputs) can be written at any time and take effect within 2 frames. Settings that belong together may take effect in different frames.
- **Status** is at most 2 µs old. Fields of one register are taken at the same time, unless the RDL says otherwise. While the PLL is not locked or `run = 0`, all status from `clk_sys` reads as 0.
- **Event bits** in `IRQ_STATUS` stay set until the host writes a 1 to them. An event in the same cycle as the write is not lost.
- **Condition bits** in `IRQ_STATUS` show the present state and cannot be cleared.
- **`hspi_irq_n`** is 0 while a bit is set in both `IRQ_STATUS` and `IRQ_ENABLE`.
- **Counters** have 16 bits and wrap around. They cannot be cleared and keep their value while `run = 0`. The host uses differences.

## 4. FIFO Ports

`CAPTURE_DATA` and `CONTROL_DATA` deliver the records of `gateware.md` section 5.6. `CAPTURE_LEVEL` and `CONTROL_LEVEL` tell how many words can be read.

1. Read the level.
2. Read up to that many words from the data register with command `0x40`.
3. Split them into records: bits 31 to 27 of each header tell how many words follow. A record may continue in the next read.

An empty FIFO reads as 0, and nothing is taken from it. The header of a damaged frame can be 0 as well, so only the level tells how much there is to read.

`run = 0` empties both FIFOs. A record that did not fit is missing as a whole, and the sequence numbers show the gap.

## 5. Transmitter

The pin `fot_tx` can only give light if the gateware was built with `ALLOW_TX = 1`. `CORE_STATUS.tx_allowed` shows this. The default is 0, because rule 4 in [SOURCES.md](SOURCES.md) section 1 forbids sending on a ring with real devices while wire values are unconfirmed.

<!-- SPDX-License-Identifier: MIT -->
# OpenRing25 Packet Data Channel Specification (`or25_pkt`)

**Document ID:** `OR25-SPEC-PKT-001`  
**Revision:** `1.0.0`  
**Status:** Published facts only. Not implemented in the reference model.  

## 1. Scope

This document collects what is published about the asynchronous packet data channel of MOST25. It is not complete enough to send or receive packets, see section 4. OpenRing25 aims to be compatible with the MOST25 physical and link layers (*MOST* is a registered trademark of the MOST Cooperation).

Status labels (`SOURCED`, `DERIVED`, `ORIGINAL`, `ASSUMED`, `CONFLICT`) and source IDs are defined in [SOURCES.md](SOURCES.md).

## 2. Position in the Frame

Packet data uses the part of bytes 1 to 60 that the boundary descriptor (BD) leaves free: $4 \cdot (15 - BD)$ bytes per frame, at most 36 (`SOURCED` `SPEC25` p. 110). A packet can take several frames (`SOURCED` `SPEC25` p. 115). With a BD of 15 a frame carries no packet data (`SOURCED` `SPEC25` p. 110). With a BD below 6, OpenRing25 treats it as carrying none (`ORIGINAL`, `phy_layer.md` section 6.4). `SPEC25` p. 110 also describes a count of 0 as 15 quadlets of packet data, but allows only 6 to 15.

## 3. Packet Layout

There are two layouts. They differ only in the size of the data field.

| Field | Size | Bytes, short layout | Bytes, long layout | Source |
| :--- | :---: | :---: | :---: | :--- |
| Arbitration. Holds the token. | 1 | 0 | 0 | `SOURCED` `SPEC25` Tables 3-4 and 3-5, p. 115; `BOOK` p. 98 |
| Target address | 2 | 1 to 2 | 1 to 2 | `SOURCED` `SPEC25` Tables 3-4 and 3-5, p. 115 |
| Length in quadlets (4 bytes) | 1 | 3 | 3 | `SOURCED` `SPEC25` Tables 3-4 and 3-5, p. 115 |
| Source address | 2 | 4 to 5 | 4 to 5 | `SOURCED` `SPEC25` Tables 3-4 and 3-5, p. 115 |
| Data | up to 48 or 1014 | 6 to 53 | 6 to 1019 | `SOURCED` `SPEC25` Tables 3-4 and 3-5, p. 115 |
| CRC | 4 | 54 to 57 | 1020 to 1023 | `SOURCED` `SPEC25` Tables 3-4 and 3-5, p. 115 |

| Rule | Source |
| :--- | :--- |
| $\text{length} = \lceil (\text{data bytes} + 2) / 4 \rceil$, 1 to 254. The 2 is probably the source address, which follows the length. The source does not say so. | `SOURCED` `BOOK` Fig. 5.8, p. 97 |
| A token travels round the ring. A node that wants to send takes it, sends one packet and puts it back. | `SOURCED` `BOOK` p. 99 |
| A node with low priority lets the token pass several times before it takes it | `SOURCED` `BOOK` p. 99 |
| The link layer does not repeat a packet that failed its CRC. Higher layers must do that. | `SOURCED` `SPEC25` p. 115; `BOOK` p. 98 |

The packet layout in `SPEC30` is that of MOST150. It puts the CRC before the data and counts the length in bytes, so it must not be used here (`SOURCED` `BOOK` Fig. 5.9, p. 98).

## 4. Unknown

| Question | Source |
| :--- | :--- |
| CRC polynomial, initial value, reflection, final XOR and covered bytes. MOST150 uses the Ethernet CRC-32 for one of its packet types (`BOOK` p. 98), which makes it a first guess to test against a capture, and no more. | `ASSUMED` |
| How the token is encoded in the arbitration byte, and what the channel carries when it is idle | `ASSUMED` |
| How a receiver finds the start of a packet | `ASSUMED` |
| Whether the data is padded to a full quadlet. The length rule rounds up, so a packet with 48 data bytes has length 13, or 52 bytes. The table puts the CRC directly after 2 + 48 = 50 bytes. | `ASSUMED` |
| What happens to a packet when the BD changes while it is being sent | `ASSUMED` |

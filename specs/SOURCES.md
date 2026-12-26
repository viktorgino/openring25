<!-- SPDX-License-Identifier: MIT -->
# OpenRing25 Source Register

**Document ID:** `OR25-SPEC-SRC-001`  
**Revision:** `1.1.0`  

This file defines how values in `/specs` are marked by source, and lists every document they cite.

## 1. Status Labels

| Status | Meaning | May RTL depend on it? |
| :--- | :--- | :--- |
| `SOURCED` | The cited public document states the value. | Yes |
| `DERIVED` | Calculated from other marked values. | Yes, if its inputs may be used |
| `ORIGINAL` | OpenRing25's own design choice. It does not claim to describe real MOST25 equipment. | Yes |
| `ASSUMED` | No public source found. The value is a guess and may be wrong on a real ring. | Only as a run-time or build-time parameter |
| `CONFLICT` | A public source gives a different value. The OpenRing25 value is kept until someone decides, and the published value is shown beside it. | No |

Rules:

1. Every table in `/specs` has a **Source** column, or a `**Source:**` line directly above it.
2. Every leaf value in `frame_format.yaml` is covered by an entry in its `provenance` section.
3. `SOURCED` and `CONFLICT` entries cite a source ID from section 2, with a page, table, figure or reference numeral.
4. A node must not transmit on a ring with real MOST25 devices while any wire-level value it uses is `ASSUMED` or `CONFLICT`.

`ref_model/tests/test_spec_provenance.py` checks rules 1 to 3. It checks that marks exist, are well formed and name a place in the source. It cannot check that a citation is correct.

## 2. Cited Documents

| ID | Document | Used for |
| :--- | :--- | :--- |
| `BOOK` | A. Grzemba (ed.), *MOST: The Automotive Multimedia Network, From MOST25 to MOST150*, Franzis, 2011. Free download from the MOST Cooperation: <https://www.mostcooperation.com/fileadmin/content_filestorage/most-book/MOST_Book_2.pdf>. Page numbers are the printed ones. | Frame, control message, addresses, line code, fibre |
| `SPEC25` | MOST Cooperation, *MOST Specification*, Rev. 2.5, 10/2006. Its document history (p. 237) states that it is no longer specified as confidential. | Frame, control message, addresses, timing |
| `US8154989` | Xilinx patent, <https://patents.google.com/patent/US8154989B1/en> | Preamble types, super blocks, frame trailer |
| `US8311174` | Xilinx patent, <https://patents.google.com/patent/US8311174B1/en> | Biphase units, frame and block synchronisation |
| `AFBR` | Broadcom AFBR-1012/AFBR-2012 MOST transmitter and receiver data sheet, <https://static.datasheets.com/doc/6530861-broadcom-afbr-2012-ds.pdf> | MOST25 optical levels and signal timing |
| `AES3` | AES3 / IEC 60958 preambles, <https://en.wikipedia.org/wiki/AES3> | Origin of the assumed preamble waveforms. Not a MOST source. |
| `ICE40UP` | Lattice iCE40 UltraPlus Family Data Sheet, FPGA-DS-02008-2.0 | PLL limits |

Limits of these sources:

* `SPEC25` confirms the frame, control message and address layouts. It gives no preamble waveforms, bit order, parity sense, CRC algorithm, arbitration encoding or acknowledgement bits, so it closes none of the questions in section 3. Rev. 2.4 and 3.0 were not checked.
* The MOST25 optical physical layer specification (Rev. 1.1, its addenda and the current sublayer specification), its compliance documents and the optical application note are marked "MOSTCO CONFIDENTIAL", for disclosure to member companies only. They were not used. They may only be cited here if the MOST Cooperation has released them to the public.
* `US8154989` and `US8311174` describe a third party's controller. They are weaker evidence than `BOOK`.
* `BOOK` describes some registers of commercial controllers in passing. Those passages are on the project's Red List and must not be copied into `/specs`. For this reason the control channel spec leaves out the default retry values that `BOOK` gives there. `BOOK` Fig. 5.13 is credited there to a controller data sheet, so message types are cited from the body text of p. 101 instead.

## 3. Open Questions for Real-Ring Compatibility

A receive-only capture of a real MOST25 ring could answer most of these.

| # | Question | Current handling | Source |
| :---: | :--- | :--- | :--- |
| 1 | Preamble waveforms for frame, block, super block and wakeup | S/PDIF patterns, `phy_layer.md` section 5 | `ASSUMED` |
| 2 | Bit order within a byte (this also decides how the four boundary descriptor bits are read), and byte order within 16-bit fields | MSB first, big-endian | `ASSUMED` |
| 3 | Parity sense and coverage | Even, wire bits 4 to 510 | `ASSUMED` |
| 4 | Control CRC polynomial, initial value, reflection, final XOR and covered bytes | `ControlWireProfile`, `control_channel.md` section 5 | `ASSUMED` |
| 5 | Meaning of the four arbitration bytes, and how an idle block looks | Carried as opaque bytes | `ASSUMED` |
| 6 | Bit positions of the acknowledgement states | `ControlWireProfile`, `control_channel.md` section 6 | `ASSUMED` |
| 7 | Which two blocks of a super block carry administration data, and their layout | Passed to the host like any other block | `ASSUMED` |
| 8 | Fields of the frame status bits, wire bits 504 to 510 | OpenRing25 flags kept, see `frame_format.yaml` | `CONFLICT` `US8154989` (trailer field 840) |
| 9 | How the TimingMaster forwards control blocks around the ring | Not specified, transmit is blocked | `ASSUMED` |

<!-- SPDX-License-Identifier: MIT -->
# OpenRing25 Source Register

**Document ID:** `OR25-SPEC-SRC-001`  
**Revision:** `1.5.0`  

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
3. `SOURCED` and `CONFLICT` entries cite a source ID from section 2, with a page, table, figure, equation, drawing code or reference numeral.
4. A node must not transmit on a ring with real MOST25 devices while any wire-level value it uses is `ASSUMED` or `CONFLICT`.

`ref_model/tests/test_spec_provenance.py` checks rules 1 to 3. It checks that marks exist, are well formed and name a place in the source. It cannot check that a citation is correct.

## 2. Cited Documents

| ID | Document | Used for |
| :--- | :--- | :--- |
| `BOOK` | A. Grzemba (ed.), *MOST: The Automotive Multimedia Network, From MOST25 to MOST150*, Franzis, 2011. Free download from the MOST Cooperation: <https://www.mostcooperation.com/fileadmin/content_filestorage/most-book/MOST_Book_2.pdf>. Page numbers are the printed ones. | Frame, control message, addresses, line code, fibre |
| `SPEC25` | MOST Cooperation, *MOST Specification*, Rev. 2.5, 10/2006. Its document history (p. 237) states that it is no longer specified as confidential. | Frame, control message, addresses, timing |
| `OPHY25` | MOST Cooperation, *MOST Specification of Physical Layer*, Rev. 1.1, 09/2003 (MOST25 optical) | Optical and electrical limits, timing, frame rate tolerance |
| `OPHY25A` | The same, Addendum A, 04/2005 | Wavelength limits |
| `OPHY25B` | The same, Addendum B, 10/2005 | Shape of the light pulse |
| `OPHY25C` | The same, Addendum C, 05/2007 | List of the connector drawings |
| `OCT25` | MOST Cooperation, *MOST Compliance Test of Physical Layer*, Rev. 1.0, 12/2003 | Preamble waveforms, parity |
| `OPHYAN` | MOST Cooperation, *MOST Application Note Optical Physical Layer*, Rev. 1.0, 08/2006 | Link loss budget, transceiver circuit and layout rules |
| `HDR25` | The connector drawings that `OPHY25C` lists. Cited by drawing code. | Position of the optical contacts |
| `SPEC30` | MOST Cooperation, *MOST Specification*, Rev. 3.0 E2, 07/2010 | Broadcast release, ring closure check. Written for faster rings, see the limits below. |
| `POFAN` | MOST Cooperation, *Application Note POF Transfer Function*, Rev. 1.1, 11/2010 | Bandwidth and delay of the fibre |
| `FOTREC` | *Automotive Application Recommendation for optical MOST Components, Through Hole Mount*, Rev. 3V2-00, 01/2014. Written by a test house and car makers and passed to the MOST Cooperation (p. 4). It calls itself a requirement specification for component suppliers (p. 6). | Behaviour of MOST25 transceivers |
| `PHYBASIC` | MOST Cooperation, *MOST Physical Layer Basic Specification*, Rev. 1.0, 10/2008 | Jitter measurement method |
| `OPHY150` | MOST Cooperation, *MOST150 oPHY Automotive Physical Layer Sub-Specification*, Rev. 1.1, 05/2010 | Values of a faster ring, for comparison only |
| `BPHY50` | MOST Cooperation, *MOST50 bPHY Automotive Physical Layer Sub-Specification*, Rev. 1.0E1, 06/2019, and its test pattern files | Values of a faster ring, for comparison only |
| `US8154989` | Xilinx patent, <https://patents.google.com/patent/US8154989B1/en> | Preamble types, super blocks, frame trailer |
| `US8311174` | Xilinx patent, <https://patents.google.com/patent/US8311174B1/en> | Biphase units, frame and block synchronisation |
| `AFBR` | Broadcom AFBR-1012/AFBR-2012 MOST transmitter and receiver data sheet, <https://static.datasheets.com/doc/6530861-broadcom-afbr-2012-ds.pdf> | MOST25 optical levels and signal timing, ratings of the transceiver on the Phase 2 board |
| `AES3` | AES3 / IEC 60958 preambles, <https://en.wikipedia.org/wiki/AES3> | Origin of the assumed `ALT` preamble. Not a MOST source. |
| `ICE40UP` | Lattice iCE40 UltraPlus Family Data Sheet, FPGA-DS-02008-2.0 | Limits of the PLL and the oscillator |
| `TE108` | TE Connectivity product specification 108-94198, Rev. B, 06/2013, *Pigtail for MOST with Avago ODIN CM FOT* | Ratings of the transceiver on the Phase 2 board |
| `TE114` | TE Connectivity application specification 114-18997, Rev. A3, 10/2011, for the same family | Its pins, mounting and soldering |
| `TECD` | TE Connectivity customer drawing C-2141577, Rev. B2, 10/2017, *Micropigtail with AVAGO CM Elements / POF* | Which Avago parts the transceiver contains, its dimensions and hole pattern |
| `SI5351` | Skyworks Si5351A/B/C-B Data Sheet, Rev. 1.3, 08/2021 | Clock generator limits |
| `AN619` | Skyworks application note AN619, Rev. 0.8, *Manually Generating an Si5351 Register Map* | Divider rules and registers of the clock generator |
| `AN551` | Skyworks application note AN551, Rev. 0.3, *Crystal Selection Guide for Si5350/51 Devices* | Crystal choice and layout |
| `ICESUGAR` | MuseLab iCESugar schematic v1.5, 06/2020, and `src/common/io.pcf`, <https://github.com/wuxx/icesugar> | Connectors and pins of the FPGA board |
| `PMOD` | Digilent *Pmod Interface Specification*, 10/2020 | Connector pin order |

Limits of these sources:

* `SPEC25`, `OPHY25`, `OPHY25A`, `OPHY25B`, `OPHY25C`, `OCT25` and `OPHYAN` are in the "MOST version 2V5" archives that the MOST Cooperation offers without login at <https://www.mostcooperation.com/specifications/> (checked 2026-12-26; the copies used are identical to those downloads). `OPHY25`, `OPHY25A`, `OPHY25B`, `OPHY25C`, `OCT25` and `OPHYAN` still carry a "Confidential" notice from before this release. The project treats them as publicly released.
* `HDR25`, `SPEC30`, `POFAN`, `FOTREC`, `PHYBASIC`, `OPHY150` and `BPHY50` are in the "MOST version 3V0" archives on the same page (checked 2026-12-26). All except `SPEC30` and `FOTREC` carry the same "Confidential" notice and are treated the same way. `FOTREC` says on p. 4 that it was released on the MOST intranet; it is now in the public archive. The project cites facts from them and does not store the documents or drawings.
* `SPEC30` calls itself speed independent and not fully backward compatible with MOST25 (p. 17), and it leaves out most MOST25 parts. Where it differs from `SPEC25`, `SPEC25` applies. A rule that only `SPEC30` states is likely, but not proven, for MOST25, and the specs say so where they use one.
* `OPHY150` and `BPHY50` describe rings with another line code, frame size and speed. Their numbers are never limits for OpenRing25.
* The published 3.1 and 4.0 archives hold no core specification and nothing further about MOST25. The published test pattern files were decoded. They hold made-up data, not network traffic.
* The archives also hold content protection documents (DTCP, HDCP, content security). They are on the project's Red List and were not opened.
* `OCT25` p. 12 mentions a register of a commercial controller. It was not used.
* `SPEC25` confirms the frame, control message and address layouts, but gives no preamble waveforms, bit order, parity sense, CRC algorithm, arbitration encoding or acknowledgement bits. `SPEC30` does not give them either. Rev. 2.4 was not checked.
* The preambles and the parity sense are read from an oscilloscope picture (`OCT25` Fig. 3-2). `phy_layer.md` section 5.3 gives the readings and what they do and do not show.
* The "Physical Media Dependent Sublayer Specification" in the MOST25 archive describes the DCA line code of MOST150. Its preambles and lock rules do not apply here.
* `US8154989` and `US8311174` describe a third party's controller. They are weaker evidence than `BOOK`.
* `TE108` and `TE114` describe a family and do not list part numbers. They leave the electrical values to `AFBR` or to the AFBR-1013/2013 data sheet, depending on the variant (`TE108` p. 2). The TE 2-2141577-1 contains the AFBR-1012 and AFBR-2012 (`TECD` drawing sheet 2, note 13), so `AFBR` applies to it. `TECD` is a controlled document of TE. The project cites dimensions from it and does not store it.
* `BOOK` describes some registers of commercial controllers in passing. Those passages are on the project's Red List and must not be copied into `/specs`. For this reason the control channel spec leaves out the default retry values that `BOOK` gives there. `BOOK` Fig. 5.13 is credited there to a controller data sheet, so message types are cited from the body text of p. 101 instead.

## 3. Open Questions for Real-Ring Compatibility

A receive-only capture of a real MOST25 ring could answer most of these. It is planned at the end of Phase 2 (`plans/ORCHESTRATOR.md`). [capture_analysis.md](capture_analysis.md) defines how to record it and which answers the decoder can give.

| # | Question | Current handling | Source |
| :---: | :--- | :--- | :--- |
| 1 | Preamble waveforms for super block and wakeup. The frame preamble is confirmed and the block preamble very likely, see `phy_layer.md` section 5.3. | `ALT` keeps an S/PDIF pattern | `ASSUMED` |
| 2 | Bit order within a byte (this also decides how the four boundary descriptor bits are read), and byte order within 16-bit fields. `phy_layer.md` section 5.3 has one hint for each order, and a capture during ring start-up would settle it. | MSB first, big-endian | `ASSUMED` |
| 3 | Whether parity covers the boundary descriptor. The sense is settled: even. A capture during ring start-up would settle this too. | Covered, wire bits 4 to 510 | `ASSUMED` |
| 4 | Control CRC polynomial, initial value, reflection, final XOR and covered bytes | `ControlWireProfile`, `control_channel.md` section 5 | `ASSUMED` |
| 5 | Meaning of the four arbitration bytes, and how an idle block looks. Target address `0x0000` alone does not mean idle, see `control_channel.md` section 7. | Carried as opaque bytes | `ASSUMED` |
| 6 | Bit positions of the acknowledgement states | `ControlWireProfile`, `control_channel.md` section 6 | `ASSUMED` |
| 7 | Which two blocks of a super block carry the channel allocation table, and their layout | Passed to the host like any other block | `ASSUMED` |
| 8 | Fields of the frame status bits, wire bits 504 to 510. On a real ring, bit 504 was set in frames that had gone round the ring (`OCT25` Fig. 3-2). The highest node position is sent cyclically on the network (`SPEC25` p. 148), but its place is not stated. | OpenRing25 flags kept, see `frame_format.yaml` | `CONFLICT` `US8154989` (trailer field 840) |
| 9 | How the TimingMaster forwards control blocks around the ring | Not specified, transmit is blocked | `ASSUMED` |
| 10 | Content of the message that releases a blocking broadcast | Not specified, transmit is blocked | `ASSUMED` |
| 11 | Packet channel: CRC, token encoding, start of a packet and padding | Not specified, see `packet_channel.md` section 4 | `ASSUMED` |

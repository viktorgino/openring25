---
name: or25-phase-roadmap
description: >-
  Track and enforce the sequential Phase 0–5 execution roadmap for OpenRing25
  from plans/ORCHESTRATOR.md. Use when planning the next milestone, checking
  project progress, or deciding whether it is allowed to start a new phase.
---

# OpenRing25 Phased Execution Roadmap

Do **not** start Phase `N+1` until Phase `N` passes all applicable gates in `or25-gates`. Keep the authoritative checklist updated in [plans/ORCHESTRATOR.md](../../../plans/ORCHESTRATOR.md).

## Phase 0: Bootstrap & CI Infrastructure
* Initialize Git repo (`openring25`), SPDX license files, and monorepo directory layout.
* Configure Docker/Nix devcontainer with `yosys`, `nextpnr-ice40`, `icestorm`, `verilator`, `cocotb`, `sby`, `peakrdl`, `kicad-cli`, `cmake`, `g++`/`clang++` (C++20), and `pytest`.
* Enable GitHub Actions workflow running all gates on every PR.

## Phase 1: Clean-Room Spec Distillation & Golden Model
* Author `specs/phy_layer.md`, `specs/frame_format.yaml`, `specs/control_channel.md`, and `specs/clocking_cdr.md`. `specs/packet_channel.md` holds published facts only and is not implemented in the model.
* Implement `ref_model/or25_ref`: biphase-mark codec, preamble generator/detector, 512-bit frame packer/unpacker, 16-frame control block assembler, parity/CRC calculators.
* Pass Python Golden Model Gate with `>= 95%` coverage including bit-error and jitter-injection tests.

## Phase 2: Hardware PHY & Clock Recovery Prototype
* Define pinout (`hw/pins.pcf`) and power/ground isolation guidelines for the 650 nm FOT.
* Generate the schematic (`hw/kicad/gen/board.py`) of a PMOD add-on for the iCESugar board with FOT + Si5351A. SPI and I2S use the iCESugar's own connectors.
* Pass `kicad-cli` ERC/DRC gates and flag PCB layout for human review.
* Capture a live MOST25 ring, receive-only, including its start-up, and use it to answer the open questions in `specs/SOURCES.md`. Without a ring, flag `[HUMAN_REVIEW_REQUIRED]`; Phase 3 may start, but transmitting on a real ring stays blocked.

## Phase 3: Core FPGA Gateware & Register Map
* Author `rdl/or25_regs.rdl` and run PeakRDL sync gate.
* Implement & verify `rtl/phy/`, `rtl/framing/`, and `rtl/channels/`.
* Close timing in `nextpnr-ice40` at `>= 49.152 MHz` and pass full Cocotb regression against `ref_model`.

## Phase 4: C++20 Host Driver & Clean-Room Network Stack
* Implement `libopenring25` core driver (`-fno-exceptions -fno-rtti` safe, `openring25::`).
* Build native C++ Verilator virtual-SPI shim so unit tests run against compiled RTL in CI.
* Implement clean-room Timing Master/Slave initialization, node discovery, sync channel allocation, passive sniffer mode, and Wireshark Lua dissector.

## Phase 5: Hardware-in-the-Loop (HIL) & Real-World Ring Validation
* Optical self-loopback test (1 mm POF patchcord) with zero bit errors.
* 2-node ring test (Timing Master + Timing Slave) streaming 48 kHz I2S audio + continuous control traffic.
* Passive optical tap test of the finished receiver on a live ring (RX-only) confirming preamble lock and control-frame decoding.

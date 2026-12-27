# OpenRing25

An open-source, clean-room FPGA transceiver compatible with the MOST25 physical and link layers — spanning Hardware (`hw/`), Gateware/HDL (`rtl/`, `rdl/`), Verification (`sim/`, `ref_model/`), and C++20 Host Drivers (`sw/`).

> **Trademark & Clean-Room Notice:** "MOST" is a registered trademark of the MOST Cooperation. OpenRing25 is an independent, clean-room implementation that uses only public documents, off-the-shelf component datasheets, and open-source standards. No NDA-protected, leaked, or proprietary commercial INIC materials are used. See [plans/ORCHESTRATOR.md](plans/ORCHESTRATOR.md) and [AGENTS.md](AGENTS.md) for the full clean-room policy.

> **Compatibility status:** Not yet confirmed on real MOST25 equipment. The frame and block preambles match a published measurement of a MOST25 ring, but some wire-level values, including the bit order and the control channel CRC, have no public source and are assumptions. Every value in `specs/` is marked by source; see [specs/SOURCES.md](specs/SOURCES.md).

## Repository Layout

```text
openring25/
├── plans/ORCHESTRATOR.md    # Master orchestration plan & roadmap
├── specs/                   # Clean-room distilled Markdown/YAML specs
├── ref_model/               # Golden Python reference model & pytest suite
├── rdl/                     # SystemRDL register map (single source of truth)
├── hw/                      # FPGA pinout, schematic generator (Python) & KiCad PCB
├── rtl/                     # Synthesizable SystemVerilog/Verilog (iCE40)
├── sim/                     # Cocotb testbenches, Verilator harnesses, SymbiYosys
├── sw/                      # C++20 core driver (libopenring25), shims, CLI tools
├── scripts/                 # Repository hygiene & automation scripts
├── LICENSES/                # Full license texts
└── .github/workflows/       # Deterministic CI/CD gates
```

## Licensing

OpenRing25 uses directory-scoped SPDX licensing (see [LICENSE](LICENSE) and `LICENSES/`):

| Scope | License | SPDX Identifier |
| :--- | :--- | :--- |
| Hardware (`/hw`) | CERN Open Hardware Licence v2 - Strongly Reciprocal | `CERN-OHL-S-2.0` |
| Gateware, RDL & Simulation (`/rtl`, `/rdl`, `/sim`) | Apache License 2.0 | `Apache-2.0` |
| Software, Reference Model & Scripts (`/sw`, `/ref_model`, `/scripts`) | MIT License (`GPL-2.0-only` for Linux kernel modules under `/sw`) | `MIT` / `GPL-2.0-only` |

Run the SPDX header check locally:

```bash
python3 scripts/check_spdx.py
```

Files that cannot hold comments, such as KiCad files, carry the header in a sidecar file named `<file>.license`.

## Development Environment

Open this repository in a VS Code Dev Container (`.devcontainer/devcontainer.json`) for a reproducible toolchain including:

- **FPGA / HDL:** `yosys`, `nextpnr-ice40`, `icestorm`, `verilator`, `sby` (SymbiYosys), `yices2`, `z3` (via pinned `oss-cad-suite`), and Ubuntu's `iverilog` for the Cocotb tests
- **Python / Verification:** `pytest`, `pytest-cov`, `cocotb`, `peakrdl`, `peakrdl-regblock`, `peakrdl-cheader`, `pyyaml`
- **Hardware:** `kicad` / `kicad-cli`
- **C++20 Driver:** `cmake`, `ninja`, `g++`, `clang++`, `tshark`

## Decoding a Logic Analyser Recording

`or25_decode` needs no FPGA, only the PHY add-on and a logic analyser with at least 200 MHz. It decodes the recording, and tells which of the open questions about the ring it answers:

```bash
python3 -m pip install -e ref_model
python3 -m or25_decode ring.sr --channel RX --pcap ring.pcap
```

It reads files of sigrok, PulseView and Saleae Logic 2, and VCD. How to record is in [specs/capture_analysis.md](specs/capture_analysis.md), how to connect the analyser in [hw/README.md](hw/README.md). It has been tested only with made-up recordings, not with a real ring. Recordings can hold personal data, so keep them out of the repository; the folder `recordings/` is ignored by git.

## Listening to a Ring

`or25_sniff` runs on a Linux computer with an SPI port, such as a Raspberry Pi. It never sends light. It writes a file for Wireshark, or sends it there directly:

```bash
cmake -B sw/build -S sw -DOR25_BUILD_TESTS=OFF && cmake --build sw/build
sw/build/tools/or25_sniff --device /dev/spidev0.0 ring.pcap     # Ctrl+C stops
wireshark -X lua_script:sw/wireshark/openring25.lua ring.pcap
```

What the driver does, and what it cannot do yet, is in [specs/host_driver.md](specs/host_driver.md). It has been tested only against the simulated gateware, not on a board.

## Testing Boards

`or25_bringup` starts one or more boards, counts errors for minutes or hours, and writes a report. It is built together with `or25_sniff`:

```bash
sw/build/tools/or25_bringup --check --listen /dev/spidev0.0     # SPI port and clock, no light
sw/build/tools/or25_bringup --only-openring25 --master /dev/spidev0.0 --time 10m     # own light back
sw/build/tools/or25_bringup --only-openring25 --master /dev/spidev0.0 --slave /dev/spidev0.1 \
    --audio --time 8h --report ring.md
```

`--only-openring25` confirms that every node on the ring is an OpenRing25 node. Never use it on a ring with other devices. What counts as an error, and when a test has passed, is in [specs/bring_up.md](specs/bring_up.md). The program has been tested only against the simulated gateware, not on a board.

[hw/TEST_PLAN.md](hw/TEST_PLAN.md) leads step by step from the bare board to a tested ring, and says how to load the FPGA.

## CI Gates

Every pull request and push to `main` runs the automated verification gates defined in [.github/workflows/ci.yml](.github/workflows/ci.yml):

1. SPDX license header hygiene (`scripts/check_spdx.py`)
2. Python golden model (`pytest` with >= 95% coverage)
3. PeakRDL register map sync (`scripts/gen_regs.py --check`) and tests of the gate scripts
4. RTL lint (`verilator --lint-only -Wall`), Cocotb simulation, and SymbiYosys formal proofs
5. iCE40UP5K synthesis & timing closure (`yosys` + `nextpnr-ice40`, with `clk_sys` at 49.152 MHz, `clk_fast` at 98.304 MHz and `clk_host` at 28.8 MHz checked by `scripts/check_timing.py`)
6. Hardware: generated schematic up to date and matching `hw/pins.pcf` (`hw/kicad/gen/board.py`), KiCad ERC, netlist check & PCB DRC (`kicad-cli`)
7. C++20 driver build & CTest suite, which runs the driver against the compiled gateware

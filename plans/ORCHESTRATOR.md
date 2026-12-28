# OpenRing25: Agentic Orchestration Plan & Rules

**Target Harness:** Claude Code (Ultracode) / Antigravity Orchestrator\
**Project Goal:** Design, verify, and build a low-cost, 100% open-source, clean-room FPGA transceiver compatible with the MOST25 optical ring physical and link layers (Hardware, Gateware/HDL, and C++ Host Drivers).

---

## 1. Non-Negotiable Clean-Room & IP Hygiene Rules

Every agent spawned by the orchestrator **MUST** obey these hard constraints. Any violation triggers an immediate halt and rollback of the offending branch.

### 1.1 The "Green List" (Allowed Knowledge & Sources)

Agents may **only** ingest, reference, or cite:

* Publicly released MOST Cooperation specifications (e.g., *MOST Specification Rev. 2.4 / 2.5 / 3.0 E2*) and *The MOST Book*.
* Publicly available datasheets for off-the-shelf components (e.g., Lattice iCE40UP5K/HX4K, TE 2-2141577-1 or other standard 650 nm POF FOTs, Si5351A, standard VCXOs).
* Open-source libraries, toolchains, and standards (I2S, SPI, SystemRDL, Yosys, Verilator, Cocotb, KiCad).

### 1.2 The "Red List" (Strictly Prohibited)

Agents are **strictly forbidden** from searching for, reading, summarizing, or mimicking:

* Leaked, confidential, or NDA-protected Microchip / SMSC INIC datasheets (e.g., OS8104, OS81050, OS81082, OS81110).
* Commercial INIC register maps, memory layouts, or proprietary I2C/MediaLB command sequences.
* Decompiled, leaked, or proprietary NetServices / MOST Linux driver source code.
* DRM, DTCP, or proprietary content-protection schemes.

### 1.3 Originality & Trademark Hygiene

* **Original Host Interface:** Invent a clean, original register map defined in SystemRDL (`rdl/or25_regs.rdl`). Do not replicate commercial chip register offsets or bitfield names.
* **Naming:** "MOST" is a registered trademark of the MOST Cooperation. Use neutral identifiers (`OpenRing25`, `openring25`, `or25_`) in code, packages, and schematics. Describe the project as *"compatible with the MOST25 physical and link layers."*
* **Licensing Headers:** Every generated file must include an SPDX license identifier:
  * Hardware (`/hw`): `SPDX-License-Identifier: CERN-OHL-S-2.0`
  * Gateware & RDL (`/rtl`, `/rdl`, `/sim`): `SPDX-License-Identifier: Apache-2.0`
  * Software & Drivers (`/sw`, `/ref_model`): `SPDX-License-Identifier: MIT` (or `GPL-2.0-only` for Linux kernel modules).

---

## 2. Repository Architecture

The Orchestrator must initialize and enforce the following monorepo layout:

```text
openring25/
├── ORCHESTRATOR.md          # This master rulebook
├── specs/                   # Clean-room distilled Markdown/YAML specs (No code)
│   ├── phy_layer.md
│   ├── frame_format.yaml
│   ├── clocking_cdr.md
│   ├── control_channel.md
│   └── packet_channel.md
├── ref_model/               # Golden Python reference model (pytest verified)
│   └── or25_ref/
├── rdl/                     # Single source of truth for host registers
│   └── or25_regs.rdl
├── hw/                      # FPGA pinout, schematic generator & KiCad PCB
│   ├── pins.pcf
│   └── kicad/               # Generated KiCad files, generator in gen/
├── rtl/                     # Synthesizable SystemVerilog / Verilog
│   ├── phy/                 # Biphase TX/RX, oversampling CDR, PFD
│   ├── framing/             # Preamble sync, 512-bit frame parser, ring bypass
│   ├── channels/            # Sync (I2S/TDM), Control (16-frame), Async FIFOs
│   └── host/                # SPI/QSPI slave + PeakRDL-generated regfile
├── sim/                     # Cocotb testbenches, Verilator harnesses, SymbiYosys
├── sw/                      # C++20 core driver library (libopenring25), shims, CLI tools
└── .github/workflows/       # Deterministic CI/CD gates
```

---

## 3. Multi-Agent Topology & Scoped Permissions

The Orchestrator decomposes work into isolated sub-agent tasks. **No sub-agent may modify files outside its write scope.**

| Agent Role | Read Scope | Write Scope | Primary Responsibility |
| :--- | :--- | :--- | :--- |
| **0. Orchestrator** | All | `ORCHESTRATOR.md`, `.github/`, Git branches | Task scheduling, context hygiene, gate enforcement, PR merging. |
| **1. Spec-Distiller** | Public spec PDFs, `/specs` | `/specs`, `/ref_model` | Translate public MOST25 specs into unambiguous Markdown/YAML and a bit-accurate Python Golden Model. Never writes RTL or C++. |
| **2. Hardware / EDA** | `/specs`, Datasheets, `/hw` | `/hw` | Generate schematics with `hw/kicad/gen/board.py`, BOMs, power budgets, and KiCad netlists. |
| **3. RTL Engineer** | `/specs`, `/rdl`, `/rtl` | `/rtl`, `/rdl` | Write synthesizable Verilog/SV targeting Lattice iCE40 (`yosys` + `nextpnr-ice40`). |
| **4. Verification** | `/specs`, `/ref_model`, `/rtl`, `/sim` | `/sim` | Write Cocotb testbenches comparing RTL against `ref_model`, fault/jitter injection, and SymbiYosys formal proofs. |
| **5. Driver / Stack** | `/specs`, `/rdl`, `/sw` | `/sw` | Write modern C++20 driver (`libopenring25`), PeakRDL headers, embedded/Linux transport shims, and Verilator-backed HIL tests. |

---

## 4. Orchestration Loop & Verification Gates

For every task or feature ticket, the Orchestrator **MUST** execute the following deterministic state machine:

1. **SPECIFY:** Confirm the behavior is defined in `/specs` and implemented in `/ref_model`.
2. **TEST-FIRST:** Instruct the Verification Agent (or Driver Agent) to write failing tests against the interface contract.
3. **IMPLEMENT:** Instruct the target implementation agent (HW, RTL, or SW) to satisfy the contract.
4. **GATE:** Run the mandatory automated verification suite locally/in CI.
5. **COMMIT / MERGE:** Only merge to `main` when all gates return exit code `0`.

### 4.1 Mandatory Automated Gates

* **Python Golden Model Gate:**

  ```bash
  pytest ref_model/tests --cov=or25_ref --cov-fail-under=95
  ```
* **Register Map Sync Gate (PeakRDL):**

  ```bash
  python3 scripts/gen_regs.py --check
  ```
* **RTL Lint, Simulation & Formal Gate:**

  ```bash
  python3 scripts/lint_rtl.py            # verilator -Wall on every module
  pytest sim/cocotb/
  sby -f sim/formal/fifo_proof.sby
  ```
* **FPGA Synthesis & Timing Gate (iCE40UP5K / HX4K):**

  ```bash
  python3 scripts/build_fpga.py  # yosys, nextpnr-ice40 and check_timing.py, without and with the transmitter
  ```
* **Hardware ERC/DRC Gate:**

  ```bash
  python3 hw/kicad/gen/board.py --check --footprints /usr/share/kicad/footprints
  kicad-cli sch erc --severity-all --exit-code-violations hw/kicad/openring25.kicad_sch
  kicad-cli sch export netlist -o build/openring25.net hw/kicad/openring25.kicad_sch
  python3 hw/kicad/gen/board.py --netlist build/openring25.net
  kicad-cli pcb drc --schematic-parity --severity-all --exit-code-violations hw/kicad/openring25.kicad_pcb  # once routed
  ```
* **C++ Driver & Virtual-Hardware Gate:**

  ```bash
  cmake -B sw/build -S sw -DCMAKE_CXX_STANDARD=20
  cmake --build sw/build
  ctest --test-dir sw/build --output-on-failure
  ```

### 4.2 Failure & Escalation Rules (Anti-Hallucination Policy)

* **Max Retries:** A sub-agent gets a maximum of **3 attempts** to fix a failing gate.
* **No Cheating:** Sub-agents are strictly forbidden from weakening assertions, deleting tests, adding `/* verilator lint_off */` without Orchestrator approval, or lowering `nextpnr` target frequencies to pass a gate.
* **Escalation:** If a gate fails after 3 attempts, the Orchestrator pauses the sub-agent, dumps the exact error log + waveform/trace summary, and either:
  1. Re-scopes the task into smaller sub-modules, or
  2. Flags `[HUMAN_REVIEW_REQUIRED]` in the task log.

---

## 5. Baseline Technical Architecture

All agents must adhere to these fixed engineering parameters unless formally amended in `/specs`:

* **Target FPGA:** Lattice `iCE40UP5K-SG48` (primary, 128 KB SPRAM for buffers) or `iCE40HX4K-TQ144` (if higher fabric Fmax is required for oversampling).
* **Optical PHY:** 650 nm red RCLED + PIN photodiode FOT for 1 mm PMMA POF (TE 2-2141577-1 on the Phase 2 board).
* **Line Rate & Coding:** Biphase-mark coding at $512 \times f_s$:
  * $f_s = 44.1\text{ kHz} \implies 22.5792\text{ Mbps}$ (max transition rate $45.1584\text{ MHz}$)
  * $f_s = 48.0\text{ kHz} \implies 24.5760\text{ Mbps}$ (max transition rate $49.1520\text{ MHz}$)
* **Clock Recovery (Timing Slave):** Digital Phase-Frequency Detector (PFD) inside FPGA driving a low-pass filtered PWM/DAC or I2C fractional PLL (e.g., Si5351A / external VCXO) to lock local $512 \times f_s$ clock to the incoming optical preamble rate.
* **Frame Structure (512 bits / 64 bytes):**
  * 4-bit Preamble (biphase coding violation)
  * 4-bit Boundary Descriptor (splits Sync vs. Async payload)
  * 60 bytes Synchronous + Asynchronous payload
  * 2 bytes Control channel data (16 frames = 32-byte control block)
  * Frame Control, Parity, and Status bits
* **Host Interface:** SPI/QSPI slave for control/async/config + I2S/TDM for low-jitter synchronous audio.
* **Driver Design (C++20):** Embedded-friendly C++20 (`-fno-exceptions -fno-rtti` compatible core under `openring25::`) using `std::span`, `constexpr` bitfield wrappers over PeakRDL headers, and a templated/abstract SPI transport interface so the exact same `libopenring25` core compiles for bare-metal MCUs, Zephyr RTOS, Linux `spidev`, and Verilator C++ simulations.

---

## 6. Phased Execution Roadmap

The Orchestrator tracks progress by checking off these milestones sequentially. Do not start Phase $N+1$ until Phase $N$ passes all gates.

### Phase 0: Bootstrap & CI Infrastructure

* \[x\] Initialize Git repo (`openring25`), SPDX license files, and directory structure.
* \[x\] Configure Docker/Nix devcontainer with `yosys`, `nextpnr-ice40`, `icestorm`, `verilator`, `cocotb`, `sby`, `peakrdl`, `kicad-cli`, `cmake`, `g++`/`clang++` (C++20), and `pytest`.
* \[x\] Enable GitHub Actions workflow running all gates on every PR.

### Phase 1: Clean-Room Spec Distillation & Golden Model

* \[x\] Author `/specs/phy_layer.md`, `/specs/frame_format.yaml`, `/specs/control_channel.md`, and `/specs/clocking_cdr.md`. `/specs/packet_channel.md` holds published facts only and is not implemented in the model.
* \[x\] Implement `ref_model/or25_ref`: biphase-mark encoder/decoder, preamble generator/detector, 512-bit frame packer/unpacker, 16-frame control block assembler, and parity/CRC calculators.
* \[x\] Achieve $\ge 95\%$ test coverage on `ref_model` including bit-error and jitter-injection tests.

### Phase 2: Hardware PHY & Clock Recovery Prototype

* \[x\] Define pinout (`hw/pins.pcf`) and power/ground isolation guidelines for the 650 nm FOT (`hw/README.md`).
* \[x\] Generate the schematic of a PMOD add-on for the iCESugar board with FOT + Si5351A. SPI and I2S use the iCESugar's own connectors. The schematic comes from a small Python generator, because `atopile` writes no schematics and `SKiDL` gives a different file on every run.
* \[ \] Pass `kicad-cli` ERC/DRC gates and flag PCB layout for human review. ERC and DRC pass, and the transceiver footprint follows TE customer drawing C-2141577. The board is laid out and routed (`hw/kicad/gen/layout.py`). `[HUMAN_REVIEW_REQUIRED]`: a person must review the layout before boards are ordered.
* \[ \] Capture a live MOST25 ring, receive-only, with the Phase 2 receiver board on an optical tap. Record its start-up from dark, and at least two super blocks (2048 frames) in normal operation. Decode the recording offline with `ref_model` and update the open questions in `specs/SOURCES.md` section 3. A logic analyser on the FOT data output is enough, so this needs no gateware. If no ring is available, flag `[HUMAN_REVIEW_REQUIRED]`: Phase 3 may start, because RTL keeps the unknown values configurable, but transmitting on a real ring stays blocked.

### Phase 3: Core FPGA Gateware & Register Map

* \[x\] Author `rdl/or25_regs.rdl` (Status, Control, Timing Master/Slave mode, Boundary Descriptor, Sync routing matrix, Control/Async FIFO ports).
* \[x\] Implement & verify `rtl/phy/`: Biphase TX, 4x/8x oversampling RX, preamble violation detector, and PFD error output.
* \[x\] Implement & verify `rtl/framing/`: Frame lock FSM, 16-frame block counter, deterministic ring bypass.
* \[x\] Implement & verify `rtl/channels/`: Sync quadlet-to-I2S/TDM router, Control channel 16-frame FIFO, Async packet FIFO.
* \[x\] Implement & verify the clock start-up and tracking: set up the `Si5351A` over I2C from `SB_HFOSC`, then follow the ring as TimingSlave. Without it the board has no `clk_ref`.
* \[x\] Close timing in `nextpnr-ice40` at $\ge 49.152\text{ MHz}$ and pass full Cocotb regression against `ref_model`.

### Phase 4: C++20 Host Driver & Clean-Room Network Stack

* \[x\] Implement C++20 `libopenring25` core driver (`-fno-exceptions -fno-rtti` safe) under namespace `openring25::`, wrapping PeakRDL-generated headers with `std::span` and type-safe register accessors.
* \[x\] Build a native C++ Verilator virtual-SPI transport shim so `libopenring25` unit tests (Catch2/GoogleTest) run directly against the compiled RTL in CI.
* \[x\] Implement clean-room Timing Master/Slave initialization, node discovery, and synchronous channel allocation. Limits in `specs/host_driver.md` section 1: discovery only by listening, and only this node's own slots. Asking other nodes needs a transmit path for the control channel, which stays blocked until the open questions in `specs/control_channel.md` section 8 are answered.
* \[x\] Add passive sniffer mode and Wireshark Lua dissector for debugging.

### Phase 5: Hardware-in-the-Loop (HIL) & Real-World Ring Validation

The steps and pass limits are in `hw/TEST_PLAN.md`. The second item cannot be completed as written before the gateware can send on the control channel.

* \[ \] Optical self-loopback test (1 mm POF patchcord) verifying eye diagram and zero bit errors.
* \[ \] 2-node ring test (Board A = Timing Master, Board B = Timing Slave) streaming 48 kHz I2S audio + continuous control traffic.
* \[ \] Passive optical tap test of the finished receiver on a live automotive MOST25 ring (RX-only) to confirm preamble lock and control-frame decoding in the FPGA.
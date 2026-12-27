# OpenRing25 — Antigravity Workspace Rules

Master orchestration plan and full roadmap: [plans/ORCHESTRATOR.md](./plans/ORCHESTRATOR.md).
Project goal: design, verify, and build a low-cost, 100% open-source, clean-room FPGA transceiver compatible with the MOST25 physical and link layers (Hardware, Gateware/HDL, and C++20 Host Drivers).

---

## 1. Non-Negotiable Clean-Room & IP Hygiene

Violations require an immediate halt and rollback of the offending branch.

* **Green List (Allowed sources only):**
  * Publicly released MOST Cooperation specifications (e.g., *MOST Specification Rev. 2.4 / 2.5 / 3.0 E2*) and *The MOST Book*.
  * Public datasheets for off-the-shelf parts (Lattice iCE40UP5K/HX4K, TE 2-2141577-1 or other standard 650 nm POF FOTs, Si5351A, standard VCXOs).
  * Open-source standards and toolchains (I2S, SPI, SystemRDL, Yosys, Verilator, Cocotb, KiCad).
* **Red List (Strictly prohibited — never search, read, summarize, or mimic):**
  * Leaked, confidential, or NDA-protected Microchip / SMSC INIC datasheets (e.g., OS8104, OS81050, OS81082, OS81110).
  * Commercial INIC register maps, memory layouts, or proprietary I2C/MediaLB command sequences.
  * Decompiled, leaked, or proprietary NetServices / MOST Linux driver source code.
  * DRM, DTCP, or proprietary content-protection schemes.
* **Originality & Trademark Hygiene:**
  * Original host register map defined solely in SystemRDL (`rdl/or25_regs.rdl`).
  * "MOST" is a registered trademark of the MOST Cooperation. Use neutral identifiers (`OpenRing25`, `openring25`, `or25_`) in code, packages, and schematics; describe the project as *"compatible with the MOST25 physical and link layers."*
* **Required SPDX License Headers on every generated file:**
  * Hardware (`/hw`): `SPDX-License-Identifier: CERN-OHL-S-2.0`
  * Gateware & RDL (`/rtl`, `/rdl`, `/sim`): `SPDX-License-Identifier: Apache-2.0`
  * Software & Drivers (`/sw`, `/ref_model`): `SPDX-License-Identifier: MIT` (or `GPL-2.0-only` for Linux kernel modules)

---

## 2. Repository Layout

```text
openring25/
├── plans/ORCHESTRATOR.md    # Master orchestration plan & roadmap
├── specs/                   # Clean-room distilled Markdown/YAML specs (no code)
├── ref_model/or25_ref/      # Golden Python reference model (pytest verified)
├── rdl/or25_regs.rdl        # Single source of truth for host registers
├── hw/                      # FPGA pinout, schematic generator (Python) & KiCad PCB
├── rtl/                     # Synthesizable SystemVerilog/Verilog (phy, framing, channels, host)
├── sim/                     # Cocotb testbenches, Verilator harnesses, SymbiYosys formal
├── sw/                      # C++20 core driver (libopenring25), shims, CLI tools
└── .github/workflows/       # Deterministic CI/CD gates
```

---

## 3. Multi-Agent Scopes

When delegating work with subagents, enforce strict write-scope isolation. **No subagent may modify files outside its write scope.** Use the `or25-subagents` skill for exact role prompts.

| Role | Read Scope | Write Scope |
| :--- | :--- | :--- |
| **0. Orchestrator** | All | `plans/ORCHESTRATOR.md`, `.github/`, Git branches |
| **1. Spec-Distiller** | Public spec PDFs, `/specs` | `/specs`, `/ref_model` |
| **2. Hardware / EDA** | `/specs`, Datasheets, `/hw` | `/hw` |
| **3. RTL Engineer** | `/specs`, `/rdl`, `/rtl` | `/rtl`, `/rdl` |
| **4. Verification** | `/specs`, `/ref_model`, `/rtl`, `/sim` | `/sim` |
| **5. Driver / Stack** | `/specs`, `/rdl`, `/sw` | `/sw` |

---

## 4. Orchestration Loop & Failure Policy

For every task or feature ticket, execute sequentially:

1. **SPECIFY** — Confirm behavior is defined in `/specs` and implemented in `/ref_model`.
2. **TEST-FIRST** — Write failing tests against the interface contract (Verification or Driver agent).
3. **IMPLEMENT** — Satisfy the contract in the scoped implementation agent (HW, RTL, or SW).
4. **GATE** — Run mandatory automated checks (see `or25-gates` skill).
5. **COMMIT / MERGE** — Merge to `main` only when all gates exit `0`.

**Anti-Hallucination & Escalation Policy:**
* Maximum **3 retries** per subagent to fix a failing gate.
* Never weaken assertions, delete tests, add `/* verilator lint_off */` without Orchestrator approval, or lower `nextpnr-ice40` target frequencies to pass a gate.
* After 3 failed attempts, stop, capture the exact error log and trace summary, and either re-scope into smaller modules or flag `[HUMAN_REVIEW_REQUIRED]`.

---

## 5. Baseline Technical Parameters

Do not deviate from these unless formally amended in `/specs`:

* **FPGA:** Lattice `iCE40UP5K-SG48` (primary, 128 KB SPRAM) or `iCE40HX4K-TQ144` (if higher Fmax is needed).
* **Optical PHY:** 650 nm red RCLED + PIN photodiode FOT for 1 mm PMMA POF (TE 2-2141577-1 on the Phase 2 board).
* **Line Rate & Coding:** Biphase-mark at `512 * fs`:
  * `fs = 44.1 kHz` → `22.5792 Mbps` (max transition rate `45.1584 MHz`)
  * `fs = 48.0 kHz` → `24.5760 Mbps` (max transition rate `49.1520 MHz`)
* **Clock Recovery (Timing Slave):** Digital PFD in FPGA driving filtered PWM/DAC or I2C fractional PLL (Si5351A / external VCXO).
* **Frame Structure:** 512 bits (64 bytes): 4-bit preamble (biphase coding violation), 4-bit boundary descriptor, 60 bytes sync + async payload, 2 bytes control channel (16 frames = 32-byte control block), frame control/parity/status.
* **Host Interface:** SPI/QSPI slave (control/async/config) + I2S/TDM (low-jitter sync audio).
* **C++20 Core Driver:** `openring25::` namespace, `-fno-exceptions -fno-rtti` safe, `std::span`, `constexpr` wrappers over PeakRDL headers, abstract/templated SPI transport for bare-metal, Zephyr, Linux `spidev`, and Verilator simulation.

---

## 6. Workspace Skills

Activate these on-demand skills when relevant:

* **`or25-gates`** — Exact verification gate commands and pass criteria.
* **`or25-subagents`** — Ready-to-use scoped role definitions for `define_subagent` / `invoke_subagent`.
* **`or25-phase-roadmap`** — Sequential Phase 0–5 checklist and exit gating rules.

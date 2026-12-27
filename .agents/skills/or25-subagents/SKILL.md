---
name: or25-subagents
description: >-
  Define and invoke the scoped OpenRing25 subagent roles (Spec-Distiller,
  Hardware/EDA, RTL Engineer, Verification, Driver/Stack) with clean-room rules
  and strict read/write boundaries. Use when orchestrating multi-agent work in
  openring25.
---

# OpenRing25 Multi-Agent Role Definitions

Before delegating tasks in parallel or across domains, define only the subagent types you need with `define_subagent`, then launch them with `invoke_subagent`. Keep every subagent strictly within its assigned write scope.

## Common Constraints (Include in every subagent SystemPrompt)

* Obey all Clean-Room & IP Hygiene rules in `AGENTS.md` and `plans/ORCHESTRATOR.md`.
* Never read, reference, or mimic Red List materials (NDA/leaked INIC datasheets, proprietary register maps, NetServices code, DRM/DTCP).
* Use neutral naming (`OpenRing25`, `openring25`, `or25_`).
* Add the required SPDX license header to every created file.
* Never weaken tests, silence lint errors without Orchestrator approval, or lower timing targets.
* Maximum 3 retries on a failing gate; then stop and report `[HUMAN_REVIEW_REQUIRED]` with the exact log output.

## Role Definitions

### 1. `or25-spec-distiller`
* **Tools:** `EnableWriteTools: true`
* **Read scope:** Public spec PDFs, `specs/`
* **Write scope:** `specs/`, `ref_model/`
* **Responsibility:** Distill public MOST25 specs into unambiguous Markdown/YAML under `specs/` and implement the bit-accurate Python golden model under `ref_model/or25_ref/` (`SPDX-License-Identifier: MIT`). Never write RTL or C++.

### 2. `or25-hardware`
* **Tools:** `EnableWriteTools: true`
* **Read scope:** `specs/`, public datasheets, `hw/`
* **Write scope:** `hw/`
* **Responsibility:** Generate schematics with `hw/kicad/gen/board.py`, BOMs, power budgets, pinouts (`hw/pins.pcf`), and KiCad netlists/PCBs (`SPDX-License-Identifier: CERN-OHL-S-2.0`).

### 3. `or25-rtl`
* **Tools:** `EnableWriteTools: true`
* **Read scope:** `specs/`, `rdl/`, `rtl/`
* **Write scope:** `rtl/`, `rdl/`
* **Responsibility:** Author `rdl/or25_regs.rdl` and synthesizable SystemVerilog/Verilog targeting Lattice iCE40 (`yosys` + `nextpnr-ice40`, `>= 49.152 MHz`) under `rtl/` (`SPDX-License-Identifier: Apache-2.0`).

### 4. `or25-verification`
* **Tools:** `EnableWriteTools: true`
* **Read scope:** `specs/`, `ref_model/`, `rtl/`, `sim/`
* **Write scope:** `sim/`
* **Responsibility:** Write Cocotb testbenches comparing RTL against `ref_model`, fault/jitter injection suites, and SymbiYosys formal proofs (`SPDX-License-Identifier: Apache-2.0`).

### 5. `or25-driver`
* **Tools:** `EnableWriteTools: true`
* **Read scope:** `specs/`, `rdl/`, `sw/`
* **Write scope:** `sw/`
* **Responsibility:** Implement C++20 `libopenring25` core driver (`-fno-exceptions -fno-rtti` safe, `openring25::`, `std::span`), PeakRDL wrappers, transport shims, and Verilator-backed HIL tests (`SPDX-License-Identifier: MIT`; `GPL-2.0-only` for Linux kernel modules).

## Delegation Workflow

1. Follow the `SPECIFY -> TEST-FIRST -> IMPLEMENT -> GATE -> COMMIT / MERGE` loop.
2. Give each invoked subagent a single focused ticket, explicit allowed write paths, and the exact gate command(s) from the `or25-gates` skill that verify completion.
3. Verify the subagent did not modify files outside its write scope before accepting its output.

---
name: or25-gates
description: >-
  Run and verify the mandatory OpenRing25 automated verification gates (Python
  golden model, PeakRDL register sync, Verilator/Cocotb/SymbiYosys RTL checks,
  Yosys/nextpnr-ice40 synthesis and timing, KiCad ERC/DRC, and C++20 CMake/CTest).
  Use whenever implementing, reviewing, or finishing a task or phase in openring25.
---

# OpenRing25 Verification Gates

Run the relevant gates below before committing or merging any OpenRing25 task. Every gate must exit `0` without weakening assertions, deleting tests, adding unapproved `/* verilator lint_off */` pragmas, or lowering `nextpnr-ice40` target frequencies.

> Note: On Windows PowerShell 5.1, run commands inside the project devcontainer/WSL/Linux environment when Linux EDA binaries are used, or verify tool availability before running.

## 1. Python Golden Model Gate

```bash
pytest ref_model/tests --cov=or25_ref --cov-fail-under=95
```

Pass criteria: all tests pass and coverage on `or25_ref` is at least 95%.

## 2. Register Map Sync Gate (PeakRDL)

```bash
peakrdl regblock rdl/or25_regs.rdl -o rtl/host/generated/
peakrdl c-header rdl/or25_regs.rdl -o sw/include/openring25/regs.h
```

Pass criteria: both generated outputs stay in sync with `rdl/or25_regs.rdl`.

## 3. RTL Lint, Simulation & Formal Gate

```bash
verilator --lint-only -Wall -Werror rtl/**/*.sv
pytest sim/cocotb/
sby -f sim/formal/fifo_proof.sby
```

Pass criteria: zero lint warnings/errors, all Cocotb tests match `ref_model`, and formal proof passes.

## 4. FPGA Synthesis & Timing Gate (iCE40UP5K / HX4K)

```bash
yosys -p "synth_ice40 -top or25_top -json build/or25.json" rtl/**/*.sv
nextpnr-ice40 --up5k --package sg48 --json build/or25.json --pcf hw/pins.pcf --asc build/or25.asc --freq 49.152
```

Pass criteria: synthesis completes and `nextpnr-ice40` closes timing at `>= 49.152 MHz`.

## 5. Hardware ERC/DRC Gate

```bash
kicad-cli sch erc --severity-error --exit-code-violations hw/kicad/openring25.kicad_sch
kicad-cli pcb drc --severity-error --exit-code-violations hw/kicad/openring25.kicad_pcb
```

Pass criteria: zero error-severity ERC or DRC violations.

## 6. C++20 Driver & Virtual-Hardware Gate

```bash
cmake -B sw/build -S sw -DCMAKE_CXX_STANDARD=20
cmake --build sw/build
ctest --test-dir sw/build --output-on-failure
```

Pass criteria: compiles cleanly as C++20 (`-fno-exceptions -fno-rtti` safe core) and all tests pass.

## Failure & Escalation Procedure

1. Allow at most **3 retry attempts** to fix a failing gate.
2. Do not bypass, mute, or weaken the gate.
3. If still failing after 3 attempts: halt, record the exact error output and waveform/trace summary, and either decompose the task into smaller sub-modules or mark it `[HUMAN_REVIEW_REQUIRED]`.

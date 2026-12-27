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
pytest ref_model/tests --cov=or25_ref --cov=or25_decode --cov-fail-under=95
```

Pass criteria: all tests pass and coverage on `or25_ref` and `or25_decode` is at least 95%.

## 2. Register Map Sync Gate (PeakRDL)

```bash
python3 scripts/gen_regs.py           # after changing rdl/or25_regs.rdl, then commit the result
python3 scripts/gen_regs.py --check
```

Pass criteria: `--check` finds no missing, stale or extra file in `rtl/host/generated/` and `sw/include/openring25/regs.h`. Never edit those files by hand. Use the PeakRDL versions pinned in `.github/workflows/ci.yml`.

## 3. RTL Lint, Simulation & Formal Gate

```bash
python3 scripts/lint_rtl.py            # verilator -Wall on every module
pytest sim/cocotb/
sby -f sim/formal/fifo_proof.sby
```

Pass criteria: zero lint warnings/errors (with `-Wall`, Verilator exits non-zero on any warning), all Cocotb tests match `ref_model`, and formal proof passes. The Cocotb tests use Icarus Verilog and need `pip install -e ref_model`. `sim/models/lint.vlt` waives warnings for the simulation stand-ins of iCE40 cells only. Do not add RTL files to it.

The tests of the real clock loop in `sim/cocotb/test_top_tx.py` take about 10 minutes each and run side by side. Two longer ones, with the start values and with two nodes on a ring, are skipped unless `OR25_LONG=1` is set. Run them after a change to `rtl/clock/`, `rtl/phy/or25_pfd.sv` or `rtl/node/`.

## 4. FPGA Synthesis & Timing Gate (iCE40UP5K / HX4K)

```bash
python3 scripts/build_fpga.py  # yosys, nextpnr-ice40 and check_timing.py, without and with the transmitter
```

Pass criteria: `build_fpga.py` ends with `0`. It also writes the images for the flash, `build/or25_tx0.bin` and `build/or25_tx1.bin`. It takes the first of 5 placement seeds that passes `check_timing.py`. That script requires `clk_sys` to meet 49.152 MHz, `clk_fast` to meet 98.304 MHz, `clk_host` to meet 28.8 MHz (the internal oscillator at its upper limit), and paths between them to fit in the time between their closest edges.

`hw/pins.pcf` must constrain the PLL input, for example `set_frequency clk_ref 24.576`. Without that line `nextpnr-ice40` checks `clk_fast` at only 49.152 MHz and still reports a pass.

## 5. Hardware ERC/DRC Gate

```bash
python3 hw/kicad/gen/board.py --check --footprints /usr/share/kicad/footprints
kicad-cli sch erc --severity-all --exit-code-violations hw/kicad/openring25.kicad_sch
kicad-cli sch export netlist -o build/openring25.net hw/kicad/openring25.kicad_sch
python3 hw/kicad/gen/board.py --netlist build/openring25.net
kicad-cli pcb drc --schematic-parity --severity-all --exit-code-violations hw/kicad/openring25.kicad_pcb
```

Pass criteria: the generated files are up to date and match `hw/pins.pcf`, zero ERC and DRC violations of any severity, and the netlist equals the intended connections. Use KiCad 9. On Windows, give `--footprints` the `share/kicad/footprints` folder of the KiCad installation. Change the schematic only through `hw/kicad/gen/board.py`. Commit `openring25.kicad_pcb` only when it is fully routed. `hw/kicad/gen/layout.py` replaces that file, so do not run it after somebody has changed the board by hand.

On Windows, KiCad 9.0.0 can crash on the first `sch erc` run with an empty configuration folder. Run it again.

## 6. C++20 Driver & Virtual-Hardware Gate

```bash
cmake -B sw/build -S sw
cmake --build sw/build --parallel
ctest --test-dir sw/build --output-on-failure --parallel 4
```

Pass criteria: compiles cleanly as C++20 (`-fno-exceptions -fno-rtti` safe core) and all tests pass.

The tests run the driver against `or25_top`, compiled with Verilator, so they also find changes of the gateware that break the driver. They need Verilator, Python with `ref_model`, and an internet connection for the first configuration (Catch2). Set `VERILATOR_ROOT` if the build does not find Verilator, for example to `/opt/oss-cad-suite/share/verilator`. The Wireshark dissector is tested only if there is a `tshark`, in `PATH` or given with `-DTSHARK=...`; look for the test "the dissector shows the records of the reference model". `or25_sniff` is built only on Linux.

## Failure & Escalation Procedure

1. Allow at most **3 retry attempts** to fix a failing gate.
2. Do not bypass, mute, or weaken the gate.
3. If still failing after 3 attempts: halt, record the exact error output and waveform/trace summary, and either decompose the task into smaller sub-modules or mark it `[HUMAN_REVIEW_REQUIRED]`.

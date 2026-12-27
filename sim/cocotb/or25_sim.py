# SPDX-License-Identifier: Apache-2.0
"""Build a module with Icarus Verilog and run the cocotb tests of a test file on it."""

from __future__ import annotations

import os
import pathlib
import re
import shutil
import subprocess
import sys

from cocotb_tools.runner import get_results, get_runner

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
# The runner passes sys.path on to the simulator, so tests can import or25_ref there too
sys.path[:0] = [str(REPO_ROOT / "scripts"), str(REPO_ROOT / "ref_model")]

from rtl_sources import rtl_sources  # noqa: E402  (needs the path above)


MODELS = REPO_ROOT / "sim" / "models" / "ice40"
WRAPPERS = REPO_ROOT / "sim" / "cocotb" / "hdl"


def _netlist(toplevel: str, build_dir: pathlib.Path) -> list[pathlib.Path]:
    """Synthesize toplevel and return the netlist and the models of its cells."""
    # CI keeps OSS CAD Suite out of PATH here, because its Icarus Verilog must not be used
    yosys = os.environ.get("OR25_YOSYS") or shutil.which("yosys")
    assert yosys, "Yosys not found. Put it in PATH or set OR25_YOSYS."
    build_dir.mkdir(parents=True, exist_ok=True)
    sources = [p.relative_to(REPO_ROOT).as_posix() for p in rtl_sources()]
    netlist = build_dir / "netlist.v"
    script = f"synth_ice40 -top {toplevel}; write_verilog -noattr {netlist.relative_to(REPO_ROOT).as_posix()}"
    subprocess.run([yosys, "-q", "-p", script, *sources], cwd=REPO_ROOT, check=True)

    # The cells come from Yosys, so this also checks the project's own cell models. Only the
    # PLL has no behaviour there.
    library = pathlib.Path(yosys).resolve().parents[1] / "share" / "yosys" / "ice40" / "cells_sim.v"
    pll = "SB_PLL40_2F_CORE"
    text, removed = re.subn(
        rf"^module {pll} .*?^endmodule", "", library.read_text(encoding="utf-8"), flags=re.M | re.S
    )
    assert removed == 1, f"{pll} not found in {library}"
    cells = build_dir / "cells.v"
    cells.write_text(text, encoding="utf-8")
    # The cells last: they set a time unit of 1 ps, also for the files after them
    return [MODELS / f"{pll}.sv", netlist, cells]


def run(toplevel: str, test_file: str, *, prefix: str = "", netlist: bool = False) -> None:
    """Run the @cocotb.test functions of test_file (pass __file__) on the module toplevel.

    toplevel: a module of the design, or a wrapper in sim/cocotb/hdl.
    prefix: run only the tests whose names start with it, for files with several modules.
    netlist: test the result of the synthesis instead of the RTL.
    """
    build_dir = REPO_ROOT / "sim" / "build" / (toplevel + ("_netlist" if netlist else ""))
    if netlist:
        sources = _netlist(toplevel, build_dir)
    else:
        parts = (rtl_sources(), sorted(MODELS.glob("*.sv")), sorted(WRAPPERS.glob("*.sv")))
        sources = [path for part in parts for path in part]
    runner = get_runner("icarus")
    runner.build(
        sources=sources,
        hdl_toplevel=toplevel,
        build_args=["-Wall", "-Wno-timescale"],
        build_dir=build_dir,
        timescale=("1ns", "1ps"),
        always=True,
    )
    results = runner.test(
        hdl_toplevel=toplevel,
        test_module=pathlib.Path(test_file).stem,
        test_dir=pathlib.Path(test_file).parent,
        build_dir=build_dir,
        results_xml=str(build_dir / "results.xml"),
        test_filter=rf"\.{prefix}" if prefix else None,
    )
    tests, failed = get_results(results)
    # A filter that matches nothing would otherwise count as a pass
    assert tests > 0 and failed == 0, f"{failed} of {tests} tests failed for {toplevel}"

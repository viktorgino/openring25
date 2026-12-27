# SPDX-License-Identifier: Apache-2.0
"""Build a module with Icarus Verilog and run the cocotb tests of a test file on it."""

from __future__ import annotations

import os
import pathlib
import re
import shutil
import subprocess
import sys
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from copy import copy

from cocotb_tools.runner import get_results, get_runner

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
# The runner passes sys.path on to the simulator, so tests can import or25_ref there too
sys.path[:0] = [str(REPO_ROOT / "scripts"), str(REPO_ROOT / "ref_model")]

from rtl_sources import rtl_sources  # noqa: E402  (needs the path above)


MODELS = REPO_ROOT / "sim" / "models" / "ice40"
WRAPPERS = REPO_ROOT / "sim" / "cocotb" / "hdl"
# Cells for which Yosys has no behaviour
OWN_CELLS = ("SB_PLL40_2F_CORE", "SB_HFOSC")


def _netlist(design: str, build_dir: pathlib.Path, parameters: Mapping[str, int]) -> list[pathlib.Path]:
    """Synthesize design and return the netlist and the models of its cells."""
    # CI keeps OSS CAD Suite out of PATH here, because its Icarus Verilog must not be used
    yosys = os.environ.get("OR25_YOSYS") or shutil.which("yosys")
    assert yosys, "Yosys not found. Put it in PATH or set OR25_YOSYS."
    build_dir.mkdir(parents=True, exist_ok=True)
    sources = [p.relative_to(REPO_ROOT).as_posix() for p in rtl_sources()]
    netlist = build_dir / "netlist.v"
    given = "".join(f" -chparam {name} {value}" for name, value in parameters.items())
    script = (
        f"read_verilog -sv {' '.join(sources)}; hierarchy -top {design}{given}; "
        f"rename -top {design}; synth_ice40 -dsp -device u -top {design}; "
        f"write_verilog -noattr {netlist.relative_to(REPO_ROOT).as_posix()}"
    )
    subprocess.run([yosys, "-q", "-p", script], cwd=REPO_ROOT, check=True)

    # The cells come from Yosys, so this also checks the project's own cell models
    library = pathlib.Path(yosys).resolve().parents[1] / "share" / "yosys" / "ice40" / "cells_sim.v"
    text = library.read_text(encoding="utf-8")
    for name in OWN_CELLS:
        text, removed = re.subn(rf"^module {name}\b.*?^endmodule", "", text, flags=re.M | re.S)
        assert removed == 1, f"{name} not found in {library}"
    cells = build_dir / "cells.v"
    cells.write_text(text, encoding="utf-8")
    # The cells last: they set a time unit of 1 ps, also for the files after them
    return [*(MODELS / f"{name}.sv" for name in OWN_CELLS), netlist, cells]


def run(
    toplevel: str,
    test_file: str,
    *,
    prefix: str | tuple[str, ...] = "",
    netlist: bool | str = False,
    parameters: Mapping[str, int] | None = None,
) -> None:
    """Run the @cocotb.test functions of test_file (pass __file__) on the module toplevel.

    toplevel: a module of the design, or a wrapper in sim/cocotb/hdl.
    prefix: run only the tests whose names start with it, for files with several modules. Several
        prefixes: one simulation for each, side by side.
    netlist: test the result of the synthesis instead of the RTL. If toplevel is a wrapper, give the
        name of the module inside it, and write the wrapper so that OR25_NETLIST leaves out its
        parameters.
    parameters: values for parameters of toplevel, and of the module of a netlist.
    """
    parameters = parameters or {}
    name = "_".join([toplevel, *(["netlist"] if netlist else []), *(f"{k}_{v}" for k, v in parameters.items())])
    build_dir = REPO_ROOT / "sim" / "build" / name
    defines = {}
    if netlist:
        sources = _netlist(toplevel if netlist is True else netlist, build_dir, parameters)
        if netlist is not True:
            sources.insert(0, WRAPPERS / f"{toplevel}.sv")
        defines["OR25_NETLIST"] = 1
    else:
        parts = (rtl_sources(), sorted(MODELS.glob("*.sv")), sorted(WRAPPERS.glob("*.sv")))
        sources = [path for part in parts for path in part]
    runner = get_runner("icarus")
    runner.build(
        sources=sources,
        hdl_toplevel=toplevel,
        build_args=["-Wall", "-Wno-timescale"],
        defines=defines,
        parameters={} if netlist is True else parameters,
        build_dir=build_dir,
        timescale=("1ns", "1ps"),
        always=True,
    )

    def simulate(start: str) -> str:
        """Returns what went wrong."""
        folder = build_dir / (start or "all")
        folder.mkdir(exist_ok=True)
        results = folder / "results.xml"
        results.unlink(missing_ok=True)
        ended = ""
        try:
            copy(runner).test(
                hdl_toplevel=toplevel,
                test_module=pathlib.Path(test_file).stem,
                test_dir=pathlib.Path(test_file).parent,
                build_dir=build_dir,
                results_xml=str(results),
                test_filter=rf"\.{start}" if start else None,
                extra_env={"OR25_BUILD_DIR": str(build_dir), "OR25_RUN_DIR": str(folder)},
            )
        except (RuntimeError, SystemExit):  # after a failed test, or if the simulator has crashed
            ended = " with an error of the simulator"
        tests, failed = get_results(results) if results.is_file() else (0, 0)
        # A filter that matches nothing would otherwise count as a pass
        if tests > 0 and failed == 0 and not ended:
            return ""
        return f"{failed} of {tests} tests failed for {name} {start}{ended}"

    prefixes = (prefix,) if isinstance(prefix, str) else prefix
    with ThreadPoolExecutor(len(prefixes)) as pool:
        problems = [problem for problem in pool.map(simulate, prefixes) if problem]
    assert not problems, "; ".join(problems)


def build_folder() -> pathlib.Path:
    """The folder of the build, for a test that runs in the simulator."""
    return pathlib.Path(os.environ["OR25_BUILD_DIR"])


def run_folder() -> pathlib.Path:
    """The folder for the files of this simulation alone."""
    return pathlib.Path(os.environ["OR25_RUN_DIR"])

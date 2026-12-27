# SPDX-License-Identifier: Apache-2.0
"""Build a module with Icarus Verilog and run the cocotb tests of a test file on it."""

from __future__ import annotations

import pathlib
import sys

from cocotb_tools.runner import get_results, get_runner

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
# The runner passes sys.path on to the simulator, so tests can import or25_ref there too
sys.path[:0] = [str(REPO_ROOT / "scripts"), str(REPO_ROOT / "ref_model")]

from rtl_sources import rtl_sources  # noqa: E402  (needs the path above)


def run(toplevel: str, test_file: str, *, prefix: str = "") -> None:
    """Run the @cocotb.test functions of test_file (pass __file__) on the module toplevel.

    prefix: run only the tests whose names start with it, for files with several modules.
    """
    build_dir = REPO_ROOT / "sim" / "build" / toplevel
    runner = get_runner("icarus")
    runner.build(
        sources=[*rtl_sources(), *sorted((REPO_ROOT / "sim" / "models").rglob("*.sv"))],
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

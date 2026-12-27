# SPDX-License-Identifier: MIT
"""Lint every RTL module with Verilator, each one as the top module.

One run with or25_top as the top would skip modules that the top level does not use yet. The top
level is linted a second time with the transmitter.

Usage: python3 scripts/lint_rtl.py
"""

from __future__ import annotations

import pathlib
import shutil
import subprocess
import sys

from rtl_sources import REPO_ROOT, rtl_sources

PRIMITIVES = "sim/models/ice40"  # stand-ins for the iCE40 cells, found by module name
WAIVERS = "sim/models/lint.vlt"  # for the stand-ins and for generated files only
TRANSMITTER = ("or25_top", "-GALLOW_TX=1")  # the build that is not the default one


def main(root: pathlib.Path = REPO_ROOT) -> int:
    # On Windows, OSS CAD Suite's "verilator" is a Perl script that cannot be started directly
    verilator = shutil.which("verilator") or shutil.which("verilator_bin")
    if verilator is None:
        print("Verilator not found.")
        return 2
    sources = [p.relative_to(root).as_posix() for p in rtl_sources(root)]
    modules = [pathlib.PurePosixPath(s).stem for s in sources if not s.endswith("_pkg.sv")]
    if not modules:
        print("No RTL modules found.")
        return 1
    runs = [(module,) for module in modules]
    if TRANSMITTER[0] in modules:
        runs.append(TRANSMITTER)
    failed = [
        " ".join(run)
        for run in runs
        if subprocess.run(
            [verilator, "--lint-only", "-Wall", WAIVERS, "-y", PRIMITIVES,
             "--top-module", *run, *sources],
            cwd=root,
            check=False,
        ).returncode
    ]
    if failed:
        print(f"Lint failed for: {', '.join(failed)}")
        return 1
    print(f"Lint passed ({len(modules)} module(s), {len(runs)} runs).")
    return 0


if __name__ == "__main__":
    sys.exit(main())

# SPDX-License-Identifier: MIT
"""Synthesize, place and route both builds of or25_top, and check their timing.

One build cannot send, the other one has the transmitter (specs/SOURCES.md, rule 4). The placer
starts from a random placement. So the script takes the first of a few seeds that meets the clock
plan of check_timing.py. Never change the frequencies here to get a pass.

Usage: python3 scripts/build_fpga.py [--seeds N]
Results: build/or25_tx0.bin and build/or25_tx1.bin for the flash of the iCESugar, with the timing
reports next to them. hw/TEST_PLAN.md says how to load them.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import subprocess
import sys

import check_timing
from rtl_sources import REPO_ROOT, rtl_sources

SEEDS = 5
# -device u: without it, Yosys counts with the delays of another iCE40
SYNTH = "synth_ice40 -dsp -device u -top or25_top"
PLACE = ("nextpnr-ice40", "--up5k", "--package", "sg48", "--pcf", "hw/pins.pcf", "--freq", "49.152")


def build(allow_tx: int, seeds: int, root: pathlib.Path) -> bool:
    """Return whether one of the seeds meets timing."""
    name = f"build/or25_tx{allow_tx}"
    sources = [p.relative_to(root).as_posix() for p in rtl_sources(root)]
    script = f"chparam -set ALLOW_TX {allow_tx} or25_top; {SYNTH} -json {name}.json"
    subprocess.run(["yosys", "-q", "-l", f"{name}.yosys.log", "-p", script, *sources], cwd=root, check=True)

    report, bitstream = root / f"{name}.timing.json", root / f"{name}.asc"
    image = root / f"{name}.bin"
    image.unlink(missing_ok=True)  # one from an earlier run must not be loaded by mistake
    for seed in range(1, seeds + 1):
        report.unlink(missing_ok=True)
        bitstream.unlink(missing_ok=True)
        # Its exit code is not enough: it knows only a part of the clock plan
        done = subprocess.run(
            [*PLACE, "-q", "--json", f"{name}.json", "--seed", str(seed), "--asc", f"{name}.asc",
             "--report", f"{name}.timing.json"],
            cwd=root, check=False, capture_output=True, text=True,
        )
        if not report.exists():
            print(done.stderr)
            print(f"ALLOW_TX={allow_tx}: nextpnr-ice40 failed before the timing report")
            return False
        result = json.loads(report.read_text(encoding="utf-8"))
        problems = check_timing.find_problems(result)
        if done.returncode and not problems:
            problems = [done.stderr.strip() or f"nextpnr-ice40 ended with {done.returncode}"]
        if not problems:
            subprocess.run(["icepack", f"{name}.asc", f"{name}.bin"], cwd=root, check=True)
            cells = result.get("utilization", {}).get("ICESTORM_LC", {})
            print(f"ALLOW_TX={allow_tx}, seed {seed}: timing met, {cells.get('used')} of "
                  f"{cells.get('available')} logic cells")
            for clock, value in result["fmax"].items():
                print(f"  {clock}: {value['achieved']:.2f} MHz")
            return True
        print(f"ALLOW_TX={allow_tx}, seed {seed}: timing not met")
        for problem in problems:
            print(f"  - {problem}")
    bitstream.unlink(missing_ok=True)  # must not be used
    return False


def main(argv: list[str], root: pathlib.Path = REPO_ROOT) -> int:
    parser = argparse.ArgumentParser(description="Build or25_top and check its timing.")
    parser.add_argument("--seeds", type=int, default=SEEDS, help="how many placements to try")
    seeds = parser.parse_args(argv).seeds
    (root / "build").mkdir(exist_ok=True)
    results = [build(allow_tx, seeds, root) for allow_tx in (0, 1)]
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

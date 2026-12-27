# SPDX-License-Identifier: MIT
"""Check a nextpnr timing report against the OpenRing25 clock plan.

nextpnr --freq applies one frequency to every clock without its own constraint, so
clk_fast would pass at 49.152 MHz. The PLL outputs only get their real constraints when
hw/pins.pcf has a set_frequency line for the PLL input. nextpnr also prints the delay
between clk_fast and clk_sys without checking it. And it takes the internal oscillator as
exactly 24 MHz, although that can be 20 % faster. This script closes these gaps.

Usage: python3 scripts/check_timing.py build/timing.json
"""

from __future__ import annotations

import json
import pathlib
import sys
from typing import Any

# specs/clocking_cdr.md section 2, at fs = 48 kHz
CLK_SYS_MHZ = 49.152
CLK_FAST_MHZ = 98.304
# specs/gateware.md section 3.1: clk_host comes from the internal oscillator, 24 MHz +-20 %
CLK_HOST_NOMINAL_MHZ = 24.0
CLK_HOST_MHZ = 28.8
# nextpnr rounds clock periods to whole picoseconds at each PLL step
TOLERANCE = 0.001


def _clocks_at(fmax: dict[str, Any], mhz: float) -> set[str]:
    return {
        name
        for name, clock in fmax.items()
        if abs(clock["constraint"] - mhz) <= mhz * TOLERANCE
    }


def find_problems(report: dict[str, Any]) -> list[str]:
    """Return one message per violated or missing constraint."""
    fmax = report.get("fmax", {})
    problems = [
        f"clock '{name}' reaches {clock['achieved']:.2f} MHz, needs {clock['constraint']:.2f} MHz"
        for name, clock in fmax.items()
        if clock["achieved"] < clock["constraint"]
    ]

    fast = _clocks_at(fmax, CLK_FAST_MHZ)
    system = _clocks_at(fmax, CLK_SYS_MHZ)
    problems += [
        f"clock '{name}' reaches {fmax[name]['achieved']:.2f} MHz, needs {CLK_HOST_MHZ} MHz, the "
        "highest frequency of the internal oscillator (clk_host)"
        for name in sorted(_clocks_at(fmax, CLK_HOST_NOMINAL_MHZ))
        if CLK_HOST_NOMINAL_MHZ <= fmax[name]["achieved"] < CLK_HOST_MHZ
    ]
    for label, mhz, found in (
        ("clk_sys", CLK_SYS_MHZ, system),
        ("clk_fast", CLK_FAST_MHZ, fast),
    ):
        if not found:
            problems.append(
                f"no clock is constrained to {mhz} MHz ({label}). Check that hw/pins.pcf has "
                "a set_frequency line for the PLL input and that the clock drives registers"
            )

    # clk_sys = clk_fast / 2, phase aligned: the closest launch and capture edges are one
    # clk_fast period apart, or half a period when clk_fast uses its falling edge.
    for path in report.get("critical_paths", []):
        ends = [path["from"].split(maxsplit=1), path["to"].split(maxsplit=1)]
        if any(len(end) != 2 for end in ends):
            continue  # <async> endpoint
        names = {name for _, name in ends}
        if not (names & fast and names & system):
            continue
        falling = any(edge == "negedge" and name in fast for edge, name in ends)
        limit = 1000.0 / CLK_FAST_MHZ * (0.5 if falling else 1.0)
        delay = sum(step["delay"] for step in path["path"])
        if delay > limit:
            problems.append(
                f"path {path['from']} -> {path['to']} takes {delay:.2f} ns, limit {limit:.2f} ns"
            )
    return problems


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print("usage: check_timing.py <nextpnr report.json>")
        return 2
    report = json.loads(pathlib.Path(argv[0]).read_text(encoding="utf-8"))
    problems = find_problems(report)
    if problems:
        print("Timing check failed:")
        for problem in problems:
            print(f"  - {problem}")
        return 1
    print("Timing check passed.")
    for name, clock in report["fmax"].items():
        print(f"  {name}: {clock['achieved']:.2f} MHz, needs {clock['constraint']:.2f} MHz")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

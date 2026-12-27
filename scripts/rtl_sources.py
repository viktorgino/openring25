# SPDX-License-Identifier: MIT
"""List the RTL source files in an order that every tool accepts: packages first.

Usage: python3 scripts/rtl_sources.py     prints one path per line, relative to the repository
"""

from __future__ import annotations

import pathlib
import sys

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent


def rtl_sources(root: pathlib.Path = REPO_ROOT) -> list[pathlib.Path]:
    """Return all rtl/**/*.sv files, files named *_pkg.sv first."""
    files = (root / "rtl").rglob("*.sv")
    return sorted(files, key=lambda p: (not p.stem.endswith("_pkg"), p.as_posix()))


if __name__ == "__main__":
    # Always with "\n": Git Bash on Windows would keep a "\r" in $(...)
    names = [source.relative_to(REPO_ROOT).as_posix() for source in rtl_sources()]
    sys.stdout.buffer.write("".join(f"{name}\n" for name in names).encode())

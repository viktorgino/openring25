# SPDX-License-Identifier: MIT
"""Verify required SPDX license headers across OpenRing25 source directories.

A file whose format has no comments, such as KiCad files or JSON, may carry its header
in a sidecar file named <file>.license, as in the REUSE specification.
"""

from __future__ import annotations

import pathlib
import re
import sys

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent

# Mapping from top-level directory to allowed SPDX license identifiers.
LICENSE_POLICY: dict[str, tuple[str, ...]] = {
    "hw": ("CERN-OHL-S-2.0",),
    "rtl": ("Apache-2.0",),
    "rdl": ("Apache-2.0",),
    "sim": ("Apache-2.0",),
    "sw": ("MIT", "GPL-2.0-only"),
    "ref_model": ("MIT",),
    "scripts": ("MIT",),
}

SKIP_DIR_NAMES = {
    "build",
    "obj_dir",
    "sim_build",
    "__pycache__",
    ".pytest_cache",
    ".venv",
    "htmlcov",
}

SKIP_FILE_NAMES = {
    ".gitkeep",
    ".DS_Store",
    "fp-info-cache",
    "Thumbs.db",
}

# Files that KiCad writes for one user only. Git ignores them.
LOCAL_EXTENSIONS = {".kicad_prl", ".lck", ".bak", ".bck"}

BINARY_EXTENSIONS = {
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".pdf",
    ".zip",
    ".tar",
    ".gz",
    ".xz",
    ".bin",
    ".bit",
    ".vcd",
    ".fst",
    ".lxt",
    ".lxt2",
    ".pyc",
    ".pyo",
    ".o",
    ".a",
    ".so",
    ".dll",
    ".exe",
}

SPDX_RE = re.compile(r"SPDX-License-Identifier:\s*([A-Za-z0-9.+-]+)")
HEADER_SCAN_LINES = 10
SIDECAR_SUFFIX = ".license"


def is_binary_bytes(sample: bytes) -> bool:
    return b"\x00" in sample


def find_identifier(text: str) -> str | None:
    for line in text.splitlines()[:HEADER_SCAN_LINES]:
        match = SPDX_RE.search(line)
        if match:
            return match.group(1)
    return None


def check_file(path: pathlib.Path, allowed: tuple[str, ...]) -> str | None:
    try:
        raw = path.read_bytes()
    except OSError as exc:
        return f"could not read file ({exc})"

    if is_binary_bytes(raw[:4096]):
        return None

    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None

    found = find_identifier(text)
    sidecar = path.with_name(path.name + SIDECAR_SUFFIX)
    if found is None and sidecar.is_file():
        found = find_identifier(sidecar.read_text(encoding="utf-8", errors="replace"))
    if found in allowed:
        return None
    if found is not None:
        return (
            f"invalid SPDX identifier '{found}' "
            f"(expected one of: {', '.join(allowed)})"
        )
    return (
        f"missing SPDX-License-Identifier in first {HEADER_SCAN_LINES} lines "
        f"and no {path.name}{SIDECAR_SUFFIX} file with one "
        f"(expected one of: {', '.join(allowed)})"
    )


def main() -> int:
    checked = 0
    errors: list[str] = []

    for top_dir, allowed in LICENSE_POLICY.items():
        base = REPO_ROOT / top_dir
        if not base.exists():
            continue

        for path in sorted(base.rglob("*")):
            if not path.is_file():
                continue

            rel = path.relative_to(REPO_ROOT)
            if any(part in SKIP_DIR_NAMES or part.endswith("-backups") for part in rel.parts[:-1]):
                continue
            if path.name in SKIP_FILE_NAMES:
                continue
            if path.suffix.lower() in BINARY_EXTENSIONS | LOCAL_EXTENSIONS:
                continue

            checked += 1
            err = check_file(path, allowed)
            if err is not None:
                errors.append(f"{rel.as_posix()}: {err}")

    if errors:
        print(f"SPDX check failed ({len(errors)} issue(s) across {checked} file(s)):")
        for error in errors:
            print(f"  - {error}")
        return 1

    print(f"SPDX check passed ({checked} file(s) checked).")
    return 0


if __name__ == "__main__":
    sys.exit(main())

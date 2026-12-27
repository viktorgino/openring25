# SPDX-License-Identifier: MIT
"""Generate the register RTL and C header from rdl/or25_regs.rdl, or check them.

Usage:
    python3 scripts/gen_regs.py           write the generated files
    python3 scripts/gen_regs.py --check   fail if the files on disk are missing, stale or extra

Requires peakrdl, peakrdl-regblock and peakrdl-cheader. Generated files depend on the
exporter versions, so use the versions pinned in .github/workflows/ci.yml.
"""

from __future__ import annotations

import argparse
import pathlib
import re
import subprocess
import sys
import tempfile

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
RDL = pathlib.Path("rdl/or25_regs.rdl")
RTL_DIR = pathlib.Path("rtl/host/generated")
C_HEADER = pathlib.Path("sw/include/openring25/regs.h")
IGNORED_NAMES = {".gitkeep"}


def _peakrdl(*args: str) -> None:
    subprocess.run([sys.executable, "-m", "peakrdl", *args], check=True)


def _with_license(path: pathlib.Path, identifier: str) -> str:
    lines = (line.rstrip() for line in path.read_text(encoding="utf-8").splitlines())
    return "\n".join((f"// SPDX-License-Identifier: {identifier}", *lines)) + "\n"


def _for_all_tools(text: str) -> str:
    """Rewrite what Yosys or Icarus Verilog 12 does not accept, without a change of function.

    Packed structs: every member is packed anyway. Variables that are not automatic: in
    always_comb this makes no difference if each one gets a value before it is read, which
    is checked here. Assertions lose their labels, which their messages do not need.
    """
    lines = text.splitlines()
    for number, line in enumerate(lines):
        if match := re.fullmatch(r"\s*automatic logic (?:\[[^]]*\] )?(\w+);", line):
            uses = (later for later in lines[number + 1 :] if re.search(rf"\b{match[1]}\b", later))
            first = next((use for use in uses if "automatic" not in use), "")
            if not re.match(rf"\s*{match[1]} = (?!.*\b{match[1]}\b)", first):
                raise ValueError(f"{match[1]} is read before it gets a value: {first.strip()!r}")
    text = text.replace("automatic logic", "logic").replace("struct {", "struct packed {")
    if "automatic" in text:
        raise ValueError("the generated RTL has a kind of automatic variable that is not handled")
    return re.sub(r"^(\s*)\w+: (?=assert\()", r"\1", text, flags=re.M)


def generate(rdl: pathlib.Path) -> dict[pathlib.Path, str]:
    """Return the expected text of every generated file, keyed by repository path."""
    with tempfile.TemporaryDirectory() as tmp:
        rtl_out = pathlib.Path(tmp) / "rtl"
        header_out = pathlib.Path(tmp) / C_HEADER.name
        # "hier" names everything by its place in the map. The default adds hash values.
        style = ("--type-style", "hier")
        _peakrdl("regblock", str(rdl), "--cpuif", "passthrough", *style, "-o", str(rtl_out))
        _peakrdl("c-header", str(rdl), *style, "-o", str(header_out))
        files = {
            RTL_DIR / path.name: _for_all_tools(_with_license(path, "Apache-2.0"))
            for path in sorted(rtl_out.iterdir())
        }
        files[C_HEADER] = _with_license(header_out, "MIT")
    return files


def existing(root: pathlib.Path) -> set[pathlib.Path]:
    """Return the repository paths of all generated files on disk."""
    found = {
        path.relative_to(root)
        for path in (root / RTL_DIR).rglob("*")
        if path.is_file() and path.name not in IGNORED_NAMES
    }
    if (root / C_HEADER).is_file():
        found.add(C_HEADER)
    return found


def find_problems(root: pathlib.Path, expected: dict[pathlib.Path, str]) -> list[str]:
    """Compare files on disk with the expected text. Line ending style is ignored."""
    on_disk = existing(root)
    problems = [f"{p.as_posix()}: missing" for p in expected if p not in on_disk]
    problems += [
        f"{p.as_posix()}: not generated from {RDL.as_posix()}"
        for p in sorted(on_disk - expected.keys())
    ]
    problems += [
        f"{p.as_posix()}: out of date"
        for p, text in expected.items()
        if p in on_disk and (root / p).read_text(encoding="utf-8") != text
    ]
    return problems


def main(argv: list[str] | None = None, root: pathlib.Path = REPO_ROOT) -> int:
    parser = argparse.ArgumentParser(description="Generate or check the register files.")
    parser.add_argument("--check", action="store_true", help="only compare, write nothing")
    args = parser.parse_args(argv)

    has_rdl = (root / RDL).is_file()
    if not has_rdl and not args.check:
        print(f"{RDL.as_posix()} not found.")
        return 1

    expected = generate(root / RDL) if has_rdl else {}

    if not args.check:
        for rel, text in expected.items():
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text(text, encoding="utf-8", newline="\n")
            print(f"wrote {rel.as_posix()}")
        for rel in sorted(existing(root) - expected.keys()):
            print(f"warning: {rel.as_posix()} is not generated from the RDL, delete it")
        return 0

    problems = find_problems(root, expected)
    if problems:
        print("Register map sync check failed:")
        for problem in problems:
            print(f"  - {problem}")
        print("Run: python3 scripts/gen_regs.py, then commit the result.")
        return 1
    if has_rdl:
        print(f"Register map sync check passed ({len(expected)} file(s)).")
    else:
        print(f"Phase 0: {RDL.as_posix()} not present yet — nothing to check.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

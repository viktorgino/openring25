# SPDX-License-Identifier: MIT
"""Tests for the gate scripts: each gate must fail on the fault it exists to catch."""

from __future__ import annotations

import copy
import importlib.util
import json
import pathlib
import subprocess
import sys
from types import ModuleType
from typing import Any

import pytest

SCRIPTS = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SCRIPTS))  # some scripts import others


def _load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


build_fpga = _load("build_fpga")
check_spdx = _load("check_spdx")
check_timing = _load("check_timing")
gen_regs = _load("gen_regs")
rtl_sources = _load("rtl_sources")


# --- check_spdx ---------------------------------------------------------------------


@pytest.fixture
def spdx_repo(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> pathlib.Path:
    monkeypatch.setattr(check_spdx, "REPO_ROOT", tmp_path)
    (tmp_path / "hw" / "kicad").mkdir(parents=True)
    return tmp_path


def test_spdx_accepts_a_sidecar_for_files_without_comments(spdx_repo: pathlib.Path) -> None:
    project = spdx_repo / "hw" / "kicad" / "board.kicad_pro"
    project.write_text('{"board": {}}\n')
    assert check_spdx.main() == 1

    sidecar = project.with_name("board.kicad_pro.license")
    sidecar.write_text("SPDX-License-Identifier: CERN-OHL-S-2.0\n")
    assert check_spdx.main() == 0

    sidecar.write_text("SPDX-License-Identifier: MIT\n")
    assert check_spdx.main() == 1
    sidecar.write_text("CERN-OHL-S-2.0\n")
    assert check_spdx.main() == 1


def test_spdx_sidecar_does_not_override_a_wrong_header(spdx_repo: pathlib.Path) -> None:
    source = spdx_repo / "hw" / "board.py"
    source.write_text("# SPDX-License-Identifier: MIT\n")
    source.with_name("board.py.license").write_text(
        "SPDX-License-Identifier: CERN-OHL-S-2.0\n"
    )
    assert check_spdx.main() == 1


def test_spdx_skips_the_local_files_of_kicad(spdx_repo: pathlib.Path) -> None:
    kicad = spdx_repo / "hw" / "kicad"
    (kicad / "board-backups").mkdir()
    for name in ("board.kicad_prl", "fp-info-cache", "~board.kicad_pcb.lck", "board-backups/board.kicad_pcb"):
        (kicad / name).write_text("{}\n")
    assert check_spdx.main() == 0
    (kicad / "board.kicad_pcb").write_text("(kicad_pcb)\n")
    assert check_spdx.main() == 1


def test_spdx_checks_generated_files(spdx_repo: pathlib.Path) -> None:
    generated = spdx_repo / "rtl" / "host" / "generated"
    generated.mkdir(parents=True)
    (generated / "or25_regs.sv").write_text("module or25_regs; endmodule\n")
    assert check_spdx.main() == 1


# --- check_timing -------------------------------------------------------------------


def _report(
    fast_constraint: float = 98.3477, f_to_s_ns: float = 4.38, launch: str = "posedge"
) -> dict[str, Any]:
    """Shape and values taken from a nextpnr-ice40 --report run of a small PLL design."""
    return {
        "fmax": {
            "f": {"achieved": 202.92, "constraint": fast_constraint},
            "s": {"achieved": 102.46, "constraint": 49.1739},
        },
        "critical_paths": [
            {"from": "posedge s", "to": "posedge s", "path": [{"delay": 9.76}]},
            {"from": "<async>", "to": "posedge f", "path": [{"delay": 30.0}]},
            {
                "from": f"{launch} f",
                "to": "posedge s",
                "path": [{"delay": 1.0}, {"delay": f_to_s_ns - 1.0}],
            },
        ],
    }


def test_timing_passes_when_both_clocks_are_constrained_and_met() -> None:
    assert check_timing.find_problems(_report()) == []


def test_timing_fails_when_the_fast_clock_only_has_the_default_constraint() -> None:
    (problem,) = check_timing.find_problems(_report(fast_constraint=49.152))
    assert "98.304 MHz (clk_fast)" in problem


def test_timing_fails_when_a_clock_is_missing_or_too_slow() -> None:
    report = _report()
    slow = copy.deepcopy(report)
    slow["fmax"]["f"]["achieved"] = 90.0
    assert len(check_timing.find_problems(slow)) == 1
    del report["fmax"]["s"]
    assert any("clk_sys" in p for p in check_timing.find_problems(report))
    assert len(check_timing.find_problems({})) == 2


@pytest.mark.parametrize(
    ("launch", "delay_ns", "ok"),
    [
        ("posedge", 10.1, True),
        ("posedge", 10.3, False),
        ("negedge", 5.0, True),
        ("negedge", 5.2, False),
    ],
)
def test_timing_limits_the_path_between_the_two_clocks(
    launch: str, delay_ns: float, ok: bool
) -> None:
    problems = check_timing.find_problems(_report(f_to_s_ns=delay_ns, launch=launch))
    assert (problems == []) is ok


@pytest.mark.parametrize(("achieved", "ok"), [(23.9, False), (24.1, False), (28.7, False), (28.9, True)])
def test_timing_allows_for_the_tolerance_of_the_internal_oscillator(achieved: float, ok: bool) -> None:
    report = _report()
    report["fmax"]["h"] = {"achieved": achieved, "constraint": 24.0004}
    assert len(check_timing.find_problems(report)) == (0 if ok else 1)


# --- build_fpga ---------------------------------------------------------------------


@pytest.fixture
def placements(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> dict[tuple[int, int], Any]:
    """Results for (ALLOW_TX, seed) of a pretended nextpnr: exit code and report or None."""
    results: dict[tuple[int, int], Any] = {}

    def run(command: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        if command[0] == "yosys":
            return subprocess.CompletedProcess(command, 0)
        if command[0] == "icepack":
            (tmp_path / command[2]).write_text((tmp_path / command[1]).read_text())
            return subprocess.CompletedProcess(command, 0)
        asc = tmp_path / command[command.index("--asc") + 1]
        allow_tx, seed = int(asc.stem[-1]), int(command[command.index("--seed") + 1])
        assert command[command.index("--freq") + 1] == "49.152"
        code, report = results.get((allow_tx, seed), (0, _report()))
        asc.write_text(f"seed {seed}")
        if report is not None:
            (tmp_path / command[command.index("--report") + 1]).write_text(json.dumps(report))
        return subprocess.CompletedProcess(command, code, stderr="")

    monkeypatch.setattr(build_fpga.subprocess, "run", run)
    return results


def test_build_takes_the_first_seed_that_meets_timing(
    tmp_path: pathlib.Path, placements: dict[tuple[int, int], Any]
) -> None:
    slow = _report(f_to_s_ns=11.0)  # nextpnr itself does not see this
    placements.update({(1, 1): (0, slow), (1, 2): (1, _report())})
    assert build_fpga.main([], root=tmp_path) == 0
    assert (tmp_path / "build" / "or25_tx0.bin").read_text() == "seed 1"
    assert (tmp_path / "build" / "or25_tx1.bin").read_text() == "seed 3"


def test_build_fails_and_leaves_no_bitstream_if_no_seed_meets_timing(
    tmp_path: pathlib.Path, placements: dict[tuple[int, int], Any]
) -> None:
    assert build_fpga.main([], root=tmp_path) == 0  # its image must not stay
    placements.update({(0, seed): (0, _report(fast_constraint=49.152)) for seed in (1, 2)})
    assert build_fpga.main(["--seeds", "2"], root=tmp_path) == 1
    assert not (tmp_path / "build" / "or25_tx0.asc").exists()
    assert not (tmp_path / "build" / "or25_tx0.bin").exists()


def test_build_fails_without_a_report(
    tmp_path: pathlib.Path, placements: dict[tuple[int, int], Any]
) -> None:
    assert build_fpga.main([], root=tmp_path) == 0  # must not take this run's reports
    placements[0, 1] = (1, None)
    assert build_fpga.main([], root=tmp_path) == 1


# --- gen_regs -----------------------------------------------------------------------

RDL_TEXT = """// SPDX-License-Identifier: Apache-2.0
addrmap or25_regs {
    default regwidth = 32;
    default sw = rw;
    default hw = r;
    reg { field {} enable[0:0] = 0; } ctrl @ 0x0;
};
"""


@pytest.fixture
def regs_repo(tmp_path: pathlib.Path) -> pathlib.Path:
    for exporter in ("peakrdl", "peakrdl_regblock", "peakrdl_cheader"):
        pytest.importorskip(exporter)
    (tmp_path / "rdl").mkdir()
    (tmp_path / gen_regs.RDL).write_text(RDL_TEXT)
    return tmp_path


def test_generated_rtl_is_made_acceptable_for_all_tools() -> None:
    block = "always_comb begin\n    automatic logic [1:0] a;\n    automatic logic b;\n"
    good = block + "    a = x.c;\n    b = '0;\n    if (b) a = a + 1;\nend\n"
    assert gen_regs._for_all_tools(good) == good.replace("automatic ", "")
    assert gen_regs._for_all_tools("typedef struct {\n") == "typedef struct packed {\n"
    assert gen_regs._for_all_tools("    a_b1: assert(x)\n") == "    assert(x)\n"
    for bad in (
        block + "    a = b;\n    b = '0;\nend\n",  # b is read first
        block + "    a = a + 1;\n    b = '0;\nend\n",
        block + "    if (c) a = '0;\n    b = '0;\nend\n",
        block.replace("logic b", "int b") + "    a = '0;\nend\n",
    ):
        with pytest.raises(ValueError):
            gen_regs._for_all_tools(bad)


def test_regs_check_without_rdl(tmp_path: pathlib.Path) -> None:
    assert gen_regs.main(["--check"], root=tmp_path) == 0
    assert gen_regs.main([], root=tmp_path) == 1
    # Generated files must not outlive their source
    (tmp_path / gen_regs.C_HEADER).parent.mkdir(parents=True)
    (tmp_path / gen_regs.C_HEADER).write_text("")
    assert gen_regs.main(["--check"], root=tmp_path) == 1


def test_regs_check_finds_missing_stale_and_extra_files(
    regs_repo: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def check() -> int:
        return gen_regs.main(["--check"], root=regs_repo)

    # The old gate passed here: git diff does not see untracked files
    assert check() == 1

    assert gen_regs.main([], root=regs_repo) == 0
    assert check() == 0
    monkeypatch.setattr(check_spdx, "REPO_ROOT", regs_repo)
    assert check_spdx.main() == 0

    header = regs_repo / gen_regs.C_HEADER
    good = header.read_bytes()
    header.write_bytes(good.replace(b"\n", b"\r\n"))
    assert check() == 0
    header.write_bytes(good + b"// edited by hand\n")
    assert check() == 1
    header.write_bytes(good)

    extra = regs_repo / gen_regs.RTL_DIR / "old_regs.sv"
    extra.write_text("// SPDX-License-Identifier: Apache-2.0\n")
    assert check() == 1
    extra.unlink()

    rdl = regs_repo / gen_regs.RDL
    rdl.write_text(RDL_TEXT.replace("enable[0:0]", "enable[1:0]"))
    assert check() == 1


# --- rtl_sources --------------------------------------------------------------------


def test_rtl_sources_puts_packages_first(tmp_path: pathlib.Path) -> None:
    for name in ("host/generated/or25_regs.sv", "host/generated/or25_regs_pkg.sv", "or25_pkg.sv",
                 "phy/or25_cdr.sv", "phy/notes.txt"):
        path = tmp_path / "rtl" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    names = [p.relative_to(tmp_path / "rtl").as_posix() for p in rtl_sources.rtl_sources(tmp_path)]
    assert names == ["host/generated/or25_regs_pkg.sv", "or25_pkg.sv",
                     "host/generated/or25_regs.sv", "phy/or25_cdr.sv"]

# SPDX-License-Identifier: Apache-2.0
"""A @cocotb.test only runs if a pytest function of its file calls run() for it."""

from __future__ import annotations

import ast
import pathlib

import pytest

FILES = [p for p in sorted(pathlib.Path(__file__).parent.glob("test_*.py")) if p.name != pathlib.Path(__file__).name]


def unreached(source: str) -> list[str]:
    """Names of the cocotb tests that no run() call in a pytest function selects."""
    functions = [n for n in ast.parse(source).body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    tests = [f.name for f in functions if any("cocotb" in ast.unparse(d) for d in f.decorator_list)]
    prefixes = []
    for function in functions:
        if not isinstance(function, ast.FunctionDef) or not function.name.startswith("test_"):
            continue
        for call in ast.walk(function):
            if isinstance(call, ast.Call) and ast.unparse(call.func) == "run":
                given = {k.arg: ast.literal_eval(k.value) for k in call.keywords if k.arg == "prefix"}
                prefix = given.get("prefix", "")
                prefixes += [prefix] if isinstance(prefix, str) else prefix
    return [name for name in tests if not name.startswith(tuple(prefixes))]


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.name)
def test_every_cocotb_test_is_reached(path: pathlib.Path) -> None:
    assert not unreached(path.read_text(encoding="utf-8"))


def test_the_check_finds_a_forgotten_test() -> None:
    test = "@cocotb.test()\nasync def rx_one(dut): ...\n"
    assert unreached(test) == ["rx_one"]
    assert unreached(test + "def test_a(): run('m', __file__, prefix='tx_')") == ["rx_one"]
    assert unreached(test + "def test_a(): run('m', __file__, prefix='rx_')") == []
    assert unreached(test + "def test_a(): run('m', __file__)") == []

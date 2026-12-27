# SPDX-License-Identifier: MIT
"""Check that every spec value is marked by source, as specs/SOURCES.md requires.

These tests check that marks exist and are well formed, not that citations are correct.
"""

from __future__ import annotations

import re
from typing import Any, Iterator

import pytest

from or25_ref import DEFAULT_FRAME_SPEC_PATH, load_frame_format_spec

SPECS_DIR = DEFAULT_FRAME_SPEC_PATH.parent
SOURCES_TEXT = (SPECS_DIR / "SOURCES.md").read_text(encoding="utf-8")
STATUSES = {"SOURCED", "DERIVED", "ORIGINAL", "ASSUMED", "CONFLICT"}
SOURCE_IDS = set(
    re.findall(r"^\| `(\w+)` \|", SOURCES_TEXT.split("## 2.")[1].split("## 3.")[0], re.M)
)
MARKDOWN_SPECS = sorted(p.name for p in SPECS_DIR.glob("*.md") if p.name != "SOURCES.md")


# A place in a source: page, table, figure, equation, drawing code or patent numeral.
LOCATOR = r"(?:p\. \d|(?:TX |RX )?[Tt]able|Figs?\. \d|Eq\. \d|drawing (?:MOST-CON-\d|sheet \d)|\(\w+(?: \w+)? \d{3}\))"


def _leaves(node: Any, path: tuple[str, ...] = ()) -> Iterator[tuple[str, ...]]:
    """Yield the path of every value. Lists of named entries use the names as keys."""
    if isinstance(node, dict):
        for key, val in node.items():
            yield from _leaves(val, (*path, str(key)))
    elif isinstance(node, list) and node and all(isinstance(e, dict) and "name" in e for e in node):
        for entry in node:
            yield from _leaves(entry, (*path, str(entry["name"])))
    else:
        yield path


def _tables(text: str) -> Iterator[tuple[str, list[str]]]:
    """Yield (last non-blank line before the table, table rows)."""
    before, rows = "", []
    for line in [*text.splitlines(), ""]:
        if line.startswith("|"):
            rows.append(line)
            continue
        if rows:
            yield before, rows
            rows = []
        if line.strip():
            before = line


def _check_mark(text: str) -> None:
    assert set(re.findall(r"`(\w+)`", text)) & STATUSES, f"no status label in {text!r}"


def test_source_register_defines_all_labels() -> None:
    assert {"BOOK", "US8154989", "US8311174", "AFBR"} <= SOURCE_IDS
    labels = set(re.findall(r"^\| `(\w+)` \|", SOURCES_TEXT.split("## 2.")[0], re.M))
    assert labels == STATUSES


def test_every_yaml_value_has_a_provenance_entry() -> None:
    spec = load_frame_format_spec()
    provenance = {tuple(k.split(".")): v for k, v in spec["provenance"].items()}
    leaves = list(_leaves(spec))
    used = set()
    for leaf in leaves:
        match = next((leaf[:n] for n in range(len(leaf), 0, -1) if leaf[:n] in provenance), None)
        assert match, f"no provenance entry covers {'.'.join(leaf)}"
        used.add(match)
    # An entry that covers nothing is a typo or refers to a removed value.
    assert set(provenance) == used

    for path, entry in provenance.items():
        assert entry["status"] in STATUSES, path
        assert set(entry) <= {"status", "source", "note"}, path
        if entry["status"] in {"SOURCED", "CONFLICT"}:
            source_id, _, place = entry["source"].partition(" ")
            assert source_id in SOURCE_IDS, path
            assert re.match(LOCATOR, place), f"no page, table or figure for {path}"


@pytest.mark.parametrize("name", MARKDOWN_SPECS)
def test_every_markdown_table_is_marked_by_source(name: str) -> None:
    tables = list(_tables((SPECS_DIR / name).read_text(encoding="utf-8")))
    assert tables
    for before, rows in tables:
        if before.startswith("**Source:**"):
            _check_mark(before)
            continue
        header = [c.strip() for c in rows[0].strip("|").split("|")]
        assert header[-1] == "Source", f"table is not marked: {rows[0]}"
        for row in rows[2:]:
            _check_mark(row.rstrip().rstrip("|").rsplit("|", 1)[1])


@pytest.mark.parametrize("name", MARKDOWN_SPECS)
def test_every_citation_names_a_source_and_a_place(name: str) -> None:
    text = (SPECS_DIR / name).read_text(encoding="utf-8")
    text = re.sub(r"^Status labels .*$", "", text, flags=re.M)  # The list of labels itself
    for mark in re.finditer(r"`(?:SOURCED|CONFLICT)`(.{0,60})", text):
        cite = re.match(rf" \(?`(\w+)` {LOCATOR}", mark.group(1))
        assert cite and cite.group(1) in SOURCE_IDS, f"incomplete citation: {mark.group(0)!r}"

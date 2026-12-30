"""The harness keeps no go-ahead ledger (owner decision, 2026-12-14): the harness asks for, records and checks no approval. A source scan proves the removed names are gone from `harness/` and
`tests/harness/`, with a planted-string control so the scan itself is known to see what it looks for. What stays (the run lock, `run.json`,
`run-game.json`) is covered by its own tests."""

from __future__ import annotations

import pathlib

import pytest

import launch
import run_record

HARNESS = pathlib.Path(__file__).resolve().parents[2] / "harness"
TESTS = pathlib.Path(__file__).resolve().parent

# Built by concatenation so this file does not contain the strings it looks for.
REMOVED = ("--" + "approval", "run-" + "approval", "run-" + "live", "--run-" + "ledger",
           "approved" + "-by-owner")


def scan(*roots: pathlib.Path) -> list[str]:
    """`file:line: needle` for every removed name found in a text file under `roots` (bytecode caches are not sources)."""
    hits = []
    for root in roots:
        for path in sorted(root.rglob("*")):
            if not path.is_file() or "__pycache__" in path.parts or path.suffix in (".pyc", ".png"):
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            for n, line in enumerate(text.splitlines(), 1):
                hits += [f"{path}:{n}: {needle}" for needle in REMOVED if needle in line]
    return hits


def test_no_removed_go_ahead_name_is_left_in_harness_or_its_tests():
    assert scan(HARNESS, TESTS) == []


@pytest.mark.parametrize("needle", REMOVED)
def test_the_scan_finds_each_removed_name_where_it_is_planted(tmp_path, needle):
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "x.py").write_text(f"ok = 1\nbad = '{needle}'\n")
    (tmp_path / "__pycache__").mkdir()
    (tmp_path / "__pycache__" / "x.py").write_text(needle)             # a cache folder is skipped
    (found,) = scan(tmp_path)
    assert found.endswith("x.py:2: " + needle) and "__pycache__" not in found


def test_the_ledger_module_is_gone_and_the_game_record_has_its_own_module():
    assert not (HARNESS / ("run_" + "approval.py")).exists()
    assert (HARNESS / "run_record.py").is_file()
    assert launch.run_record is run_record                              # watch_game records through it


def test_the_dispatcher_usage_names_none_of_the_removed_options():
    assert not [n for n in REMOVED if n in (HARNESS / "civ4-test").read_text()]

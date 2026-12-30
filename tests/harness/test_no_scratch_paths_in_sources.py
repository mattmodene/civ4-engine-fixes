"""No scratch path, container path or sprint id is in a committed source, doc or build file (AGENTS.md hard constraint: nothing that is
only true on one machine is committed). The harness has its own scan (test_pack_spikes.py); this one covers everything else a commit
can hold: modules, adapters, lib, tools, mk, tests, docs, the signature indexes and the top-level files. Directories that are not
committed (build output, stages, the release output, hidden caches and the toolchain) are skipped, as are the top-level vendor/ and harness/ (own checks)."""

from __future__ import annotations

import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parent.parent.parent  # the civ4-engine-fixes checkout
# A path under a placeholder (`<SANDBOX>/home/...`, the manager contract fixtures) is not a machine path.
BAD = re.compile(r"(?<![\w.>])/(data|home)/|\.ai-scratchpad|sprint-[0-9a-f]{8}")
# Skipped at the top level only: tests/harness and docs/harness are committed and are scanned.
SKIP_TOP = {"build", "stage", "dist", "vendor", "harness"}
# The files that name the patterns themselves (the scans that look for them).
SELF = {"tests/harness/test_no_scratch_paths_in_sources.py", "tests/harness/test_pack_spikes.py", "tests/harness/test_latitude_session.py"}
TEXT = {".h", ".cpp", ".c", ".inc", ".py", ".sh", ".mk", ".md", ".ini", ".txt", ".json", ".sighash", ".def", ""}


def _files():
    for p in sorted(ROOT.rglob("*")):
        rel = p.relative_to(ROOT)
        if rel.parts[0] in SKIP_TOP or any(part == "__pycache__" or part.startswith(".") for part in rel.parts) or not p.is_file():
            continue
        if rel.as_posix() in SELF or (p.suffix not in TEXT and p.name != "Makefile"):
            continue
        yield p, rel


def hits(text: str):
    return [n for n, ln in enumerate(text.splitlines(), 1) if BAD.search(ln)]


def test_the_scan_finds_the_line_that_was_once_committed():
    line = "// Engine facts, all [binary: GOG exe] (static read of 2026-12-02, .ai-scratchpad/civml-sprint5/wp-a-findings.md); offsets and"
    assert hits(line) == [1]
    assert hits("a path /data/_repos/x and sprint-812272e3") == [1]
    assert hits("docs/minimap-engine-findings.md and /usr/data/x") == []
    assert hits('"<SANDBOX>/home/.local/share/Steam"') == [] and hits('"/home/user/x"') == [1]


def test_no_committed_source_names_a_scratch_or_container_path():
    bad, scanned = [], 0
    for p, rel in _files():
        scanned += 1
        for n in hits(p.read_text(errors="replace")):
            bad.append(f"{rel}:{n}")
    assert scanned > 100, f"only {scanned} files scanned: the walk is wrong"
    assert not bad, bad

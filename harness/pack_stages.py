"""Pack stages for a harness run: the stage of a map-script pack at version N and at version N+1, made with the map-script repository's own
tool (`tools/stage_pack.py`, run as a program, never copied or imported; CMS-003, PACK-001 item 16).

The harness installs nothing (CEF-007): a stage built here is a folder in the run's own folder that a manager profile lists
(`profile apply --stage <folder> --pack <id>`), and civ4ml-manager places it. Version N is the repository's pack definition as it stands.
Version N+1 is the same definition with the patch number raised, written beside the stage as `<id>-<version>.json` and staged from the
same checkout (`stage_pack.py` reads the body relative to its own repository, wherever the definition file sits), so its load contracts
and scripts are N's: an update that keeps every load contract, which is what the save-across-an-update check wants.
"""

from __future__ import annotations

import json
import pathlib
import re
import subprocess
import sys

SEMVER = re.compile(r"^(\d+)\.(\d+)\.(\d+)(.*)$")


class StageError(Exception):
    """The stage could not be built: the message names the command and what it said."""


def bump_patch(version: str) -> str:
    """`0.1.0` -> `0.1.1` (a pre-release or build suffix is dropped: the next version is a plain one)."""
    m = SEMVER.match(version)
    if not m:
        raise StageError(f"the pack version {version!r} is not a semantic version (major.minor.patch)")
    return f"{m.group(1)}.{m.group(2)}.{int(m.group(3)) + 1}"


def definition_path(repo: pathlib.Path, pack_id: str) -> pathlib.Path:
    return repo / "packs" / f"{pack_id}.json"


def read_definition(repo: pathlib.Path, pack_id: str) -> dict:
    path = definition_path(repo, pack_id)
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise StageError(f"cannot read the pack definition {path}: {exc}") from exc


def stage_command(repo: pathlib.Path, definition: pathlib.Path, out: pathlib.Path) -> list[str]:
    """The exact command line that builds one stage (printed by a dry run)."""
    return [sys.executable, "-I", str(repo / "tools" / "stage_pack.py"), str(definition), "--out", str(out)]


def verify_command(repo: pathlib.Path, definition: pathlib.Path, out: pathlib.Path) -> list[str]:
    return [sys.executable, "-I", str(repo / "tools" / "stage_pack.py"), "--verify", str(out), str(definition)]


def build_pair(repo: pathlib.Path, pack_id: str, work: pathlib.Path,
               run: "subprocess.run | None" = None) -> tuple[pathlib.Path, str, pathlib.Path, str]:
    """Build the stage of version N and of version N+1 under `work` (`work/N/<id>`, `work/N1/<id>`), verify each with the tool's own
    `--verify`, and return (stage N, version N, stage N+1, version N+1). Refuses, naming the tool's words, when it refuses."""
    runner = run or subprocess.run
    d = read_definition(repo, pack_id)
    n = str(d.get("version", ""))
    n1 = bump_patch(n)
    defs = work / "definitions"
    defs.mkdir(parents=True, exist_ok=True)
    d_n = defs / f"{pack_id}-{n}.json"
    d_n1 = defs / f"{pack_id}-{n1}.json"
    d_n.write_text(json.dumps(d, indent=2) + "\n", encoding="utf-8")
    d_n1.write_text(json.dumps({**d, "version": n1}, indent=2) + "\n", encoding="utf-8")
    out_n, out_n1 = work / "N" / pack_id, work / "N1" / pack_id
    for definition, out in ((d_n, out_n), (d_n1, out_n1)):
        for argv in (stage_command(repo, definition, out), verify_command(repo, definition, out)):
            done = runner(argv, capture_output=True, text=True, check=False)
            if done.returncode != 0:
                raise StageError(f"`{' '.join(argv[2:])}` exited {done.returncode}: {(done.stdout + done.stderr).strip()[-600:]}")
    return out_n, n, out_n1, n1

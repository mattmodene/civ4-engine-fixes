"""``civ4-test spike swap-dll`` and ``swap-dll-back``: the ledgered mod-DLL swap (the latitude session; the owner's standing approval of 2026-12-03).

They swap the installed mod's ``Assets/CvGameCoreDLL.dll`` and ``.pdb`` and put them back. The approval holds only through these two
commands (the owner placed those files, so no other route is covered): every source and current hash must match the values named on the
command line before a byte is written, the current pair is first backed up and verified in a new ``dll-swap-backup-<date>`` folder under
the work folder, the swap has its own ledger, nothing runs while the game does, and the legacy ``uninstall`` refuses while a swap is
outstanding. Standard library only.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import shutil
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))  # python3 -I does not add the script folder
from common import EXIT_IO, EXIT_OK, EXIT_RUNNING, HarnessError, atomic_write, game_running, running_text  # noqa: E402
from placement import _OWNED_LEDGERS, RUN_OWNER, _write_ledger  # noqa: E402
from repl_client import mod_root  # noqa: E402
from saves import PART_SUFFIX, sha256_file  # noqa: E402

EXIT_USAGE, EXIT_REFUSED = 2, 4


# The latitude session (owner decision, 2026-12-03: "Agent swaps, I approve", made a standing approval the same day): an agent may swap
# the installed mod's game DLL and its PDB, both ways, for the in-game parity session, only through these two commands. The
# install approval of 2026-11-29 never overwrites a file the agent did not place and the mod's DLL is the owner's, so the
# swap is its own command with its own ledger and its own refusals, and no other command touches the pair. The harness holds no
# record of the approval and the command has no option for one (owner decision, 2026-12-14).
# Everything is hash-gated: the source files and the current target files must hash to the values the caller names before
# a byte is written, a backup of the current pair is made and verified first, `swap-dll-back` restores from that backup,
# and `uninstall` refuses while a swap is outstanding.
SWAP_LEDGER_NAME = "spike-swap-ledger.json"


SWAP_BACKUP_PREFIX = "dll-swap-backup-"


SWAP_DIR = "Assets"  # under the installed mod


SWAP_NAMES = ("CvGameCoreDLL.dll", "CvGameCoreDLL.pdb")


SHA256_TEXT = re.compile(r"[0-9a-f]{64}")


def read_swap_ledger(path: pathlib.Path) -> dict | None:
    """The swap ledger, or None when no swap is outstanding. A garbled file is an error that says what to check."""
    try:
        text = path.read_text()
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise HarnessError(f"cannot read the swap ledger {path}: {exc}", EXIT_IO) from exc
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise HarnessError(f"cannot read the swap ledger {path}: {exc}. Check the mod's {SWAP_DIR}/ by hand before "
                         "removing the file", EXIT_IO) from exc
    files = data.get("files") if isinstance(data, dict) else None
    if (not isinstance(data, dict) or data.get("kind") != "dll-swap" or not isinstance(files, list)
            or not isinstance(data.get("target_dir"), str) or not isinstance(data.get("backup_dir"), str)
            or not all(isinstance(e, dict) and all(isinstance(e.get(k), str) for k in ("name", "current_sha256", "source_sha256"))
                       for e in files)):
        raise HarnessError(f"the swap ledger {path} is not a mod-DLL swap ledger; check the mod's {SWAP_DIR}/ and the "
                         "backup folder by hand before removing the file", EXIT_IO)
    return data


def sha_or_none(path: pathlib.Path) -> str | None:
    """sha256 of a regular file, None when it is absent; a symlink or other non-file is reported as 'not-a-file'."""
    if not os.path.lexists(path):
        return None
    if path.is_symlink() or not path.is_file():
        return "not-a-file"
    return sha256_file(path)


def replace_verified(src: pathlib.Path, target: pathlib.Path, sha: str) -> None:
    """Put the bytes of `src` (which must hash to `sha`) onto `target`: an exclusive-create copy beside it, fsynced and
    verified, then an atomic rename over it. The overwrite of the old file is the whole point of this command and is
    gated by its callers; a leftover `.civml-part` that this call did not make is never touched."""
    part = target.with_name(target.name + PART_SUFFIX)
    with open(part, "xb") as fout:  # exclusive: only after this succeeds is the file ours
        try:
            with open(src, "rb") as fin:
                shutil.copyfileobj(fin, fout)
            fout.flush()
            os.fsync(fout.fileno())
        except BaseException:
            fout.close()
            part.unlink(missing_ok=True)
            raise
    try:
        if sha256_file(part) != sha:
            raise HarnessError(f"the copy of {src.name} does not match the expected sha256; {target} is unchanged", EXIT_REFUSED)
        if target.exists():
            shutil.copymode(target, part)
        os.replace(part, target)
    except BaseException:
        part.unlink(missing_ok=True)
        raise
    if sha256_file(target) != sha:
        raise HarnessError(f"{target} does not read back as the expected sha256 after the write", EXIT_REFUSED)


def swap_target_dir(args: argparse.Namespace) -> pathlib.Path:
    return pathlib.Path(os.path.abspath(mod_root(args))) / SWAP_DIR


def cmd_swap_dll(args: argparse.Namespace) -> int:
    """Swap the installed mod's CvGameCoreDLL.dll and .pdb for another pair, under the owner's standing approval of
    2026-12-03 (for the latitude session), which holds only through this command and `swap-dll-back`. Refuses before writing anything unless: the game is not running, no swap is outstanding, the two
    source files and the two current target files hash to the values named, and the current pair has been backed up
    (a new dated folder under the work folder) and the backup verified. `swap-dll-back` restores from that backup."""
    names = {"dll": SWAP_NAMES[0], "pdb": SWAP_NAMES[1]}
    expect_source = {"dll": args.expect_source_dll, "pdb": args.expect_source_pdb}
    expect_current = {"dll": args.expect_current_dll, "pdb": args.expect_current_pdb}
    sources = {"dll": pathlib.Path(args.source_dll), "pdb": pathlib.Path(args.source_pdb)}
    for label, value in [*(("--expect-source-" + k, v) for k, v in expect_source.items()),
                         *(("--expect-current-" + k, v) for k, v in expect_current.items())]:
        if SHA256_TEXT.fullmatch(value or "") is None:
            raise HarnessError(f"{label} must be 64 lowercase hex digits", EXIT_USAGE)
    work = pathlib.Path(args.work_dir)
    ledger_path = work / SWAP_LEDGER_NAME
    if read_swap_ledger(ledger_path) is not None:
        raise HarnessError(f"a mod-DLL swap is already outstanding ({ledger_path}); run `civ4-test spike swap-dll-back` first",
                         EXIT_REFUSED)
    target_dir = swap_target_dir(args)
    if target_dir.is_symlink() or not target_dir.is_dir():
        raise HarnessError(f"{target_dir} is not a plain folder (is --mod-root the installed mod?)", EXIT_REFUSED)
    targets = {k: target_dir / n for k, n in names.items()}
    problems = []
    for k in names:
        if expect_source[k] == expect_current[k]:
            problems.append(f"the {k}: the expected source and current hashes are equal, so there is nothing to swap")
        got = sha_or_none(sources[k])
        if got != expect_source[k]:
            problems.append(f"source {sources[k]} is {'absent' if got is None else 'sha256 ' + got}, expected {expect_source[k]}")
        got = sha_or_none(targets[k])
        if got != expect_current[k]:
            problems.append(f"current {targets[k]} is {'absent' if got is None else 'sha256 ' + got}, expected {expect_current[k]}")
        if os.path.lexists(targets[k].with_name(targets[k].name + PART_SUFFIX)):  # not ours: refuse before any write
            problems.append(f"{targets[k].name + PART_SUFFIX} is already beside {targets[k]} and was not made by this run; "
                            "it is never touched by this tool")
    if problems:
        for p in problems:
            print(f"spike: STOP: {p}", file=sys.stderr)
        return EXIT_REFUSED
    if game_running():
        print(f"spike: STOP: {running_text()}; not swapping", file=sys.stderr)
        return EXIT_RUNNING
    print(f"spike: swap the mod's game DLL pair in {target_dir}" + (" (DRY RUN: nothing is written)" if args.dry_run else ""))
    for k in names:
        print(f"    {names[k]}: {expect_current[k]} -> {expect_source[k]} (from {sources[k]})")
    print(f"    backup: a new {SWAP_BACKUP_PREFIX}<date> folder under {work}; ledger {ledger_path}; "
          "back again: civ4-test spike swap-dll-back")
    if args.dry_run:
        return EXIT_OK
    if game_running():  # immediately before the first write
        print("spike: the game started meanwhile; not swapping", file=sys.stderr)
        return EXIT_RUNNING
    work.mkdir(parents=True, exist_ok=True)
    day = time.strftime("%Y-%m-%d")
    n = 1
    while True:
        backup = work / (SWAP_BACKUP_PREFIX + day + ("" if n == 1 else f"-{n}"))
        try:
            backup.mkdir()
            break
        except FileExistsError:
            n += 1
    sums = []
    for k, name in names.items():  # the backup of the pair that is installed now, verified before anything is written
        with open(targets[k], "rb") as fin, open(backup / name, "xb") as fout:
            shutil.copyfileobj(fin, fout)
            fout.flush()
            os.fsync(fout.fileno())
        if sha256_file(backup / name) != expect_current[k]:
            raise HarnessError(f"the backup of {targets[k]} does not match the expected sha256 (the file changed while it "
                             f"was copied); nothing was swapped. The partial backup folder {backup} is left", EXIT_REFUSED)
        sums.append(f"{expect_current[k]}  {name}\n")
    (backup / "SHA256SUMS").write_text("".join(sums))
    print(f"spike: backed up and verified the current pair in {backup}")
    ledger = {"schema": 1, "kind": "dll-swap", "created": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "owner": RUN_OWNER,
              "target_dir": str(target_dir), "backup_dir": str(backup),
              "state": "swapping",
              "files": [{"name": names[k], "current_sha256": expect_current[k], "source_sha256": expect_source[k],
                         "source": str(sources[k]), "state": "backed-up"} for k in names]}
    _write_ledger(ledger_path, ledger, create=True)  # before the first write to the mod
    try:
        for entry, k in zip(ledger["files"], names, strict=True):
            if sha_or_none(targets[k]) != expect_current[k]:
                raise HarnessError(f"{targets[k]} changed since the check; stopping", EXIT_REFUSED)
            replace_verified(sources[k], targets[k], expect_source[k])
            entry["state"] = "swapped"
            _write_ledger(ledger_path, ledger)
    except (HarnessError, OSError):
        ledger["state"] = "partial"
        _write_ledger(ledger_path, ledger)
        print(f"spike: PARTIAL SWAP: the swap stopped; the ledger {ledger_path} records which file changed. Restore "
              "with: civ4-test spike swap-dll-back", file=sys.stderr)
        raise
    ledger["state"] = "swapped"
    _write_ledger(ledger_path, ledger)
    print(f"spike: swapped and verified {', '.join(names.values())} in {target_dir}; restore with "
          "`civ4-test spike swap-dll-back` (uninstall refuses until then)")
    return EXIT_OK


def cmd_swap_dll_back(args: argparse.Namespace) -> int:
    """Restore the pair from the backup `swap-dll` made, and verify. A file that is neither the swapped-in bytes nor the
    backed-up ones is not ours: nothing is written and the command stops. The ledger is removed (its final record is kept
    in the backup folder) only once both files read back as the backup."""
    work = pathlib.Path(args.work_dir)
    ledger_path = work / SWAP_LEDGER_NAME
    ledger = read_swap_ledger(ledger_path)
    if ledger is None:
        print(f"spike: STOP: no swap is outstanding ({ledger_path})", file=sys.stderr)
        return EXIT_REFUSED
    target_dir, backup = pathlib.Path(ledger["target_dir"]), pathlib.Path(ledger["backup_dir"])
    todo, problems = [], []
    for entry in ledger["files"]:
        name = entry["name"]
        saved = backup / name
        if sha_or_none(saved) != entry["current_sha256"]:
            problems.append(f"the backup {saved} is missing or does not match its recorded sha256 {entry['current_sha256']}")
            continue
        now = sha_or_none(target_dir / name)
        if now == entry["current_sha256"]:
            print(f"    {name}: already the original")
        elif now in (entry["source_sha256"], None):
            todo.append((name, saved, entry["current_sha256"]))
        else:
            problems.append(f"{target_dir / name} is neither the swapped-in file nor the backed-up one (sha256 {now}); "
                            "not touching it")
    if problems:
        for p in problems:
            print(f"spike: STOP: {p}", file=sys.stderr)
        return EXIT_REFUSED
    if game_running():
        print(f"spike: STOP: {running_text()}; not restoring", file=sys.stderr)
        return EXIT_RUNNING
    print(f"spike: restore {', '.join(n for n, _s, _h in todo) or 'nothing (both already original)'} in {target_dir} from "
          f"{backup}" + (" (DRY RUN: nothing is written)" if args.dry_run else ""))
    if args.dry_run:
        return EXIT_OK
    if game_running():
        print("spike: the game started meanwhile; not restoring", file=sys.stderr)
        return EXIT_RUNNING
    for name, saved, sha in todo:
        replace_verified(saved, target_dir / name, sha)
    for entry in ledger["files"]:
        if sha_or_none(target_dir / entry["name"]) != entry["current_sha256"]:
            raise HarnessError(f"{target_dir / entry['name']} does not read back as the original", EXIT_REFUSED)
    ledger["state"] = "restored"
    record = backup / "swap-record.json"
    # the final record stays beside the backup; the ledger itself goes. Atomic and re-runnable: a run that stopped between
    # writing the record and removing the ledger must be able to finish on the next call, not fail on the record
    blob = (json.dumps(ledger, indent=2) + "\n").encode()
    if record.exists():
        atomic_write(record, blob)
    else:
        with open(record, "xb") as fh:
            fh.write(blob)
            fh.flush()
            os.fsync(fh.fileno())
    ledger_path.unlink()
    _OWNED_LEDGERS.discard(str(ledger_path))
    print(f"spike: restored and verified {', '.join(e['name'] for e in ledger['files'])}; record kept at {record}")
    return EXIT_OK

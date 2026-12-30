"""Ledgered placement of run-scoped files (CEF-007 item 11).

What the harness still places itself is run-scoped: the size probe map script ``make-save --probe-size`` puts into the installed mod's
``PrivateMaps/`` for one run, and the other probe map scripts. It goes through the per-file ledger: each file written to the ledger as
"creating" before its copy, copied under a temporary name with an exclusive create, verified, linked into place with no replace
(``saves.link_no_replace``), and removed again by ``uninstall`` only while its hash matches: an installed file only while its sha256
matches, a temporary copy always when this tool created it, a file that was in the way never, then the folders it created once empty.
Everything else a run needs in the game folder is the manager's (``civ4-test profile``); this module reads no ledger of an earlier
harness's install. ``log_files`` lists the loader's session logs for the tools that read them. Standard library only.
"""

from __future__ import annotations

import json
import os
import pathlib
import shutil
import sys
import time
import uuid
from collections.abc import Callable, Collection

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))  # python3 -I does not add the script folder
from common import EXIT_IO, EXIT_OK, HarnessError, atomic_write  # noqa: E402
from saves import PART_SUFFIX, link_no_replace, sha256_file  # noqa: E402

EXIT_REFUSED, EXIT_LEFTOVER = 4, 13
Files = list[tuple[str, pathlib.Path, str]]  # (sha256, source file, path under the placement root)
# The loader's folder in the game folder (HOST-004 item 1); its session logs are civ4ml-<shim>-<UTC start>-<pid>.log.
LOADER_DIR = "civ4ml"
LOG_GLOB = "civ4ml-*.log"


# Which ledgers THIS invocation created. A cleanup (make-save's, probe-load's) uninstalls a ledger only when it is in
# here and still carries RUN_OWNER: a ledger that appeared from another session between the preflight and the install
# (install() then refuses) is not ours and is never uninstalled by us. `civ4-test spike uninstall`, run by hand, is the one
# command that acts on whatever ledger is there.
RUN_OWNER = uuid.uuid4().hex


_OWNED_LEDGERS: set[str] = set()


def ledger_is_ours(path: pathlib.Path) -> bool:
    """True only when this invocation created the ledger at `path` (and it is still there with our owner token). A
    ledger this process left half-written (a failed first write) is ours too: nothing else wrote it."""
    if str(path) not in _OWNED_LEDGERS:
        return False
    try:
        data = json.loads(path.read_text())
    except FileNotFoundError:
        return False
    except (OSError, ValueError):
        return True
    return isinstance(data, dict) and data.get("owner") == RUN_OWNER


def _write_ledger(path: pathlib.Path, data: dict, create: bool = False) -> None:
    """Write the ledger. `create` is the first write: an exclusive create (it never replaces a ledger another session
    made) that records, before anything is written, that this invocation owns the file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    blob = (json.dumps(data, indent=2) + "\n").encode()
    if create:
        try:
            fh = open(path, "xb")
        except FileExistsError:
            raise HarnessError(f"a placement ledger already exists ({path}); run `civ4-test spike uninstall --ledger {path}` first",
                             EXIT_REFUSED) from None
        _OWNED_LEDGERS.add(str(path))
        with fh:
            fh.write(blob)
            fh.flush()
            os.fsync(fh.fileno())
    elif path.exists():
        atomic_write(path, blob)
    else:
        with open(path, "xb") as fh:
            fh.write(blob)
            fh.flush()
            os.fsync(fh.fileno())


def read_ledger(path: pathlib.Path) -> dict | None:
    """The placement ledger, or None when there is none. An empty or garbled file, or JSON of the wrong shape, is an
    error that says what it means (an empty ledger is what a kill between its creation and its first write leaves:
    nothing had been copied)."""
    try:
        text = path.read_text()
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise HarnessError(f"cannot read the placement ledger {path}: {exc}", EXIT_IO) from exc
    if not text.strip():
        raise HarnessError(f"the placement ledger {path} is empty: the install was stopped before it wrote anything, so "
                         "nothing was copied. Check the game folder for files this tool placed (none are expected), "
                         "then remove the ledger file by hand", EXIT_IO)
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise HarnessError(f"cannot read the placement ledger {path}: {exc}. Check the game folder by hand before "
                         "removing the file", EXIT_IO) from exc
    files = data.get("files") if isinstance(data, dict) else None
    if (not isinstance(data, dict) or not isinstance(data.get("game_dir"), str) or not isinstance(files, list)
            or not all(isinstance(e, dict) and isinstance(e.get("path"), str) for e in files)):
        raise HarnessError(f"the placement ledger {path} is not a placement ledger (it needs a game_dir and a list of "
                         "files, each with a path); check the game folder by hand before removing the file", EXIT_IO)
    return data


def install(files: Files, game_dir: pathlib.Path, ledger_path: pathlib.Path, purpose: str,
            log: Callable[[str], None], pyc_siblings: Collection[str] = ()) -> None:
    """Copy `files` into the folder `game_dir` (today the installed mod's PrivateMaps, for the probe map scripts).

    Refuses on a ledger, a file in the way or a source hash mismatch. Writes the ledger, every file as "creating",
    before the first copy. Each file is copied to `<dest>.civml-part` (exclusive create), fsynced and verified, then
    linked onto its real name with no replace (a file that appeared there meanwhile is never overwritten) and marked
    "installed". A failed copy therefore never leaves a partial file under the real name, and whatever was started is
    in the ledger for uninstall. `pyc_siblings` names the destinations that are map scripts the game compiles beside
    themselves, recorded per file, so uninstall also removes a `.pyc` or `.pyo` the game wrote for them; the caller
    has checked that none was there.
    """
    if ledger_path.exists():
        raise HarnessError(f"a placement ledger already exists ({ledger_path}); run `civ4-test spike uninstall --ledger {ledger_path}` first",
                         EXIT_REFUSED)
    for sha, src, dest in files:
        if src.is_symlink() or not src.is_file() or sha256_file(src) != sha:
            raise HarnessError(f"staged file {src} does not match MANIFEST.sha256 (or, for a file the caller named, the "
                             "sha256 recorded when it was read)", EXIT_REFUSED)
        part = game_dir / (dest + PART_SUFFIX)
        if os.path.lexists(part):
            raise HarnessError(f"refusing to install: {dest + PART_SUFFIX} is in the game folder and was not made by "
                             "this run (left by an earlier one?); it is never removed by this tool", EXIT_REFUSED)
        if os.path.lexists(game_dir / dest):
            raise HarnessError(f"refusing to install: {dest} is already there and was not placed by this run; it is never "
                             "overwritten", EXIT_REFUSED)
        for parent in pathlib.PurePosixPath(dest).parents:
            here = game_dir / parent
            if str(parent) != "." and os.path.lexists(here) and (here.is_symlink() or not here.is_dir()):
                raise HarnessError(f"refusing to install: {parent} in the game folder is not a plain folder (a link or a "
                                 "file); nothing is placed through it", EXIT_REFUSED)
    dirs: list[str] = []
    for _sha, _src, dest in files:
        for parent in reversed(pathlib.PurePosixPath(dest).parents):
            p = str(parent)
            if p != "." and p not in dirs and not os.path.lexists(game_dir / p):
                dirs.append(p)
    entries = [{"path": dest, "sha256": sha, "state": "creating", "tmp": dest + PART_SUFFIX, "tmp_created": False,
                **({"pyc_siblings": True} if dest in pyc_siblings else {})}
               for sha, _src, dest in files]
    ledger = {"schema": 2, "created": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "purpose": purpose,
              "owner": RUN_OWNER, "game_dir": str(game_dir), "state": "installing", "dirs": dirs, "files": entries}
    _write_ledger(ledger_path, ledger, create=True)
    made: list[str] = []
    for d in dirs:
        try:
            (game_dir / d).mkdir()
        except FileExistsError:  # appeared since the check: not ours, so it must not stay in the ledger's list
            ledger["dirs"] = made
            ledger["foreign_dirs"] = [d]  # uninstall never removes it, even if it is empty
            _write_ledger(ledger_path, ledger)
            raise HarnessError(f"{d} appeared in the game folder during the install; it was left alone and nothing "
                             "was copied", EXIT_REFUSED) from None
        made.append(d)
    for entry, (sha, src, dest) in zip(entries, files, strict=True):
        tmp, final = game_dir / entry["tmp"], game_dir / dest
        if os.path.lexists(final):  # in the way since the check above: never ours, never removed
            entry["state"] = "preexisting"
            _write_ledger(ledger_path, ledger)
            raise HarnessError(f"{dest} appeared in the game folder during the install; it was not overwritten",
                             EXIT_REFUSED)
        with open(tmp, "xb") as fout:  # exclusive create: only after it succeeds is the file ours to remove
            entry["tmp_created"] = True
            _write_ledger(ledger_path, ledger)
            with open(src, "rb") as fin:
                shutil.copyfileobj(fin, fout)
            fout.flush()
            os.fsync(fout.fileno())
        if sha256_file(tmp) != sha:
            raise HarnessError(f"the copy of {dest} does not match its checksum (left as {tmp.name} for uninstall)",
                             EXIT_REFUSED)
        try:
            link_no_replace(tmp, final)  # no replace: fails if anything is there
        except FileExistsError:
            tmp.unlink()
            entry["state"] = "preexisting"  # whatever is there is not ours, even with identical bytes: never removed
            _write_ledger(ledger_path, ledger)
            raise HarnessError(f"{dest} appeared in the game folder during the install; it was not overwritten",
                             EXIT_REFUSED) from None
        tmp.unlink()
        entry["state"] = "installed"
        _write_ledger(ledger_path, ledger)
    ledger["state"] = "installed"
    _write_ledger(ledger_path, ledger)
    log(f"installed {len(files)} file(s) into {game_dir}: " + ", ".join(d for _s, _r, d in files))


def log_files(game_dir: pathlib.Path) -> list[pathlib.Path]:
    """The loader's session logs in the game folder: civ4ml/civ4ml-*.log (regular files only), oldest first.

    Only the game folder's civ4ml/ is read, never written."""
    d = game_dir / LOADER_DIR
    if not d.is_dir() or d.is_symlink():
        return []
    return [p for p in sorted(d.glob(LOG_GLOB)) if p.is_file() and not p.is_symlink()]


def uninstall(ledger_path: pathlib.Path, log: Callable[[str], None]) -> int:
    """Remove the ledger's files: an "installed" one only while its hash matches; a "creating" one's temporary copy
    always (it is ours by name), and its real name only when it holds exactly our bytes. Then the folders the install
    created, once empty. Keeps the ledger (exit 13) for anything it had to leave."""
    ledger = read_ledger(ledger_path)
    if ledger is None:
        log("uninstall: no placement ledger; nothing was placed by this tool")
        return EXIT_OK
    game_dir = pathlib.Path(ledger["game_dir"])
    ledger["state"] = "uninstalling"   # written before the first removal: a stop part-way leaves a ledger that no longer claims "installed"
    _write_ledger(ledger_path, ledger)
    left = []
    for entry in ledger["files"]:
        tmp = game_dir / entry["tmp"] if entry.get("tmp") else None
        if tmp is not None and os.path.lexists(tmp) and not tmp.is_dir():
            if entry.get("tmp_created"):
                tmp.unlink()
                log(f"uninstall: removed the unfinished copy {entry['tmp']}")
            else:  # the exclusive create never succeeded: the file there is not ours
                log(f"uninstall: LEFT {entry['tmp']}: this tool did not create it")
        p = game_dir / entry["path"]
        if entry.get("state") == "preexisting":  # in the way before our link: not ours, whatever its bytes
            log(f"uninstall: LEFT {entry['path']}: it was in the game folder before this tool linked its copy "
                "(never removed, whatever its bytes)")
            left.append(entry)
            continue
        if not os.path.lexists(p):
            log(f"uninstall: {entry['path']} {'never placed' if entry.get('state') == 'creating' else 'already gone'}")
            continue
        if p.is_symlink() or not p.is_file() or sha256_file(p) != entry["sha256"]:
            why = ("not the bytes this tool wrote" if entry.get("state") == "creating"
                   else "changed since it was placed (not ours any more)")
            log(f"uninstall: LEFT {entry['path']}: {why}")
            left.append(entry)
            continue
        p.unlink()
        log(f"uninstall: removed {entry['path']}")
        if entry.get("pyc_siblings"):
            for ext in (".pyc", ".pyo"):
                q = p.with_suffix(ext)
                if q.is_file() and not q.is_symlink():
                    q.unlink()
                    log(f"uninstall: removed {q.name} (compiled by the game from our script)")
    dirs_made = ledger.get("dirs", [])   # `foreign_dirs` (appeared during the placement) are never in this list: not ours, whatever they hold
    for d in [game_dir / rel for rel in reversed(dirs_made)]:
        try:
            d.rmdir()
            log(f"uninstall: removed folder {d.relative_to(game_dir)}")
        except FileNotFoundError:
            pass
        except OSError:
            log(f"uninstall: LEFT folder {d.relative_to(game_dir)} (not empty)")
    remaining_dirs = [rel for rel in dirs_made if (game_dir / rel).exists()]
    if left or remaining_dirs:
        ledger["files"], ledger["dirs"], ledger["state"] = left, remaining_dirs, "partial"
        _write_ledger(ledger_path, ledger)
        log(f"uninstall: the ledger is kept at {ledger_path} for what is left")
        return EXIT_LEFTOVER
    ledger["files"], ledger["dirs"], ledger["state"] = [], [], "uninstalled"   # the final state, on disk before the file goes
    _write_ledger(ledger_path, ledger)
    ledger_path.unlink()
    _OWNED_LEDGERS.discard(str(ledger_path))
    log("uninstall: done; the game folder is as it was")
    return EXIT_OK



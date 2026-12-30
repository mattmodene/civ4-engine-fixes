"""Backup and restore of the profile's quick-save slot (owner decision 2026-12-08, "S5 quick slot: Allow").

``civ4-test spike quick-slot backup  --run-dir DIR [--profile-dir PROFILE]``
``civ4-test spike quick-slot restore --run-dir DIR [--profile-dir PROFILE] [--dry-run]``
``civ4-test spike quick-slot place   --run-dir DIR --save FILE [--name NAME] [--profile-dir PROFILE] [--work-dir DIR]``

A run that tests quick-save and quick-load writes the owner's quick slot, ``Saves/single/quick/`` in the game's profile folder
(``My Games/Beyond the Sword``; PROFILE defaults to the Steam copy's, resolved as ``launch-hold`` resolves it, and
``--profile-dir`` names another, a GOG one for example). The slot may hold the owner's own quick save, so a run is allowed to
use it only with a ledgered, hash-checked backup and a guaranteed restore (AGENTS.md, "AgentRepl write mode"). This is that
backup and that restore.

``backup`` hashes every file under the slot and copies each into ``DIR/quick-backup/`` (verified byte for byte), then writes
``DIR/quick-slot-ledger.json`` (the only thing it writes besides the copies; never over an existing one). An empty slot, or one
whose folder does not exist, is recorded as such and works the same way. It reads the profile and writes nothing there.

``restore`` makes the slot match the ledger again, touching only the slot's own folder:

* a file in the slot that is not in the ledger (it appeared after the backup) is removed, and so is a folder that is not in
  the ledger once it is empty;
* a ledgered file that is missing, or whose bytes changed, is put back from the backup (written under a temporary name in the
  slot, verified, then moved into place; an existing file is replaced only by a verified copy);
* when the slot's folder did not exist at backup time and is empty afterwards, it is removed;
* then every hash is checked against the ledger. ``restore`` can be run again: it repeats nothing that is already right.

Before it changes anything, ``restore`` checks that the backup copies still have their ledgered hashes (a damaged backup
refuses, and the slot is left as it is). With ``--dry-run`` it prints what it would do and writes nothing.

``place`` copies one save a run made and ledgered (make-save's record under ``<work>/spike-saves``, path and sha256 both matching; a
``.CivBeyondSwordSave``, no link followed, never the slot's own content) into the slot as NAME (a plain file name; ``--name``, else
``CIV4_QUICK_SLOT_NAME`` or ``[quick_slot] name`` in ``local.ini``; the quick save's real name is unobserved until S5 step 2). It refuses
without a valid ``backup`` ledger of this run and profile (the owner's slot is backed up first, CEF-005 item 18). The game check is made
again, last, after the ledger write and immediately before the first byte goes into the slot; the placement is ledgered in
``DIR/quick-slot-placed.json`` (``pending``; a second placement of a name keeps the first entry's ``prior_sha256``) before the first byte is
copied, copied through a temporary name and an atomic rename, hash-checked (``verified``). The source's make-save record must carry this
run's id when the run folder has a ``run.json`` (a record with no ``run`` refuses). An existing file of that name is replaced (``restore``
puts the owner's back from the backup) only when the backup ledger holds it or this run placed it: a file that appeared after the backup
refuses (exit 4). A stale ``.civml-part`` refuses and is left alone (only a part this copy created is ever removed). ``restore`` removes or replaces a placed file like any file that appeared after the
backup, and reports it as placed.

All three commands refuse while a Civ4 game runs (exit 3), refuse a symbolic link or any non-regular file anywhere in the slot or
among the folders ``Saves``, ``single`` and ``quick`` themselves (exit 4), and never read, write or remove anything outside
``Saves/single/quick/`` of the profile (and, for the backup, the run folder).

Exit codes: 0 done (restore: every hash verified; place: placed and verified); 1 restore finished but the verification failed; 2 usage error; 3 a game is
running; 4 refused (a link, a missing, damaged or foreign ledger, an existing ledger or backup, a changed slot during the
backup; place: no backup ledger, an unledgered or wrongly named source, a bad name); 5 a file could not be read or written.
"""

from __future__ import annotations

import argparse
import dataclasses
import datetime
import json
import os
import pathlib
import stat
import sys
from collections.abc import Callable

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))  # python3 -I does not add the script folder

import config  # noqa: E402
from saves import SAVE_EXT, read_record, record_path, sha256_file  # noqa: E402 - the one implementation

EXIT_OK, EXIT_FAILED, EXIT_USAGE, EXIT_RUNNING, EXIT_REFUSED, EXIT_IO = 0, 1, 2, 3, 4, 5

SCHEMA = "civ4-quick-slot-ledger"
VERSION = 1
LEDGER_NAME = "quick-slot-ledger.json"
BACKUP_DIR = "quick-backup"
PLACED_NAME = "quick-slot-placed.json"   # `place`'s ledger, in the run folder
PLACED_SCHEMA = "civ4-quick-slot-placed"
QUICK_REL = ("Saves", "single", "quick")
PART = ".civml-part"


class QuickError(Exception):
    def __init__(self, message: str, code: int = EXIT_REFUSED):
        super().__init__(message)
        self.code = code


class GameRunning(Exception):
    """The game check found a running game immediately before a write."""


@dataclasses.dataclass
class Tree:
    """What a scan of the slot found: `files` is relative path -> (sha256, size); `dirs` the relative folders."""
    exists: bool
    files: dict[str, tuple[str, int]]
    dirs: set[str]


def quick_dir(profile: pathlib.Path) -> pathlib.Path:
    return profile.joinpath(*QUICK_REL)


def check_chain(profile: pathlib.Path) -> None:
    """`Saves`, `single` and `quick`, where they exist, are real folders: no link below the profile folder itself (the profile
    folder is reached through the prefix's own Documents link and is not judged)."""
    here = profile
    for part in QUICK_REL:
        here = here / part
        if os.path.islink(here):
            raise QuickError(f"{here} is a symbolic link; refusing (nothing is followed)")
        if os.path.lexists(here) and not here.is_dir():
            raise QuickError(f"{here} is not a folder; refusing")


def scan(quick: pathlib.Path) -> Tree:
    """Every file and folder under `quick`, hashed. A symbolic link or a file that is not a regular file refuses."""
    if not os.path.lexists(quick):
        return Tree(False, {}, set())
    files: dict[str, tuple[str, int]] = {}
    dirs: set[str] = set()

    def walk(directory: pathlib.Path, prefix: str) -> None:
        try:
            with os.scandir(directory) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError as exc:
            raise QuickError(f"cannot list {directory}: {exc.strerror or exc}", EXIT_IO) from exc
        for e in entries:
            rel = prefix + e.name
            if e.is_symlink():
                raise QuickError(f"{directory / e.name} is a symbolic link; refusing (nothing is followed)")
            if e.is_dir(follow_symlinks=False):
                dirs.add(rel)
                walk(directory / e.name, rel + "/")
            elif e.is_file(follow_symlinks=False):
                try:
                    files[rel] = (sha256_file(directory / e.name), e.stat(follow_symlinks=False).st_size)
                except OSError as exc:
                    raise QuickError(f"cannot read {directory / e.name}: {exc.strerror or exc}", EXIT_IO) from exc
            else:
                raise QuickError(f"{directory / e.name} is not a regular file or folder; refusing")

    walk(quick, "")
    return Tree(True, files, dirs)


def valid_rel(rel: object) -> bool:
    """A ledger path is relative, uses `/` and holds no empty, `.` or `..` part, no backslash and no NUL."""
    if not isinstance(rel, str) or not rel or "\\" in rel or "\0" in rel or rel.startswith("/"):
        return False
    return all(part not in ("", ".", "..") for part in rel.split("/"))


def inside(path: pathlib.Path, root: pathlib.Path) -> bool:
    real, base = pathlib.Path(os.path.realpath(path)), pathlib.Path(os.path.realpath(root))
    return real == base or base in real.parents


def linked_below(root: pathlib.Path, path: pathlib.Path) -> bool:
    """Whether `path` or any folder between `root` (not judged) and it is a symbolic link."""
    here = path
    while here != root and root in here.parents:
        if os.path.islink(here):
            return True
        here = here.parent
    return False


def write_new(path: pathlib.Path, data: bytes) -> None:
    """Whole content or nothing, never over an existing file: a temporary file, then a hard link."""
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        with open(tmp, "xb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.link(tmp, path)
    except FileExistsError:
        raise QuickError(f"{path} exists; it is never overwritten") from None
    except OSError as exc:
        raise QuickError(f"cannot write {path}: {exc.strerror or exc}", EXIT_IO) from exc
    finally:
        try:
            tmp.unlink()
        except FileNotFoundError:
            pass


def copy_verified(src: pathlib.Path, dest: pathlib.Path, sha: str, replace: bool) -> None:
    """Copy `src` to `dest` through `<dest>.civml-part` (exclusive create, fsync, hash check). `replace` allows an existing
    `dest` to be replaced by the verified copy; otherwise an existing `dest` refuses. The part file is removed only when THIS call created it:
    a `.civml-part` that was already there (a stale one, or a planted one) refuses and is left exactly as it was."""
    part = dest.with_name(dest.name + PART)
    created = False
    try:
        with open(src, "rb") as fin:
            try:
                fout = open(part, "xb")
            except FileExistsError:
                raise QuickError(f"{part} already exists (not made by this copy); left as it is, nothing copied. "
                                 "Remove it by hand once you know what it is") from None
            created = True
            with fout:
                for chunk in iter(lambda: fin.read(1 << 20), b""):
                    fout.write(chunk)
                fout.flush()
                os.fsync(fout.fileno())
        if sha256_file(part) != sha:
            raise QuickError(f"the copy of {src.name} does not match its sha256; not used")
        if replace:
            os.replace(part, dest)
        else:
            os.link(part, dest)
    except FileExistsError:
        raise QuickError(f"{dest} appeared during the copy; not overwritten") from None
    except OSError as exc:
        raise QuickError(f"cannot copy {src} to {dest}: {exc.strerror or exc}", EXIT_IO) from exc
    finally:
        if created:
            try:
                part.unlink()
            except FileNotFoundError:
                pass


def utc_now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ------------------------------------------------------------------------------------------------ backup

def backup(profile: pathlib.Path, run_dir: pathlib.Path, say: Callable[[str], None] = print) -> int:
    quick = quick_dir(profile)
    ledger = run_dir / LEDGER_NAME
    store = run_dir / BACKUP_DIR
    if inside(run_dir, profile):
        raise QuickError(f"--run-dir {run_dir} is inside the profile folder; the backup goes outside it")
    if os.path.lexists(ledger):
        raise QuickError(f"{ledger} exists; a quick-slot ledger is never overwritten (use a new run folder, or restore first)")
    if os.path.lexists(store):
        raise QuickError(f"{store} exists; a backup is never overwritten")
    check_chain(profile)
    before = scan(quick)
    try:
        run_dir.mkdir(parents=True, exist_ok=True)
        store.mkdir()
        for rel in sorted(before.dirs):
            (store / rel).mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise QuickError(f"cannot prepare {store}: {exc.strerror or exc}", EXIT_IO) from exc
    for rel, (sha, _size) in sorted(before.files.items()):
        copy_verified(quick / rel, store / rel, sha, replace=False)
    after = scan(quick)
    if after.files != before.files or after.dirs != before.dirs or after.exists != before.exists:
        raise QuickError("the quick slot changed while it was being backed up; nothing recorded (is the game running?)")
    state = "absent" if not before.exists else ("empty" if not before.files and not before.dirs else "files")
    doc = {"schema": SCHEMA, "version": VERSION, "created": utc_now(), "quick_dir": str(quick), "state": state,
           "dirs": sorted(before.dirs),
           "files": [{"path": rel, "sha256": sha, "size": size} for rel, (sha, size) in sorted(before.files.items())]}
    write_new(ledger, (json.dumps(doc, indent=1, sort_keys=True) + "\n").encode("utf-8"))
    say(f"quick-slot: backup done: slot {state} ({len(before.files)} file(s)); ledger {ledger}")
    for rel, (sha, size) in sorted(before.files.items()):
        say(f"quick-slot:   {rel} {size} bytes sha256 {sha}")
    return EXIT_OK


# ------------------------------------------------------------------------------------------------ restore

@dataclasses.dataclass
class Ledger:
    quick_dir: str
    state: str
    dirs: list[str]
    files: dict[str, tuple[str, int]]


def read_ledger(path: pathlib.Path) -> Ledger:
    if os.path.islink(path) or not path.is_file():
        raise QuickError(f"{path} is missing or not a regular file; there is nothing to restore from")
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise QuickError(f"{path} is unreadable: {exc}") from exc
    try:
        if doc["schema"] != SCHEMA or doc["version"] != VERSION or doc["state"] not in ("absent", "empty", "files"):
            raise ValueError("schema, version or state")
        dirs = doc["dirs"]
        files = {e["path"]: (e["sha256"], int(e["size"])) for e in doc["files"]}
        qd = doc["quick_dir"]
        if not isinstance(qd, str) or not isinstance(dirs, list):
            raise ValueError("shape")
        if not all(valid_rel(p) for p in [*dirs, *files]):
            raise ValueError("a path in the ledger is not a plain relative path")
        if not all(isinstance(s, str) and len(s) == 64 and set(s) <= set("0123456789abcdef") for s, _n in files.values()):
            raise ValueError("a sha256 in the ledger is not 64 hex digits")
        if (doc["state"] == "files") != bool(files or dirs):
            raise ValueError("state disagrees with the entries")
    except (KeyError, TypeError, ValueError) as exc:
        raise QuickError(f"{path} is not a valid quick-slot ledger ({exc})") from exc
    return Ledger(qd, doc["state"], [str(d) for d in dirs], files)


def checked_backup(profile: pathlib.Path, run_dir: pathlib.Path) -> Ledger:
    """The run's backup ledger, read and checked against the profile and the backup copies (shared by `restore` and `place`): it is
    this profile's, the run folder is outside the profile, and every ledgered file still has its backup copy with its ledgered hash.
    Anything else refuses before the slot is touched."""
    quick = quick_dir(profile)
    led = read_ledger(run_dir / LEDGER_NAME)
    if led.quick_dir != str(quick):
        raise QuickError(f"the ledger is for {led.quick_dir}, not {quick}; refusing (another profile?)")
    store = run_dir / BACKUP_DIR
    if inside(run_dir, profile):   # the backup must not sit in what restore removes (backup refuses this too)
        raise QuickError(f"--run-dir {run_dir} is inside the profile folder; the ledger and backup must be outside it")
    if os.path.islink(store) or (led.files and not store.is_dir()):
        raise QuickError(f"{store} is missing or a link; the backup is gone")
    for rel, (sha, _size) in sorted(led.files.items()):
        copy = store / rel
        try:
            ok = not linked_below(run_dir, copy) and copy.is_file() and sha256_file(copy) == sha
        except OSError as exc:
            raise QuickError(f"cannot read the backup of {rel}: {exc.strerror or exc}", EXIT_IO) from exc
        if not ok:
            raise QuickError(f"the backup of {rel} is missing, a link or no longer has its ledgered sha256; the slot is untouched")
    return led


def restore(profile: pathlib.Path, run_dir: pathlib.Path, dry_run: bool = False, say: Callable[[str], None] = print) -> int:
    quick = quick_dir(profile)
    led = checked_backup(profile, run_dir)
    store = run_dir / BACKUP_DIR
    check_chain(profile)
    now = scan(quick)
    extras = sorted(set(now.files) - set(led.files))
    changed = sorted(r for r in led.files if r in now.files and now.files[r][0] != led.files[r][0])
    missing = sorted(set(led.files) - set(now.files))
    extra_dirs = sorted(now.dirs - set(led.dirs), key=lambda d: -d.count("/"))
    placed = read_placed(run_dir, say)
    note = lambda r: " (placed by quick-slot place)" if r in placed else ""  # noqa: E731
    for line in ([f"remove   {r}{note(r)}" for r in extras] + [f"replace  {r}{note(r)}" for r in changed]
                 + [f"restore  {r}" for r in missing] + [f"rmdir    {d}" for d in extra_dirs]):
        say(f"quick-slot: {'would ' if dry_run else ''}{line}")
    if dry_run:
        say("quick-slot: dry run; nothing written")
        return EXIT_OK
    try:   # what the run left goes first, so a file where the ledger has a folder (or the reverse) cannot block the put-back
        for rel in extras:
            os.unlink(quick / rel)
        for d in extra_dirs:
            os.rmdir(quick / d)
    except OSError as exc:
        raise QuickError(f"cannot remove a file the run left: {exc.strerror or exc}", EXIT_IO) from exc
    if (missing or changed or led.dirs) and not now.exists:
        parent = quick.parent
        if not parent.is_dir():
            raise QuickError(f"{parent} does not exist; not creating folders outside the quick slot")
        try:
            quick.mkdir()
        except OSError as exc:
            raise QuickError(f"cannot create {quick}: {exc.strerror or exc}", EXIT_IO) from exc
    try:
        for d in sorted(led.dirs, key=lambda d: d.count("/")):
            (quick / d).mkdir(exist_ok=True)
    except OSError as exc:
        raise QuickError(f"cannot create a folder in {quick}: {exc.strerror or exc}", EXIT_IO) from exc
    for rel in missing:
        copy_verified(store / rel, quick / rel, led.files[rel][0], replace=False)
    for rel in changed:
        copy_verified(store / rel, quick / rel, led.files[rel][0], replace=True)
    try:
        if led.state == "absent" and os.path.lexists(quick):
            os.rmdir(quick)     # the slot's folder did not exist at backup time, and holds nothing now
    except OSError as exc:
        raise QuickError(f"cannot remove a file the run left: {exc.strerror or exc}", EXIT_IO) from exc
    final = scan(quick)
    problems = []
    if final.files != led.files:
        problems += [f"{r}: not as ledgered" for r in sorted(set(final.files) ^ set(led.files))]
        problems += [f"{r}: sha256 differs" for r in sorted(set(final.files) & set(led.files)) if final.files[r][0] != led.files[r][0]]
    if led.state == "absent" and final.exists:
        problems.append("the slot's folder still exists")
    if problems:
        for p in problems:
            say(f"quick-slot: VERIFY FAILED: {p}")
        return EXIT_FAILED
    say(f"quick-slot: restored: removed {len(extras)} file(s), put back {len(missing)}, replaced {len(changed)}"
        + (f" ({len([r for r in [*extras, *changed] if r in placed])} of them placed by `place`)" if placed else "")
        + f"; {len(led.files)} file(s) verified against the ledger (state {led.state})")
    return EXIT_OK


# ------------------------------------------------------------------------------------------------ place

def valid_slot_name(name: object) -> bool:
    """A file name inside the slot: one plain component (no separator, no NUL, not `.`/`..`, not hidden, not a temporary-copy name)."""
    return (isinstance(name, str) and bool(name) and "/" not in name and "\\" not in name and "\0" not in name
            and not name.startswith(".") and not name.endswith(PART) and name == name.strip() and len(name) <= 200)


def read_placed(run_dir: pathlib.Path, say: Callable[[str], None] = print) -> dict[str, dict]:
    """The placements `place` ledgered in this run folder, by file name in the slot. A missing ledger is no placements; an unreadable
    one is reported and ignored, because `restore` must work without it (it removes whatever is not in the backup ledger anyway)."""
    path = run_dir / PLACED_NAME
    if not os.path.lexists(path):
        return {}
    try:
        if os.path.islink(path) or not path.is_file():
            raise ValueError("not a regular file")
        doc = json.loads(path.read_text(encoding="utf-8"))
        if doc["schema"] != PLACED_SCHEMA or doc["version"] != VERSION:
            raise ValueError("schema or version")
        return {e["name"]: e for e in doc["placed"] if valid_slot_name(e["name"])}
    except (OSError, ValueError, KeyError, TypeError) as exc:
        say(f"quick-slot: note: {path} is unreadable ({exc}); the restore does not depend on it")
        return {}


def write_placed(run_dir: pathlib.Path, entries: dict[str, dict]) -> None:
    """The placement ledger, rewritten whole through a temporary file and an atomic rename (it is this command's own file)."""
    path = run_dir / PLACED_NAME
    doc = {"schema": PLACED_SCHEMA, "version": VERSION, "placed": [entries[n] for n in sorted(entries)]}
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        with open(tmp, "wb") as fh:
            fh.write((json.dumps(doc, indent=1, sort_keys=True) + "\n").encode("utf-8"))
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except OSError as exc:
        raise QuickError(f"cannot write {path}: {exc.strerror or exc}", EXIT_IO) from exc


def run_id_of(run_dir: pathlib.Path) -> str | None:
    """The run's id from its `run.json`, when the folder has a readable one (a profile run); None otherwise."""
    try:
        rid = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))["run_id"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return rid if isinstance(rid, str) else None


def check_source(save: pathlib.Path, profile: pathlib.Path, run_dir: pathlib.Path, work: pathlib.Path) -> tuple[str, int]:
    """Whether `save` may be copied into the slot: a regular `.CivBeyondSwordSave` file (nothing followed through a link) that a run made
    and ledgered (make-save's record, path and sha256), and that still has its ledgered hash. A save of the owner's has no record of ours
    and is refused as unledgered, wherever it lies; the quick slot itself is never a source. When the run folder has a `run.json` with a run
    id, the record's `run` must equal it and a record with no `run` refuses (both writers of the record stamp it); only a run folder with no
    `run.json` (a spike run outside the profile flow) has nothing to compare. Returns (sha256, size).

    Not judged, by design (as `check_chain` says of the profile folder): the profile and output-root folders themselves may be reached
    through a link. The anchor test is on the path as given (`save.parents`, a string test, nothing resolved), and `linked_below` then
    refuses a link between the anchor and the file."""
    if not save.name.endswith(SAVE_EXT) or save.name == SAVE_EXT:
        raise QuickError(f"{save.name} does not end in {SAVE_EXT}; only a save is placed")
    try:
        st = os.lstat(save)
    except OSError as exc:
        raise QuickError(f"cannot read {save}: {exc.strerror or exc}") from exc
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
        raise QuickError(f"{save} is a symbolic link or not a regular file; refusing (nothing is followed)")
    anchor = next((a for a in (profile, work) if a in save.parents), None)
    if anchor is None:
        raise QuickError(f"{save} is outside the profile folder and the output root; only a save a run made is placed")
    if linked_below(anchor, save):
        raise QuickError(f"{save} lies below a symbolic link; refusing (nothing is followed)")
    if inside(save, quick_dir(profile)):
        raise QuickError(f"{save} is in the quick slot itself; the source is a run's own save, never the slot's content")
    record = record_path(work, save.name[:-len(SAVE_EXT)])
    rec = read_record(work, save.name[:-len(SAVE_EXT)])   # the one reader of the record (saves.read_record): the schema every writer keeps
    if rec is None:
        raise QuickError(f"{save} has no usable make-save record ({record}); it is not a save a run ledgered "
                         "(an owner's save is never placed)")
    rec_path, rec_sha, rec_run = pathlib.Path(rec["path"]), rec["sha256"], rec.get("run")
    if rec_path != save:
        raise QuickError(f"the record {record} is for {rec_path}, not {save}; not ledgered")
    mine = run_id_of(run_dir)
    if mine is not None:
        if rec_run is None:
            raise QuickError(f"the record {record} names no run, and this run folder has one ({mine}); {save} is not a save this run made")
        if rec_run != mine:
            raise QuickError(f"{save} was made by run {rec_run}, not this run ({mine}); not placed")
    try:
        sha = sha256_file(save)
    except OSError as exc:
        raise QuickError(f"cannot read {save}: {exc.strerror or exc}", EXIT_IO) from exc
    if sha != rec_sha:
        raise QuickError(f"{save} no longer matches its make-save record (sha256 differs); not placed")
    return sha, st.st_size


def place(profile: pathlib.Path, run_dir: pathlib.Path, save: pathlib.Path, name: str | None, work: pathlib.Path,
          game_running: Callable[[], bool], say: Callable[[str], None] = print) -> int:
    """Copy one ledgered run save into the slot as `name`, under the run's backup. Refuses without a valid backup ledger of this
    profile (the owner's slot is backed up first), a source that is not a run's ledgered save, or a name that is not one plain file name.
    The placement is ledgered (`quick-slot-placed.json`, state `pending`) before the first byte is copied, the copy goes through a
    temporary name and an atomic rename, and the result is hash-checked (state `verified`). `restore` then removes or replaces it like
    any file that appeared after the backup."""
    quick = quick_dir(profile)
    led = checked_backup(profile, run_dir)   # no backup ledger, no placement
    if name is None or not valid_slot_name(name):
        raise QuickError(f"{name!r} is not a plain file name for the quick slot (no path separator, not hidden)")
    check_chain(profile)
    sha, size = check_source(save, profile, run_dir, work)
    now = scan(quick)   # a link or special file in the slot refuses; so does a folder where the file would go
    if name in now.dirs:
        raise QuickError(f"{quick / name} is a folder; not replaced")
    if not now.exists and not quick.parent.is_dir():
        raise QuickError(f"{quick.parent} does not exist; not creating folders outside the quick slot")
    if game_running():   # at the entry of the placement (checked again, last, just before the first byte)
        raise GameRunning()
    entries = read_placed(run_dir, say)
    if name in now.files and name not in led.files and name not in entries:
        raise QuickError(f"{quick / name} appeared after the backup and is not a file this run placed; not replaced (the backup does not hold it)")
    here = now.files[name][0] if name in now.files else None
    # a second placement of the same name keeps the FIRST entry's prior_sha256: that is the owner's file (or none), not our earlier copy
    prior = entries[name].get("prior_sha256") if name in entries else here
    entry = {"name": name, "source": str(save), "sha256": sha, "size": size, "prior_sha256": prior, "state": "pending", "time": utc_now(),
             "backup_state": led.state}
    entries[name] = entry
    write_placed(run_dir, entries)            # the ledger first
    if game_running():   # the last check before the first write into the slot: the ledger write above takes time
        entry["state"] = "not-placed"
        write_placed(run_dir, entries)
        raise GameRunning()
    try:
        if not now.exists:
            quick.mkdir()
        copy_verified(save, quick / name, sha, replace=True)
        if sha256_file(quick / name) != sha:
            raise QuickError(f"{quick / name} does not match {sha} after the copy; run `restore`")
    except OSError as exc:
        raise QuickError(f"cannot place {save} as {quick / name}: {exc.strerror or exc}", EXIT_IO) from exc
    entry["state"] = "verified"
    write_placed(run_dir, entries)
    say(f"quick-slot: placed {save.name} as {name} ({size} bytes, sha256 {sha}"
        + (f"; replaced a file with sha256 {here}" if here else "") + f"); ledger {run_dir / PLACED_NAME}; `restore` removes it")
    return EXIT_OK


# ------------------------------------------------------------------------------------------------ the command

def resolve_profile(given: str | None) -> pathlib.Path:
    """The profile folder (`My Games/Beyond the Sword`): `--profile-dir`, else the Steam copy's, as launch-hold resolves it."""
    if given:
        import common  # noqa: PLC0415

        try:
            return common.documents_spelling(os.path.abspath(given))
        except common.HarnessError as exc:
            raise QuickError(str(exc), exc.code) from exc
    import launch as L  # noqa: PLC0415 - imported when used

    p = argparse.ArgumentParser()
    L.add_launch_arguments(p)
    try:
        return L.resolve_launch(p.parse_args([])).docs
    except L.RunError as exc:
        raise QuickError(f"cannot locate the profile folder ({exc}); pass --profile-dir", EXIT_USAGE) from exc


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="quick-slot", description="Back up and restore the profile's Saves/single/quick/ with a hash "
                                "ledger. Exit 0 done, 1 verification failed, 2 usage, 3 game running, 4 refused, 5 file error.")
    p.add_argument("action", choices=("backup", "restore", "place"))
    p.add_argument("--run-dir", required=True, type=pathlib.Path, help="the run folder holding the ledger and the backup copies")
    p.add_argument("--profile-dir", default=None, help="the profile folder (default: the Steam copy's, as launch-hold resolves it)")
    p.add_argument("--dry-run", action="store_true", help="restore only: print what would be done and write nothing")
    p.add_argument("--save", default=None, help="place only: the run-made, ledgered .CivBeyondSwordSave to copy into the slot")
    p.add_argument("--name", default=None, help="place only: the file name in the slot (one plain name); default CIV4_QUICK_SLOT_NAME or "
                                                "[quick_slot] name in local.ini, once the quick save's name is observed")
    p.add_argument("--work-dir", default=None, help="place only: the output root holding make-save's records (<work>/spike-saves)")
    return p


def main(argv: list[str] | None = None, game_running: Callable[[], bool] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.dry_run and args.action != "restore":
        print("quick-slot: --dry-run is for restore", file=sys.stderr)
        return EXIT_USAGE
    if args.action != "place" and (args.save or args.name or args.work_dir):
        print("quick-slot: --save, --name and --work-dir are for place", file=sys.stderr)
        return EXIT_USAGE
    if args.action == "place" and not args.save:
        print("quick-slot: place needs --save FILE", file=sys.stderr)
        return EXIT_USAGE
    try:
        if game_running is None:
            import common as spike  # noqa: PLC0415 - the reviewed game check

            game_running = spike.game_running
        if game_running():
            print("quick-slot: STOP: a Civ4 game is running (the owner may be playing); nothing was read or changed", file=sys.stderr)
            return EXIT_RUNNING
        profile = resolve_profile(args.profile_dir)
        if not profile.is_dir():   # an absent folder would read as an empty slot, and the comparison after it would pass
            raise QuickError(f"the profile folder {profile} is not there (a copy of the game that was never started has none); nothing was "
                             "read or changed", EXIT_IO)
        run_dir = pathlib.Path(os.path.abspath(args.run_dir))
        if args.action == "backup":
            return backup(profile, run_dir)
        if args.action == "place":
            name = args.name or config.quick_slot_name()
            if not name:
                print("quick-slot: no quick-save file name: pass --name, set CIV4_QUICK_SLOT_NAME, or set `name` under [quick_slot] in "
                      "local.ini (S5 step 2 observes the name; until then it is unknown)", file=sys.stderr)
                return EXIT_USAGE
            return place(profile, run_dir, pathlib.Path(os.path.abspath(args.save)), name, config.work_dir(args.work_dir), game_running)
        return restore(profile, run_dir, dry_run=args.dry_run)
    except QuickError as exc:
        print(f"quick-slot: {exc}", file=sys.stderr)
        return exc.code
    except GameRunning:
        print("quick-slot: STOP: a Civ4 game is running (the owner may be playing); nothing was changed", file=sys.stderr)
        return EXIT_RUNNING
    except config.ConfigError as exc:
        print(f"quick-slot: {exc}", file=sys.stderr)
        return EXIT_USAGE


if __name__ == "__main__":
    sys.exit(main())

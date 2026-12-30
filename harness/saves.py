"""Saves a run loads: the verified copy of a save in a folder the game can read, and the sha256 record ``make-save`` keeps.

A save is never moved or written. A run that loads one at launch (the manager's ``--load-save``) or by hand works on a verified copy in
the save-copy folder (it lies outside the installed mod, the game folder, every protected root and every git work tree; the copy
itself goes in the subfolder ``COPY_SUBDIR`` of it, whose name has the space the unclosed-quote ``/FXSLOAD`` word needs, so the configured
folder needs none). An existing copy is reused only when its sha256 matches; a new one is written
exclusively, verified, then published by a hard link that never replaces a file. The make-save record (``<work>/spike-saves/<stem>.json``)
has one writer (``write_record``, an exclusive create) and one reader (``read_record``, one schema), shared by every tool that makes or
checks a save. Standard library only.
"""

from __future__ import annotations

import errno
import hashlib
import json
import os
import pathlib
import shutil
import sys
import time
from collections.abc import Callable

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))  # python3 -I does not add the script folder
from common import EXIT_IO, HarnessError  # noqa: E402

EXIT_REFUSED = 4
PART_SUFFIX = ".civml-part"
SAVE_EXT = ".CivBeyondSwordSave"
COPY_SUBDIR = "civml saves"   # the harness's own subfolder of the save-copy folder: its space is the one the game's /FXSLOAD word needs (CEF-007)
SAVES_RECORD_DIR = "spike-saves"   # <work>/spike-saves/<stem>.json: make-save's record of each save (path and sha256)
NO_HARD_LINK_ERRNOS = frozenset({errno.EPERM, errno.ENOTSUP, errno.EOPNOTSUPP, errno.ENOSYS, errno.EMLINK})   # what a link-less filesystem answers


def sha256_file(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def link_no_replace(src: pathlib.Path, dst: pathlib.Path) -> None:
    """Publish `src` under the name `dst` with a hard link, which never replaces: a file already there is a `FileExistsError` the caller
    handles (it is not ours and is never overwritten). There is no fallback to a copy or a rename, either of which would overwrite a file
    that appeared meanwhile; so a filesystem that refuses hard links (FAT, exFAT, some network shares) is a clear refusal."""
    try:
        os.link(src, dst)
    except FileExistsError:
        raise
    except OSError as exc:
        if exc.errno not in NO_HARD_LINK_ERRNOS:   # a full disk or an I/O error is not "no hard links"
            raise
        raise HarnessError(f"cannot place {dst.name}: the filesystem refused the hard link this tool publishes files with ({exc.strerror}); "
                           "it places files only by a link that cannot replace one, so this folder is not usable (nothing was overwritten)",
                           EXIT_REFUSED) from exc


def copy_path(cdir: pathlib.Path, name: str) -> pathlib.Path:
    """Where the copy of the save file ``name`` goes for the configured save-copy folder ``cdir``: in its ``COPY_SUBDIR`` (made when needed)."""
    return pathlib.Path(cdir) / COPY_SUBDIR / name


def fxsload_path_problem(path: pathlib.Path | str) -> str | None:
    """Why ``path`` may not be handed to the game's ``/FXSLOAD`` word, or None: the game's parser takes the unclosed-quote form only for a
    path with a space in it, and a path that ends in a backslash would escape the closing quote."""
    text = str(path)
    if " " not in text:
        return f"{text} has no space in it; the /FXSLOAD value needs one (the unclosed-quote form)"
    if text.endswith("\\"):
        return f"{text} ends in a backslash; the /FXSLOAD value cannot carry that"
    return None


def copy_dir_problem(d: pathlib.Path, forbidden: list[pathlib.Path]) -> str | None:
    """Why the save-copy folder may not be used, or None: inside one of ``forbidden`` (the installed mod, a clone, the game folder);
    inside any git work tree. It needs no space: the copy goes in its ``COPY_SUBDIR`` (``copy_path``)."""
    real = pathlib.Path(os.path.realpath(d))
    for f in forbidden:
        fr = pathlib.Path(os.path.realpath(f))
        if real == fr or real.is_relative_to(fr):
            return f"{real} is inside {fr} (the installed mod, a clone, a fork, the game folder or its Saves folder); the copies go beside it"
    for anc in (real, *real.parents):
        if (anc / ".git").exists():
            return f"{real} is inside a git work tree ({anc})"
    return None


def record_path(work: pathlib.Path, name: str) -> pathlib.Path:
    """Where make-save's record of the save ``name`` (its stem) lives: ``<work>/spike-saves/<name>.json``."""
    return pathlib.Path(work) / SAVES_RECORD_DIR / f"{name}.json"


def read_record(work: pathlib.Path, name: str) -> dict | None:
    """The make-save record of ``name``, or None when it is missing, unreadable or not the schema every writer here keeps: a JSON object with
    a string ``path`` and a string ``sha256`` (and, when present, a string ``run``). The one reader of the record; every writer is
    ``write_record``."""
    try:
        rec = json.loads(record_path(work, name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(rec, dict) or not isinstance(rec.get("path"), str) or not isinstance(rec.get("sha256"), str):
        return None
    if rec.get("run") is not None and not isinstance(rec["run"], str):
        return None
    return rec


def write_record(work: pathlib.Path, name: str, path: pathlib.Path, sha256: str, *, map_script: str | None = None, run_id: str | None = None,
                 grid: dict[str, int] | None = None, requested_size: str | None = None, created: str | None = None, **extra: object) -> dict:
    """Write the make-save record of the save ``name`` by exclusive create (a record is never overwritten: ``FileExistsError`` otherwise) and
    return it. ``grid`` is ``{"grid_w": .., "grid_h": ..}`` (then ``plots`` is their product); ``run_id`` is the run's id (the quick-slot
    placement refuses a record of another run); ``extra`` are the writer's own fields (``start``, ``world_size``, ``kind``...)."""
    record: dict[str, object] = {"name": name, "path": str(path), "sha256": sha256}
    if map_script is not None:
        record["map_script"] = map_script
    record.update(extra)
    if grid:
        record.update(grid)
        record["plots"] = grid["grid_w"] * grid["grid_h"]
    if requested_size is not None:
        record["requested_size"] = requested_size
    record["created"] = created or time.strftime("%Y-%m-%dT%H:%M:%S%z")
    if run_id is not None:
        record["run"] = run_id
    target = record_path(work, name)
    target.parent.mkdir(parents=True, exist_ok=True)
    with open(target, "x", encoding="utf-8") as fh:
        fh.write(json.dumps(record, indent=2) + "\n")
    return record


def expected_save_sha(src: pathlib.Path, work: pathlib.Path) -> str:
    """The sha256 a save must have: make-save's record for that name when there is one, else the file's own."""
    rec = read_record(work, src.stem)
    if rec is not None and pathlib.Path(rec["path"]) == src:
        return rec["sha256"]
    return sha256_file(src)


def prepare_save_copy(src: pathlib.Path, expected: str, cdir: pathlib.Path, log: Callable[[str], None], name: str | None = None) -> pathlib.Path:
    """The copy of `src` in `cdir` (under ``name``, else its own file name), verified against `expected`. An existing copy is reused only when its hash matches
    and refused otherwise; a new one is written exclusively as `<name>.civml-part`, verified, then linked onto its name
    with no replace. Nothing is ever overwritten."""
    if sha256_file(src) != expected:
        raise HarnessError(f"{src} does not match its expected sha256 (the make-save record); not copied", EXIT_REFUSED)
    target = cdir / (name or src.name)
    if os.path.lexists(target):
        if target.is_file() and not target.is_symlink() and sha256_file(target) == expected:
            log(f"save copy {target} already there and verified (sha256 {expected[:12]}...); reused")
            return target
        raise HarnessError(f"{target} exists and does not match {src} (sha256); it is never overwritten", EXIT_REFUSED)
    part = cdir / (target.name + PART_SUFFIX)
    if os.path.lexists(part):
        raise HarnessError(f"{part} exists (an unfinished copy from an earlier run?); remove it by hand", EXIT_REFUSED)
    cdir.mkdir(parents=True, exist_ok=True)
    try:
        with open(part, "xb") as fout, open(src, "rb") as fin:
            shutil.copyfileobj(fin, fout)
            fout.flush()
            os.fsync(fout.fileno())
        if sha256_file(part) != expected:
            raise HarnessError(f"the copy of {src.name} does not match its sha256; not used", EXIT_REFUSED)
        link_no_replace(part, target)
    except FileExistsError:
        raise HarnessError(f"{target} appeared during the copy; it was not overwritten", EXIT_REFUSED) from None
    except OSError as exc:
        raise HarnessError(f"cannot copy {src.name}: {exc.strerror or exc}", EXIT_IO) from exc
    finally:
        if part.exists():
            part.unlink()  # ours: made by the exclusive create above
    log(f"copied {src} -> {target} (sha256 {expected[:12]}... verified)")
    return target


def saves_folder(docs: pathlib.Path) -> pathlib.Path:
    """The single-player saves of the profile folder ``docs`` (the folder that holds ``CivilizationIV.ini``)."""
    return pathlib.Path(docs) / "Saves" / "single"

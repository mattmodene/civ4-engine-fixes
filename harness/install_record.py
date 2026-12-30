"""The files civ4ml-manager installed in a game folder, with their sha256, for the independent restore check (``profile_run``, H7). Read only.

``status --json`` names no installed files, so the list is taken from the manager's install record (its ledger, CMM-005 item 2 in
civ4ml-manager): the text file under ``<state>/civ4ml-manager/ledgers/`` whose ``install`` line names the game folder, where ``<state>`` is
``XDG_STATE_HOME`` when it is an absolute path and ``$HOME/.local/state`` otherwise, as the manager resolves it. Its ``placed`` and
``adopted`` entries are hashed where they are on disk, and so is ``civ4ml/civ4ml.ini``, which the manager renders whole from the applied
profile (its header names the profile and its digest, no time) and which is not an entry. Files the manager placed in a mod folder are in
that folder's own record, ``<state>/civ4ml-manager/folders/`` (CMM-016), whichever copy of the game they were placed for. Every such record
is read too, because a run changes a shared mod folder for the other copy as well; their files are named by their full path. A record set
aside (``.aside-<n>``) is not read. No other path is added. Left out in any case: what the game or the loader writes (compiled files, logs,
the crash ledger). The mod control files the manager edits (a record's ``listing`` lines) are not entries and are not compared.

The record's format is the manager's own, not part of its ``--json`` contract, so the reading is strict: a format or a line this reader
does not know, a record that is cut short, an open run, or a file that cannot be read gives "not compared" with the reason, never a shorter
list and never a guess.
"""

from __future__ import annotations

import hashlib
import os
import pathlib
import re
from collections.abc import Mapping

FORMATS = ("civ4ml-manager ledger 1", "civ4ml-manager ledger 2")
OWNED = ("placed", "adopted")
STATES = ("none", *OWNED, "removed-not-placed", "removed")
HEADER_LINES = ("install ", "prefix ", "runs ", "applied ", "origin ", "from ", "attention\t", "listing\t", "map\t")
SHARES = re.compile("shares [^ ]+ [0-9a-f]{64} (/.*)")
FOLDER_FORMAT = "civ4ml-manager folder 1"
FOLDER_HEADER_LINES = ("runs ", "marker set ", "from ", "attention\t", "listing\t")
PREFIX_KEY = "prefix:"
MANAGER_INI = "civ4ml/civ4ml.ini"
WRITTEN_AT_RUN_TIME = (".pyc", ".pyo", ".log")
CRASH_LEDGER = "crash-ledger.txt"


def records_dir(env: Mapping[str, str]) -> pathlib.Path | None:
    """The folder of the manager's install records, or None when the environment names no usable state folder."""
    state = env.get("XDG_STATE_HOME", "")
    if not os.path.isabs(state):
        home = env.get("HOME", "")
        if not os.path.isabs(home):
            return None
        state = os.path.join(home, ".local", "state")
    return pathlib.Path(state) / "civ4ml-manager" / "ledgers"


def _find(folder: pathlib.Path, store: str, game_dir: str | os.PathLike[str]) -> tuple[pathlib.Path | None, str, list[str]]:
    """(the record of the install ``store`` at ``game_dir``, its text, []), or (None, "", the records that cannot be told apart from it:
    unreadable, or without a usable ``install`` line)."""
    want = os.path.realpath(game_dir)
    head = f"install {store} "
    try:
        names = sorted(n for n in os.listdir(folder) if n.endswith(".ledger"))
    except FileNotFoundError:
        return None, "", []
    except OSError:
        return None, "", [str(folder)]
    broken: list[str] = []
    for path in (folder / n for n in names):
        try:
            text = path.read_bytes().decode("utf-8")
            install = text.split("\n")[1]
            if not install.startswith("install ") or "\0" in install:
                raise ValueError("no install line")
            if install.startswith(head) and os.path.realpath(install[len(head):]) == want:
                return path, text, []
        except (OSError, ValueError, IndexError):   # ValueError: not UTF-8, or no usable install line
            broken.append(str(path))
    return None, "", broken


def _entry(line: str, number: int) -> str | None:
    """The path of a ``placed`` or ``adopted`` entry line, None for an entry in another state. Raises ValueError for any other line."""
    fields = line.split(" ", 7)     # settled hash stage run step before unit path
    if (len(fields) != 8 or fields[0] not in STATES or not fields[7]
            or (fields[0] in OWNED and not re.fullmatch("[0-9a-f]{64}", fields[1]))):
        raise ValueError(f"has a line this harness does not know (line {number})")
    return fields[7] if fields[0] in OWNED else None


def _folder_entries(text: str) -> tuple[str, list[str]]:
    """(the mod folder, the paths in it of the ``placed`` and ``adopted`` entries) of a mod folder's record. Raises ValueError as
    ``_entries`` does."""
    lines = text.split("\n")
    if lines[0] != FOLDER_FORMAT:
        raise ValueError(f"is of a format this harness does not know ({lines[0][:60]!r})")
    if lines[-2:] != ["end", ""]:
        raise ValueError("is cut short")
    if "\0" in text:
        raise ValueError("has a NUL byte")
    if not lines[1].startswith("folder /"):
        raise ValueError("names no mod folder")
    keys = []
    for number, line in enumerate(lines[2:-2], start=3):
        if line.startswith("run "):
            raise ValueError(f"has an open run (line {number})")
        if not line.startswith(FOLDER_HEADER_LINES) and (key := _entry(line, number)) is not None:
            keys.append(key)
    return lines[1][len("folder "):], keys


def _mod_folder_files(folder: pathlib.Path) -> dict[str, list[str]]:
    """{mod folder: the paths in it that the manager placed} of every mod folder record in ``folder``. Raises ValueError with the reason."""
    try:
        names = sorted(n for n in os.listdir(folder) if n.endswith(".ledger"))
    except FileNotFoundError:
        return {}
    except OSError as exc:
        raise ValueError(f"the mod folder records in {folder} cannot be read") from exc
    found: dict[str, list[str]] = {}
    for path in (folder / n for n in names):
        try:
            where, keys = _folder_entries(path.read_bytes().decode("utf-8"))
        except (OSError, UnicodeDecodeError) as exc:
            raise ValueError(f"the mod folder record {path} cannot be read") from exc
        except ValueError as exc:
            raise ValueError(f"the mod folder record {path} {exc}") from exc
        found[where] = keys
    return found


def _entries(text: str) -> tuple[str | None, list[str], set[str]]:
    """(the prefix folder or None, the paths of the ``placed`` and ``adopted`` entries, the mod folders the install takes files from) of an
    install record's text. Raises ValueError with the reason for anything this reader does not know."""
    first = text.split("\n", 1)[0]
    if first not in FORMATS:
        raise ValueError(f"is of a format this harness does not know ({first[:60]!r})")
    if not text.endswith("\n"):
        raise ValueError("does not end with a newline")
    prefix, keys, shared = None, [], set()
    for number, line in enumerate(text[:-1].split("\n")[1:], start=2):
        if "\0" in line:
            raise ValueError(f"has a NUL byte in line {number}")
        if line.startswith("run "):
            raise ValueError(f"has an open run (line {number})")
        if line.startswith("shares "):
            claim = SHARES.fullmatch(line)
            if claim is None or first != FORMATS[1]:
                raise ValueError(f"has a line this harness does not know (line {number})")
            shared.add(claim[1])
            continue
        if line.startswith(HEADER_LINES):
            if line.startswith("prefix "):
                prefix = line[len("prefix "):]
            continue
        if (key := _entry(line, number)) is not None:
            keys.append(key)
    return prefix, keys, shared


def _sha256(path: str) -> str | None:
    """The file's sha256, None when there is no file. Raises OSError when there is something there that cannot be read as a file."""
    if not os.path.lexists(path):
        return None
    if not os.path.isfile(path):
        raise OSError("not a regular file")
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def installed_files(store: str, game_dir: str | os.PathLike[str], applied_state: str, env: Mapping[str, str] | None = None) -> dict:
    """``{"record": path or None, "sha256": {record path of a file: its sha256, None when it is not on disk}}``, or
    ``{"not_compared": why}`` when the list cannot be had. No record and nothing applied lists ``civ4ml.ini`` alone: the manager placed
    nothing, and a left-over ini is still a file the run's apply would replace."""
    folder = records_dir(os.environ if env is None else env)
    if folder is None:
        return {"not_compared": "no state folder for the manager's install record (neither XDG_STATE_HOME nor HOME)"}
    path, text, broken = _find(folder, store, game_dir)
    if path is None:
        if broken:
            return {"not_compared": f"the install record cannot be read: {', '.join(broken)}"}
        if applied_state != "nothing":
            return {"not_compared": f"no install record of this game folder in {folder}"}
    try:
        prefix, keys, shared = _entries(text) if path is not None else (None, [], set())
    except ValueError as exc:
        return {"not_compared": f"the install record {path} {exc}"}
    try:
        mod_folders = _mod_folder_files(folder.parent / "folders")
    except ValueError as exc:
        return {"not_compared": str(exc)}
    if shared - set(mod_folders):
        return {"not_compared": f"no record of the mod folder {', '.join(sorted(shared - set(mod_folders)))}"}
    files: dict[str, str | None] = {}
    unreadable: list[str] = []
    for key in [*keys, MANAGER_INI, *(os.path.join(where, k) for where, held in sorted(mod_folders.items()) for k in held)]:
        name = key.rsplit("/", 1)[-1].lower()
        if name.endswith(WRITTEN_AT_RUN_TIME) or name == CRASH_LEDGER:
            continue
        if key.startswith(PREFIX_KEY):
            if prefix is None:
                return {"not_compared": f"the install record {path} has a prefix file and no prefix line"}
            where = os.path.join(prefix, key[len(PREFIX_KEY):])
        else:
            where = os.path.join(os.fspath(game_dir), key)   # a mod folder's file has its full path, which join keeps
        try:
            files[key] = _sha256(where)
        except OSError:
            unreadable.append(key)
    if unreadable:
        return {"not_compared": f"cannot be read: {', '.join(unreadable)}"}
    return {"record": None if path is None else str(path), "sha256": files}


def not_compared(before: dict, after: dict) -> str | None:
    """Why the installed files of two baselines cannot be compared, or None when they can."""
    for doc, when in ((before, "at the run's start"), (after, "after the restore")):
        held = doc.get("installed")
        if not isinstance(held, dict):
            return f"the run's baseline {when} records none (it was started before they were recorded)"
        if "sha256" not in held:
            return f"{when}: {held.get('not_compared')}"
    return None


def differences(before: dict, after: dict) -> list[str]:
    """One line for each installed file that was changed, is missing, was added or is no longer in the manager's record ([] when none, or
    when ``not_compared`` says why). ``civ4ml.ini`` is listed with or without a file, so absent on both sides is no difference."""
    if not_compared(before, after) is not None:
        return []
    was, now = before["installed"]["sha256"], after["installed"]["sha256"]
    out: list[str] = []
    for key in sorted(set(was) | set(now)):
        if key == MANAGER_INI and was.get(key) is None and now.get(key) is None:
            continue
        if key not in was:
            out.append(f"installed file added: {key}")
        elif key not in now:    # an adopted file may still be on disk: only the record is known to have dropped it
            out.append(f"installed file no longer in the manager's record: {key}")
        elif was[key] is not None and now[key] is None:
            out.append(f"installed file missing: {key}")
        elif was[key] != now[key]:
            out.append(f"installed file changed: {key}: sha256 {was[key] or 'absent'} before the run, {now[key] or 'absent'} after")
    return out

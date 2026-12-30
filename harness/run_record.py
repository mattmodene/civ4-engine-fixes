"""The game a run launched, recorded in its run folder (CEF-005 items 14 and 15): ``run-game.json``.

``launch_hold.start_game`` writes it in two steps: ``begin_launch`` (no game pid yet) just before the manager's
``launch`` call, and ``record_game`` (the game's pid and its /proc start time) once the harness's own game check has
seen the one game that started after the launch (``launch.watch_game``). A relaunch replaces the record, so an earlier game's pid never
stays behind. ``quit``, the hung-quit escalation and ``mapshot`` read it back with ``read_game``, which returns only a game that is proven
to be the launch's (``origin``, written by ``saves_guard.judge_game``) and raises ``UnprovenGame`` for any other: the pid and start time then
tell the run's game from any other process. ``own_game`` compares it with what is running.

The same file keeps ``launches``, one entry for every launch of the run and how it ended, which is what the holder of the ini and ``Saves``
guards waits on (``saves_guard.outstanding``): ``announced`` (a relaunch is coming; written before the old game is told to quit),
``asked`` (the manager was called), ``seen`` (the game, with pid and start time), ``ended`` (that process is gone), ``failed`` (no game
came of it that the harness saw, or it cannot be told) or ``refused`` (nothing was started). Every change is made under ``locked``. An entry
that launch-hold made also gets its exit code, ``hold_exit``, as that command's last act (``record_hold_exit``): a resumed session, which holds
no handle of that process, reads from it how the helper ended (``hold_exit``).

The record is the only thing in the run folder that names the run's game. It says nothing about who may launch: the run lock
(``run_lock.py``) is what makes a launch the run's own. This module never launches anything and never touches the game folder. Standard
library only.

The same folder holds one more record, ``run-taint.json`` (``mark_tainted``, ``read_taint``): the process in which a named
``exitingToMainMenu`` call was made at the main menu (AUT-002 Decision 6).
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import pathlib
import threading
import time
import uuid
from collections.abc import Iterator

GAME_NAME = "run-game.json"
GAME_SCHEMA = "civ4-run-game"
VERSION = 1
EXIT_REFUSED = 4            # the same code as launch.EXIT_REFUSED (a test holds them equal)


class RunRecordError(Exception):
    """A run record that is there but is not what this module writes; ``code`` is the exit code."""

    def __init__(self, message: str, code: int = EXIT_REFUSED):
        super().__init__(message)
        self.code = code


class UnprovenGame(RunRecordError):
    """The recorded game is not proven to be the one the run launched (``saves_guard.judge_game``): it may be the player's own."""

    def __init__(self, pid: int, pid_start: str, why: str):
        super().__init__(f"the game of pid {pid} is NOT proven to be this run's ({why})")
        self.pid, self.pid_start, self.why = pid, pid_start, why


def _resolved(run_dir: pathlib.Path) -> str:
    return str(pathlib.Path(run_dir).resolve())


def game_path(run_dir: pathlib.Path) -> pathlib.Path:
    return pathlib.Path(run_dir) / GAME_NAME


def _write_atomic(path: pathlib.Path, d: dict) -> None:
    tmp = path.with_name(path.name + f".{os.getpid()}.{threading.get_ident()}.part")   # a watcher thread and the launcher never share one
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), 0o644)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write((json.dumps(d, indent=2, sort_keys=True) + "\n").encode("utf-8"))
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _write_game(run_dir: pathlib.Path, d: dict) -> None:
    _write_atomic(game_path(run_dir), d)


LOCK_NAME = "run-game.lock"
_holding = threading.local()


@contextlib.contextmanager
def locked(run_dir: pathlib.Path) -> Iterator[None]:
    """The record's lock (waiting), shared by every process of the run; taken again inside itself it is a no-op."""
    key = _resolved(run_dir)
    mine = _holding.__dict__.setdefault("dirs", set())
    if key in mine:
        yield
        return
    with open(pathlib.Path(run_dir) / LOCK_NAME, "a+b") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        mine.add(key)
        try:
            yield
        finally:
            mine.discard(key)


def _raw(run_dir: pathlib.Path) -> dict:
    """The record as it is, for the writers: {} when there is none or it cannot be read (``read_game`` is the strict reader)."""
    try:
        d = json.loads(game_path(run_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) and d.get("schema") == GAME_SCHEMA else {}


def launches(run_dir: pathlib.Path) -> list[dict]:
    """Every launch of the run, oldest first."""
    return [e for e in _raw(run_dir).get("launches", []) if isinstance(e, dict)]


def _game_record(run_dir: pathlib.Path, launcher_pid: int, launched_epoch: float, pid: int | None, pid_start: str | None,
                 entries: list[dict]) -> dict:
    """The record. It has no state of its own: how a launch stands or ended is that launch's entry in ``launches``."""
    return {"schema": GAME_SCHEMA, "version": VERSION, "launcher_pid": launcher_pid, "launched_epoch": launched_epoch,
            "pid": pid, "pid_start": pid_start, "run_dir": _resolved(run_dir), "launches": entries}


def _entry(launcher_pid: int, state: str, since: float) -> dict:
    import run_lock  # noqa: PLC0415

    return {"id": uuid.uuid4().hex[:12], "state": state, "since": since, "launcher_pid": launcher_pid,
            "launcher_start": run_lock.pid_start(launcher_pid)}


def announce_launch(run_dir: pathlib.Path, launcher_pid: int, bound: float) -> str:
    """A relaunch is coming: said before the old game is told to quit, so no moment has nothing outstanding between the two. The current
    game's record stays as it is. ``bound``: the seconds after which an announcement nothing followed is a failure (the announcer's own
    limits). Returns the entry's id."""
    with locked(run_dir):
        d = _raw(run_dir) or _game_record(run_dir, launcher_pid, time.time(), None, None, [])
        entry = {**_entry(launcher_pid, "announced", time.time()), "bound": bound}
        _write_game(run_dir, {**d, "launches": [*d.get("launches", []), entry]})
        return entry["id"]


def begin_launch(run_dir: pathlib.Path, launcher_pid: int, launched_epoch: float) -> str:
    """A launch of the run's game has just been started (``launch_hold.start_game``): write ``run-game.json`` with no game pid yet, replacing any
    earlier game's record, so a relaunch never leaves the previous game's pid behind, and add the launch (or the one this process
    announced) as ``asked``. Atomic. Returns the launch's id."""
    with locked(run_dir):
        entries = launches(run_dir)
        entry = next((e for e in entries if e.get("state") == "announced" and e.get("launcher_pid") == launcher_pid), None)
        if entry is None:
            entry = _entry(launcher_pid, "asked", launched_epoch)
            entries.append(entry)
        # a new id: a backup taken after the announcement lists the old one as earlier, and must still wait for this launch
        entry.update(id=uuid.uuid4().hex[:12], state="asked", since=launched_epoch)
        _write_game(run_dir, _game_record(run_dir, launcher_pid, launched_epoch, None, None, entries))
        return entry["id"]


def update_launch(run_dir: pathlib.Path, launch_id: str, only_if: tuple[str, ...], **fields: object) -> None:
    """Set ``fields`` on the launch ``launch_id`` while its state is one of ``only_if``."""
    with locked(run_dir):
        d = _raw(run_dir)
        for entry in d.get("launches", []):
            if entry.get("id") == launch_id and entry.get("state") in only_if:
                entry.update(fields)
                _write_game(run_dir, d)


def record_hold_exit(run_dir: pathlib.Path, code: int) -> None:
    """The last act of a ``launch-hold`` that started a launch: its exit code, in the launches this process made. Nothing is written when it made none."""
    import run_lock  # noqa: PLC0415

    me = os.getpid(), run_lock.pid_start(os.getpid())

    def mine(entry: dict) -> bool:
        return (entry.get("launcher_pid"), entry.get("launcher_start")) == me and "hold_exit" not in entry

    if not any(mine(e) for e in launches(run_dir)):
        return
    with locked(run_dir):
        d = _raw(run_dir)
        for entry in filter(mine, d.get("launches", [])):
            entry["hold_exit"] = code
        if d:
            _write_game(run_dir, d)


def hold_exit(run_dir: pathlib.Path, before: list[str]) -> int | None:
    """The exit code of the launch-hold that made the first launch after those in ``before`` (ids); None when it made none or recorded no code."""
    entry = next((e for e in launches(run_dir) if e.get("id") not in before), {})
    code = entry.get("hold_exit")
    return code if isinstance(code, int) else None


def record_game(run_dir: pathlib.Path, pid: int, pid_start: str, launcher_pid: int, launched_epoch: float, others: bool = False) -> None:
    """The game the run's launch started: its pid and /proc start time, replacing the record of ``begin_launch`` (or an earlier game's). Atomic."""
    with locked(run_dir):
        entries = launches(run_dir)
        for entry in reversed(entries):
            if entry.get("state") == "asked":
                entry.update(state="seen", pid=pid, pid_start=pid_start, others=others)
                break
        _write_game(run_dir, _game_record(run_dir, launcher_pid, launched_epoch, pid, pid_start, entries))


def read_game(run_dir: pathlib.Path) -> dict | None:
    """The run's own game (``pid`` and ``pid_start`` set), or None when there is no record, or the launch is not finished: no game seen yet,
    or its game is recorded and not judged yet. A game that has ended is still handed out: whether it runs is the process table's answer. A game that was judged and is not proven to be the launch's raises ``UnprovenGame``: this
    reader never hands one out, so nothing that asks it for the run's game can act on the player's. A record that is there but is not what
    ``record_game`` writes (a link, damaged, another folder's) raises RunRecordError."""
    path = game_path(run_dir)
    if not os.path.lexists(path):
        return None
    try:
        if path.is_symlink() or not path.is_file():
            raise ValueError("a link or not a regular file")
        d = json.loads(path.read_text(encoding="utf-8"))
        if (not isinstance(d, dict) or d.get("schema") != GAME_SCHEMA or d.get("version") != VERSION or d.get("run_dir") != _resolved(run_dir)
                or not {"pid", "pid_start"} <= d.keys()):
            raise ValueError("not what `begin_launch` and `record_game` write")
        no_game = d["pid"] is None and d["pid_start"] is None
        if not no_game and (not isinstance(d["pid"], int) or isinstance(d["pid"], bool) or d["pid"] <= 0
                            or not isinstance(d["pid_start"], str) or not d["pid_start"]):
            raise ValueError("a game without a pid and start time")
    except (OSError, ValueError) as exc:
        raise RunRecordError(f"{path} is not a readable game record ({exc})") from exc
    if no_game:
        return None
    found = [e for e in launches(run_dir) if (e.get("pid"), e.get("pid_start")) == (d["pid"], d["pid_start"])]
    if not found:
        raise UnprovenGame(d["pid"], d["pid_start"], "no launch of the run is recorded for it")
    if "origin" not in found[-1]:
        return None
    if found[-1]["origin"] != "proven":
        raise UnprovenGame(d["pid"], d["pid_start"], found[-1].get("origin_why") or "no reason was recorded")
    return d


# ------------------------------------------------------------------------------------------------ the tainted process (AUT-002 Decision 6)

TAINT_NAME = "run-taint.json"
TAINT_SCHEMA = "civ4-run-taint"


def taint_path(run_dir: pathlib.Path) -> pathlib.Path:
    return pathlib.Path(run_dir) / TAINT_NAME


def mark_tainted(run_dir: pathlib.Path, *, session: str | None, reason: str, save: str | None = None, when: float | None = None) -> None:
    """Record that a named ``exitingToMainMenu`` call was made (or may have been made) while the game was at the main menu. The request
    is consumed only by a loaded game, so whether it fires at the next game entry of the same process is unmeasured (AUT-002 Context and
    Decision 6): the process is tainted. ``session`` is AgentRepl's session token, one per game process, which is what ties the taint to
    the process: a relaunch is a new token, so the taint ends with the process and nothing has to be deleted. An earlier record is
    replaced (the same process is tainted either way); atomic."""
    _write_atomic(taint_path(run_dir), {"schema": TAINT_SCHEMA, "version": VERSION, "session": session, "reason": reason, "save": save,
                                        "time": time.time() if when is None else when, "run_dir": _resolved(run_dir)})


def read_taint(run_dir: pathlib.Path, session: str | None) -> dict | None:
    """The taint record that applies to the process whose AgentRepl session token is ``session``, or None (no record, or a record of
    another process). A process whose token is unknown (``session`` None, or a record that holds none) counts as the tainted one: a
    taint is never dropped on a missing token. A record that is there but is not what ``mark_tainted`` writes raises RunRecordError."""
    path = taint_path(run_dir)
    if not os.path.lexists(path):
        return None
    try:
        if path.is_symlink() or not path.is_file():
            raise ValueError("a link or not a regular file")
        d = json.loads(path.read_text(encoding="utf-8"))
        if (not isinstance(d, dict) or d.get("schema") != TAINT_SCHEMA or d.get("version") != VERSION or d.get("run_dir") != _resolved(run_dir)
                or not isinstance(d.get("reason"), str)):
            raise ValueError("not what `mark_tainted` writes")
    except (OSError, ValueError) as exc:
        raise RunRecordError(f"{path} is not a readable taint record ({exc})") from exc
    mine = d.get("session")
    return d if session is None or mine is None or mine == session else None

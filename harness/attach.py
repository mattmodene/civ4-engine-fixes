"""`civ4-test attach`: the go-ahead of a developer-launched game (CEF-005 item 19; owner decision 2026-12-07).

When a developer enables the automation module (through civ4ml-manager) and starts the game themselves, that launch is their go-ahead for that
game and that game only. An agent may attach, and `attach` is the step that decides whether there is a go-ahead: it reads four facts, all
observed and none supplied by anyone, and records them. If any is missing there is no go-ahead and the agent stops.

1. the game process: `civ4-test status`'s own detector reports the game running, with exactly one pid, and the pid's start time is read;
2. the loader's session header: the newest session log in `civ4ml/` holds the `header: loader` line, and the log belongs to THIS game (it
   was written after the process started, so it is not the log of an earlier game);
3. the module's init line: the same log holds the line the automation module writes when it initialises (`core mod: level=info
   module=automation automation: ...`);
4. `enabled=true` for the module in `civ4ml/civ4ml.ini` (`[automation]`).

What it writes is one file in the run folder (`attach-record.json`: `started-by=user`, `go-ahead=user-launch`, the four facts with the log lines
as seen). It never starts, stops, signals or debugs the game, never launches anything, and never writes into the game folder: it only reads
the game's own files and `/proc`. It never turns on AgentRepl's `ENABLE` or `ENABLE_WRITE`. A record that exists is never replaced or removed: when
the game exits the go-ahead ends, and the next game needs a new developer launch.

One record per GAME, not per work folder (owner, 2026-12-08, "That should be handled automatically"). The first game of a work folder is
recorded at `<work>/attach-record.json` as always. When every earlier record's game has provably ended (its pid is gone from `/proc`, or the
pid now has another start time: a reused pid), the next game gets its own folder, `<work>/attach/<date>-pid<pid>-<starttime>/`, with its own
record, and the earlier records stay as history. A record whose game is still running, or whose state cannot be read, refuses. Nothing is
signalled to decide this: it is a read of `/proc`.

Standard library only.
"""

from __future__ import annotations

import hashlib
import json
import os
import pathlib
import re
import time

import loader_logs
import run_lock
from common import game_state

RECORD_NAME = "attach-record.json"
ROLLOVER_DIR = "attach"        # <work>/attach/<date>-pid<pid>-<starttime>/attach-record.json: the records of the games after the first
MODULE_ID = "automation"
INI_REL = "civ4ml/civ4ml.ini"
# The module's own log line, as the loader writes a module's lines: `core mod: level=<level> module=<id> <text>` (HOST-004).
MODULE_INIT = re.compile(r"^seq=\d{10} \S+ tid=\d+ (?:INFO|WARN) core mod: level=(?:info|warn) module=" + MODULE_ID + r" automation: menu pump on")
LOG_SLACK_SECONDS = 2.0        # clock granularity between a process's start time and its log file's modification time


class AttachError(Exception):
    """There is no go-ahead: `problems` says which evidence is missing, each with why."""

    def __init__(self, problems: list[str]) -> None:
        super().__init__("; ".join(problems))
        self.problems = problems


def record_path(work_dir: str | os.PathLike) -> pathlib.Path:
    return pathlib.Path(work_dir) / RECORD_NAME


def refuse_during_a_harness_run(run_root: pathlib.Path) -> None:
    """While a harness profile run holds its lock (``run.lock`` in the harness run root, CEF-007 item 5), a game that is running may be
    the one that run launched, which is never a developer's go-ahead. Raises RunLockError("harness-run-active", ...); a stale lock
    refuses too (its run is not finished until ``civ4-test profile restore`` has run)."""
    present, _fields = run_lock.read_lock(run_root)
    if present:
        raise run_lock.RunLockError("harness-run-active", f"{run_lock.describe(run_root)}: a harness run owns the game folder now, so no "
                                    "game in it is a developer's launch. Attach is for a game the developer started themselves")


def _game_evidence(problems: list[str]) -> dict | None:
    state = game_state()
    if state.state != "running" or len(state.pids) != 1:
        problems.append("game process: " + (f"`civ4-test status` reports the game {state.state}" + (f" with pids {list(state.pids)}" if state.pids else "")
                                           + "; one running game is needed"))
        return None
    pid = state.pids[0]
    start, epoch = run_lock.pid_start(pid), run_lock.pid_start_epoch(pid)
    if start is None or epoch is None:
        problems.append(f"game process: the start time of pid {pid} cannot be read from /proc")
        return None
    return {"pid": pid, "pid_start": start, "start_epoch": epoch}


def _log_evidence(game_dir: pathlib.Path, started: float | None, problems: list[str]) -> tuple[dict, dict] | None:
    log = loader_logs.newest_log(game_dir)
    if log is None:
        problems.append(f"session header: no session log of the loader in {game_dir / loader_logs.LOG_DIR_REL}")
        return None
    try:
        fields, header_line = loader_logs.session_header(log)
        text = loader_logs.read_log_head(log)
        mtime = log.stat().st_mtime
    except (loader_logs.LogReadError, OSError) as exc:
        problems.append(f"session header: {exc}")
        return None
    if started is not None and mtime + LOG_SLACK_SECONDS < started:
        problems.append(f"session header: the newest log, {log.name}, was last written before the running game started; it is an earlier game's")
        return None
    header = {"log": log.name, "line": header_line, "sdk_abi": f"{fields.get('sdk_abi')}.{fields.get('sdk_abi_minor')}"}
    init_line = next((ln for ln in text.splitlines() if MODULE_INIT.match(ln)), None)
    if init_line is None:
        problems.append(f"module init line: {log.name} holds no `module={MODULE_ID} automation: ...` line, so the module did not initialise "
                        f"(or the line is beyond the first {loader_logs.MAX_LOG_HEAD_BYTES} bytes of the log)")
        return header, {}
    return header, {"log": log.name, "line": init_line}


def _ini_evidence(game_dir: pathlib.Path, problems: list[str]) -> dict | None:
    path = game_dir / INI_REL
    try:
        value = loader_logs.config_enabled(path, MODULE_ID)
        data = path.read_bytes()
    except (loader_logs.LogReadError, OSError) as exc:
        problems.append(f"civ4ml.ini: {exc}")
        return None
    if value != "true":
        problems.append(f"civ4ml.ini: [{MODULE_ID}] enabled is {value!r}, not true; the developer has not enabled the module")
        return None
    return {"path": INI_REL, "section": MODULE_ID, "enabled": "true", "sha256": hashlib.sha256(data).hexdigest()}


def collect_evidence(game_dir: pathlib.Path) -> dict:
    """The four facts, read now and read only; an AttachError naming every one that is missing."""
    problems: list[str] = []
    game = _game_evidence(problems)
    logs = _log_evidence(game_dir, game["start_epoch"] if game else None, problems)
    ini = _ini_evidence(game_dir, problems)
    if problems or game is None or logs is None or ini is None:
        raise AttachError(problems)
    header, init = logs
    return {"game": {k: v for k, v in game.items() if k != "start_epoch"}, "session_header": header, "module_init": init, "civ4ml_ini": ini}


def record(game_dir: pathlib.Path, work_dir: str | os.PathLike, evidence: dict) -> pathlib.Path:
    """Write the attach record into the run folder (created if absent): exclusive create, durable, never replacing."""
    path = record_path(work_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    body = {"schema": 1, "started-by": "user", "go-ahead": "user-launch", "recorded": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "game_dir": os.path.abspath(game_dir), "evidence": evidence}
    blob = (json.dumps(body, indent=2) + "\n").encode()
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o644)
    with os.fdopen(fd, "wb") as fh:
        fh.write(blob)
        fh.flush()
        os.fsync(fh.fileno())
    return path


def read_record(work_dir: str | os.PathLike) -> dict | None:
    """The attach record of a run folder, or None when there is none or it is not ours."""
    try:
        body = json.loads(record_path(work_dir).read_text())
    except (OSError, ValueError):
        return None
    return body if isinstance(body, dict) and body.get("go-ahead") == "user-launch" and body.get("started-by") == "user" else None


# ------------------------------------------------------------------------------------------------ one record per game

class AttachRefused(Exception):
    """An earlier record blocks a new attach (its game is running, or its state cannot be told, or the file is not ours)."""


def game_liveness(record: dict) -> str:
    """`alive` when the recorded pid exists with the recorded start time, `ended` when it provably does not (the pid is gone, or has another
    start time: a reused pid), `unknown` when it cannot be told (a malformed record, an unreadable /proc entry). Read only; nothing is signalled."""
    game = (record.get("evidence") or {}).get("game") if isinstance(record.get("evidence"), dict) else None
    pid, start = (game or {}).get("pid"), (game or {}).get("pid_start")
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0 or not isinstance(start, str) or not start.isdigit():
        return "unknown"
    now = run_lock.pid_start(pid)
    if now is not None:
        return "alive" if now == start else "ended"
    return "ended" if not (run_lock.PROC / str(pid)).exists() else "unknown"


def record_files(work_dir: str | os.PathLike) -> list[pathlib.Path]:
    """Every attach record file under a work folder, oldest first: the root one, then the per-game folders in name order (date first)."""
    work = pathlib.Path(work_dir)
    found = [record_path(work)] if os.path.lexists(record_path(work)) else []
    sub = work / ROLLOVER_DIR
    try:
        names = sorted(n for n in os.listdir(sub))
    except OSError:
        names = []
    return found + [sub / n / RECORD_NAME for n in names if os.path.lexists(sub / n / RECORD_NAME)]


def read_record_file(path: pathlib.Path) -> dict | None:
    return read_record(path.parent) if path.name == RECORD_NAME else None


def check_history(work_dir: str | os.PathLike) -> list[pathlib.Path]:
    """The records already in a work folder; raises AttachRefused when a new attach must not go ahead (a record not ours, a game still running,
    a state that cannot be told). An empty list means this is the first game of the folder."""
    files = record_files(work_dir)
    for path in files:
        body = read_record_file(path)
        if body is None:
            raise AttachRefused(f"{path} exists but is not an attach record of ours, so whether its game has ended cannot be told")
        state = game_liveness(body)
        if state == "alive":
            pid = body["evidence"]["game"]["pid"]
            raise AttachRefused(f"{path} already records an attach for the running game of pid {pid}; the go-ahead is per game and ends when that game "
                                "does. When it has exited, run `civ4-test attach` again: it then opens a new record for the next game by itself")
        if state == "unknown":
            raise AttachRefused(f"{path} records a game whose state cannot be read from /proc (or the record is malformed), so it cannot be shown to "
                                "have ended")
    return files


def target_folder(work_dir: str | os.PathLike, history: list[pathlib.Path], evidence: dict) -> pathlib.Path:
    """Where this game's record goes: the work folder itself for its first game, else `<work>/attach/<date>-pid<pid>-<starttime>/`."""
    work = pathlib.Path(work_dir)
    if not history:
        return work
    game = evidence["game"]
    return work / ROLLOVER_DIR / f"{time.strftime('%Y%m%d')}-pid{game['pid']}-{game['pid_start']}"


def live_record(work_dir: str | os.PathLike) -> pathlib.Path | None:
    """The record file whose game is the one running now (pid and start time read from /proc), or None. More than one is a refusal."""
    alive = []
    for path in record_files(work_dir):
        body = read_record_file(path)
        if body is not None and game_liveness(body) == "alive":
            alive.append(path)
    if len(alive) > 1:
        raise AttachRefused("more than one attach record names a running game: " + ", ".join(str(p) for p in alive))
    return alive[0] if alive else None


def latest_record(work_dir: str | os.PathLike) -> pathlib.Path | None:
    """The newest record file by the time it recorded (history order as a tie-break)."""
    best: tuple[str, int, pathlib.Path] | None = None
    for i, path in enumerate(record_files(work_dir)):
        body = read_record_file(path)
        if body is not None and (best is None or (str(body.get("recorded")), i) >= best[:2]):
            best = (str(body.get("recorded")), i, path)
    return best[2] if best else None

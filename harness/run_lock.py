"""The run lock in the harness's own run root (CEF-007 item 5 step 1), and the shared ``/proc`` readers.

Runs exclude each other through one file, ``<run root>/run.lock``, created exclusively at a run's start and removed by the run's end
(``civ4-test profile restore --run-dir D``). Never a file in the game folder: the manager is the only writer there (CEF-007 item 14).

* **The lock.** One JSON object: ``schema`` (``civ4-run-lock``), ``version`` (1), ``run_id``, ``run_dir`` (absolute), ``pid``,
  ``pid_start`` (the pid's start time, stat field 22), ``pid_ns``, ``boot_id`` and ``started`` (epoch seconds). A second run that finds it
  refuses with ``run-active``, naming the lock and its run folder. A lock is **held** for as long as it exists in this boot: a run is many commands and the lock records the one
  that started it (`profile apply`), which exits at once, so a gone pid is not "stale" (run s5-20261215). **Stale** is only a lock written
  before this boot or in another PID namespace; it is not free either: the run still refuses and names ``civ4-test profile restore --run-dir`` of the earlier run, which removes the lock when it succeeds. A lock that cannot
  be read is refused the same way (it is never taken over or removed by the harness).
* **The ``/proc`` readers** (``PROC`` is their one seam, a per-pid read, never a listing of the table): ``pid_start``, ``pid_start_epoch``,
  ``proc_stat_fields``, ``current_pid_ns`` and ``current_boot_id``. They tell a reused pid from the process that was recorded;
  ``attach.py`` and ``launch.py`` use them too.

Standard library only.
"""

from __future__ import annotations

import json
import os
import pathlib
import re
import stat
import time

import recovery
from recovery import profile_cmd as restore_cmd

LOCK_NAME = "run.lock"
SCHEMA = "civ4-run-lock"
VERSION = 1
MAX_LOCK_BYTES = 8192
WORD_ACTIVE = "run-active"   # the harness's own word for its run lock (CMM-011 Appendix A.6: never the manager's)

PROC = pathlib.Path("/proc")   # a seam: tests point it at a folder that holds (or lacks) the identity files
PID_NS_FILE = "self/ns/pid"
BOOT_ID_FILE = "sys/kernel/random/boot_id"
_PID_NS = re.compile(r"pid:\[[0-9]{1,20}\]")
_BOOT_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_RUN_ID = re.compile(r"[0-9a-z][0-9a-z-]{0,63}")


class RunLockError(Exception):
    """A refusal with a stable word (the first token of the message) and the text the operator sees."""

    def __init__(self, word: str, text: str) -> None:
        super().__init__(f"{word}: {text}")
        self.word = word


# ------------------------------------------------------------------------------------------------ /proc readers

def current_pid_ns() -> str | None:
    """The PID namespace of this process, `pid:[inode]` as the kernel names it, or None when `/proc` cannot say. A pid means something
    only inside the namespace that recorded it."""
    try:
        text = os.readlink(PROC / PID_NS_FILE)
    except OSError:
        return None
    return text if _PID_NS.fullmatch(text) else None


def current_boot_id() -> str | None:
    """This boot's id (`/proc/sys/kernel/random/boot_id`), or None when it cannot be read in its one form."""
    try:
        text = (PROC / BOOT_ID_FILE).read_text(encoding="ascii").strip()
    except (OSError, UnicodeDecodeError):
        return None
    return text if _BOOT_ID.fullmatch(text) else None


def read_proc_stat(pid: int | str) -> str:
    """The text of `<PROC>/<pid>/stat`: the one place the harness opens a process's stat file. Raises OSError (FileNotFoundError when the
    process is not there)."""
    return (PROC / str(pid) / "stat").read_text()


def stat_fields(stat_text: str) -> list[str] | None:
    """The fields of a stat line after the command name (which may itself hold spaces and brackets): [0] is the state (stat field 3),
    [19] the start time in clock ticks since boot (stat field 22). None when the line is too short."""
    fields = stat_text.rpartition(")")[2].split()
    return fields if len(fields) > 19 else None


def proc_stat_fields(pid: object) -> list[str] | None:
    """`stat_fields` of a process, or None when `pid` is not a positive int or its stat file cannot be read."""
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return None
    try:
        return stat_fields(read_proc_stat(pid))
    except OSError:
        return None


def pid_start(pid: object) -> str | None:
    """The start time of `pid` (stat field 22, as text), which tells a reused pid from the process that was recorded."""
    fields = proc_stat_fields(pid)
    return fields[19] if fields else None


def pid_start_epoch(pid: object) -> float | None:
    """The start time of `pid` in epoch seconds (boot time from `<PROC>/stat` plus the start ticks), or None when it cannot be read."""
    start = pid_start(pid)
    if start is None or not start.isdigit():
        return None
    try:
        btime = next(int(ln.split()[1]) for ln in (PROC / "stat").read_text().splitlines() if ln.startswith("btime "))
    except (OSError, StopIteration, ValueError, IndexError):
        return None
    return btime + int(start) / os.sysconf("SC_CLK_TCK")


# ------------------------------------------------------------------------------------------------ the run lock

def lock_path(run_root: pathlib.Path) -> pathlib.Path:
    return pathlib.Path(run_root) / LOCK_NAME


def _read_raw(path: pathlib.Path) -> bytes | None:
    """The bytes of a lock (a plain file within the size limit, never through a link), or None when it is absent or not such a file."""
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    except OSError:
        return None
    with os.fdopen(fd, "rb") as fh:
        info = os.fstat(fh.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_LOCK_BYTES:
            return None
        return fh.read(MAX_LOCK_BYTES + 1)


def parse_lock(data: bytes) -> dict | None:
    """The lock's fields, or None unless ``data`` is exactly what ``acquire`` writes."""
    try:
        d = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    if not isinstance(d, dict) or d.get("schema") != SCHEMA or d.get("version") != VERSION:
        return None
    if not isinstance(d.get("run_id"), str) or not _RUN_ID.fullmatch(d["run_id"]):
        return None
    if not isinstance(d.get("run_dir"), str) or not os.path.isabs(d["run_dir"]):
        return None
    pid = d.get("pid")
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return None
    if not isinstance(d.get("pid_start"), (str, type(None))) or not isinstance(d.get("started"), (int, float)):
        return None
    return d


def read_lock(run_root: pathlib.Path) -> tuple[bool, dict | None]:
    """(present, fields): whether anything is at the lock's path, and its fields when it is a lock of ours (None otherwise)."""
    path = lock_path(run_root)
    if not os.path.lexists(path):
        return False, None
    raw = _read_raw(path)
    return True, (None if raw is None else parse_lock(raw))


def left_by_an_earlier_boot(fields: dict) -> bool:
    """Whether the lock was written before this boot or in another PID namespace (or without either): no command of that run can still be
    running, so the lock is provably left over. The only case called STALE. The recorded pid being gone proves nothing: a run is many
    commands, the lock records the one that started it (`profile apply`), and that exits at once (run s5-20261215 showed STALE right after
    an apply)."""
    return (fields.get("boot_id") is None or fields.get("boot_id") != current_boot_id()
            or fields.get("pid_ns") is None or fields.get("pid_ns") != current_pid_ns())


def starting_command(fields: dict) -> str:
    """``starting command: still running`` or ``starting command: exited`` for the pid and start time the lock recorded. Information only, never
    a verdict: the command that took the lock is only the first of a run's commands and normally exits at once."""
    alive = fields.get("pid_start") is not None and pid_start(fields["pid"]) == fields["pid_start"]
    return "starting command: " + ("still running" if alive else "exited")


def refusal(run_root: pathlib.Path) -> RunLockError | None:
    """Why a new run may not start under ``run_root`` (None: no lock is there)."""
    present, fields = read_lock(run_root)
    if not present:
        return None
    path = lock_path(run_root)
    if fields is None:
        return RunLockError(WORD_ACTIVE, f"{path} exists and is not a readable run lock of this harness; it is never taken over or removed "
                                         "by the harness: find the run it belongs to and finish it "
                                         f"{recovery.steps('<its run folder>')}, or ask the owner")
    if not left_by_an_earlier_boot(fields):
        return RunLockError(WORD_ACTIVE, f"another run holds {path}: run {fields['run_id']} (started by pid {fields['pid']}), run folder "
                                         f"{fields['run_dir']} ({starting_command(fields)}). One run at a time; wait for it to finish. A run is many commands and the lock "
                                         "stays until its end, so the starting command having exited does not mean the run is over: "
                                         f"when its work is done, end it with `{restore_cmd(fields['run_dir'])}`")
    return RunLockError(WORD_ACTIVE, f"{path} is left by run {fields['run_id']} (run folder {fields['run_dir']}) from an earlier boot or another "
                                     "PID namespace, so none of its commands can still be running: the run did not finish. A stale lock is not "
                                     f"free: finish that run first, {recovery.steps(fields['run_dir'])}, which re-applies the profile it "
                                     "saved and removes the lock")


def acquire(run_root: pathlib.Path, run_id: str, run_dir: pathlib.Path, now: float | None = None) -> dict:
    """Create the lock exclusively (``O_EXCL``, never through a link) for this process. Raises RunLockError (``run-active``) when anything
    is already there, alive or stale."""
    if not _RUN_ID.fullmatch(run_id):
        raise ValueError(f"not a run id: {run_id!r}")
    why = refusal(run_root)
    if why is not None:
        raise why
    run_root = pathlib.Path(run_root)
    run_root.mkdir(parents=True, exist_ok=True)
    fields = {"schema": SCHEMA, "version": VERSION, "run_id": run_id, "run_dir": os.path.abspath(run_dir), "pid": os.getpid(),
              "pid_start": pid_start(os.getpid()), "pid_ns": current_pid_ns(), "boot_id": current_boot_id(),
              "started": time.time() if now is None else now}
    data = (json.dumps(fields, indent=2, sort_keys=True) + "\n").encode("utf-8")
    path = lock_path(run_root)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o644)
    except FileExistsError:
        raise refusal(run_root) or RunLockError(WORD_ACTIVE, f"{path} appeared while this run was taking it") from None
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return fields


def release(run_root: pathlib.Path, run_id: str) -> bool:
    """Remove the lock when it is this run's (its ``run_id``); a lock of another run, or one that cannot be read, is left. True when
    removed or already absent."""
    present, fields = read_lock(run_root)
    if not present:
        return True
    if fields is None or fields.get("run_id") != run_id:
        return False
    lock_path(run_root).unlink(missing_ok=True)
    return True


def describe(run_root: pathlib.Path) -> str:
    """One line for `civ4-test profile status`."""
    present, fields = read_lock(run_root)
    if not present:
        return f"run lock: none ({lock_path(run_root)})"
    if fields is None:
        return f"run lock: UNREADABLE at {lock_path(run_root)}"
    if left_by_an_earlier_boot(fields):
        state = "STALE (left by an earlier boot or another PID namespace; no command of it can be running)"
    else:
        state = "held"
    return (f"run lock: {state}: run {fields['run_id']}, run folder {fields['run_dir']}, started by pid {fields['pid']} "
            f"({starting_command(fields)})")

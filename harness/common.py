"""Helpers shared by the harness modules (``launch.py``, ``spike.py``, ``save_runs.py`` and the rest).

Standard library only. Holds what they need and must agree on: the exit codes they share, the
"is the game running" check (the loader's vendored detector, re-exported; reads /proc only, fails closed), environment-variable path resolution,
the exclusive-create backup writer and the atomic file replace.
"""

from __future__ import annotations

import os
import pathlib
import shutil
import sys
import tempfile
import time
from collections.abc import Callable

# Exit codes with the same meaning in every tool (each tool adds its own others).
EXIT_OK, EXIT_RUNNING, EXIT_IO = 0, 3, 5

# The "is the game running" check is the loader's one detector, vendored hash-verified (vendor/loader/tools/game_process.py,
# CEF-001 item 6; a fix to it is made in civ4-mod-loader and re-vendored). The names below are re-exported so callers do not change.
# No bytecode is written beside it: a stray __pycache__ under vendor/ fails `make verify-vendor`.
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "vendor" / "loader" / "tools"))  # python3 -I
_dwb, sys.dont_write_bytecode = sys.dont_write_bytecode, True
try:
    import game_process as _gp  # noqa: E402
    from game_process import (  # noqa: E402,F401  (re-exports)
        GAME_PROCESS,
        STATE_ABSENT,
        STATE_LINGERING,
        STATE_RUNNING,
        GameState,
    )
finally:
    sys.dont_write_bytecode = _dwb

# The one process table every game check of the harness reads. A TEST SEAM and nothing else: only the test suite's conftest
# (tests/harness/conftest.py) points it at a fake table. No command-line flag, environment variable or configuration file reaches it,
# so no run of the real tool can hide the game from a game-running check (games/Civ4/AGENTS.md, "never hide the game").
PROC_ROOT = pathlib.Path("/proc")

RAISED = 1   # civ4dbg's exit when the request itself raised an exception in the game: asking again, or for less, raises it again


_IS_IMAGE = _gp._is_image   # bound at import: a rename in the vendored detector fails when this module loads, not mid-escalation


def is_game_image(comm: str, argv: list[str]) -> bool:
    """The vendored detector's own image rule: ``comm`` (lower case), argv[0] or a wine loader's argv[1] names the game exe. The public
    face of the detector's private rule, so callers do not reach into the vendored module."""
    return bool(_IS_IMAGE(comm, argv))


def game_state() -> GameState:
    """The vendored detector's verdict on ``PROC_ROOT`` (the host's /proc), looked up at call time. It takes no root argument on purpose:
    the table is named in one place only. The detector itself looks again at a passing process and names each pid it counts in ``note``."""
    return _gp.game_state(PROC_ROOT)


def proc_file(pid: int, name: str) -> pathlib.Path:
    """``<table>/<pid>/<name>`` of the one process table, for a reader of one process's files."""
    return PROC_ROOT / str(pid) / name


def table_unreadable() -> str | None:
    """Why the process table itself cannot be read, or None. The detector then answers "running" for as long as it lasts, which says nothing
    about a game: a wait on that answer alone would never end."""
    try:
        if any(e.name.isdigit() for e in PROC_ROOT.iterdir()):
            return None
    except OSError as exc:
        return f"the process table {PROC_ROOT} cannot be read ({exc.strerror or exc})"
    return f"the process table {PROC_ROOT} shows no process"


def game_running() -> bool:
    """True unless the game is provably absent (running and lingering both block; an unreadable table reads as running)."""
    return game_state().state != STATE_ABSENT


def game_up() -> str | None:
    """For a check that refuses: None when no game is up, else what blocks and why it was counted, from the same look that decided."""
    state = game_state()
    if state.state == STATE_ABSENT:
        return None
    return state.message if state.state == STATE_LINGERING else f"a Civ4 game is running ({state.note})"


def games_up(state_fn: Callable[[], GameState] | None = None) -> list[tuple[int, str | None]]:
    """(pid, /proc start time) of every game process up now; [] when none is (a lingering launcher is no game), [(0, None)] when the process
    table cannot be read, so what runs is not known. A listed pid with no start time is gone already (it ended after the look): the table is
    looked at once more, and only a pid that is still listed counts."""
    import run_lock  # noqa: PLC0415

    look = state_fn or game_state
    state, again = look(), None
    if state.state != STATE_RUNNING:
        return []
    found: list[tuple[int, str | None]] = []
    for pid in state.pids:
        start = run_lock.pid_start(pid)
        if start is None:
            again = look() if again is None else again
            if again.state != STATE_RUNNING or (again.pids and pid not in again.pids):
                continue
            if not again.pids:
                return [(0, None)]
            start = run_lock.pid_start(pid)
        found.append((pid, start))
    return found if state.pids else [(0, None)]


class HarnessError(Exception):
    """A refusal or failure of a harness command: the message the operator reads and the exit code the command returns."""

    def __init__(self, message: str, code: int):
        super().__init__(message)
        self.code = code


# ------------------------------------------------------------------------------- the game's documents folder, in any letter case

def resolve_case(root: str | os.PathLike[str], parts: tuple[str, ...]) -> pathlib.Path:
    """``root`` joined with ``parts``, each part taken in the spelling that is on disk (a Linux name is case sensitive, Wine's is not: a GOG
    copy's documents folder is ``Beyond The Sword``, a Steam copy's ``Beyond the Sword``). ``root`` is taken as given. A part that is not
    there leaves it and the parts after it as written: the folder does not exist, and the caller says what that means for it. Two names that
    differ only in case, or a folder that cannot be listed, raise ``HarnessError``: neither is ever picked."""
    here = pathlib.Path(root)
    for i, part in enumerate(parts):
        try:
            names = os.listdir(here)
        except (FileNotFoundError, NotADirectoryError):
            return here.joinpath(*parts[i:])
        except OSError as exc:
            raise HarnessError(f"cannot list {here}: {exc.strerror or exc}", EXIT_IO) from exc
        hits = sorted(n for n in names if n.casefold() == part.casefold())
        if len(hits) > 1:
            raise HarnessError("which folder the game uses cannot be told: " + " and ".join(str(here / n) for n in hits)
                               + " differ only in letter case. Keep one (move or merge the others), then run again", EXIT_IO)
        if not hits:
            return here.joinpath(*parts[i:])
        here = here / hits[0]
    return here


def documents_spelling(docs: str | os.PathLike[str]) -> pathlib.Path:
    """A documents folder named by someone else (the manager's ``install.docs_dir``, an option), as ``resolve_case`` finds it on disk: from
    ``drive_c`` down where the path has one, else its last two parts (``My Games`` and the game's folder)."""
    parts = pathlib.Path(docs).parts
    drive = [i for i, part in enumerate(parts) if i and part.casefold() == "drive_c"]
    cut = drive[-1] if drive else max(len(parts) - 2, 1)
    return resolve_case(pathlib.Path(*parts[:cut]), parts[cut:])


def fmt_time(ts: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))


def write_backup(path: pathlib.Path, data: bytes, stamp: str, tag: str = "pre-debug-logging") -> pathlib.Path:
    """Write ``data`` (the bytes the edit was computed from) to a new backup beside ``path``; never overwrites."""
    return _write_beside(path, data, f"{path.name}.bak-{stamp}-{tag}")


def keep_copy(path: pathlib.Path, data: bytes) -> pathlib.Path:
    """Write ``data``, what ``path`` holds now, to a new file ``<name>.kept-<stamp>`` beside it before ``path`` is overwritten, and read it back.
    It is no backup of a run: its name matches no backup pattern, so nothing restores, removes or refuses over it. Raises OSError."""
    kept = _write_beside(path, data, f"{path.name}.kept-{time.strftime('%Y%m%d-%H%M%S')}")
    if kept.read_bytes() != data:
        raise OSError(f"{kept} does not read back equal")
    return kept


def _write_beside(path: pathlib.Path, data: bytes, name: str) -> pathlib.Path:
    base = path.with_name(name)
    i = 1
    while True:
        cand = base if i == 1 else base.with_name(f"{base.name}-{i}")
        try:
            fh = open(cand, "xb")  # exclusive create: an existing backup is never replaced or removed
        except FileExistsError:
            i += 1
            continue
        try:  # from here the file is ours: a partial or metadata-less backup must not look like a valid one
            with fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
            shutil.copystat(path, cand)  # a failure here removes the backup and fails the run
        except BaseException:
            cand.unlink(missing_ok=True)
            raise
        return cand


def new_stamped_folder(root: pathlib.Path) -> pathlib.Path:
    """A new folder under ``root`` named by the time, created exclusively: a second one in the same second is ``<stamp>-2``, and so on."""
    root.mkdir(parents=True, exist_ok=True)
    stamp, n = time.strftime("%Y%m%d-%H%M%S"), 1
    while True:
        folder = root / (stamp if n == 1 else f"{stamp}-{n}")
        try:
            folder.mkdir()
            return folder
        except FileExistsError:
            n += 1


def atomic_write(path: pathlib.Path, data: bytes, mode_from: pathlib.Path | None = None) -> None:
    """Replace ``path`` with ``data`` via a temp file in the same folder; keeps the mode, cleans up on failure. When ``path`` is absent
    and ``mode_from`` is given, the mode is that file's; without ``mode_from`` a missing ``path`` raises."""
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        shutil.copymode(mode_from if mode_from is not None and not os.path.lexists(path) else path, tmp)
        os.replace(tmp, path)
    except BaseException:
        pathlib.Path(tmp).unlink(missing_ok=True)
        raise
    try:  # best effort: make the rename durable
        dfd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    except OSError:
        pass


def env_path(name: str, default: pathlib.Path) -> pathlib.Path:
    return pathlib.Path(os.environ.get(name) or default)


def running_text(running: str = "the game is running (the owner may be playing)") -> str:
    """Why a game-running check refused: the plain text for a game process, the launcher-still-up text when only a
    Proton/Steam supervisor still names the exe (a distinct state: the game itself has exited)."""
    st = game_state()
    if st.state == STATE_LINGERING:
        return st.message
    return f"{running}: {st.note}" if st.state == STATE_RUNNING else running

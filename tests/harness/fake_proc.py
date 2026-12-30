"""Test helper (not a test): the fake process table every harness test runs on (conftest's ``fake_proc`` fixture).

The harness's one game check (``common.game_state``, the loader's vendored detector) reads ``common.PROC_ROOT``. The conftest points that
at a folder built here, so no test reads the host's real ``/proc`` and the suite gives the same answer whether or not the owner's game is
running. The seam is a module attribute that only the test suite sets: no flag or variable of the real tool reaches it.

The default table is a quiet machine: ``init`` and this process. A test makes the game appear (``running``), a launcher outlive it
(``lingering``) or the table unreadable (``unreadable``; the detector fails closed and reads it as a running game).
"""

from __future__ import annotations

import os
import pathlib
import tempfile

GAME_EXE = "Civ4BeyondSword"
BOOT_EPOCH = 1_700_000_000   # when the fake machine booted: a start time of N ticks is this plus N / SC_CLK_TCK seconds


def _entry(root: pathlib.Path, pid: int, comm: str, argv: list[str], ppid: int = 1, state: str = "S", start: str = "1", tracer: int = 0) -> None:
    """One process, whole: written aside and renamed into the table, so a watcher thread never reads half an entry."""
    d = _aside(root)
    (d / "comm").write_text(comm + "\n")
    (d / "cmdline").write_bytes(b"\0".join(a.encode() for a in argv) + (b"\0" if argv else b""))
    # the fields after the name run to field 22 (the start time, in ticks), the one the hung-quit ladder compares with the run's record
    (d / "stat").write_text(f"{pid} ({comm}) {state} {ppid} {pid} {pid} 0 -1 4194560 0 0 0 0 0 0 0 0 20 0 1 0 {start}\n")
    (d / "status").write_text(f"Name:\t{comm}\nState:\t{state}\nPid:\t{pid}\nTracerPid:\t{tracer}\n")
    task = d / "task" / str(pid)        # the leader's own thread entry: ptrace attaches per thread, so the ladder reads every one
    task.mkdir(parents=True, exist_ok=True)
    (task / "status").write_text(f"Name:\t{comm}\nState:\t{state}\nPid:\t{pid}\nTracerPid:\t{tracer}\n")
    _gone(root, pid)
    d.rename(root / str(pid))


def _aside(root: pathlib.Path) -> pathlib.Path:
    """A new empty folder beside the table, on the same file system."""
    return pathlib.Path(tempfile.mkdtemp(prefix="aside-", dir=root.parent))


def _gone(root: pathlib.Path, name: object) -> None:
    """An entry leaves the table in one step, as a process does."""
    if (root / str(name)).is_dir():
        (root / str(name)).rename(_aside(root) / "gone")


def mark_proven(run_dir) -> None:
    """Every recorded game of ``run_dir`` is its launch's own, as ``saves_guard.judge_game`` would write after reading its command line."""
    import run_record  # noqa: PLC0415

    for entry in run_record.launches(run_dir):
        if entry.get("pid"):
            run_record.update_launch(run_dir, entry["id"], ("seen", "ended"), origin="proven")


def record_own_game(run_dir, pid: int = 4242, start: str = "1", launcher: int | None = None, launched: float = 1.0) -> None:
    """The run's game as a finished launch leaves it: asked, seen, and judged to be the launch's own."""
    import run_record  # noqa: PLC0415

    launcher = os.getpid() if launcher is None else launcher
    run_record.begin_launch(run_dir, launcher, launched)
    run_record.record_game(run_dir, pid, start, launcher, launched)
    mark_proven(run_dir)


def standing_of(running: bool):
    """What a session fake's ``game_standing`` answers for the game it plays: the run's own while it runs."""
    import own_game  # noqa: PLC0415

    return own_game.Standing(own_game.OWN if running else own_game.NO_GAME)


def prove_games(monkeypatch) -> None:
    """For a test whose watch stands in for a game with no command line: the recorded game counts as the launch's own.
    ``saves_guard.judge_game`` itself is tested in ``test_saves_guard_origin.py``."""
    import saves_guard  # noqa: PLC0415

    monkeypatch.setattr(saves_guard, "judge_game", lambda run_dir, *_a: mark_proven(run_dir) or "")


class FakeProcTable:
    """A /proc-shaped folder under a test's temporary tree."""

    def __init__(self, root: pathlib.Path) -> None:
        self.root = root
        self.reset()

    def reset(self) -> None:
        """A quiet machine: its boot time and identity files, init and this process (a parent shell that merely quotes the exe name would not
        count either)."""
        quiet = {"1", str(os.getpid())}
        if self.root.is_dir():   # the table is never missing in between: that reads as "cannot be read", a game nobody can name
            for entry in list(self.root.iterdir()):
                if entry.name.isdigit() and entry.name not in quiet:
                    _gone(self.root, entry.name)
            return
        self.root.parent.mkdir(parents=True, exist_ok=True)
        root = _aside(self.root)
        (root / "stat").write_text(f"cpu 0 0 0 0\nbtime {BOOT_EPOCH}\n")
        (root / "self" / "ns").mkdir(parents=True)
        (root / "self" / "ns" / "pid").symlink_to("pid:[4026531836]")
        (root / "sys" / "kernel" / "random").mkdir(parents=True)
        (root / "sys" / "kernel" / "random" / "boot_id").write_text("00000000-0000-4000-8000-000000000001\n")
        _entry(root, 1, "init", ["init"], ppid=0)
        _entry(root, os.getpid(), "python3", ["python3", "-m", "pytest"], ppid=1, start="7")   # not a game's "1"
        root.rename(self.root)

    def gone(self, pid: int) -> None:
        """Process ``pid`` ends."""
        _gone(self.root, pid)

    def maps(self, pid: int, text: str | bytes) -> None:
        """``/proc/<pid>/maps`` of a process already in the table, replaced in one step."""
        target = self.root / str(pid) / "maps"
        aside = _aside(self.root) / "maps"
        aside.write_bytes(text.encode("utf-8", "surrogateescape") if isinstance(text, str) else text)
        aside.replace(target)

    def running(self, *pids: int, start: str = "1") -> None:
        """One game process per pid (the Proton image form: comm is the exe's name); ``start`` is its /proc start time (stat field 22)."""
        for pid in pids:
            _entry(self.root, pid, GAME_EXE, [f"Z:\\g\\{GAME_EXE}.exe"], ppid=1, start=start)

    def dying(self, pid: int) -> None:
        """The game's main thread is a zombie while another of its threads still ends: the detector counts it as running."""
        _entry(self.root, pid, GAME_EXE, [], state="Z")
        (self.root / str(pid) / "task" / str(pid + 1)).mkdir()

    def trace(self, pid: int, tracer: int) -> None:
        """``/proc/<pid>/status`` shows ``TracerPid: <tracer>`` (a debugger is attached)."""
        for status in (self.root / str(pid) / "status", self.root / str(pid) / "task" / str(pid) / "status"):
            status.write_text(status.read_text().replace("TracerPid:\t0", f"TracerPid:\t{tracer}"))

    def trace_thread(self, pid: int, tid: int, tracer: int) -> None:
        """A debugger attached to ONE worker thread: the process's own status shows ``TracerPid: 0``, thread ``tid``'s shows ``tracer``."""
        task = self.root / str(pid) / "task" / str(tid)
        task.mkdir(parents=True, exist_ok=True)
        (task / "status").write_text(f"Name:\tworker\nState:\tS\nPid:\t{tid}\nTracerPid:\t{tracer}\n")

    def process(self, pid: int, comm: str, argv: list[str], ppid: int = 1) -> None:
        """Any other process (a winedbg, a wineserver, a reaper...)."""
        _entry(self.root, pid, comm, argv, ppid=ppid)

    def lingering(self, pid: int = 2 ** 22 + 77) -> None:
        """No game process, but a launcher still names the exe: the game is starting or shutting down."""
        _entry(self.root, pid, "reaper", ["/steam/reaper", "SteamLaunch", "AppId=8800", "--", "proton", "waitforexitandrun",
                                         f"/g/{GAME_EXE}.exe"])

    def absent(self) -> None:
        self.reset()

    def unreadable(self) -> None:
        """The table cannot be listed (not there at all): the detector fails closed and reports a running game with no pid."""
        _gone(self.root.parent, self.root.name)


# ------------------------------------------------------------------------------------------------ the real tool, run as a subprocess
#
# A subprocess cannot be given the fake table: no flag, variable or file of the real tool may name one (that would be a way to hide the game),
# so a child of a test that checks the game reads the HOST's table. The guard (conftest's audit hook) therefore refuses to start such a child.
# `reads_the_table` decides from every argument and every shell string, not from argv[0] alone, and by DEFAULT-DENY: only `--help`, a usage
# error the bash dispatcher raises before any Python runs, and the offline `spike` verbs below are allowed. `spike.py` run directly is
# default-deny on its own: any verb but `--help` and the offline verbs reads (it also takes `attach`, `repl` and verbs the dispatcher does not
# route). A harness script run directly is default-deny too, except the offline scripts listed. A tool named INSIDE a string the shell split
# leaves whole (``python3 -c 'subprocess.run(["civ4-test", "status"])'``) cannot be classified, so it reads. It does not depend on the order of
# the tool's own code (a test that wants an offline answer from a verb that checks the game runs that verb in-process on the fake table).

import contextlib
import re
import shlex

DISPATCHER_NAME = "civ4-test"
_KNOWN_TOP = {"status", "spike", "attach", "repl", "session", "launch-hold", "pack-spikes", "pack-phase5", "profile", "new-game", "map-census", "fix001", "auto", "watch-prompts", "replay"}
_KNOWN_SPIKE = {"make-save", "probe-load", "place-markers", "capture", "uninstall", "status", "swap-dll",
                "swap-dll-back", "row-census", "row-compare", "row-probe-log", "mapdump", "maprender", "mapdiff", "mapshot", "await-load", "quick-slot",
                "api-survey", "device-reset", "pak-maps", "pak-log"}
_KNOWN_FIX001 = {"provoke"}
_KNOWN_CENSUS = {"run", "seed-check"}
_KNOWN_AUTO = {"status", "menu", "quit", "load"}
_KNOWN_REPLAY = {"run", "compare"}                                                 # `compare` reads two recordings only
_OFFLINE_SPIKE = {"row-compare", "row-probe-log", "maprender", "mapdiff", "pak-log"}           # read files only, never the game or its process table
_KNOWN_SESSION = {"latitude", "ack", "first-launch"}
_KNOWN_REPL = {"status", "on", "off", "install"}
_KNOWN_PROFILE = {"apply", "plan", "status", "restore"}
_PROCESS_TOOLS = {"pgrep", "pkill", "ps", "pidof", "top", "htop", "pstree"}
# Harness scripts that read files only (never the game, the manager or the process table): run directly, they are allowed. Every other script of
# harness/ (and its fix001/ and guided/ folders) run directly reads by default; probe/ holds the game's own Python 2.4 scripts, never run here.
_OFFLINE_HARNESS_SCRIPTS = {"compare_captures.py", "map_diff.py", "map_render.py", "map_png.py", "pack_results.py"}
_HARNESS_DIR = pathlib.Path(__file__).resolve().parent.parent.parent / "harness"
_HARNESS_SCRIPTS = frozenset(p.name for d in (_HARNESS_DIR, _HARNESS_DIR / "fix001", _HARNESS_DIR / "guided") for p in d.glob("*.py")) - {"spike.py"}
# A name that appears inside a word (a string of code the shell split leaves whole), between delimiters that cannot be part of a file name
_EMBEDDED = re.compile(r"(?:^|[/\s'\",(\[{=])(" + "|".join(re.escape(n) for n in ("civ4-test", "civ4ml-manager", "spike.py", "pgrep", "pkill", "pidof"))
                       + r")(?:[\s'\",)\]}]|$)")
_CONTROL = {";", "&&", "||", "|", "&", "|&", "(", ")"}
_CODE_PUNCTUATION = re.compile(r"^[\[\]{},]+$")       # list or call syntax around a tool named in code: not an argument of the tool
_HELP = {"help", "-h", "--help"}

# civ4-debug-tools' own scripts print or act on the real table (agentrepl_switch.py status prints `game running:`). The fakes of the tests are
# named the same but live in a temporary folder; only a script of the real checkout is refused, unless the run opted in on purpose.
# The opt-in is for a person to use on purpose, with the game down for a clean result (the real script reads the real table).
OPT_IN_REAL_DEBUG_TOOLS = "CIV4_HARNESS_REAL_DEBUG_TOOLS"      # read by the test suite only
_DEBUG_TOOLS_SCRIPTS = {"agentrepl_switch.py", "debug_logging.py", "mem_snapshot.py"}


def flatten(parts) -> list[str]:
    """Every word of every argument: a string with spaces or shell punctuation (a ``bash -c`` body, a ``shell=True`` command) is split like a shell."""
    words: list[str] = []
    for part in parts:
        if isinstance(part, (list, tuple)):
            words.extend(flatten(part))
            continue
        if isinstance(part, (bytes, os.PathLike)):
            part = os.fsdecode(part)
        if not isinstance(part, str):
            continue
        if re.search(r"[\s;&|()]", part):
            try:
                split = list(shlex.shlex(part, posix=True, punctuation_chars=True))
            except ValueError:
                split = part.split()
            # a token that still holds a space was quoted inside the string (a nested ``sh -c '...'``, code's string literal): split it too
            words.extend(flatten(split) if split != [part] else split)
        else:
            words.append(part)
    return words


# The real civ4ml-manager reads the host's process table (its game-running check, `status`'s game_state): a test never starts it, except the
# one opt-in real test, which a person runs with CIV4ML_MANAGER_BIN naming the binary, with the game down (a running game makes the manager refuse and the test fail).
MANAGER_NAME = "civ4ml-manager"


def _real_manager(words: list[str]) -> bool:
    from support import original_env

    opted = original_env("CIV4ML_MANAGER_BIN")
    for w in words:
        if pathlib.PurePath(w).name.startswith(MANAGER_NAME):
            if opted and os.path.realpath(w) == os.path.realpath(opted):
                continue
            return True
    return False


def _real_debug_tools_script(words: list[str]) -> bool:
    from support import original_env

    checkout = original_env("CIV4DBG_REPO") or os.environ.get("CIV4DBG_REPO")
    if not checkout or os.environ.get(OPT_IN_REAL_DEBUG_TOOLS) == "1":
        return False
    root = os.path.realpath(checkout)
    return any(pathlib.PurePath(w).name in _DEBUG_TOOLS_SCRIPTS and os.path.realpath(w).startswith(root + os.sep) for w in words)


def _dispatcher_reads(words: list[str]) -> bool:
    """``words`` follow ``civ4-test`` (or ``spike.py``, whose words start at the verb after it)."""
    if _HELP & set(words) or not words:
        return False
    top = words[0]
    if top not in _KNOWN_TOP:
        return False                       # the dispatcher's own usage error, raised in bash before any Python runs
    sub = words[1] if len(words) > 1 else ""
    if top == "watch-prompts":
        return False                       # reads the state file, LATEST and a session log only: never the process table
    if top == "spike":
        return sub in _KNOWN_SPIKE and sub not in _OFFLINE_SPIKE
    if top == "session":
        return sub in _KNOWN_SESSION
    if top == "repl":
        return sub in _KNOWN_REPL
    if top == "profile":
        return sub in _KNOWN_PROFILE
    if top == "fix001":
        return sub in _KNOWN_FIX001
    if top == "auto":
        return sub in _KNOWN_AUTO
    if top == "map-census":
        return sub in _KNOWN_CENSUS
    if top == "replay":
        return sub == "run"
    return True


def _spike_py_reads(words: list[str]) -> bool:
    """``words`` follow ``spike.py`` run directly: argparse, no bash usage check in front, so every verb reads but help and the offline ones."""
    if _HELP & set(words) or not words:
        return False                       # no verb: argparse's own usage error (the subcommand is required), before anything runs
    return words[0] not in _OFFLINE_SPIKE


def _harness_script(word: str) -> bool:
    p = pathlib.PurePath(word)
    if p.name not in _HARNESS_SCRIPTS or p.name in _OFFLINE_HARNESS_SCRIPTS:
        return False
    if p.parent.name in ("harness", "fix001", "guided"):
        return True
    try:
        return pathlib.Path(word).resolve().is_relative_to(_HARNESS_DIR)
    except OSError:
        return True


def _embedded_tool(words: list[str]) -> bool:
    """A tool named inside a word rather than as one (code in ``python -c``, a list literal): it cannot be classified, so it reads."""
    return any(_EMBEDDED.search(w) and pathlib.PurePath(w).name not in (DISPATCHER_NAME, "spike.py") for w in words)


def reads_the_table(argv) -> bool:
    """True when running ``argv`` (a list, or a shell string) may read the host's real process table: a process tool, a real civ4-debug-tools
    script, or ``civ4-test`` / a harness entry point with a verb that checks the game, wherever it sits in the arguments."""
    words = flatten([argv] if isinstance(argv, (str, bytes)) else list(argv))
    if any(pathlib.PurePath(w).name in _PROCESS_TOOLS for w in words) or _real_debug_tools_script(words) or _real_manager(words):
        return True
    if _embedded_tool(words):
        return True
    for i, w in enumerate(words):
        name = pathlib.PurePath(w).name
        rest: list[str] = []
        if name == DISPATCHER_NAME:
            rest = words[i + 1:]
        elif name == "spike.py":
            rest = words[i + 1:]
        elif _harness_script(w):
            rest = words[i + 1:]
            for j, x in enumerate(rest):
                if x in _CONTROL:
                    rest = rest[:j]
                    break
            if not (_HELP & set(rest)):
                return True
            continue
        else:
            continue
        for j, x in enumerate(rest):
            if x in _CONTROL:
                rest = rest[:j]
                break
        rest = [x for x in rest if not _CODE_PUNCTUATION.match(x)]
        if (_spike_py_reads(rest) if name == "spike.py" else _dispatcher_reads(rest)):
            return True
    return False


# ------------------------------------------------------------------------------------------------ violations stay visible
#
# The audit hook and the guarded detector raise AssertionError where the read starts; code under test with a broad ``except`` could swallow it
# and the test would pass on a quiet fallback. So every refusal is also recorded here, and the conftest's fixture fails the test at teardown
# when any is left. A test that provokes a refusal on purpose does it inside ``refused(...)``, which consumes the record it expected.

VIOLATIONS: list[str] = []


def violation(message: str) -> AssertionError:
    VIOLATIONS.append(message)
    return AssertionError(message)


@contextlib.contextmanager
def refused(match: str):
    import pytest

    before = len(VIOLATIONS)
    with pytest.raises(AssertionError, match=match):
        yield
    assert len(VIOLATIONS) > before, "the refusal was not recorded"
    del VIOLATIONS[before:]

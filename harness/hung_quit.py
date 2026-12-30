"""The module's quit, and the bounded escalation when it hangs (CEF-005 items 14, 15 and 17). The ONE module of the harness that may signal a
process: ``tests/harness/test_no_signal_in_new_tools.py`` holds every other source under ``harness/`` to no signal call.

``quit_game`` ends the game a run launched: it stages the automation module's ``quit`` through AgentRepl and watches the loader log and the game.
Only a quit that was REQUESTED and then did not complete reaches the ladder:

* the clock starts at the module's own ``automation: accepted command=quit seq=<n>`` line (read through ``automation_log``, the one parser of
  those lines), never at AgentRepl's ``auto_taken`` receipt, which a refused command also produces. ``ACCEPTED_WAIT`` (120 s) after that line,
  or ``NO_ACCEPT_WAIT`` (300 s) after the request when no such line arrived, the ladder runs;
* a module that REFUSES the quit (a result word other than ``called``), is absent or disabled (the loader log holds no ``module=automation``
  line once ``accept_timeout`` has passed), or cannot be told apart from absent (no loader log), never reaches it: the caller falls back to
  the operator's Exit Game block and nothing is signalled.

``escalate`` is the ladder itself: refuse unless every guard holds (below), snapshot first (the window, the loader log, PythonErr.log; no
memory-snapshot helper exists in the harness, which the record says), SIGTERM the exact game pid recorded in the run's ``run-game.json``, wait
``TERM_WAIT`` (30 s), then SIGKILL that pid only. The guards are read again, with the pid's /proc start time against the record, before EACH
signal.

The signal goes through a PIDFD, not through the pid number (``signal.pidfd_send_signal``; Python 3.9+, Linux 5.3+; there is no fallback to
a signal by pid number: a host without it refuses). The pidfd is opened BEFORE the first guard read, so it pins the process that held the pid at that
moment; the start time and image are read after the open (a match proves the fd is the recorded process), the slow winedbg scan runs before
those reads, and the signal is sent immediately after them, so a pid reused in the meantime cannot be hit: a pidfd of a dead process answers
ESRCH. It refuses, and never signals, when:

* the run's record is an attach record (``started-by=user``), the run lock is not held by this run, or the game is not proven to be the one the
  run launched (``own_game``; the same check stands before the quit is staged, so such a game is not even asked to quit);
* the pid is gone, or its start time differs from the record (a reused pid), or its image is not the game's: the process the record
  names is not there to signal;
* ``TracerPid`` is other than 0 on the process or on ANY of its threads (``/proc/<pid>/task/*/status``: ptrace attaches per thread), or
  cannot be read, or any ``winedbg`` image is alive anywhere (a debugger is attached or may share the game's wineserver);
* the process table cannot be read (fail closed).

Never the wineserver, the reaper, pressure-vessel, Steam, Heroic or any other process: ``SEND`` is called only with the recorded pid. The
result is always a FAIL with the reason ``hung-quit`` (``hung-quit-<n>.json`` in the run folder), also when a guard refused and the game stays
up; it is never used to cut a test short. A killed Proton game can leave its prefix's wineserver to time out and rarely a stale lock, so a caller
waits for the status check to show no ``lingering`` state before it launches again. What a caller does with the outcome is ``settle_quit``, the one
shared decision (ladder ended the game: FAIL, no block; ladder refused or lost to SIGKILL: the Exit Game block, then FAIL, never a relaunch;
no ladder, module absent or refusing: the block, no FAIL).

Seams (tests only): ``SEND(pid, sig, pidfd)`` (the one signal call; the test suite's conftest replaces it with a refusal), ``PIDFD_OPEN`` and
``PIDFD_CLOSE`` (the conftest replaces them with fakes, so no test opens a pidfd on a real pid), ``common.PROC_ROOT`` (the process table), and
the clock, sleep and window-grab parameters. Standard library only.
"""

from __future__ import annotations

import dataclasses
import json
import os
import pathlib
import re
import shutil
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Sequence

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))  # python3 -I does not add the script folder
import attach  # noqa: E402
import automation_log as AL  # noqa: E402
import common  # noqa: E402
import own_game  # noqa: E402
import profile_run as pr  # noqa: E402
import run_lock  # noqa: E402
import run_record as rr  # noqa: E402
import waits  # noqa: E402

ACCEPTED_WAIT = 120.0      # seconds after the module's `accepted command=quit` line (CEF-005 item 15)
NO_ACCEPT_WAIT = 300.0     # seconds after the request when that line never arrived
MODULE_EXIT_BOUND = waits.MODULE_EXIT_BOUND   # 15 s, from 18 measured quits (data basis in waits.py); seconds after the module's `result=called` within which the process must be gone for the exit to be credited to the module
#   quit. `called` only means SetDone(true) was REQUESTED (the module observes nothing about the game); the engine acts on it between frames, so a
#   game whose main thread is busy (map generation, a modal) ends later or never. Measured (from the runs of 2026-12-16 to 2026-12-18): the
#   loader's `exit-hook` line came 0.15 to 0.16 s after the `called` line (n=4) and `auto quit` printed `called-to-exit 0.0 s` (n=18), all on a
#   Small map in a running game; the 60 s that stood here was a stated guess. 15 s is about 100 times the largest measurement (see waits.py); a quit
#   of a big game has no sample. Every quit records its called-to-exit time (`QuitOutcome.called_to_exit`, `auto quit` prints it, the run's result keeps it): a later exit is reported as a failed quit, never as a module success.
QUIT_NOTICE_SECONDS = 5.0  # a planned quit is announced (session log and desktop notification) this long before it is staged (`announce_quit`)
TERM_WAIT = 30.0           # seconds between SIGTERM and SIGKILL
KILL_WAIT = 10.0           # seconds to look for the end of the process after SIGKILL
LINGER_WAIT = 120.0        # seconds a launcher may still name the exe after the game process is gone (never signalled)
GRAB_TIMEOUT = 90.0
REASON = "hung-quit"
VERDICT = "FAIL"
DISPATCHER = HERE / "civ4-test"
EXIT_FAILED = 1

# The guards' names, as they appear in a refusal.
WINEDBG_IMAGES = ("winedbg", "winedbg.exe")
WINE_LOADERS = ("wine", "wine64", "wine-preloader", "wine64-preloader", "wine-stable", "wine-development")


def _pidfd_open(pid: int) -> int:
    return os.pidfd_open(pid)


def _send(pid: int, sig: int, pidfd: int) -> None:
    """The one signal call in the harness: through the pidfd opened for ``pid`` (never through the number)."""
    signal.pidfd_send_signal(pidfd, sig)


SEND: Callable[[int, int, int], None] = _send   # the one signal call in the harness; the test suite replaces it
PIDFD_OPEN: Callable[[int], int] = _pidfd_open
PIDFD_CLOSE: Callable[[int], None] = os.close


# ------------------------------------------------------------------------------------------------ the guards


def _base(arg: str) -> str:
    return arg.replace("\\", "/").rsplit("/", 1)[-1].strip().lower()


def pid_state(pid: int, start: str) -> str:
    """The recorded process, by its /proc entry: ``alive`` (there, not a zombie, same start time), ``gone`` (no entry, a zombie, or another
    process under the same pid: its start time differs) or ``unknown`` (the entry cannot be read)."""
    try:
        text = (common.PROC_ROOT / str(pid) / "stat").read_text(errors="replace")
    except (FileNotFoundError, ProcessLookupError, NotADirectoryError):
        return "gone"
    except OSError:
        return "unknown"
    fields = run_lock.stat_fields(text)
    if fields is None:
        return "unknown"
    if fields[0] in ("Z", "X", "x"):
        return "gone"
    return "alive" if fields[19] == start else "gone"


def _tracer_of(path: pathlib.Path) -> int | None:
    try:
        text = path.read_text(errors="replace")
    except OSError:
        return None
    m = re.search(r"^TracerPid:\s*(\d+)\s*$", text, re.M)
    return int(m.group(1)) if m else None


def tracer_pid(pid: int) -> int | None:
    """The first non-zero ``TracerPid`` of the process or of any of its threads, else 0; None when it cannot be told (the process status or
    the thread list cannot be read, or a thread's status has no readable TracerPid). ptrace attaches per thread, so a debugger on a worker
    thread shows 0 on the leader's status: every ``/proc/<pid>/task/<tid>/status`` is read. A thread that exited between the listing and the
    read is skipped (a gone thread traces nothing)."""
    entry = common.PROC_ROOT / str(pid)
    leader = _tracer_of(entry / "status")
    if leader is None:
        return None
    try:
        tids = sorted(p.name for p in (entry / "task").iterdir())
    except OSError:
        return None
    found = leader
    for tid in tids:
        path = entry / "task" / tid / "status"
        try:
            text = path.read_text(errors="replace")
        except (FileNotFoundError, ProcessLookupError):
            continue
        except OSError:
            return None
        m = re.search(r"^TracerPid:\s*(\d+)\s*$", text, re.M)
        if not m:
            return None
        if int(m.group(1)) != 0 and found == 0:
            found = int(m.group(1))
    return found


def _image(pid: int) -> tuple[str, list[str]] | None:
    try:
        entry = common.PROC_ROOT / str(pid)
        comm = (entry / "comm").read_text(errors="replace").strip().lower()
        raw = (entry / "cmdline").read_bytes()
    except OSError:
        return None
    return comm, [a.decode("latin-1") for a in raw.split(b"\0") if a]


def is_game_image(pid: int) -> bool:
    """The vendored detector's own image rule (``common.is_game_image``): comm, argv[0] or a wine loader's argv[1] names the game exe."""
    got = _image(pid)
    return got is not None and common.is_game_image(got[0], got[1])


def _is_winedbg(comm: str, argv: list[str]) -> bool:
    """An exact image check, never a text match: comm, argv[0]'s base name or a wine loader's argv[1] base name is ``winedbg``. A process
    whose command line merely CONTAINS the word (this one, a grep, a shell) is not one."""
    if comm in WINEDBG_IMAGES:
        return True
    if argv:
        first = _base(argv[0])
        if first in WINEDBG_IMAGES:
            return True
        if (first in WINE_LOADERS or first.endswith("-preloader")) and len(argv) > 1 and _base(argv[1]) in WINEDBG_IMAGES:
            return True
    return False


def winedbg_alive() -> tuple[list[int], str | None]:
    """(the pids of every winedbg image alive, a problem text or None). A table that cannot be read, or an entry that exists and cannot be
    inspected, is a problem: the caller refuses (fail closed)."""
    try:
        entries = list(common.PROC_ROOT.iterdir())
    except OSError as exc:
        return [], f"the process table cannot be read ({exc})"
    found: list[int] = []
    me = os.getpid()
    for entry in entries:
        if not entry.name.isdigit() or int(entry.name) == me:
            continue
        try:
            comm = (entry / "comm").read_text(errors="replace").strip().lower()
            raw = (entry / "cmdline").read_bytes()
        except (FileNotFoundError, ProcessLookupError):
            continue
        except OSError as exc:
            return found, f"pid {entry.name} cannot be inspected ({exc})"
        if _is_winedbg(comm, [a.decode("latin-1") for a in raw.split(b"\0") if a]):
            found.append(int(entry.name))
    return found, None


def signal_check(pid: int, start: str) -> tuple[str, str]:
    """Whether ``pid`` may be signalled now: ``("ok", "")``, ``("gone", why)`` (the recorded process is not there: nothing to signal) or
    ``("refuse", why)``. Read again before every signal. The order puts the slow read (the winedbg scan over the whole table) first and the
    pid's own reads (start time, image, tracers) last, so the caller sends the signal right after the reads that identify the process."""
    def stat_verdict() -> tuple[str, str] | None:
        state = pid_state(pid, start)
        if state == "gone":
            return "gone", f"pid {pid} is gone, a zombie, or another process now (its /proc start time is not the record's {start})"
        if state == "unknown":
            return "refuse", f"/proc/{pid}/stat cannot be read"
        return None

    early = stat_verdict()
    if early:
        return early
    dbg, problem = winedbg_alive()          # the slow read, before the identifying ones
    if problem:
        return "refuse", problem
    if dbg:
        return "refuse", f"winedbg is alive (pid {', '.join(map(str, dbg))}): a debugger may be attached or share the wineserver"
    again = stat_verdict()                  # from here the reads are the ones nearest the send
    if again:
        return again
    if not is_game_image(pid):
        return "refuse", f"pid {pid} is not the game's image"
    tracer = tracer_pid(pid)
    if tracer is None:
        return "refuse", f"/proc/{pid}/status or its task/*/status shows no readable TracerPid"
    if tracer != 0:
        return "refuse", f"a process (pid {tracer}) is tracing pid {pid} (TracerPid {tracer}): a debugger may be attached"
    last = stat_verdict()                   # the start time once more, last
    return last if last else ("ok", "")


def scope_problem(run: pr.Run | None) -> tuple[str | None, dict | None]:
    """(why the game is not the run's own, None) or (None, the ``run-game.json`` record). A game the run did not launch, one that is not proven to
    be its launch's, and the run's own with another game up beside it (``own_game.standing``) is never asked to quit and never signalled."""
    if run is None:
        return "no run: the game was not launched by a run of this harness", None
    if os.path.lexists(attach.record_path(run.run_dir)):
        return "the run folder holds an attach record (started-by=user): the game is a developer's own, never signalled", None
    try:
        pr.check_lock_is_ours(run)
    except pr.RunError as exc:
        return f"the run lock is not this run's: {exc}", None
    found = own_game.standing(run.run_dir)
    if found.word in (own_game.FOREIGN, own_game.WAITING):
        return found.why, None
    try:
        rec = rr.read_game(run.run_dir)
    except rr.RunRecordError as exc:
        return f"the run's game record is unusable: {exc}", None
    if rec is None:
        return "the run folder records no game this run launched (run-game.json)", None
    return None, rec


def require_own(run: pr.Run | None) -> None:
    """Before a quit is announced or staged: raises ``own_game.NotOwnGame`` unless the game that is up is the run's own (``scope_problem``)."""
    problem, _rec = scope_problem(run)
    if problem:
        raise own_game.NotOwnGame(problem, "<run folder>" if run is None else run.run_dir)


# ------------------------------------------------------------------------------------------------ the evidence


def default_grab(out_dir: pathlib.Path) -> str:
    """The window picture, through the harness's own capture verb (``civ4-test spike capture``); one line on how it went. Never raises."""
    try:
        cp = subprocess.run([str(DISPATCHER), "spike", "capture", "--out-dir", str(out_dir), "--name", "hung-quit", "--method", "import"],
                            capture_output=True, text=True, timeout=GRAB_TIMEOUT)
    except (OSError, subprocess.SubprocessError) as exc:
        return f"window grab failed ({type(exc).__name__}: {exc})"
    return f"window grab exit {cp.returncode}"


@dataclasses.dataclass
class Result:
    """The escalation's record, ``hung-quit-<n>.json`` in the run folder. ``outcome``: ``refused`` (no signal sent), ``gone-before-signal``,
    ``terminated`` (gone after SIGTERM), ``killed`` (gone after SIGKILL), ``survived`` (still there after SIGKILL) or ``exited-late``
    (no signal sent: the game ended later than ``MODULE_EXIT_BOUND`` after the module's ``called``; built by ``quit_game``, not ``escalate``)."""

    verdict: str = VERDICT
    reason: str = REASON
    outcome: str = ""
    refused: str | None = None
    accepted: bool = False
    waited: float = 0.0
    pid: int | None = None
    pid_start: str | None = None
    signals: list[dict] = dataclasses.field(default_factory=list)
    snapshot: dict = dataclasses.field(default_factory=dict)
    record: str | None = None

    def to_dict(self) -> dict:
        return {"schema": "civ4-hung-quit", "version": 1, **dataclasses.asdict(self)}


def snapshot(out_dir: pathlib.Path, sources: Sequence[tuple[str, pathlib.Path | None]], grab: Callable[[pathlib.Path], str]) -> dict:
    """Evidence first: the window, then each source file copied into ``out_dir``. Nothing here may stop the ladder: a failure is recorded."""
    notes: dict = {"dir": str(out_dir), "files": [], "notes": []}
    try:
        notes["notes"].append(grab(out_dir))
    except Exception as exc:  # noqa: BLE001 - a failing grab must not stop the ladder
        notes["notes"].append(f"window grab raised {type(exc).__name__}: {exc}")
    for label, path in sources:
        if path is None or not pathlib.Path(path).is_file():
            notes["notes"].append(f"{label}: not found, not collected")
            continue
        try:
            dest = out_dir / pathlib.Path(path).name
            shutil.copyfile(path, dest)
            notes["files"].append(dest.name)
        except OSError as exc:
            notes["notes"].append(f"{label}: not copied ({exc.strerror or exc})")
    notes["notes"].append("memory snapshot: the harness has no helper for it [gap]")
    return notes


def _next_record(run_dir: pathlib.Path) -> tuple[pathlib.Path, pathlib.Path]:
    for n in range(1, 1000):
        rec, snap = run_dir / f"hung-quit-{n}.json", run_dir / f"hung-quit-{n}"
        if not os.path.lexists(rec) and not os.path.lexists(snap):
            return rec, snap
    raise OSError("no free hung-quit record name")


def _write(rec: pathlib.Path, res: Result) -> None:
    try:
        with open(rec, "x", encoding="utf-8") as fh:
            fh.write(json.dumps(res.to_dict(), indent=2, sort_keys=True) + "\n")
        res.record = str(rec)
    except OSError:
        res.record = None


# ------------------------------------------------------------------------------------------------ the ladder


def _wait_gone(pid: int, start: str, timeout: float, poll: float, clock: Callable[[], float], sleep: Callable[[float], None]) -> bool:
    deadline = clock() + timeout
    while True:
        if pid_state(pid, start) == "gone":
            return True
        if clock() >= deadline:
            return False
        sleep(poll)


def escalate(run: pr.Run | None, *, accepted: bool, waited: float, sources: Sequence[tuple[str, pathlib.Path | None]] = (),
             grab: Callable[[pathlib.Path], str] | None = None, say: Callable[[str], None] = print, poll: float = 1.0,
             clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep) -> Result:
    """The ladder, for a quit that was requested and did not complete (the caller has waited ``ACCEPTED_WAIT`` or ``NO_ACCEPT_WAIT``).
    Always a FAIL ``hung-quit``; ``outcome`` and ``refused`` say what was done. See the module docstring for the guards."""
    res = Result(accepted=accepted, waited=round(waited, 1))
    problem, rec = scope_problem(run)
    if run is None or problem or rec is None:
        res.outcome, res.refused = "refused", problem
        if run is not None:
            _write(_next_record(run.run_dir)[0], res)
        say(f"hung-quit: {problem}; nothing is signalled")
        return res
    pid, start = int(rec["pid"]), str(rec["pid_start"])
    res.pid, res.pid_start = pid, start
    rec_path, snap_dir = _next_record(run.run_dir)
    try:
        pidfd = PIDFD_OPEN(pid)       # before the first guard read: the fd pins the process that holds the pid now
    except ProcessLookupError:
        res.outcome = "gone-before-signal"
        _write(rec_path, res)
        say(f"hung-quit: pid {pid} is not there (no process to open); nothing is signalled")
        return res
    except (OSError, AttributeError) as exc:
        res.outcome = "refused"
        res.refused = f"no pidfd for pid {pid} ({getattr(exc, 'strerror', None) or exc}): a signal by pid number is never sent"
        _write(rec_path, res)
        say(f"hung-quit: {res.refused}; nothing is signalled")
        return res
    try:
        return _ladder(run, res, pid, start, pidfd, rec_path, snap_dir, accepted, waited, sources, grab, say, poll, clock, sleep)
    finally:
        try:
            PIDFD_CLOSE(pidfd)
        except OSError:
            pass


def _ladder(run: pr.Run, res: Result, pid: int, start: str, pidfd: int, rec_path: pathlib.Path, snap_dir: pathlib.Path, accepted: bool,
            waited: float, sources: Sequence[tuple[str, pathlib.Path | None]], grab: Callable[[pathlib.Path], str] | None,
            say: Callable[[str], None], poll: float, clock: Callable[[], float], sleep: Callable[[float], None]) -> Result:
    """The steps of ``escalate`` once the pidfd is open (``escalate`` closes it)."""

    def verdict() -> tuple[str, str]:
        v, why = signal_check(pid, start)
        if v == "gone":
            res.outcome = "gone-before-signal"
        elif v == "refuse":
            res.outcome, res.refused = "refused", why
        return v, why

    v, why = verdict()
    if v != "ok":
        _write(rec_path, res)
        say(f"hung-quit: {why}; nothing is signalled")
        return res
    say(f"hung-quit: the quit did not complete {waited:.0f} s after {'the module accepted it' if accepted else 'it was requested'}; evidence first")
    try:
        snap_dir.mkdir()
        res.snapshot = snapshot(snap_dir, sources, grab or default_grab)   # looked up at call time (a test seam)
    except OSError as exc:
        res.snapshot = {"dir": str(snap_dir), "notes": [f"snapshot folder not made ({exc.strerror or exc})"]}
    for sig, name, wait in ((signal.SIGTERM, "SIGTERM", TERM_WAIT), (signal.SIGKILL, "SIGKILL", KILL_WAIT)):
        v, why = verdict()      # the guards and the pid's start time again, before EACH signal
        if v != "ok":
            break
        try:
            SEND(pid, int(sig), pidfd)
        except OSError as exc:
            res.signals.append({"signal": name, "pid": pid, "error": f"{exc.strerror or exc}"})
            if pid_state(pid, start) == "gone":
                res.outcome = "terminated" if sig == signal.SIGTERM else "killed"
                break
            res.outcome, res.refused = "refused", f"{name} to pid {pid} failed: {exc.strerror or exc}"
            break
        res.signals.append({"signal": name, "pid": pid})
        say(f"hung-quit: {name} sent to the game's pid {pid} (only that pid); waiting {wait:.0f} s")
        if _wait_gone(pid, start, wait, poll, clock, sleep):
            res.outcome = "terminated" if sig == signal.SIGTERM else "killed"
            break
        res.outcome = "survived"
    _write(rec_path, res)
    return res


# ------------------------------------------------------------------------------------------------ the quit


@dataclasses.dataclass
class QuitOutcome:
    """How the game's end came about. ``route``: ``gone`` (no game was up), ``module`` (the process was gone within ``MODULE_EXIT_BOUND`` of the
    module's ``result=called``), ``hung-quit`` (the ladder ended it, or the game ended later than the bound after ``called`` with no signal sent
    (``ladder.outcome == "exited-late"``): a FAIL either way), ``unattributed`` (the process vanished before the module reported the quit as
    called: the end is not attributable to the module quit, and is never a module success) or ``operator`` (the caller shows the Exit Game
    block; ``why`` says why; a FAIL too when ``ladder`` is set)."""

    route: str
    why: str = ""
    ladder: Result | None = None
    called_to_exit: float | None = None    # seconds from the module's `result=called` to the game process being gone (None: no `called` seen, or still up)

    @property
    def failed(self) -> bool:
        return self.ladder is not None


def _game_up(run: pr.Run | None) -> bool:
    """Whether the run's game process is up: the recorded pid with its start time, else the harness's game check (running; a lingering
    launcher is not the game)."""
    if run is not None:
        try:
            rec = rr.read_game(run.run_dir)
        except rr.RunRecordError:
            rec = None
        if rec is not None:
            return pid_state(int(rec["pid"]), str(rec["pid_start"])) != "gone"
    return common.game_state().state == common.STATE_RUNNING


def module_present(tail: AL.LogTail) -> bool:
    return f"module={AL.MODULE_ID} {AL.MODULE_ID}: " in tail.whole()


def announce_quit(say: Callable[[str], None], step: str, delay: float = QUIT_NOTICE_SECONDS, sleep: Callable[[float], None] = time.sleep,
                  notify: Callable[[str, str, str], object] | None = None) -> None:
    """Say, before the run's game is ended through the automation module, that the quit is the run's own and coming in ``delay`` seconds: a
    line (the session log) and, with ``notify``, a desktop notification (``kind`` quit). Then wait ``delay``. Re-run 2 (2026-12-16): the
    window vanished 14 s after a load with nothing said, and the owner reported a crash; it was the run's own planned quit. It stages nothing
    and signals nothing: the quit that follows is ``quit_game``'s."""
    text = f"planned quit of the game in {delay:.0f} s through the automation module (the run ends it: not a crash)"
    say(f"{step}: PLANNED QUIT: {text}")
    if notify is not None:
        notify("quit", step, text)
    if delay > 0:
        sleep(delay)


def quit_game(repl, tail: AL.LogTail, run: pr.Run | None, *, repl_timeout: float = 30.0, accept_timeout: float = waits.MODULE_ACCEPT_TIMEOUT, poll: float = 0.5,
              say: Callable[[str], None] = print, step: str = "quit", err_log: pathlib.Path | None = None,
              grab: Callable[[pathlib.Path], str] | None = None, clock: Callable[[], float] = time.monotonic,
              sleep: Callable[[float], None] = time.sleep) -> QuitOutcome:
    """End the run's game through the automation module's ``quit``; the ladder only after that quit was requested and did not complete.
    Returns the route (``QuitOutcome``); never signals unless ``escalate`` does. ``tail`` is the loader-log tail (``mark`` is called here);
    ``accept_timeout`` is how long no ``accepted`` line may take before the module is judged absent (then the operator, no ladder).
    Raises ``own_game.NotOwnGame`` when a game is up that is not proven to be the run's, before anything is staged and when one is found up after
    the run's own has ended (``quit_outcome`` then says how that one ended): no quit is asked of it, and the operator is not asked to exit it."""
    if not _game_up(run):
        # no game process: a launcher that still names the exe (lingering) is waited for, never signalled, and no quit is staged for it
        return _after_gone(run, QuitOutcome("gone"), say, clock, sleep, poll)
    require_own(run)
    try:
        tail.mark()
        seq = AL.stage(repl, "quit", timeout=repl_timeout)
    except AL.AutomationError as exc:
        return QuitOutcome("operator", str(exc))
    say(f"{step}: quit staged through the automation module (AgentRepl seq {seq})")
    staged_at = clock()
    out = AL.Outcome("quit")
    accepted_at: float | None = None
    called_at: float | None = None
    late_said = False
    judged = False
    while True:
        text = tail.read()
        if text:
            AL.answer_in(text, "quit", out)
        if out.done and out.word != AL.CALLED:
            return QuitOutcome("operator", f"the module refused the quit: {out.lines[-1] if out.lines else out.word}")
        if out.accepted and accepted_at is None:
            accepted_at = clock()
            say(f"{step}: the module took the quit: {out.lines[-1] if out.lines else 'accepted'}")
        if out.done and out.word == AL.CALLED and called_at is None:
            called_at = clock()
        if not _game_up(run):
            break
        now = clock()
        if called_at is not None and not late_said and now - called_at > MODULE_EXIT_BOUND:
            late_said = True
            say(f"{step}: the quit was called {now - called_at:.0f} s ago and the game is still up (its main thread may be busy: map generation or a "
                "modal dialog); an exit now is not credited to the module quit; the ladder runs at its own time")
        if accepted_at is None and not judged and now - staged_at >= accept_timeout:
            judged = True
            if not module_present(tail):
                return QuitOutcome("operator", f"the module did not answer the quit in {accept_timeout:.0f} s and the loader log holds no "
                                               f"`module={AL.MODULE_ID}` line (is the automation module in the run's profile, and enabled?)")
        origin = accepted_at if accepted_at is not None else staged_at
        wait = ACCEPTED_WAIT if accepted_at is not None else NO_ACCEPT_WAIT
        if now - origin >= wait:
            res = escalate(run, accepted=accepted_at is not None, waited=now - origin,
                           sources=[("loader log", tail.path), ("PythonErr.log", err_log)], grab=grab, say=lambda m: say(f"{step}: {m}"),
                           poll=poll, clock=clock, sleep=sleep)
            if res.outcome in ("terminated", "killed", "gone-before-signal"):
                return _after_gone(run, QuitOutcome("hung-quit", "the quit hung and the game was ended by the ladder", res), say, clock, sleep, poll)
            why = res.refused or "the game survived the ladder"
            return QuitOutcome("operator", f"the quit hung ({why})", res)
        sleep(poll)
    ended_at = clock()
    if called_at is None:
        return _after_gone(run, QuitOutcome("unattributed", "the game ended before the module reported the quit as called: the end is not attributable to the "
                                       "module quit (something else ended it)"), say, clock, sleep, poll)
    elapsed = ended_at - called_at
    if elapsed > MODULE_EXIT_BOUND:
        late = Result(outcome="exited-late", accepted=accepted_at is not None, waited=elapsed, refused=None)
        return _after_gone(run, QuitOutcome(REASON, f"the game ended {elapsed:.0f} s after the quit was called, later than the {MODULE_EXIT_BOUND:.0f} s a module "
                                       "quit needs, and no signal was sent: the exit is not credited to the module quit", late, elapsed), say, clock, sleep, poll)
    say(f"{step}: called-to-exit {elapsed:.1f} s: the game ended after the quit was called (bound {MODULE_EXIT_BOUND:.0f} s): the module quit")
    return _after_gone(run, QuitOutcome("module", called_to_exit=elapsed), say, clock, sleep, poll)


@dataclasses.dataclass
class Settled:
    """What the caller does with a ``QuitOutcome`` (``settle_quit``): ``failed`` (the quit hung: a FAIL ``hung-quit``, whether the ladder ended
    the game or refused or lost to it), ``operator_shown`` (the Exit Game block was shown and waited on), ``exited`` (False only when the
    operator's wait ended with the game still up) and ``why`` (the ladder's own words, plus what the operator wait found)."""

    out: QuitOutcome
    failed: bool
    operator_shown: bool
    exited: bool
    why: str


def settle_quit(out: QuitOutcome, say: Callable[[str], None], step: str, operator_exit: Callable[[], bool]) -> Settled:
    """The ONE decision after a quit, shared by ``new_game.end_game``, ``auto.cmd_quit`` and ``guided.lifecycle.quit_and_relaunch`` (AGENTS.md:
    a quit that hangs or is refused falls back to the operator, who exits the game; the script waits on the status check).

    * ``gone``, ``module``: nothing to do. ``hung-quit``: the ladder ENDED the game: a FAIL, no block (none is needed).
    * ``operator``: the game may still be up (the module refused, is absent or disabled; or the ladder REFUSED to signal, or the game survived
      SIGKILL). ``operator_exit()`` shows the Exit Game block and waits for the game to be gone (True) or the wait to end (False). It runs
      whether or not the ladder ran. ``failed`` is True when the ladder ran (the quit hung): the caller records the FAIL and NEVER relaunches
      (AUT-004 Decision 6), the operator's exit changes none of that."""
    failed = out.ladder is not None or out.route == REASON
    if out.route != "operator":
        return Settled(out, failed, False, True, out.why)
    say(f"{step}: {out.why}; falling back to the operator")
    exited = bool(operator_exit())
    why = out.why if exited else f"{out.why}; the game was still up after the Exit Game block".lstrip("; ")
    return Settled(out, failed, True, exited, why)


def _after_gone(run: pr.Run | None, done: QuitOutcome, say: Callable[[str], None], clock: Callable[[], float], sleep: Callable[[float], None],
                poll: float) -> QuitOutcome:
    """The game process is gone: a launcher that still names the exe may take a while; it is waited for, never signalled. So is the run's own
    game while it dies: its main thread is a zombie, which ``pid_state`` calls gone, and its other threads still end, so the detector lists it.
    Any other game that is up now is ``own_game.NotOwnGame``. A record that is unproven or cannot be read names no own game."""
    try:
        rec = None if run is None else rr.read_game(run.run_dir)
    except rr.RunRecordError:
        rec = None
    mine = None if rec is None else (rec["pid"], rec["pid_start"])
    deadline = clock() + LINGER_WAIT
    while common.game_running():
        games = common.games_up()
        up = [g for g in games if g != mine]
        if up:
            exc = own_game.NotOwnGame(f"no game of this run is up ({done.route}), and another game is running (pid "
                                      f"{', '.join(str(pid) for pid, _start in up)})", "<run folder>" if run is None else run.run_dir)
            exc.quit_outcome = done   # type: ignore[attr-defined]  # a hung quit's FAIL is still recorded by the caller
            raise exc
        if clock() >= deadline:
            why = (f"the run's own game (pid {mine[0]}) has not ended {LINGER_WAIT:.0f} s after its main thread did" if mine in games else
                   f"the game process is gone but its launcher still names the exe after {LINGER_WAIT:.0f} s")
            return QuitOutcome("operator", why, done.ladder)
        sleep(poll)
    return done

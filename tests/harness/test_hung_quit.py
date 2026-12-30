"""hung_quit.py: the module's quit and the bounded escalation (CEF-005 item 15), the one place the harness may signal.

Everything runs on the fake process table with the injectable clock; ``hung_quit.SEND`` is replaced by a recorder (conftest makes any other
signal a failed test). Covered: the constants (120 / 300 / 30 s) and the timers keyed on the module's `accepted command=quit` line (and not on
AgentRepl's `auto_taken`); PID-only targeting and the start-time re-check before each signal; every refusal (TracerPid, winedbg by exact
image, an attach record, a foreign run, no record, a pid that is not the game); the FAIL `hung-quit` record; the evidence first; the quit
that is refused or whose module is absent (no signal, the operator); the lifecycle's quit, wait on `lingering`, relaunch.
Each guard has a mutation proof.
"""

from __future__ import annotations

import dataclasses
import json
import os
import re
import signal
import time
import types

import pytest
from test_launch_hold import in_place, run  # noqa: F401  (the fixture: a started run over the fake manager)
from test_new_game import LOG_NAME, MODULE
from test_profile_run import world  # noqa: F401

import attach
import automation_log as AL
import hung_quit as hq
import own_game
import run_record as rr
from fake_proc import record_own_game
from guided import lifecycle as lc

ORIGINAL_GRAB = hq.default_grab
GAME_PID = 4242
TERM, KILL = int(signal.SIGTERM), int(signal.SIGKILL)
ACCEPTED = MODULE + "accepted command=quit seq=1\n"
CALLED = MODULE + "command=quit seq=1 result=called\n"
INIT = MODULE + "menu pump on\n"


class Clock:
    """A clock that only the sleep moves, so a ladder of minutes runs at once."""

    def __init__(self) -> None:
        self.t = 0.0
        self.hooks: list = []

    def now(self) -> float:
        return self.t

    def sleep(self, d: float) -> None:
        self.t += d
        assert self.t < 5000, "runaway fake clock: a quit loop that never ends (a mutation that stops the ladder must fail here, not hang)"
        for hook in list(self.hooks):
            hook(self.t)


class Signals:
    """Replaces ``hung_quit.SEND``: records (time, pid, signal); ``ends`` names the signals that end the game."""

    def __init__(self, monkeypatch, clock: Clock, proc, ends: tuple[int, ...] = (TERM,)) -> None:
        self.sent: list[tuple[float, int, int]] = []
        self.fds: list[int | None] = []
        self.events: list[str] = []
        self.clock, self.proc, self.ends = clock, proc, ends
        monkeypatch.setattr(hq, "SEND", self)
        real = hq.signal_check

        def traced(pid, start):
            self.events.append("check")
            return real(pid, start)

        monkeypatch.setattr(hq, "signal_check", traced)

    def __call__(self, pid: int, sig: int, pidfd: int | None = None) -> None:
        self.events.append("send")
        self.sent.append((self.clock.t, pid, sig))
        self.fds.append(pidfd)
        if sig in self.ends:
            self.proc.absent()

    @property
    def pairs(self) -> list[tuple[int, int]]:
        return [(p, s) for _t, p, s in self.sent]


@pytest.fixture
def game(run, fake_proc):  # noqa: F811
    """The run's game: ``run-game.json`` names pid 4242 with start time 1, and the fake table shows it."""
    record_own_game(run.run_dir, GAME_PID)
    fake_proc.running(GAME_PID)
    run.proc = fake_proc
    run.clock = Clock()
    (run.game / "civ4ml").mkdir(parents=True, exist_ok=True)
    run.loader_log = run.game / "civ4ml" / LOG_NAME
    run.loader_log.write_text("")
    run.err_log = run.tmp / "PythonErr.log"
    run.err_log.write_text("Traceback: none\n")
    return run


def logline(w, text: str) -> None:
    with open(w.loader_log, "a") as fh:
        fh.write(text)


class Repl:
    """AgentRepl: staging the quit succeeds (``staged=1``) and prints AgentRepl's own `auto_taken` receipt, which says nothing about the module."""

    def __init__(self, w, on_stage=None, fail: bool = False) -> None:
        self.w, self.on_stage, self.fail, self.requests = w, on_stage, fail, []

    def request(self, code, write=False, timeout=None, **_kw):
        self.requests.append((code, write))
        if self.fail:
            return 5, "", "refused: no ENABLE_WRITE"
        if self.on_stage:
            self.on_stage()
        return 0, "staged=1\nauto_taken: seq=1 command=quit\n", ""


def quit_now(w, repl, **kw):
    tail = AL.LogTail(w.game)
    clk = w.clock
    say: list[str] = []
    out = hq.quit_game(repl, tail, w.run, poll=1.0, say=say.append, err_log=w.err_log, clock=clk.now, sleep=clk.sleep, **kw)
    out.said = say
    return out


def ladder(w, **kw):
    clk = w.clock
    return hq.escalate(w.run, accepted=True, waited=120.0, sources=[("loader log", w.loader_log), ("PythonErr.log", w.err_log)], say=lambda m: None,
                       clock=clk.now, sleep=clk.sleep, **kw)


def records(w) -> list[dict]:
    return [json.loads(p.read_text()) for p in sorted(w.run_dir.glob("hung-quit-*.json"))]


# ---------------------------------------------------------------------------------------------------- the constants

def test_the_ladder_waits_are_120_300_and_30_seconds():
    assert (hq.ACCEPTED_WAIT, hq.NO_ACCEPT_WAIT, hq.TERM_WAIT) == (120.0, 300.0, 30.0)


# ---------------------------------------------------------------------------------------------------- the ladder itself

def test_sigterm_to_the_recorded_pid_ends_the_game_and_the_result_is_a_fail_hung_quit(game, monkeypatch):
    sig = Signals(monkeypatch, game.clock, game.proc)
    res = ladder(game)
    assert sig.pairs == [(GAME_PID, TERM)] and res.outcome == "terminated"
    assert (res.verdict, res.reason) == ("FAIL", "hung-quit")
    (rec,) = records(game)
    assert rec["verdict"] == "FAIL" and rec["reason"] == "hung-quit" and rec["pid"] == GAME_PID and rec["signals"] == [{"signal": "SIGTERM", "pid": GAME_PID}]


def test_a_game_that_ignores_sigterm_gets_sigkill_30_seconds_later_and_nothing_else(game, monkeypatch):
    sig = Signals(monkeypatch, game.clock, game.proc, ends=(KILL,))
    res = ladder(game)
    assert sig.pairs == [(GAME_PID, TERM), (GAME_PID, KILL)] and res.outcome == "killed"
    gap = sig.sent[1][0] - sig.sent[0][0]
    assert hq.TERM_WAIT <= gap <= hq.TERM_WAIT + 1.0           # SIGKILL no earlier than 30 s after SIGTERM
    assert sig.events == ["check", "check", "send", "check", "send"]   # the guards read again before EACH signal (first: the entry check)


def test_a_game_that_survives_sigkill_is_recorded_survived_and_still_a_fail(game, monkeypatch):
    Signals(monkeypatch, game.clock, game.proc, ends=())
    res = ladder(game)
    assert res.outcome == "survived" and (res.verdict, res.reason) == ("FAIL", "hung-quit")
    assert [s["signal"] for s in res.signals] == ["SIGTERM", "SIGKILL"]


def test_only_the_recorded_pid_is_ever_signalled_beside_a_wineserver_a_reaper_and_steam(game, monkeypatch):
    for pid, comm, argv in ((5000, "wineserver", ["/proton/wineserver", "-f"]), (5001, "reaper", ["/steam/reaper", "SteamLaunch"]),
                            (5002, "steam", ["/usr/bin/steam"]), (5003, "pressure-vessel", ["pv-adverb"])):
        game.proc.process(pid, comm, argv)
    sig = Signals(monkeypatch, game.clock, game.proc, ends=(KILL,))
    ladder(game)
    assert {p for p, _s in sig.pairs} == {GAME_PID} and len(sig.pairs) == 2


def test_the_pid_start_time_is_read_against_the_record_before_each_signal(game, monkeypatch):
    """The evidence takes time; if the pid is another process by then (reused), nothing is sent."""
    sig = Signals(monkeypatch, game.clock, game.proc)

    def reuse(_out_dir):
        game.proc.running(GAME_PID, start="999")       # the same pid, a process that started later
        return "grabbed"

    res = ladder(game, grab=reuse)
    assert sig.sent == [] and res.outcome == "gone-before-signal" and (res.verdict, res.reason) == ("FAIL", "hung-quit")


def test_a_reused_pid_at_the_start_is_not_signalled(game, monkeypatch):
    game.proc.running(GAME_PID, start="777")
    refused(game, monkeypatch, "which has ended")


def test_a_second_game_beside_the_runs_own_refuses_the_ladder(game, monkeypatch):
    game.proc.running(GAME_PID + 1, start="9")
    refused(game, monkeypatch, f"pid {GAME_PID + 1}: a game is running that is not the one this run launched")


def test_a_game_that_is_not_proven_to_be_the_launchs_is_not_signalled(game, monkeypatch):
    rr.update_launch(game.run_dir, rr.launches(game.run_dir)[-1]["id"], ("seen",), origin="unproven", origin_why="it started 90 s after the reply")
    refused(game, monkeypatch, "it started 90 s after the reply")


def test_the_evidence_is_collected_before_the_first_signal(game, monkeypatch):
    sig = Signals(monkeypatch, game.clock, game.proc)
    order: list[str] = []
    monkeypatch.setattr(hq, "SEND", lambda pid, s, fd=None: (order.append("send"), game.proc.absent()))

    def grab(out_dir):
        (out_dir / "hung-quit.png").write_bytes(b"png")
        order.append("grab")
        return "window grab exit 0"

    res = ladder(game, grab=grab)
    assert order == ["grab", "send"]
    snap = res.snapshot
    assert sorted(snap["files"]) == sorted([game.loader_log.name, "PythonErr.log"]) and (game.run_dir / "hung-quit-1" / "PythonErr.log").is_file()
    assert any("memory snapshot" in n and "[gap]" in n for n in snap["notes"]) and sig.sent == []


def test_a_failing_window_grab_does_not_stop_the_ladder(game, monkeypatch):
    sig = Signals(monkeypatch, game.clock, game.proc)

    def boom(_d):
        raise RuntimeError("no display")

    res = ladder(game, grab=boom)
    assert sig.pairs == [(GAME_PID, TERM)] and any("no display" in n for n in res.snapshot["notes"])


# ---------------------------------------------------------------------------------------------------- the refusals

def refused(game, monkeypatch, why: str):
    sig = Signals(monkeypatch, game.clock, game.proc)
    res = ladder(game)
    assert sig.sent == [], "a refusal never signals"
    assert res.outcome == "refused" and why in (res.refused or "")
    assert (res.verdict, res.reason) == ("FAIL", "hung-quit") and records(game)[0]["refused"] == res.refused
    return res


def test_a_tracer_on_the_game_refuses(game, monkeypatch):
    game.proc.trace(GAME_PID, 31337)
    refused(game, monkeypatch, "TracerPid 31337")


def test_a_status_file_with_no_tracerpid_refuses(game, monkeypatch):
    (game.proc.root / str(GAME_PID) / "status").write_text("Name:\tx\n")
    refused(game, monkeypatch, "TracerPid")


@pytest.mark.parametrize("comm,argv", [("winedbg", ["winedbg", "--gdb", "4242"]), ("winedbg.exe", ["Z:\\opt\\wine\\winedbg.exe"]),
                                       ("wine64-preloader", ["wine64-preloader", "/opt/wine/winedbg.exe", "--auto"]),
                                       ("x", ["/usr/lib/wine/WINEDBG.EXE"])])
def test_any_winedbg_alive_refuses(game, monkeypatch, comm, argv):
    game.proc.process(6000, comm, argv)
    refused(game, monkeypatch, "winedbg is alive")


def test_a_command_line_that_only_mentions_winedbg_is_not_a_winedbg(game, monkeypatch):
    """The check is on the image, not on text: this very test's command line, a grep or a shell that quotes the word do not refuse."""
    game.proc.process(6001, "bash", ["bash", "-c", "echo winedbg is not running"])
    game.proc.process(6002, "grep", ["grep", "winedbg", "/tmp/x"])
    sig = Signals(monkeypatch, game.clock, game.proc)
    res = ladder(game)
    assert res.outcome == "terminated" and sig.pairs == [(GAME_PID, TERM)]


def test_an_attach_record_refuses_a_developers_own_game(game, monkeypatch):
    attach.record_path(game.run_dir).write_text(json.dumps({"schema": 1, "started-by": "user", "go-ahead": "user-launch"}))
    refused(game, monkeypatch, "attach record")


def test_a_run_lock_that_is_not_this_runs_refuses(game, monkeypatch):
    sig = Signals(monkeypatch, game.clock, game.proc)
    other = dataclasses.replace(game.run, run_id="some-other-run")
    res = hq.escalate(other, accepted=True, waited=120.0, say=lambda m: None, clock=game.clock.now, sleep=game.clock.sleep)
    assert sig.sent == [] and res.outcome == "refused" and "run lock" in res.refused


def test_no_run_means_no_signal(game, monkeypatch):
    sig = Signals(monkeypatch, game.clock, game.proc)
    res = hq.escalate(None, accepted=True, waited=120.0, say=lambda m: None, clock=game.clock.now, sleep=game.clock.sleep)
    assert sig.sent == [] and res.outcome == "refused"


def test_a_game_the_run_did_not_launch_has_no_record_and_is_not_signalled(game, monkeypatch):
    rr.game_path(game.run_dir).unlink()
    refused(game, monkeypatch, "no launch of this run recorded as its own")


def test_a_pid_that_is_not_the_games_image_refuses(game, monkeypatch):
    game.proc.process(GAME_PID, "bash", ["bash"])
    refused(game, monkeypatch, "not the game's image")


def test_an_unreadable_process_table_refuses(game, monkeypatch):
    sig = Signals(monkeypatch, game.clock, game.proc)
    monkeypatch.setattr(hq, "pid_state", lambda pid, start: "unknown")
    res = ladder(game)
    assert sig.sent == [] and res.outcome == "refused"


def test_a_record_that_is_still_launching_names_no_game(game, monkeypatch):
    rr.begin_launch(game.run_dir, os.getpid(), time.time())
    refused(game, monkeypatch, "not recorded and judged yet")


# ---------------------------------------------------------------------------------------------------- the timers (quit_game)

def keyed(w, accepted_at: float | None):
    """A log that gains the module's accepted line when the clock reaches ``accepted_at`` (never when None)."""
    logline(w, INIT)
    done = {"x": False}

    def hook(t):
        if accepted_at is not None and t >= accepted_at and not done["x"]:
            done["x"] = True
            logline(w, ACCEPTED + CALLED)

    w.clock.hooks.append(hook)


def test_the_120_second_timer_starts_at_the_modules_accepted_line(game, monkeypatch):
    sig = Signals(monkeypatch, game.clock, game.proc)
    keyed(game, accepted_at=40.0)
    out = quit_now(game, Repl(game))
    assert out.route == "hung-quit" and out.ladder.accepted is True
    first = sig.sent[0][0]
    assert 40.0 + hq.ACCEPTED_WAIT <= first <= 40.0 + hq.ACCEPTED_WAIT + 3.0, first


def test_without_an_accepted_line_the_wait_is_300_seconds_and_agentrepls_auto_taken_does_not_start_the_120(game, monkeypatch):
    sig = Signals(monkeypatch, game.clock, game.proc)
    keyed(game, accepted_at=None)            # the module logged its init only; AgentRepl's request printed `auto_taken`
    out = quit_now(game, Repl(game))
    assert out.route == "hung-quit" and out.ladder.accepted is False
    first = sig.sent[0][0]
    assert hq.NO_ACCEPT_WAIT <= first <= hq.NO_ACCEPT_WAIT + 3.0, first
    assert not any(t < hq.NO_ACCEPT_WAIT for t, _p, _s in sig.sent)


def test_the_game_ending_by_itself_long_after_the_accepted_line_is_never_signalled_and_never_a_module_success(game, monkeypatch):
    sig = Signals(monkeypatch, game.clock, game.proc)
    keyed(game, accepted_at=5.0)
    game.clock.hooks.append(lambda t: game.proc.absent() if t >= 100 else None)       # 95 s after `called`: the owner's Steam stop, not the quit
    out = quit_now(game, Repl(game))
    assert out.route == "hung-quit" and out.failed and out.ladder.outcome == "exited-late" and out.ladder.waited > hq.MODULE_EXIT_BOUND
    assert sig.sent == [] and records(game) == []
    assert any("still up" in m and "not credited" in m for m in out.said)     # said once the bound passed with the game still up


def test_a_game_gone_within_the_bound_after_called_is_the_module_quit(game, monkeypatch):
    sig = Signals(monkeypatch, game.clock, game.proc)
    keyed(game, accepted_at=5.0)
    game.clock.hooks.append(lambda t: game.proc.absent() if t >= 5.0 + hq.MODULE_EXIT_BOUND - 5 else None)
    out = quit_now(game, Repl(game))
    assert out.route == "module" and out.ladder is None and not out.failed and sig.sent == []
    assert out.called_to_exit is not None and 0 <= out.called_to_exit <= hq.MODULE_EXIT_BOUND     # recorded: the first live quit measures it


def test_the_bound_is_15_seconds_from_the_measured_quits_and_below_the_ladder():
    assert hq.MODULE_EXIT_BOUND == 15.0 < hq.ACCEPTED_WAIT   # 60 s before the 2026-12-18 retune; the ladder's own waits (120/300/30 s) are not retuned


def test_a_game_that_vanishes_before_the_module_called_is_not_attributable_to_the_quit(game, monkeypatch):
    sig = Signals(monkeypatch, game.clock, game.proc)
    keyed(game, accepted_at=None)             # the module logged no accepted or called line
    game.clock.hooks.append(lambda t: game.proc.absent() if t >= 10 else None)
    out = quit_now(game, Repl(game))
    assert out.route == "unattributed" and "not attributable" in out.why and not out.failed and out.ladder is None and sig.sent == []
    sq = hq.settle_quit(out, lambda m: None, "t", lambda: pytest.fail("no operator block for a game that is gone"))
    assert not sq.failed and sq.exited and not sq.operator_shown


def test_a_late_exit_is_settled_as_a_failed_hung_quit_with_no_block_and_no_relaunch(game, monkeypatch):
    Signals(monkeypatch, game.clock, game.proc)
    keyed(game, accepted_at=5.0)
    game.clock.hooks.append(lambda t: game.proc.absent() if t >= 100 else None)
    out = quit_now(game, Repl(game))
    assert out.called_to_exit > hq.MODULE_EXIT_BOUND
    sq = hq.settle_quit(out, lambda m: None, "t", lambda: pytest.fail("the game is gone: no Exit Game block"))
    assert sq.failed and not sq.operator_shown


def test_a_module_that_refuses_the_quit_means_the_operator_and_no_signal(game, monkeypatch):
    sig = Signals(monkeypatch, game.clock, game.proc)
    logline(game, INIT)
    out = quit_now(game, Repl(game, on_stage=lambda: logline(game, MODULE + "command=quit seq=1 result=gate-kind kind=hotseat\n")))
    assert out.route == "operator" and "refused the quit" in out.why and out.ladder is None
    assert sig.sent == [] and game.clock.t < 5 and records(game) == []


def test_a_module_that_is_absent_or_disabled_means_the_operator_and_no_signal(game, monkeypatch):
    sig = Signals(monkeypatch, game.clock, game.proc)
    logline(game, "seq=0000000001 10:00:00 tid=1 INFO core: loader up\n")      # a session log with no automation module line at all
    out = quit_now(game, Repl(game), accept_timeout=30.0)
    assert out.route == "operator" and "no `module=automation` line" in out.why and sig.sent == []
    assert 30.0 <= game.clock.t <= 33.0 and game.proc  # judged at the accept timeout, never after the 300 s


def test_no_loader_log_at_all_cannot_tell_absent_from_hung_so_it_never_signals(game, monkeypatch):
    sig = Signals(monkeypatch, game.clock, game.proc)
    game.loader_log.unlink()
    out = quit_now(game, Repl(game))
    assert out.route == "operator" and sig.sent == []


def test_a_quit_that_cannot_be_staged_means_the_operator_and_no_signal(game, monkeypatch):
    sig = Signals(monkeypatch, game.clock, game.proc)
    out = quit_now(game, Repl(game, fail=True))
    assert out.route == "operator" and "was not staged" in out.why and sig.sent == []


def test_a_ladder_that_refuses_hands_the_game_to_the_operator_and_is_still_a_fail(game, monkeypatch):
    sig = Signals(monkeypatch, game.clock, game.proc)
    game.proc.trace(GAME_PID, 4)
    keyed(game, accepted_at=1.0)
    out = quit_now(game, Repl(game))
    assert out.route == "operator" and out.failed and out.ladder.outcome == "refused" and sig.sent == []
    assert (out.ladder.verdict, out.ladder.reason) == ("FAIL", "hung-quit")


def test_a_launcher_that_lingers_after_the_game_is_waited_for_and_never_signalled(game, monkeypatch):
    sig = Signals(monkeypatch, game.clock, game.proc)
    keyed(game, accepted_at=1.0)

    def end(t):
        if t >= 10 and (game.proc.root / str(GAME_PID)).exists():
            game.proc.absent()
            game.proc.lingering()
        if t >= 60:
            game.proc.absent()

    game.clock.hooks.append(end)
    out = quit_now(game, Repl(game))
    assert out.route == "module" and sig.sent == [] and game.clock.t >= 60


def test_a_launcher_that_lingers_for_ever_ends_in_the_operator_not_a_signal(game, monkeypatch):
    sig = Signals(monkeypatch, game.clock, game.proc)
    keyed(game, accepted_at=1.0)
    game.clock.hooks.append(lambda t: (game.proc.absent(), game.proc.lingering()) if t >= 10 and (game.proc.root / str(GAME_PID)).exists() else None)
    out = quit_now(game, Repl(game))
    assert out.route == "operator" and "launcher still names the exe" in out.why and sig.sent == []


def test_a_game_whose_last_threads_never_end_is_named_and_the_launcher_is_not_blamed(game, monkeypatch):
    sig = Signals(monkeypatch, game.clock, game.proc)
    keyed(game, accepted_at=1.0)
    game.clock.hooks.append(lambda t: game.proc.dying(GAME_PID) if t >= 10 else None)
    out = quit_now(game, Repl(game))
    assert out.route == "operator" and f"own game (pid {GAME_PID}) has not ended" in out.why and "launcher" not in out.why and sig.sent == []


@pytest.mark.parametrize("by", ["module", "hung-quit"])
def test_the_runs_own_game_is_waited_for_while_its_last_threads_end(game, monkeypatch, by):
    """Its main thread is a zombie for 3 s: the detector still lists the game, and it is not "another game"."""
    sig = Signals(monkeypatch, game.clock, game.proc)
    until: list[float] = []

    def die():
        game.proc.dying(GAME_PID)
        until.append(game.clock.t + 3)

    def staged():
        logline(game, ACCEPTED + (CALLED if by == "module" else ""))
        if by == "module":
            die()

    logline(game, INIT)
    sig.proc = types.SimpleNamespace(absent=die)       # what SIGTERM does here
    game.clock.hooks.append(lambda t: game.proc.absent() if until and t >= until[0] else None)
    out = quit_now(game, Repl(game, on_stage=staged))
    assert out.route == by and game.clock.t >= until[0] and len(sig.sent) == (by == "hung-quit")


@pytest.mark.parametrize("record", ["damaged", "unproven"])
def test_a_record_that_names_no_own_game_does_not_stop_the_wait_for_the_launcher(game, record):
    if record == "damaged":
        rr.game_path(game.run_dir).write_text("{not json")
    else:
        rr.update_launch(game.run_dir, rr.launches(game.run_dir)[-1]["id"], ("seen",), origin="unproven", origin_why="x")
    game.proc.absent()
    game.proc.lingering()
    game.clock.hooks.append(lambda t: game.proc.absent() if t >= 5 else None)
    assert quit_now(game, Repl(game)).route == "gone" and game.clock.t >= 5


# ---------------------------------------------------------------------------------------------------- the lifecycle: quit, wait, relaunch

class Launcher:
    """Replaces the one launcher (``launch_hold.start_game``) and the checks before it; records the status the launch saw."""

    def __init__(self, monkeypatch, w, states) -> None:
        self.calls: list[dict] = []
        self.polls = 0
        self.states = list(states)
        self.w = w

        class Load:
            src = w.run_dir / "x.CivBeyondSwordSave"
            sha = "0" * 64
            copy = w.run_dir / "copies" / "x.CivBeyondSwordSave"

        monkeypatch.setattr(lc.lh, "plan_load", lambda *a, **k: Load)
        monkeypatch.setattr(lc.saves, "prepare_save_copy", lambda *a, **k: None)
        monkeypatch.setattr(lc.lh, "prepare", lambda *a, **k: None)

        def start(run, client, mod, load_copy, note):
            self.calls.append({"mod": mod, "load_copy": load_copy, "polls": self.polls})
            return 5151

        monkeypatch.setattr(lc.lh, "start_game", start)

    def state(self) -> str:
        self.polls += 1
        return self.states.pop(0) if len(self.states) > 1 else self.states[0]


def relaunch(w, repl, launcher, **kw):
    clk = w.clock
    return lc.quit_and_relaunch(w.run, object(), repl, AL.LogTail(w.game), load_save=w.run_dir / "x.CivBeyondSwordSave", save_copy_dir="c", no_mod=True,
                                say=lambda m: None, poll=1.0, err_log=w.err_log, state=launcher.state, clock=clk.now, sleep=clk.sleep, **kw)


def test_the_relaunch_waits_until_the_status_shows_neither_running_nor_lingering(game, monkeypatch):
    Signals(monkeypatch, game.clock, game.proc)
    keyed(game, accepted_at=1.0)
    game.clock.hooks.append(lambda t: game.proc.absent() if t >= 5 else None)
    launcher = Launcher(monkeypatch, game, ["running", "lingering", "lingering", "lingering", "absent"])
    out = relaunch(game, Repl(game), launcher)
    assert out.ok and out.route == "module" and out.pid == 5151
    assert launcher.calls and launcher.calls[0]["polls"] == 5, "the launch came only once the status check read `absent` (after two `lingering` reads)"
    assert launcher.calls[0]["load_copy"].name == "x.CivBeyondSwordSave"


def test_a_status_that_never_clears_stops_the_relaunch_without_a_signal(game, monkeypatch):
    sig = Signals(monkeypatch, game.clock, game.proc)
    keyed(game, accepted_at=1.0)
    game.clock.hooks.append(lambda t: game.proc.absent() if t >= 5 else None)
    launcher = Launcher(monkeypatch, game, ["lingering"])
    out = relaunch(game, Repl(game), launcher, down_timeout=20.0)
    assert not out.ok and "lingering" in out.why and launcher.calls == [] and sig.sent == []


@pytest.mark.parametrize("mode", ["refused", "absent", "write-off"])
def test_when_the_module_cannot_quit_the_operator_exit_game_block_is_shown_and_nothing_is_signalled(game, monkeypatch, mode):
    sig = Signals(monkeypatch, game.clock, game.proc)
    shown: list[str] = []

    def banner(_log, step, text, _detail=()):
        shown.append(text)
        game.proc.absent()

    monkeypatch.setattr(lc.prompts, "operator_banner", banner)
    repl = Repl(game, fail=mode == "write-off")
    if mode == "refused":
        logline(game, INIT)
        repl.on_stage = lambda: logline(game, MODULE + "command=quit seq=1 result=gate-kind kind=hotseat\n")
    if mode == "absent":
        logline(game, "seq=0000000001 10:00:00 tid=1 INFO core: loader up\n")
    launcher = Launcher(monkeypatch, game, ["absent"])
    out = relaunch(game, repl, launcher)
    assert shown == ["Exit Game (quit to the desktop)"] and out.ok and out.route == "operator" and sig.sent == []
    assert out.verdict is None


def test_a_hung_quit_ended_by_the_ladder_is_a_fail_and_there_is_no_relaunch(game, monkeypatch):
    Signals(monkeypatch, game.clock, game.proc)
    keyed(game, accepted_at=1.0)
    launcher = Launcher(monkeypatch, game, ["absent"])
    out = relaunch(game, Repl(game), launcher)
    assert not out.ok and (out.verdict, out.reason, out.route) == ("FAIL", "hung-quit", "hung-quit") and launcher.calls == []


def test_an_operator_that_does_not_exit_the_game_leaves_it_alone(game, monkeypatch):
    sig = Signals(monkeypatch, game.clock, game.proc)
    monkeypatch.setattr(lc.prompts, "operator_banner", lambda *a, **k: None)
    logline(game, INIT)
    launcher = Launcher(monkeypatch, game, ["running"])
    out = relaunch(game, Repl(game, on_stage=lambda: logline(game, MODULE + "command=quit seq=1 result=gate-kind kind=hotseat\n")), launcher, exit_timeout=30.0)
    assert not out.ok and "still up" in out.why and launcher.calls == [] and sig.sent == []


# ---------------------------------------------------------------------------------------------------- the module itself

def test_the_source_has_exactly_one_signal_call_and_it_takes_the_recorded_pid_only():
    text = (pathlib_root() / "harness/hung_quit.py").read_text()
    assert len(re.findall(r"\bsignal\.pidfd_send_signal\(", text)) == 1 and not re.search(r"\bos\.kill\b", text)
    assert text.count("SEND(pid, int(sig), pidfd)") == 1 and len(re.findall(r"(?<![\w.`])SEND\(", text)) == 1
    assert not re.search(r"\bkillpg\b|\bpkill\b|\bkillall\b|\bshell\s*=\s*True|\._is_image|\b_gp\b", text)


# ---------------------------------------------------------------------------------------------------- the pidfd (no signal by pid number)

def test_the_default_send_goes_through_the_pidfd_and_never_through_the_pid_number(monkeypatch):
    seen: list[tuple] = []
    monkeypatch.setattr(signal, "pidfd_send_signal", lambda fd, sig: seen.append((fd, sig)))
    monkeypatch.setattr(os, "kill", lambda *a: pytest.fail("os.kill was called"))
    hq._send(4242, TERM, 77)
    assert seen == [(77, TERM)]


def test_the_default_pidfd_open_is_a_real_pidfd_that_pidfd_send_signal_accepts():
    """The two calls exist on this Python and kernel (3.9+, Linux 5.3+): the null signal to this very process, through its own pidfd."""
    fd = hq._pidfd_open(os.getpid())
    try:
        hq._send(os.getpid(), 0, fd)
    finally:
        os.close(fd)


def test_the_pidfd_is_opened_before_the_first_guard_read_handed_to_every_send_and_closed(game, monkeypatch):
    events: list[str] = []
    sig = Signals(monkeypatch, game.clock, game.proc, ends=(KILL,))
    monkeypatch.setattr(hq, "PIDFD_OPEN", lambda pid: (events.append(f"open {pid}"), 31000 + pid)[1])
    monkeypatch.setattr(hq, "PIDFD_CLOSE", lambda fd: events.append(f"close {fd}"))
    real_check = hq.signal_check
    monkeypatch.setattr(hq, "signal_check", lambda pid, start: (events.append("check"), real_check(pid, start))[1])
    ladder(game)
    assert events[0] == f"open {GAME_PID}" and events[1] == "check" and events[-1] == f"close {31000 + GAME_PID}" and events.count("check") == 3
    assert sig.fds == [31000 + GAME_PID, 31000 + GAME_PID]          # the same fd pins the process for SIGTERM and SIGKILL


def test_a_pid_taken_over_after_the_pidfd_was_opened_is_not_signalled(game, monkeypatch):
    """The start time is read AFTER the open: a match proves the fd is the recorded process, a difference means it is not."""
    sig = Signals(monkeypatch, game.clock, game.proc)

    def open_then_reuse(pid):
        game.proc.running(GAME_PID, start="999")
        return 5

    monkeypatch.setattr(hq, "PIDFD_OPEN", open_then_reuse)
    res = ladder(game)
    assert sig.sent == [] and res.outcome == "gone-before-signal"


def test_a_pid_with_no_process_has_no_pidfd_and_nothing_is_sent(game, monkeypatch):
    sig = Signals(monkeypatch, game.clock, game.proc)
    game.proc.absent()
    res = ladder(game)
    assert sig.sent == [] and res.outcome == "gone-before-signal" and records(game)[0]["outcome"] == "gone-before-signal"


@pytest.mark.parametrize("exc", [OSError(38, "Function not implemented"), PermissionError(1, "Operation not permitted"), AttributeError("pidfd_open")])
def test_a_host_without_a_usable_pidfd_refuses_and_never_falls_back_to_the_pid_number(game, monkeypatch, exc):
    sig = Signals(monkeypatch, game.clock, game.proc)

    def broken(pid):
        raise exc

    monkeypatch.setattr(hq, "PIDFD_OPEN", broken)
    monkeypatch.setattr(os, "kill", lambda *a: pytest.fail("os.kill was called"))
    res = ladder(game)
    assert sig.sent == [] and res.outcome == "refused" and "no pidfd" in res.refused and (res.verdict, res.reason) == ("FAIL", "hung-quit")


def test_the_guard_reads_end_with_the_pids_own_start_time_next_to_the_send(game, monkeypatch):
    """The slow winedbg scan comes first; the image, the tracers and the start time are read after it, the start time last."""
    seen: list[str] = []
    for name, ret in (("pid_state", None), ("winedbg_alive", None), ("is_game_image", None), ("tracer_pid", None)):
        real = getattr(hq, name)
        monkeypatch.setattr(hq, name, (lambda n, r: lambda *a: (seen.append(n), r(*a))[1])(name, real))
    assert hq.signal_check(GAME_PID, "1") == ("ok", "")
    assert seen == ["pid_state", "winedbg_alive", "pid_state", "is_game_image", "tracer_pid", "pid_state"]


# ---------------------------------------------------------------------------------------------------- tracers on any thread

def test_a_debugger_on_a_worker_thread_alone_refuses(game, monkeypatch):
    """ptrace attaches per thread: the leader's own status shows TracerPid 0 while thread 4290 is traced."""
    game.proc.trace_thread(GAME_PID, 4290, 31337)
    assert hq.tracer_pid(GAME_PID) == 31337
    refused(game, monkeypatch, "TracerPid 31337")


def test_a_clean_worker_thread_does_not_refuse_and_a_thread_that_exited_is_skipped(game, monkeypatch):
    game.proc.trace_thread(GAME_PID, 4291, 0)
    (game.proc.root / str(GAME_PID) / "task" / "4292").mkdir()          # a thread that exited between the listing and the read
    assert hq.tracer_pid(GAME_PID) == 0
    sig = Signals(monkeypatch, game.clock, game.proc)
    assert ladder(game).outcome == "terminated" and sig.pairs == [(GAME_PID, TERM)]


def test_an_unreadable_task_list_or_thread_status_refuses(game, monkeypatch):
    import shutil

    shutil.rmtree(game.proc.root / str(GAME_PID) / "task")
    assert hq.tracer_pid(GAME_PID) is None
    refused(game, monkeypatch, "TracerPid")


def test_a_thread_status_with_no_tracerpid_refuses(game, monkeypatch):
    task = game.proc.root / str(GAME_PID) / "task" / "4293"
    task.mkdir()
    (task / "status").write_text("Name:\tx\n")
    assert hq.tracer_pid(GAME_PID) is None
    refused(game, monkeypatch, "TracerPid")


# ---------------------------------------------------------------------------------------------------- a lingering launcher only

def test_a_launcher_alone_gets_no_staged_quit_and_is_waited_for_never_signalled(game, monkeypatch):
    sig = Signals(monkeypatch, game.clock, game.proc)
    game.proc.absent()
    game.proc.lingering()
    game.clock.hooks.append(lambda t: game.proc.absent() if t >= 20 else None)
    repl = Repl(game)
    out = quit_now(game, repl)
    assert out.route == "gone" and repl.requests == [] and sig.sent == [] and game.clock.t >= 20


def test_a_launcher_alone_that_never_goes_is_the_operator_not_a_staged_quit(game, monkeypatch):
    sig = Signals(monkeypatch, game.clock, game.proc)
    game.proc.absent()
    game.proc.lingering()
    repl = Repl(game)
    out = quit_now(game, repl)
    assert out.route == "operator" and "launcher still names the exe" in out.why and repl.requests == [] and sig.sent == []


# ---------------------------------------------------------------------------------------------------- Relaunch.ok is never True on a FAIL

def test_relaunch_ok_is_structurally_false_whenever_the_verdict_is_a_fail():
    assert lc.Relaunch(True, "operator", pid=5, verdict="FAIL", reason="hung-quit").ok is False
    assert lc.Relaunch(True, "module", pid=5).ok is True and lc.Relaunch(True, "module", pid=5).relaunched is True
    assert lc.Relaunch(False, "operator", verdict="FAIL").relaunched is False


def test_a_refused_ladder_shows_the_operator_exit_game_block_waits_then_fails_and_never_relaunches(game, monkeypatch):
    """AUT-004 Decision 6 and games/Civ4/AGENTS.md: the ladder REFUSED (a tracer), so the game may still be up. The OPERATOR Exit Game block
    is shown once, the script waits on the status check (the banner below plays the operator exiting the game), and the result is still the
    FAIL ``hung-quit`` with the ladder's words; no game is started and nothing is signalled."""
    sig = Signals(monkeypatch, game.clock, game.proc)
    game.proc.trace(GAME_PID, 31337)
    keyed(game, accepted_at=1.0)
    banners: list[object] = []
    monkeypatch.setattr(lc.prompts, "operator_banner", lambda log, step, text, *a, **k: (banners.append(text), game.proc.absent()))
    launcher = Launcher(monkeypatch, game, ["absent"])
    out = relaunch(game, Repl(game), launcher)
    assert out.ok is False and not out.relaunched and out.pid is None
    assert (out.verdict, out.reason, out.route) == ("FAIL", "hung-quit", "operator")
    assert launcher.calls == [] and sig.sent == []
    assert banners == ["Exit Game (quit to the desktop)"], "the operator was not asked to exit a game the ladder refused to touch"
    assert "TracerPid 31337" in out.why, f"the ladder's refusal was dropped: why={out.why!r}"


def test_a_game_that_survives_sigkill_gets_the_operator_exit_game_block_and_is_a_fail_with_no_relaunch(game, monkeypatch):
    sig = Signals(monkeypatch, game.clock, game.proc, ends=())      # neither SIGTERM nor SIGKILL ends it
    keyed(game, accepted_at=1.0)
    banners: list[str] = []
    monkeypatch.setattr(lc.prompts, "operator_banner", lambda log, step, text, *a, **k: (banners.append(text), game.proc.absent()))
    launcher = Launcher(monkeypatch, game, ["absent"])
    out = relaunch(game, Repl(game), launcher)
    assert [s for _t, _p, s in sig.sent] == [TERM, KILL]
    assert banners == ["Exit Game (quit to the desktop)"]
    assert not out.ok and not out.relaunched and (out.verdict, out.reason, out.route) == ("FAIL", "hung-quit", "operator")
    assert launcher.calls == [] and "survived" in out.why


def test_a_refused_ladder_whose_game_is_still_up_after_the_operator_wait_is_still_a_fail_and_says_so(game, monkeypatch):
    Signals(monkeypatch, game.clock, game.proc)
    game.proc.trace(GAME_PID, 31337)
    keyed(game, accepted_at=1.0)
    banners: list[str] = []
    monkeypatch.setattr(lc.prompts, "operator_banner", lambda log, step, text, *a, **k: banners.append(text))
    launcher = Launcher(monkeypatch, game, ["running"])
    out = relaunch(game, Repl(game), launcher, exit_timeout=30.0)
    assert len(banners) == 1 and not out.ok and out.reason == "hung-quit" and launcher.calls == []
    assert "TracerPid 31337" in out.why and "still up" in out.why


def test_a_hung_quit_the_ladder_ended_is_a_fail_with_no_relaunch(game, monkeypatch):
    sig = Signals(monkeypatch, game.clock, game.proc)
    keyed(game, accepted_at=1.0)
    launcher = Launcher(monkeypatch, game, ["absent"])
    out = relaunch(game, Repl(game), launcher)
    assert sig.sent and out.ok is False and not out.relaunched and (out.verdict, out.reason, out.route) == ("FAIL", "hung-quit", "hung-quit")
    assert launcher.calls == [] and "ladder" in out.why


# ---------------------------------------------------------------------------------------------------- never a game the run did not launch (quit_game level)

def not_asked(game, monkeypatch, why: str) -> None:
    """The whole quit of a game that is not the run's own: no quit is staged, no signal sent, no operator asked, and the text says what to do."""
    sig = Signals(monkeypatch, game.clock, game.proc)
    repl = Repl(game)
    with pytest.raises(own_game.NotOwnGame) as e:
        quit_now(game, repl)
    text = str(e.value)
    assert repl.requests == [] and sig.sent == [] and why in text and e.value.code == 4
    assert "left running" in text and "--restore-ini" in text and "--restore-saves" in text and "profile restore" in text


def test_a_developers_attached_game_is_not_asked_to_quit_by_a_run(game, monkeypatch):
    attach.record_path(game.run_dir).write_text(json.dumps({"schema": 1, "started-by": "user", "go-ahead": "user-launch"}))
    not_asked(game, monkeypatch, "attach record")


def test_an_unproven_game_is_not_asked_to_quit(game, monkeypatch):
    rr.update_launch(game.run_dir, rr.launches(game.run_dir)[-1]["id"], ("seen",), origin="unproven", origin_why="another mod= word")
    not_asked(game, monkeypatch, f"pid {GAME_PID} is NOT proven to be this run's (another mod= word)")


def test_a_second_game_beside_the_runs_own_keeps_the_quit_from_being_asked(game, monkeypatch):
    game.proc.running(GAME_PID + 1, start="9")
    not_asked(game, monkeypatch, f"pid {GAME_PID + 1}: a game is running")


def test_a_quit_with_no_run_is_not_asked(game, monkeypatch):
    game.run = None
    not_asked(game, monkeypatch, "no run")


def test_another_game_that_is_up_when_the_runs_own_has_ended_is_left_alone_and_the_operator_is_not_asked(game, monkeypatch):
    """The run's game goes with the module's quit and the player's own is up by then: no Exit Game block may be shown for it."""
    sig = Signals(monkeypatch, game.clock, game.proc)
    logline(game, INIT)

    def staged():
        logline(game, ACCEPTED + CALLED)
        game.proc.absent()
        game.proc.running(GAME_PID + 5, start="88")

    with pytest.raises(own_game.NotOwnGame) as e:
        quit_now(game, Repl(game, on_stage=staged))
    assert sig.sent == [] and str(GAME_PID + 5) in str(e.value) and e.value.quit_outcome.route == "module"


def test_a_game_the_run_did_not_launch_is_not_asked_to_quit(game, monkeypatch):
    rr.game_path(game.run_dir).unlink()
    not_asked(game, monkeypatch, f"pid {GAME_PID}: a game is running that no launch of this run recorded")


def test_the_image_rule_is_the_commons_public_helper(monkeypatch):
    import common

    assert common.is_game_image("civ4beyondsword", ["Z:\\g\\Civ4BeyondSword.exe"]) and not common.is_game_image("bash", ["bash"])
    assert hq.is_game_image(GAME_PID) is False         # no such entry in the (quiet) fake table


def pathlib_root():
    from support import ROOT

    return ROOT


def test_the_default_window_grab_is_the_harnesss_own_capture_verb(monkeypatch, tmp_path):
    seen: list[list[str]] = []

    class Done:
        returncode = 0

    monkeypatch.setattr(hq.subprocess, "run", lambda argv, **kw: (seen.append(argv), Done())[1])
    assert ORIGINAL_GRAB(tmp_path) == "window grab exit 0"
    assert seen[0][1:3] == ["spike", "capture"] and seen[0][0].endswith("civ4-test") and "--out-dir" in seen[0]

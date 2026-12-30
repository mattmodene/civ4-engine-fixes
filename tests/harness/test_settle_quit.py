"""``hung_quit.settle_quit``: the ONE hung-quit / operator-exit decision shared by ``new_game.end_game``, ``auto.cmd_quit`` and
``guided.lifecycle.quit_and_relaunch``, so they cannot disagree (games/Civ4/AGENTS.md: a quit that hangs or is refused falls back to the
operator, who exits the game; the script waits on the status check; AUT-004 Decision 6: never a relaunch after a hung quit).

Cases: (a) the ladder ended the game, (b) the ladder refused to signal, (c) the game survived SIGKILL, (d) the module is absent or refused
(no ladder). Then one test per caller proving it goes through the shared function.
"""

from __future__ import annotations

import argparse
import types

import pytest
from fake_proc import record_own_game
from test_auto import Env, Repl, go, make  # noqa: F401

import auto
import automation_log as AL
import hung_quit as hq
import new_game as ng
import profile_run as pr
import run_lock
import save_runs as sr
from guided import lifecycle as lc


def res(outcome: str, refused: str = "") -> hq.Result:
    r = hq.Result()
    r.outcome, r.refused = outcome, refused
    return r


CASES = {
    "a-ladder-ended-it": (hq.QuitOutcome("hung-quit", "the quit hung and the game was ended by the ladder", res("terminated")), True, False),
    "b-ladder-refused": (hq.QuitOutcome("operator", "the quit hung (TracerPid 31337: a debugger may be attached)", res("refused", "TracerPid 31337")), True, True),
    "c-survived-sigkill": (hq.QuitOutcome("operator", "the quit hung (the game survived the ladder)", res("survived")), True, True),
    "d-module-absent": (hq.QuitOutcome("operator", "the module did not answer the quit"), False, True),
}


def settle(out, exits=True):
    said: list[str] = []
    asked: list[int] = []
    sq = hq.settle_quit(out, said.append, "step", lambda: (asked.append(1), exits)[1])
    return sq, asked, said


@pytest.mark.parametrize("case", CASES)
@pytest.mark.parametrize("exits", [True, False])
def test_the_decision_for_each_way_a_quit_can_end(case, exits):
    out, failed, block = CASES[case]
    sq, asked, said = settle(out, exits)
    assert sq.failed is failed
    assert asked == ([1] if block else []), "the Exit Game block is shown exactly when the game may still be up"
    assert sq.operator_shown is block
    if block:
        assert sq.exited is exits and out.why in sq.why and ("still up" in sq.why) is (not exits)
        assert any("falling back to the operator" in s for s in said)
    else:
        assert sq.exited and said == []


@pytest.mark.parametrize("route", ["gone", "module"])
def test_a_quit_that_went_through_needs_nothing(route):
    sq, asked, _ = settle(hq.QuitOutcome(route))
    assert not sq.failed and asked == [] and sq.exited


# ------------------------------------------------------------------------------------------------ one test per caller

def own_run(tmp_path):
    """A run whose own, proven game (pid 4242) is up: what ``end_game`` asks before it announces anything."""
    run_dir = tmp_path / "own-run"
    run_dir.mkdir()
    run = pr.Run(run_dir, "20261214-000000-aaaa", "test-20261214-000000-aaaa", pr.Target("steam", tmp_path / "game", False), tmp_path / "root")
    run_lock.acquire(run.root, run.run_id, run_dir)
    record_own_game(run_dir)
    return run


class Spy:
    """Wraps ``hung_quit.settle_quit`` and records the calls: a caller that does not go through it never touches it."""

    def __init__(self, monkeypatch) -> None:
        self.calls: list[hq.QuitOutcome] = []
        real = hq.settle_quit
        monkeypatch.setattr(hq, "settle_quit", lambda out, *a, **k: (self.calls.append(out), real(out, *a, **k))[1])


@pytest.mark.parametrize("case", ["b-ladder-refused", "c-survived-sigkill", "d-module-absent"])
def test_new_game_end_game_uses_the_shared_decision(monkeypatch, fake_proc, tmp_path, case):
    out = CASES[case][0]
    spy = Spy(monkeypatch)
    fake_proc.running(4242)
    monkeypatch.setattr(ng.HQ, "quit_game", lambda *a, **k: out)
    waits: list[float] = []
    monkeypatch.setattr(sr, "await_operator_exit", lambda timeout, step, *a, **k: waits.append(timeout))
    args = argparse.Namespace(repl_timeout=1.0, quit_accept_timeout=1.0, poll=0.1, exit_timeout=77.0, quit_notice=0.0)
    got = ng.end_game(object(), AL.LogTail(tmp_path), args, "new-game", lambda m: None, own_run(tmp_path))
    assert got is out and spy.calls == [out] and waits == [77.0]
    assert (got.ladder is not None) is CASES[case][1]


def test_new_game_end_game_with_the_ladder_having_ended_the_game_shows_no_block(monkeypatch, fake_proc, tmp_path):
    out = CASES["a-ladder-ended-it"][0]
    spy = Spy(monkeypatch)
    fake_proc.running(4242)
    monkeypatch.setattr(ng.HQ, "quit_game", lambda *a, **k: out)
    monkeypatch.setattr(sr, "await_operator_exit", lambda *a, **k: pytest.fail("a block for a game the ladder ended"))
    args = argparse.Namespace(repl_timeout=1.0, quit_accept_timeout=1.0, poll=0.1, exit_timeout=77.0, quit_notice=0.0)
    assert ng.end_game(object(), AL.LogTail(tmp_path), args, "new-game", lambda m: None, own_run(tmp_path)) is out and spy.calls == [out]


@pytest.mark.parametrize("case,code,block", [("a-ladder-ended-it", 1, False), ("b-ladder-refused", 1, True), ("c-survived-sigkill", 1, True),
                                             ("d-module-absent", 4, True)])
def test_auto_quit_uses_the_shared_decision(tmp_path, monkeypatch, capsys, case, code, block):
    out = CASES[case][0]
    spy = Spy(monkeypatch)
    banners: list[str] = []
    monkeypatch.setattr(lc.prompts, "operator_banner", lambda log, step, text, *a, **k: banners.append(text))
    monkeypatch.setattr(hq, "quit_game", lambda repl, tail, run, **kw: out)
    env = make(tmp_path)
    assert go(env, "quit") == code
    assert spy.calls == [out] and banners == (["Exit Game (quit to the desktop)"] if block else [])
    err = capsys.readouterr().err
    assert ("hung-quit" in err) is (code == 1)


def test_auto_quit_says_so_when_the_game_is_still_up_after_the_block(tmp_path, monkeypatch, capsys, fake_proc):
    monkeypatch.setattr(hq, "quit_game", lambda repl, tail, run, **kw: CASES["b-ladder-refused"][0])
    monkeypatch.setattr(lc.prompts, "operator_banner", lambda *a, **k: None)
    fake_proc.running(4242)
    env = make(tmp_path)
    record_own_game(env.prof.run)
    assert go(env, "quit", "--exit-timeout", "20") == 1
    assert "STILL UP" in capsys.readouterr().err


@pytest.mark.parametrize("case", ["a-ladder-ended-it", "b-ladder-refused", "c-survived-sigkill", "d-module-absent"])
def test_quit_and_relaunch_uses_the_shared_decision(monkeypatch, tmp_path, case):
    out = CASES[case][0]
    spy = Spy(monkeypatch)
    banners: list[str] = []
    monkeypatch.setattr(lc.prompts, "operator_banner", lambda log, step, text, *a, **k: banners.append(text))
    monkeypatch.setattr(hq, "quit_game", lambda *a, **k: out)
    t = [0.0]

    def sleep(d):
        t[0] += d

    run = types.SimpleNamespace(run_dir=tmp_path)
    launched: list[int] = []
    monkeypatch.setattr(lc.lh, "Note", lambda *a, **k: launched.append(1))   # reached only past the decision
    got = lc.quit_and_relaunch(run, object(), object(), object(), load_save=None, say=lambda m: None, state=lambda: "absent",
                               clock=lambda: t[0], sleep=sleep)
    assert spy.calls == [out]
    block = CASES[case][2]
    assert banners == (["Exit Game (quit to the desktop)"] if block else [])
    if CASES[case][1]:     # a hung quit: FAIL, never a relaunch
        assert not got.ok and (got.verdict, got.reason) == ("FAIL", "hung-quit") and launched == [] and out.why in got.why
    else:
        assert launched == [1], "module absent, nothing hung: the flow goes on to the launch"


@pytest.mark.parametrize("case", ["b-ladder-refused", "c-survived-sigkill"])
def test_quit_and_relaunch_records_the_fail_when_the_operator_never_exits(monkeypatch, tmp_path, case):
    """The three callers agree on a hung quit whose game never goes: ``quit_and_relaunch`` is a FAIL ``hung-quit`` and no relaunch."""
    out = CASES[case][0]
    monkeypatch.setattr(lc.prompts, "operator_banner", lambda *a, **k: None)
    monkeypatch.setattr(hq, "quit_game", lambda *a, **k: out)
    t = [0.0]

    def sleep(d):
        t[0] += d

    launched: list[int] = []
    monkeypatch.setattr(lc.lh, "Note", lambda *a, **k: launched.append(1))
    got = lc.quit_and_relaunch(types.SimpleNamespace(run_dir=tmp_path), object(), object(), object(), load_save=None, say=lambda m: None,
                               state=lambda: "running", clock=lambda: t[0], sleep=sleep, exit_timeout=20.0)
    assert not got.ok and (got.verdict, got.reason) == ("FAIL", "hung-quit") and launched == [] and "still up" in got.why

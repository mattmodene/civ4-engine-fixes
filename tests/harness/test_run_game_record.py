"""The record of the game a run's launch started (`run-game.json`, R1 of the MS4 review): `launch_hold` writes it in the run folder
(first as `launching`, then the game's pid and /proc start time once the game appears), a relaunch replaces it, and a tool that acts on
"the run's game" matches the live game against it. A fake status detector; no game, no real launch."""

from __future__ import annotations

import json
import os

import launch as L
import pytest
import run_lock
import run_record as rr
from fake_proc import mark_proven, record_own_game


class State:
    def __init__(self, state="running", pids=None):
        self.state, self.pids = state, (pids if pids is not None else (os.getpid(),))


def clock_steps(step=100.0):
    t = [0.0]

    def clock():
        t[0] += step
        return t[0]

    return clock


@pytest.fixture
def run_dir(tmp_path):
    d = tmp_path / "run"
    d.mkdir()
    return d


def test_begin_launch_writes_the_launching_record_atomically(run_dir):
    rr.begin_launch(run_dir, 777, 5.0)
    d = json.loads(rr.game_path(run_dir).read_text())
    assert "state" not in d and d["launcher_pid"] == 777 and d["pid"] is None and d["run_dir"] == str(run_dir.resolve())
    assert d["launched_epoch"] == 5.0
    assert rr.read_game(run_dir) is None                             # launching is not a game
    assert not list(run_dir.glob("*.part"))                          # written atomically


def test_the_watcher_records_the_one_game_that_started_after_the_launch(run_dir):
    me = os.getpid()
    began = run_lock.pid_start_epoch(me) - 1                          # the launch happened just before this "game" started
    rr.begin_launch(run_dir, 9, began)
    logs = []
    assert L.watch_game(run_dir, 9, began, state_fn=lambda: State(), sleep=lambda s: None, clock=clock_steps(1.0), timeout=50, log=logs.append) is True
    assert rr.read_game(run_dir) is None                              # recorded, not judged yet: nothing may act on it
    mark_proven(run_dir)
    rec = rr.read_game(run_dir)
    assert rec["pid"] == me and rec["pid_start"] == run_lock.pid_start(me) and rec["launcher_pid"] == 9 and "state" not in rec
    assert "recorded the run's game" in logs[-1] and str(me) in logs[-1]


def test_a_relaunch_replaces_the_record_and_logs_it(run_dir):
    me = os.getpid()
    record_own_game(run_dir, 999999, "5", 1, 0.0)                     # the first game of the run
    assert rr.read_game(run_dir)["pid"] == 999999
    rr.begin_launch(run_dir, 55, 0.0)                                # the relaunch
    assert rr.read_game(run_dir) is None                              # the old game is not the run's game any more
    logs = []
    assert L.watch_game(run_dir, 55, run_lock.pid_start_epoch(me) - 1, state_fn=lambda: State(), sleep=lambda s: None, clock=clock_steps(1.0),
                        timeout=50, log=logs.append)
    mark_proven(run_dir)
    assert rr.read_game(run_dir)["pid"] == me and logs and "recorded the run's game" in logs[0]


def test_a_game_that_was_already_running_or_two_games_are_never_recorded(run_dir):
    me = os.getpid()
    logs = []
    late = run_lock.pid_start_epoch(me) + 5                          # the launch is later than this game's start: it is the owner's own game
    assert L.watch_game(run_dir, 9, late, state_fn=lambda: State(), sleep=lambda s: None, clock=clock_steps(), timeout=1000, log=logs.append) is False
    assert rr.read_game(run_dir) is None and "not recorded" in logs[-1]
    early = run_lock.pid_start_epoch(me) - 1
    for st in (State(pids=(me, me + 1)), State("absent", ()), State("lingering", (me,))):
        assert L.watch_game(run_dir, 9, early, state_fn=lambda st=st: st, sleep=lambda s: None, clock=clock_steps(), timeout=1000, log=logs.append) is False
    assert rr.read_game(run_dir) is None


def test_the_reader_never_hands_out_a_game_that_is_not_proven_to_be_the_launchs(run_dir):
    launch = rr.begin_launch(run_dir, 9, 0.0)
    rr.record_game(run_dir, 4242, "5", 9, 0.0)
    rr.update_launch(run_dir, launch, ("seen",), origin="unproven", origin_why="its command line could not be read")
    with pytest.raises(rr.UnprovenGame) as e:
        rr.read_game(run_dir)
    assert e.value.pid == 4242 and "pid 4242" in str(e.value) and "its command line could not be read" in str(e.value)


def test_a_recorded_game_with_no_launch_behind_it_is_not_the_runs(run_dir):
    rr.record_game(run_dir, 4242, "5", 9, 0.0)
    with pytest.raises(rr.UnprovenGame, match="no launch of the run is recorded"):
        rr.read_game(run_dir)


def test_a_record_of_an_older_harness_with_a_state_of_its_own_still_reads(run_dir):
    """The top-level ``state`` was dropped: it said ``running`` for ever. ``read_game`` was its only reader; an older record is read as before."""
    record_own_game(run_dir, 4242, "5", 9, 0.0)
    path = rr.game_path(run_dir)
    path.write_text(json.dumps({**json.loads(path.read_text()), "state": "running"}))
    assert rr.read_game(run_dir)["pid"] == 4242
    path.write_text(json.dumps({**json.loads(path.read_text()), "state": "launching", "pid": None, "pid_start": None}))
    assert rr.read_game(run_dir) is None


def test_the_game_record_reader_is_strict(run_dir):
    assert rr.read_game(run_dir) is None
    path = rr.game_path(run_dir)
    for text in ("{not json", json.dumps({"schema": "x"}), json.dumps({"schema": rr.GAME_SCHEMA, "version": 1, "state": "running", "run_dir": "elsewhere",
                                                                         "pid": 1, "pid_start": "2"}),
                 json.dumps({"schema": rr.GAME_SCHEMA, "version": 1, "state": "running", "run_dir": str(run_dir.resolve()), "pid": True, "pid_start": "2"}),
                 json.dumps({"schema": rr.GAME_SCHEMA, "version": 1, "run_dir": str(run_dir.resolve())}),
                 json.dumps({"schema": rr.GAME_SCHEMA, "version": 1, "run_dir": str(run_dir.resolve()), "pid": None, "pid_start": "2"})):
        path.write_text(text)
        with pytest.raises(rr.RunRecordError):
            rr.read_game(run_dir)
    path.unlink()
    target = run_dir / "elsewhere.json"
    target.write_text("{}")
    path.symlink_to(target)
    with pytest.raises(rr.RunRecordError):
        rr.read_game(run_dir)


def test_the_record_exit_code_is_the_launchs_refusal_code():
    assert rr.EXIT_REFUSED == L.EXIT_REFUSED

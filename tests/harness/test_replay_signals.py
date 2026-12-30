"""SIGTERM, SIGHUP and Ctrl-C sent by process id to a real process that runs a replay, at every point from the start of an apply to the
verified restore, and a second one during the cleanup the first one started. The process is ``replay_signal_child.py`` under its own
pytest (so it has the same guards and fake process table); it says where it is and waits there until it has been signalled. A signal that
nothing holds would end that process by its default action, which every case here rules out."""

from __future__ import annotations

import json
import os
import pathlib
import signal
import subprocess
import sys
import time

import pytest
from replay_signal_child import PLAN_ENV

CHILD = pathlib.Path(__file__).resolve().parent / "replay_signal_child.py"
T, H, I = signal.SIGTERM, signal.SIGHUP, signal.SIGINT


def run_child(tmp_path: pathlib.Path, stops: list[tuple[str, int, int]], answers: list[str]) -> dict:
    """``stops`` is [(point, which time, signal)] in the order they are reached."""
    mail = tmp_path / "mail"
    mail.mkdir()
    (tmp_path / "tmp").mkdir()
    plan = {"mail": str(mail), "answers": answers, "stops": [{"point": p, "nth": n} for p, n, _s in stops]}
    env = {**os.environ, PLAN_ENV: json.dumps(plan), "TMPDIR": str(tmp_path / "tmp")}
    log = tmp_path / "child.log"
    with open(log, "w") as out:
        child = subprocess.Popen([sys.executable, "-I", "-B", "-m", "pytest", "-q", "-s", "-p", "no:cacheprovider",
                                  f"--basetemp={tmp_path / 'base'}", str(CHILD)], stdout=out, stderr=subprocess.STDOUT, env=env)
        try:
            for k, (_point, _nth, sig) in enumerate(stops):
                deadline = time.monotonic() + 60
                while not (mail / f"at-{k}").exists():
                    assert child.poll() is None and time.monotonic() < deadline, f"stop {k} never reached\n{log.read_text()[-4000:]}"
                    time.sleep(0.005)
                os.kill(child.pid, sig)
                (mail / f"go-{k}").touch()
            child.wait(90)
        finally:
            if child.poll() is None:
                child.kill()   # our own child, by its process id
                child.wait(30)
    text = log.read_text()
    assert child.returncode == 0 and (mail / "result.json").is_file(), f"child exit {child.returncode}\n{text[-4000:]}"
    return {**json.loads((mail / "result.json").read_text()), "log": text}


def holds(got: dict, runs: list[str]) -> None:
    """What every interrupted replay keeps, whatever the point."""
    assert got["code"] == 130, got["log"][-3000:]
    assert got["runs"] == runs and got["restored"] == [True] * len(runs)
    assert not got["verdict"] and got["ini"] and got["mine"] and got["save"]
    assert got["saves"] == ["mine.CivBeyondSwordSave"]
    assert got["confirmed"][-1] == "play"   # the owner's profile is what was applied last
    assert "noted" in got["log"]


# (point, signal, how the manager's answers are scripted, launches)
FIRST_RUN = [
    ("profile-new", T, "early", 0), ("apply-dry", H, "early", 0), ("apply-confirmed", I, "early", 0),
    ("apply-confirmed", T, "early", 0), ("apply-confirmed", H, "early", 0),
    ("start", T, "checked", 0), ("save-copy", H, "checked", 0),
    ("launched", T, "whole", 1), ("launched", H, "whole", 1), ("launched", I, "whole", 1),
    ("loading", I, "whole", 1), ("reading", T, "whole", 1), ("turn-played", H, "whole", 1), ("recorded", I, "whole", 1),
    ("quit", T, "whole", 1), ("ini-restored", H, "whole", 1), ("saves-restored", I, "whole", 1), ("session-end", T, "whole", 1),
    ("restore-dry", H, "whole", 1), ("restore-confirmed", I, "whole", 1), ("restore-confirmed", T, "whole", 1),
    ("profile-delete", H, "whole", 1), ("checked", I, "whole", 1),
]


@pytest.mark.parametrize("point, sig, answers, started", FIRST_RUN, ids=[f"{p}-{s.name}" for p, s, _a, _n in FIRST_RUN])
def test_a_signal_in_the_first_run_restores_and_ends_the_replay(tmp_path, point, sig, answers, started):
    got = run_child(tmp_path, [(point, 1, sig)], [answers])
    holds(got, ["a"])
    assert got["launches"] == started and got["quits"] == started


TWO = [
    (("apply-confirmed", T), ("restore-confirmed", H), "early", 0),
    (("apply-confirmed", I), ("profile-delete", I), "early", 0),
    (("launched", T), ("quit", T), "whole", 1),
    (("reading", I), ("ini-restored", I), "whole", 1),
    (("turn-played", H), ("restore-confirmed", I), "whole", 1),
    (("quit", I), ("saves-restored", T), "whole", 1),
    (("restore-dry", T), ("checked", H), "whole", 1),
]


@pytest.mark.parametrize("first, second, answers, started", TWO, ids=[f"{a[0]}-{a[1].name}-{b[0]}-{b[1].name}" for a, b, _x, _n in TWO])
def test_a_second_signal_does_not_cut_the_cleanup_short(tmp_path, first, second, answers, started):
    got = run_child(tmp_path, [(first[0], 1, first[1]), (second[0], 1, second[1])], [answers])
    holds(got, ["a"])
    assert got["launches"] == started and got["quits"] == started and got["stops"] == [0, 1]


@pytest.mark.parametrize("point, nth, sig, answers, started", [
    ("apply-confirmed", 2, T, "early", 1), ("reading", 4, H, "whole", 2), ("restore-confirmed", 2, I, "whole", 2)],
    ids=["apply", "play", "restore"])
def test_a_signal_in_the_second_run_leaves_no_profile_and_no_verdict(tmp_path, point, nth, sig, answers, started):
    got = run_child(tmp_path, [(point, nth, sig)], ["whole", answers])
    holds(got, ["a", "b"])
    assert got["launches"] == started and got["quits"] == started


@pytest.mark.parametrize("point", ["saves-backup", "ini-guard"])
def test_a_stop_asked_before_the_launch_launches_nothing(tmp_path, point):
    got = run_child(tmp_path, [(point, 1, I)], ["whole"])
    holds(got, ["a"])
    assert got["launches"] == 0

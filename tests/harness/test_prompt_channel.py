"""The one prompt channel of every operator block (2026-12-18 live-run stall fixes): a bare banner (the Exit Game block of `auto quit`, `save_runs`, the
GP driver) is written to the log, sent to the desktop notifier and written to the fixed ack state file with a prompt id and `open`, then marked
`answered` when its wait ends; the "still waiting" note repeats the block's one line; `civ4-test watch-prompts` turns the state file, `LATEST` and the run's
session log into anchored lines. No game, no real notifier, no real display."""

from __future__ import annotations

import json
import pathlib

import pytest
import watch_prompts as wp
from guided import lifecycle as lc
from guided import notify, prompts
from guided.prompts import AckChannel, OperatorPrompt, close_prompt, operator_banner


class FakeNotifier:
    def __init__(self):
        self.calls: list[tuple[str, str, str]] = []

    def notify(self, kind, step, text=""):
        self.calls.append((kind, step, text))
        return notify.Notice(True, "handed to the fake")


def channel(tmp_path):
    return AckChannel(tmp_path / "session-run", notifier=FakeNotifier())


def state(ch):
    return json.loads(ch.state_path.read_text())


# ---- A: the one channel

def test_a_bare_banner_logs_notifies_and_writes_the_open_state(tmp_path):
    ch = channel(tmp_path)
    ch.run_path, ch.run_id = str(tmp_path / "runs" / "m2-1"), "m2-1"
    log: list[str] = []
    p = operator_banner(log.append, "L1-quit", "Exit Game (quit to the desktop)", ["detail"], ack=ch)
    assert any(">>> OPERATOR (step L1-quit): Exit Game" in ln for ln in log)
    assert ch.notifier.calls == [("operator", "L1-quit", "Exit Game (quit to the desktop)")]
    assert any(ln.strip().startswith("· notification (operator, L1-quit)") for ln in log)
    rec = state(ch)
    assert rec["prompt_state"] == "open" and rec["prompt_step"] == "L1-quit" and rec["prompt_text"] == "Exit Game (quit to the desktop)"
    assert rec["prompt_id"] and rec["run_dir"] == str(tmp_path / "runs" / "m2-1") and rec["time"]
    pid = rec["prompt_id"]
    p.close()
    rec = state(ch)
    assert rec["prompt_state"] == "answered" and rec["prompt_id"] == pid and rec["prompt_text"] == "Exit Game (quit to the desktop)"
    p.close()   # closing twice writes nothing new and never raises


def test_the_bell_is_not_the_only_signal_a_dry_run_signals_nothing(tmp_path):
    ch = channel(tmp_path)
    operator_banner(lambda m: None, "s", "t", ack=False)
    assert not ch.state_path.exists()
    close_prompt(None)
    close_prompt((1, 2))   # a faked banner's return value


def test_the_live_operator_writes_the_same_record(tmp_path):
    ch = channel(tmp_path)
    live = prompts.live_operator(lambda m: None, ch)
    live.show("k", "load the save", step="S1")
    rec = state(ch)
    assert rec["state"] == "waiting" and rec["prompt_state"] == "open" and rec["prompt_text"] == "load the save"
    live.confirm()
    assert state(ch)["prompt_state"] == "answered"


def test_default_channel_is_none_under_pytest_so_no_test_writes_the_real_state():
    assert prompts.default_ack() is None


def test_operator_exit_routes_the_block_closes_it_and_repeats_the_one_line(tmp_path):
    ch = channel(tmp_path)
    said: list[str] = []
    t = {"now": 0.0, "n": 0}

    def clock():
        return t["now"]

    def sleep(s):
        t["now"] += s
        t["n"] += 1

    seen_open: list[str] = []

    def game():
        seen_open.append(state(ch)["prompt_state"])
        return "absent" if t["n"] >= 30 else "running"
    assert lc.operator_exit(said.append, "L1-quit", game, 900.0, clock, sleep, poll=5.0, ack=ch)
    assert seen_open[0] == "open" and state(ch)["prompt_state"] == "answered"
    assert ch.notifier.calls[0][0] == "operator"
    notes = [s for s in said if s.startswith("still waiting")]
    assert notes and all("open prompt, step L1-quit: Exit Game (quit to the desktop)" in s for s in notes)


def test_a_wait_that_runs_out_still_closes_the_block(tmp_path):
    ch = channel(tmp_path)
    t = {"now": 0.0}
    gone = lc.operator_exit(lambda m: None, "L1-quit", lambda: "running", 20.0, lambda: t["now"], lambda s: t.update(now=t["now"] + s), poll=5.0, ack=ch)
    assert gone is False and state(ch)["prompt_state"] == "answered"


# ---- B: watch-prompts

def write_state(path, pid, st, step="L1-quit", text="Exit Game", run_dir=""):
    import os
    rec = {"state": "waiting", "step": step, "pid": os.getpid(), "prompt_id": pid, "prompt_state": st, "prompt_step": step, "prompt_text": text, "run_dir": run_dir}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(rec) + "\n")


@pytest.fixture
def tree(tmp_path):
    runs = tmp_path / "spikes" / "runs"
    run = runs / "m2-20261218-210231"
    run.mkdir(parents=True)
    (run / "session.log").write_text("21:02:31 PASS PRE.1 x\n")
    prompts.write_latest(run)
    return tmp_path / "session-run" / "ack-state.json", runs, run


def test_latest_is_written_and_read_back(tree):
    _state, runs, run = tree
    assert (runs / "LATEST").read_text() == str(run) + "\n" and prompts.read_latest(runs) == run


def test_watch_emits_anchored_lines_on_open_answer_and_stop(tree):
    state_file, runs, run = tree
    w = wp.Watcher(state_file, runs)
    out = w.poll_once()
    assert out == [f"PROMPT-WATCH event=run run={run.name} step=- id=- text=following {run}"]
    assert w.poll_once() == []
    write_state(state_file, "7-1", "open", run_dir=str(run))
    assert w.poll_once() == [f"PROMPT-WATCH event=open run={run.name} step=L1-quit id=7-1 text=Exit Game"]
    assert w.poll_once() == []
    write_state(state_file, "7-1", "answered", run_dir=str(run))
    assert w.poll_once() == [f"PROMPT-WATCH event=answered run={run.name} step=L1-quit id=7-1 text=Exit Game"]
    with open(run / "session.log", "a") as fh:
        fh.write("21:03:00 the WATCH line says a not honoured result is a STOP and an OPERATOR block starts the game\n")
        fh.write("21:03:10 STOP: something\n")
    got = w.poll_once()
    assert got == [f"PROMPT-WATCH event=stop run={run.name} step=- id=- text=21:03:10 STOP: something"]
    assert w.ended == "stop"


def test_an_answer_seen_without_its_open_reports_both(tree):
    state_file, runs, run = tree
    w = wp.Watcher(state_file, runs)
    w.poll_once()
    write_state(state_file, "7-2", "answered", run_dir=str(run))
    assert [ln.split()[1] for ln in w.poll_once()] == ["event=open", "event=answered"]


def test_an_open_block_of_a_process_that_is_gone_is_not_a_prompt(tree):
    state_file, runs, _run = tree
    write_state(state_file, "7-3", "open")
    rec = json.loads(state_file.read_text())
    rec["pid"] = 2 ** 22 + 12345
    state_file.write_text(json.dumps(rec))
    assert not [ln for ln in wp.Watcher(state_file, runs).poll_once() if "event=open" in ln]


def test_latest_moving_switches_runs_and_reads_the_new_log_whole(tree):
    state_file, runs, run = tree
    w = wp.Watcher(state_file, runs)
    w.poll_once()
    new = runs / "m2-20261218-220000"
    new.mkdir()
    (new / "session.log").write_text("22:00:01 FAIL L1A.01 broke\n")
    prompts.write_latest(new)
    out = w.poll_once()
    assert out[0].startswith("PROMPT-WATCH event=run ") and out[1].startswith(f"PROMPT-WATCH event=fail run={new.name} ")


def test_until_run_ends_exits_with_the_run_outcome_and_the_loop_never_needs_a_game(tree):
    state_file, runs, run = tree
    w = wp.Watcher(state_file, runs)
    emitted: list[str] = []
    n = {"i": 0}

    def sleep(_s):
        n["i"] += 1
        if n["i"] == 1:
            write_state(state_file, "9-1", "open", run_dir=str(run))
        if n["i"] == 2:
            with open(run / "session.log", "a") as fh:
                fh.write("21:05:00 PASS END.1 profile run ended\n")
    rc = wp.watch(w, emitted.append, until_run_ends=True, sleep=sleep, wait=lambda folders, s: False)
    assert rc == 0 and [e.split()[1] for e in emitted] == ["event=run", "event=open", "event=end"]
    w2 = wp.Watcher(state_file, runs, from_start=True)
    with open(run / "session.log", "a") as fh:
        fh.write("21:06:00 STOP: x\n")
    assert wp.watch(w2, lambda s: None, until_run_ends=True, sleep=lambda s: None, wait=lambda f, s: False) == 3


def test_main_reads_the_given_folders_and_prints_flushed_lines(tree, capsys):
    state_file, runs, run = tree
    write_state(state_file, "5-1", "open", run_dir=str(run))
    with open(run / "session.log", "a") as fh:
        fh.write("21:09:00 STOP: x\n")
    rc = wp.main(["--ack-dir", str(state_file.parent), "--spikes-dir", str(runs.parent), "--until-run-ends", "--from-start"])
    out = capsys.readouterr().out.splitlines()
    assert rc == 3 and all(ln.startswith("PROMPT-WATCH event=") for ln in out) and any("event=open" in ln for ln in out)


def test_the_dispatcher_knows_watch_prompts():
    text = (pathlib.Path(wp.__file__).parent / "civ4-test").read_text()
    assert "watch-prompts)" in text and "watch_prompts.py" in text


def test_two_channels_of_one_process_never_reuse_a_prompt_id(tmp_path):
    ids = []
    for _ in range(2):
        ch = prompts.AckChannel(tmp_path, default_dir=tmp_path)
        ch.mark("waiting", "make-save", False, False, "x")
        ids.append(json.loads((tmp_path / prompts.ACK_STATE_FILE).read_text())["prompt_id"])
        ch.mark("idle", "make-save")
    assert ids[0] != ids[1]


def test_the_fix001_watcher_routes_its_operator_blocks_through_the_channel_and_closes_them(tmp_path):
    from guided.watch import Watcher

    class Env:
        def say(self, t):
            pass
    ch = channel(tmp_path)
    w = Watcher(Env(), None)
    w.ack = ch
    w.operator("Main Menu -> Load Game", "S1")
    first = state(ch)
    assert first["prompt_state"] == "open" and first["prompt_step"] == "S1" and ch.notifier.calls[0][:2] == ("operator", "S1")
    w.operator("Exit Game", "S2")      # the next block closes the previous one and opens its own, with another id
    second = state(ch)
    assert second["prompt_state"] == "open" and second["prompt_id"] != first["prompt_id"] and len(ch.notifier.calls) == 2
    w.close_operator()
    assert state(ch)["prompt_state"] == "answered"
    w.close_operator()   # nothing open: nothing written, nothing raised

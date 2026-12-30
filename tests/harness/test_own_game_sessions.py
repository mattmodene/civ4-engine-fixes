"""The guided sessions and a run's own game (``own_game``): a session goes on only with the game its launch is proven to have started, and a
launch helper that ended non-zero fails the session. Fakes only."""

from __future__ import annotations

import json
import os

import pack_results as pr
import pack_spikes as psp
import pack_stubs as ps
import pytest
from guided import report
from guided.flow import Flow
from guided.game import Sight
from guided.runner import HELPER, HELPER_FAILED, Runner, State, Step, Stop, helper_failures, own_game_settled, start_helper
from test_load_named import GAME_STATUS, Console, FakeEnv, Recorder, build, look, operator_blocks, rig  # noqa: F401
from test_pack_spikes import World, boot, d_acks, exit_on, lay, run_main  # noqa: F401

import own_game as og
import run_record as rr

FOREIGN = og.Standing(og.FOREIGN, "pid 7: a game is running that no launch of this run recorded as its own")
WAITING = og.Standing(og.WAITING, "a launch of this run is not finished")
OWN = og.Standing(og.OWN)


@pytest.fixture
def pack(lay, tmp_path):  # noqa: F811
    return World(lay, tmp_path / "run")


# ---- pack spikes (pack-phase5 is built on the same class)

def test_a_pack_session_stops_at_a_game_that_is_not_its_launchs(lay, pack, tmp_path):  # noqa: F811
    real = pack.popen

    def popen(argv):
        pack.standing = FOREIGN
        return real(argv)

    pack.popen = popen
    assert run_main(pack, lay, tmp_path, "--only", "D") == og.EXIT_NOT_OWN
    text = "\n".join(pack.said)
    assert "pid 7" in text and "left running" in text and "--restore-saves" in text and "PLANNED QUIT" not in text and pack.running
    assert pack.shots == [], "nothing was driven or captured"


def packed(lay, pack, tmp_path):  # noqa: F811
    from guided.prompts import AckChannel

    state = State(tmp_path / "st.json")
    placement = ps.Placement(tmp_path / "l.json", pack.game_running)
    return psp.Pack(pack, state, pr.Results(None), AckChannel(tmp_path / "run"), tmp_path / "run", pack.say, placement, lay.layout,
                    psp.Opts(poll=0.1)), state


def test_a_resumed_pack_session_waits_for_the_judgement_and_stops_when_it_is_against_the_game(lay, pack, tmp_path):  # noqa: F811
    pk, state = packed(lay, pack, tmp_path)
    spec = psp.launches("D", False)[0]
    state.put(f"epoch_{spec.name}", 5.0)
    pack.running, pack.standing = True, FOREIGN
    for step in (pk.launch, pk.reconcile_launch, pk.wait_ready):
        with pytest.raises(Stop) as e:
            step(spec)
        assert e.value.code == og.EXIT_NOT_OWN and "pid 7" in e.value.message and "NEXT" in e.value.next_line
    pack.standing = WAITING
    slept = pack.sleep
    pack.sleep = lambda s: (slept(s), setattr(pack, "standing", OWN))[0]
    assert pk.reconcile_launch(spec) == "done"
    assert pack.popen_calls == []


def played(pack, rc):
    """The operator does section D; the launch helper ends with ``rc`` after the game."""
    real = type(pack).popen

    def popen(argv):
        real(pack, argv)
        return type("P", (), {"poll": lambda _s: None if pack.running else rc})()

    pack.popen = popen
    pack.hooks.clear()
    pack.said.clear()
    pack.boot_lines = {"D-raise": boot(["raise-bts raising at import now"])}
    d_acks(pack)
    exit_on(pack, "(step D-raise.exit)")


def test_a_launch_helper_that_ends_non_zero_fails_the_pack_session_until_its_launch_ran_again(lay, pack, tmp_path):  # noqa: F811
    played(pack, 5)
    assert run_main(pack, lay, tmp_path, "--only", "D") == report.EXIT_STOP
    assert "launch_hold of D-raise exited 5" in "\n".join(pack.said)
    row = {a["id"]: a for a in json.loads((tmp_path / "run" / "results.json").read_text())["answers"]}["D-raise.launch-hold"]
    assert "FAIL" in row["answer"]
    played(pack, 0)
    assert run_main(pack, lay, tmp_path, "--only", "D", resume=True) == 0, "\n".join(pack.said[-20:])


def test_a_pack_session_whose_every_step_passed_still_fails_for_a_helper_that_failed(lay, pack, tmp_path):  # noqa: F811
    path = tmp_path / "run" / "state.json"
    path.parent.mkdir(parents=True)
    State(path).put(HELPER_FAILED, {"E-other": 18})
    played(pack, 0)
    assert run_main(pack, lay, tmp_path, "--only", "D", resume=True) == 1
    assert "FAIL: launch_hold did not end as it must for E-other (exit 18); see launch_hold.log in the run folder" in pack.said


def test_a_helper_that_failed_also_fails_the_cleanup(lay, pack, tmp_path):  # noqa: F811
    pk, state = packed(lay, pack, tmp_path)
    pk.procs.append(type("P", (), {"poll": lambda _s: 18})())
    state.put("open_launch", "D-raise")
    (tmp_path / "run").mkdir()
    (tmp_path / "run" / "run.json").write_text("{}")   # the profile run is open: there is something to clean up
    assert pk.cleanup() == 1 and helper_failures(state) == "D-raise (exit 18)"


ENDS = pytest.mark.parametrize("code, word", [(4, "exit 4"), (18, "exit 18"), (None, "no exit code recorded")])


@ENDS
def test_a_resumed_pack_session_fails_for_a_helper_that_ended_after_the_session(lay, pack, tmp_path, code, word):  # noqa: F811
    """The session was interrupted before the helper ended: only the run folder says how it did."""
    def interrupt(w):
        w.exit_game()
        raise KeyboardInterrupt()

    pack.on("(step D0b)", interrupt)
    pack.hold_code = code
    assert run_main(pack, lay, tmp_path, "--only", "D") == report.EXIT_INTERRUPTED
    played(pack, 0)
    assert run_main(pack, lay, tmp_path, "--only", "D", resume=True) == report.EXIT_STOP
    assert f"D-raise ({word})" in "\n".join(pack.said) and len(pack.popen_calls) == 1, "nothing is launched before it is said"
    pack.hold_code = 0
    played(pack, 0)
    assert run_main(pack, lay, tmp_path, "--only", "D", resume=True) == 0, "\n".join(pack.said[-20:])
    assert len(pack.popen_calls) == 2


# ---- the latitude session

def left_by_an_earlier_session(s, code, pid=9090):
    """The state and the run folder as a session leaves them that ended while the launch_hold of L1 ran, which then exited with ``code``."""
    s.run_dir.mkdir(parents=True, exist_ok=True)
    start_helper(s.state, s.run_dir, "L1", lambda: type("P", (), {"pid": pid})())
    rr.begin_launch(s.run_dir, os.getpid(), 1.0)
    if code is not None:
        rr.record_hold_exit(s.run_dir, code)


@ENDS
def test_a_resumed_latitude_session_fails_for_a_helper_that_ended_after_the_session(world, code, word):
    s, env, *_ = world
    env.run_state = "False"
    left_by_an_earlier_session(s, code)
    for launch in (s.launch, s.wait_launcher):
        s.state.put(HELPER, {**s.state.get(HELPER), "ended": False})
        with pytest.raises(Stop, match="launch_hold of L1"):
            launch("L2")
        assert helper_failures(s.state) == f"L1 ({word})" and not any("launch_hold" in " ".join(c) for c in env.calls)
    assert "finished" in s.wait_launcher("L1"), "it is said once"


def test_a_resumed_latitude_session_waits_for_the_helper_that_still_runs_and_takes_a_clean_end(world, fake_proc):
    s, env, *_ = world
    env.run_state = "False"
    fake_proc.process(9090, "python3", ["python3", "launch_hold.py"])
    left_by_an_earlier_session(s, None)
    real = env.sleep

    def sleep(sec):
        real(sec)
        if env.clock >= 30 and (fake_proc.root / "9090").exists():
            rr.record_hold_exit(s.run_dir, 0)
            fake_proc.gone(9090)

    env.sleep = sleep
    assert "finished" in s.wait_launcher("L1") and env.clock >= 30 and helper_failures(s.state) == ""
    fake_proc.process(9090, "python3", ["python3", "launch_hold.py"])
    env.sleep = real
    with pytest.raises(Stop, match="still running"):
        s.wait_launcher("L1", limit=5.0)


def test_a_latitude_session_stops_at_a_game_that_is_not_its_launchs(world):
    s, env, *_ = world
    env.run_state = "True"
    s.state.put("launch_epoch_L1", 1.0)
    env.standing = FOREIGN
    for step in (lambda: s.launch("L1"), lambda: s.reconcile_launch("L1"), lambda: s.quit_wait("L1")):
        with pytest.raises(Stop) as e:
            step()
        assert e.value.code == og.EXIT_NOT_OWN and "pid 7" in e.value.message
    assert env.requests == [] and not any("launch_hold" in " ".join(c) for c in env.calls)
    assert not any("Exit Game" in t for t in env.said)


def test_a_latitude_launch_that_brings_up_another_game_is_a_stop_before_the_console_is_asked(world):
    s, env, *_ = world
    env.obs_on = False
    real = env.popen

    def popen(argv):
        env.run_state, env.standing = "True", FOREIGN
        return real(argv)

    env.popen = popen
    with pytest.raises(Stop) as e:
        s.launch("L1")
    assert e.value.code == og.EXIT_NOT_OWN and env.requests == []


def test_a_launch_helper_that_ends_non_zero_fails_the_latitude_session(world):
    s, env, *_ = world
    s.procs.append(type("P", (), {"poll": lambda _s: 5})())
    with pytest.raises(Stop) as e:
        s.wait_launcher("L1")
    assert "exited 5" in e.value.message and helper_failures(s.state) == "L1 (exit 5)" and s.procs == []


def test_a_latitude_launch_that_runs_again_clears_what_its_earlier_helper_ended_with(world):
    s, env, *_ = world
    s.state.put(HELPER_FAILED, {"L1": 5, "L2": 18})
    real = env.popen

    def popen(argv):
        env.run_state = "True"
        return real(argv)

    env.popen = popen
    s.launch("L1")
    assert helper_failures(s.state) == "L2 (exit 18)"


# ---- the shared pieces

def test_the_wait_for_a_judgement_can_be_interrupted(pack, tmp_path):
    pack.standing = WAITING
    with pytest.raises(Stop) as e:
        own_game_settled(pack, tmp_path, lambda: True, 0.1)
    assert e.value.code == 130


def test_any_step_that_meets_another_game_ends_the_run_as_a_stop(tmp_path):
    from guided.runner import AGENT, Act

    def act(_ctx):
        raise og.NotOwnGame("pid 7: not the run's", tmp_path)

    step = Step("S1", "D", "a step", [Act(AGENT, "asks the game", act)])
    with pytest.raises(Stop) as e:
        Runner([step], State(None), object(), lambda _m: None).run()
    assert e.value.code == og.EXIT_NOT_OWN and "--restore-saves" in e.value.next_line


def test_a_named_load_with_an_unproven_game_stops_and_asks_nobody(rig):  # noqa: F811
    """It is neither the run's own game nor an attached one: no console load, no relaunch, no Load Game block."""
    console, relaunch = Console(GAME_STATUS), Recorder()
    flow, ctx, said = build(rig, FakeEnv([look(Sight.MAP, "game")]), console, agent=True, relaunch=relaunch)
    rr.update_launch(ctx.run_dir, rr.launches(ctx.run_dir)[-1]["id"], ("seen",), origin="unproven", origin_why="another mod= word")
    assert isinstance(flow, Flow)
    with pytest.raises(Stop) as e:
        flow.load_named(rig.save, rig.expect, ctx)
    assert e.value.code == og.EXIT_NOT_OWN and "another mod= word" in e.value.message and "left running" in e.value.message
    assert console.requests == [] and relaunch.calls == [] and operator_blocks(said) == []


def test_a_sessions_console_client_is_given_the_sessions_run_folder(lay, tmp_path, monkeypatch):  # noqa: F811
    """So the gate judges by the run itself, not by whichever run holds the lock."""
    import types

    import latitude_session
    import repl_client
    from guided.prompts import AckChannel

    monkeypatch.setattr(repl_client, "make_repl", lambda ns: types.SimpleNamespace(run_dir=getattr(ns, "run_dir", None)))
    plan = {"game_dir": str(tmp_path), "work": str(tmp_path)}
    assert latitude_session.real_env(plan, tmp_path / "run").repl.run_dir == tmp_path / "run"
    env = psp.real_env(lay.layout, tmp_path / "spikes")
    psp.Pack(env, State(None), pr.Results(None), AckChannel(tmp_path / "ack"), tmp_path / "run", lambda _m: None, None, lay.layout, psp.Opts())
    assert env.repl.run_dir == tmp_path / "run"

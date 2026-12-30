"""signal_hold.py and every command that applies or restores a test profile (CEF-007 item 6): from the start of an apply to the verified
restore, SIGTERM, SIGHUP and Ctrl-C never leave the test profile in the game folder without a word. Over the fake manager and the synthetic
engine; the signals are raised in this process, or sent by process id to a process the test started."""

from __future__ import annotations

import argparse
import os
import pathlib
import signal
import subprocess
import sys

import pytest
from fake_manager import answer
from test_profile_run import apply_args, happy, owner_status, world  # noqa: F401
from test_replay import RUN_IDS, argv, launches, rig, script  # noqa: F401

import common
import manager as mgr
import phase_a
import profile_run as pr
import recovery
import replay
import session_driver as sd
import signal_hold
from guided import game, lifecycle

SIGNALS = [signal.SIGTERM, signal.SIGHUP, signal.SIGINT]
RESTORED = "civ4-test profile restore --run-dir "
STILL_HELD = "the run still holds its lock and its test profile; end it "


def last_word(capsys) -> str:
    """The last line of standard output (an apply that went well names the command too, earlier)."""
    return capsys.readouterr().out.splitlines()[-1]


@pytest.fixture(autouse=True)
def loud():
    """A signal that no hold noted fails the test instead of ending the test run."""
    def unheld(signum, _frame):
        raise AssertionError(f"signal {signum} was not held")

    old = {sig: signal.signal(sig, unheld) for sig in SIGNALS}
    yield unheld
    for sig, handler in old.items():
        signal.signal(sig, handler)


def during(monkeypatch, sig, when):
    """Raise ``sig`` right after each manager apply for which ``when(name, confirmed)`` holds; returns those applies."""
    real, hits = mgr.Manager.apply, []

    def apply(self, name, *a, **k):
        out = real(self, name, *a, **k)
        if when(name, k.get("yes") is not None):
            hits.append(name)
            signal.raise_signal(sig)
        return out

    monkeypatch.setattr(mgr.Manager, "apply", apply)
    return hits


def restores(w, name="test-" + RUN_IDS[0]):
    w.fake.add(answer("status-reported", patch={"stdout:installs.0.applied.name": name}),
               answer("profile-apply-dry-run", patch={"stdout:profile.name": "play"}),
               answer("profile-apply-performed", when=["--yes"], patch={"stdout:profile.name": "play"}),
               answer("profile-delete-deleted", patch={"stdout:name": name}), owner_status())


# ------------------------------------------------------------------------------------------------ the helper

def test_a_hold_notes_a_signal_and_an_inner_hold_is_the_same(loud):
    with signal_hold.hold() as outer:
        with signal_hold.hold() as inner:
            assert inner is outer
            signal.raise_signal(signal.SIGHUP)
        signal.raise_signal(signal.SIGINT)
        assert signal_hold.asked() == "SIGHUP" and outer.pending == [signal.SIGHUP, signal.SIGINT]
    assert signal_hold.asked() is None and all(signal.getsignal(s) is loud for s in SIGNALS)


def test_a_signal_nobody_asked_about_reaches_the_handler_of_before():
    with pytest.raises(AssertionError, match="not held"), signal_hold.hold():
        signal.raise_signal(signal.SIGTERM)
    signal.signal(signal.SIGTERM, signal.SIG_DFL)
    with pytest.raises(KeyboardInterrupt), signal_hold.hold():   # the default action would end the process without a word
        signal.raise_signal(signal.SIGTERM)


def test_an_ignored_signal_stays_ignored():
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    with signal_hold.hold() as held:
        signal.raise_signal(signal.SIGHUP)
        held.arm()
        signal.raise_signal(signal.SIGHUP)
        assert held.pending == [] and signal.getsignal(signal.SIGHUP) is signal.SIG_IGN


def test_where_a_signal_is_let_through_only_the_first_one_raises():
    with signal_hold.hold() as held:
        with pytest.raises(KeyboardInterrupt):
            held.let_through()
            signal.raise_signal(signal.SIGTERM)
        signal.raise_signal(signal.SIGTERM)   # during the cleanup the first one started
        assert len(held.pending) == 2
        with pytest.raises(KeyboardInterrupt):   # one already noted
            held.let_through()
        held.asked()


def test_a_closed_output_does_not_stop_what_is_held(tmp_path):
    """Standard output whose reader is gone (a closed terminal): the held stretch goes on and the exit code is its own."""
    code = ("import sys\nsys.path.insert(0, sys.argv[1])\nimport signal_hold\nsys.stdin.readline()\nwith signal_hold.hold():\n"
            "    for _ in range(3):\n        print('x' * 9000, flush=True)\n    open(sys.argv[2], 'w').close()\nsys.exit(7)\n")
    done = tmp_path / "done"
    p = subprocess.Popen([sys.executable, "-I", "-c", code, str(pathlib.Path(signal_hold.__file__).parent), str(done)],
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    p.stdout.close()
    p.stdin.write("go\n")
    p.stdin.close()
    assert p.wait(30) == 7 and done.exists(), p.stderr.read()
    p.stderr.close()


def test_a_signal_sent_to_a_process_that_holds_is_waited_out(tmp_path):
    """A real process, stopped by its id: it finishes the held stretch and ends by its own code."""
    code = ("import sys\nsys.path.insert(0, sys.argv[1])\nimport signal_hold\nwith signal_hold.hold():\n    print('held', flush=True)\n"
            "    while signal_hold.asked() is None:\n        pass\n    print('finished', flush=True)\nsys.exit(7)\n")
    p = subprocess.Popen([sys.executable, "-I", "-c", code, str(pathlib.Path(signal_hold.__file__).parent)], stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, text=True)
    assert p.stdout.readline() == "held\n"
    os.kill(p.pid, signal.SIGTERM)
    out, err = p.communicate(timeout=30)
    assert p.returncode == 7 and out == "finished\n" and "SIGTERM noted" in err


# ------------------------------------------------------------------------------------------------ profile apply and restore

@pytest.mark.parametrize("sig", SIGNALS)
@pytest.mark.parametrize("confirmed", [False, True])
def test_an_apply_that_is_interrupted_restores_what_was_there(world, monkeypatch, capsys, sig, confirmed):
    monkeypatch.setattr(pr, "new_run_id", lambda now=None: RUN_IDS[0])
    name = "test-" + RUN_IDS[0]
    hits = during(monkeypatch, sig, lambda n, yes: n == name and yes is confirmed)
    answers = [owner_status(), answer("profile-new-replaced"), answer("profile-apply-dry-run")]
    world.fake.add(*answers, *([answer("profile-apply-performed", when=["--yes"])] if confirmed else []))
    restores(world)
    assert pr.main(apply_args(world)) == 130
    assert hits == [name] and (world.run_dir / pr.RESTORED_FILE).is_file()
    confirmations = [c[2] for c in world.fake.calls if c[:2] == ["profile", "apply"] and "--yes" in c]
    assert confirmations == ([name] if confirmed else []) + ["play"]   # not confirmed once a signal is noted
    assert "interrupted" in capsys.readouterr().out


def test_an_interrupted_restore_after_an_interrupted_apply_names_the_command(world, monkeypatch, capsys):
    """The restore is refused (the game is up by then): the exact recovery command is the last word."""
    during(monkeypatch, signal.SIGTERM, lambda n, yes: yes)
    happy(world)
    real = pr.cmd_restore

    def restore(opts, run_cmd):
        monkeypatch.setattr(common, "game_state", lambda *a: common.GameState("running", (), "/proc unreadable"))
        return real(opts, run_cmd)

    monkeypatch.setattr(pr, "cmd_restore", restore)
    assert pr.main(apply_args(world)) == pr.EXIT_RUNNING
    assert last_word(capsys) == STILL_HELD + recovery.steps(world.run_dir)


def test_a_later_apply_of_a_run_names_the_command_and_restores_nothing(world, monkeypatch, capsys):
    """A guided run that applies a second phase goes on with --resume: the run is not ended for it, and the command that ends it is named."""
    happy(world)
    assert pr.main(apply_args(world)) == 0
    capsys.readouterr()
    during(monkeypatch, signal.SIGHUP, lambda n, yes: yes)
    world.fake.add(answer("profile-new-replaced"), answer("profile-apply-dry-run"), answer("profile-apply-performed", when=["--yes"]))
    assert pr.main(apply_args(world)) == 130
    assert not (world.run_dir / pr.RESTORED_FILE).exists() and last_word(capsys) == STILL_HELD + recovery.steps(world.run_dir)


def test_an_unexpected_error_in_an_apply_names_the_command(world, monkeypatch, capsys):
    world.fake.add(owner_status(), answer("profile-new-replaced"))
    monkeypatch.setattr(pr, "_record_applied", lambda *a: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(OSError, match="disk full"):
        pr.main(apply_args(world))
    assert f"{RESTORED}{world.run_dir}" in capsys.readouterr().out


@pytest.mark.parametrize("sig", SIGNALS)
def test_signals_during_a_restore_do_not_cut_it_short(world, monkeypatch, capsys, sig):
    monkeypatch.setattr(pr, "new_run_id", lambda now=None: RUN_IDS[0])
    happy(world)
    assert pr.main(apply_args(world)) == 0
    hits = during(monkeypatch, sig, lambda n, yes: n == "play")   # at the dry run and again at the confirmation
    restores(world)
    assert pr.main(["restore", "--run-dir", str(world.run_dir)]) == 0
    assert len(hits) == 2 and (world.run_dir / pr.RESTORED_FILE).is_file() and (world.run_dir / pr.RESTORE_CHECK_FILE).is_file()
    assert "did not cut it short" in capsys.readouterr().out


def test_a_restore_that_breaks_off_names_the_command(world, monkeypatch, capsys):
    happy(world)
    assert pr.main(apply_args(world)) == 0
    capsys.readouterr()
    monkeypatch.setattr(pr, "restore", lambda *a: (_ for _ in ()).throw(KeyboardInterrupt))
    with pytest.raises(KeyboardInterrupt):
        pr.main(["restore", "--run-dir", str(world.run_dir)])
    assert f"{RESTORED}{world.run_dir}" in capsys.readouterr().out


def test_the_manager_runs_in_a_session_of_its_own():
    seen = {}

    def run(argv, **k):
        seen.update(k)
        return subprocess.CompletedProcess(argv, 0, "{}", "")

    try:
        mgr.Manager("/bin/m", run=run).call(["status"])
    except mgr.ManagerError:
        pass
    assert seen["start_new_session"] is True


# ------------------------------------------------------------------------------------------------ the replay

@pytest.mark.parametrize("sig", SIGNALS)
def test_a_replay_interrupted_in_the_apply_restores_and_launches_nothing(rig, monkeypatch, capsys, sig):
    name = "test-" + RUN_IDS[0]
    during(monkeypatch, sig, lambda n, yes: n == name and yes)
    happy(rig)
    restores(rig)
    assert replay.main(argv(rig)) == 130
    assert launches(rig) == [] and (rig.out / "a" / pr.RESTORED_FILE).is_file() and not (rig.out / "b").exists()


@pytest.mark.parametrize("sig", SIGNALS)
def test_a_replay_interrupted_while_playing_ends_its_game_and_restores(rig, monkeypatch, capsys, sig):
    rig.engine.drift = lambda engine: signal.raise_signal(sig)
    script(rig, 2)
    assert replay.main(argv(rig)) == 130
    assert rig.console.quits == 1 and len(launches(rig)) == 1
    assert sorted(p.name for p in (rig.out / "a" / "replay").glob("turn-*")) == ["turn-100"]   # it stopped at once, in the first turn
    assert (rig.out / "a" / pr.RESTORED_FILE).is_file() and not (rig.out / replay.VERDICT).exists()


def test_a_signal_during_the_launch_waits_until_the_game_is_seen(rig, monkeypatch):
    """Cut short there, the run would restore the profile under a game that is still starting."""
    real = replay.L.watch_game

    def watch(*a, **k):
        signal.raise_signal(signal.SIGTERM)
        return real(*a, **k)

    monkeypatch.setattr(replay.L, "watch_game", watch)
    script(rig, 1)
    assert replay.main(argv(rig)) == 130
    assert rig.console.quits == 1 and (rig.out / "a" / pr.RESTORED_FILE).is_file()


@pytest.mark.parametrize("sig", SIGNALS)
def test_a_signal_during_the_saves_backup_launches_nothing(rig, monkeypatch, sig):
    real = replay.SG.SavesGuard.__enter__
    monkeypatch.setattr(replay.SG.SavesGuard, "__enter__", lambda self: (real(self), signal.raise_signal(sig))[0])
    script(rig, 1)
    rig.fake._write({**rig.fake._read(), "answers": [a for a in rig.fake._read()["answers"] if a.get("command") != "launch"]})
    before = rig.ini.read_bytes()
    assert replay.main(argv(rig)) == 130
    assert launches(rig) == [] and rig.ini.read_bytes() == before and replay.SG.open_backup(rig.out / "a") is None
    assert (rig.out / "a" / pr.RESTORED_FILE).is_file()


@pytest.mark.parametrize("sig", SIGNALS)
def test_a_first_signal_just_before_the_end_of_the_game_does_not_skip_the_quit(rig, monkeypatch, sig):
    """It lands after the last recorded turn, while the raising handler is still in place: the game is ended before the ini is put back."""
    real, hit, up = signal_hold.Hold.arm, [], []

    def arm(self):
        if not hit and "let_through" in getattr(signal.getsignal(sig), "__qualname__", ""):
            hit.append(1)
            signal.raise_signal(sig)
        return real(self)

    monkeypatch.setattr(signal_hold.Hold, "arm", arm)
    leaves = replay.L.IniGuard.restore
    monkeypatch.setattr(replay.L.IniGuard, "restore", lambda self: (up.append(common.game_running()), leaves(self))[1])
    script(rig, 1)
    assert replay.main(argv(rig)) == 130
    assert hit and rig.console.quits == 1 and up and not any(up) and (rig.out / "a" / pr.RESTORED_FILE).is_file()


@pytest.mark.parametrize("where", ["quit", "restore"])
def test_a_signal_during_the_cleanup_starts_no_second_run(rig, monkeypatch, where):
    if where == "restore":
        during(monkeypatch, signal.SIGTERM, lambda n, yes: n == "play")
    else:
        real = replay.ng.end_game
        monkeypatch.setattr(replay.ng, "end_game", lambda *a, **k: (signal.raise_signal(signal.SIGINT), real(*a, **k))[1])
    script(rig, 2)
    assert replay.main(argv(rig)) == 130
    assert len(launches(rig)) == 1 and (rig.out / "a" / pr.RESTORED_FILE).is_file() and not (rig.out / "b").exists()


def test_an_interrupted_replay_whose_game_stays_up_names_the_command(rig, monkeypatch, capsys):
    rig.engine.drift = lambda engine: (rig.proc.running(999), signal.raise_signal(signal.SIGHUP))
    script(rig, 1)
    assert replay.main(argv(rig)) == 3   # a game is running (the one that came up is not the run's: it is left alone)
    run = rig.out / "a"
    assert rig.console.quits == 0 and not (run / pr.RESTORED_FILE).exists()
    assert f"{RESTORED}{run}" in capsys.readouterr().err
    assert f"{RESTORED}{run}" in (run / pr.LOG_FILE).read_text().splitlines()[-1]   # the terminal may be gone


def test_an_interrupt_between_the_runs_is_an_exit_code(rig, monkeypatch, capsys):
    monkeypatch.setattr(replay, "compare_recordings", lambda *a: (_ for _ in ()).throw(KeyboardInterrupt))
    script(rig, 2)
    assert replay.main(argv(rig)) == 130 and "interrupted: no verdict" in capsys.readouterr().err


# ------------------------------------------------------------------------------------------------ the dispatcher and the guided sessions

@pytest.mark.parametrize("word", ["profile_run.py", "replay.py"])
def test_the_dispatcher_becomes_the_python_process(word):
    """A signal sent to `civ4-test`'s own process id must reach the harness, not a shell that waits for it."""
    text = (pathlib.Path(signal_hold.__file__).parent / "civ4-test").read_text()
    lines = [ln for ln in text.splitlines() if f"/{word}\"" in ln]
    assert lines and all('exec python3 -I "$here/' in ln for ln in lines)


APPLY, RESTORE = ["/x/civ4-test", "profile", "apply", "--run-dir", "/r"], ["/x/civ4-test", "profile", "restore", "--run-dir", "/r"]


def test_which_commands_change_the_profile():
    assert signal_hold.changes_the_profile(APPLY) and signal_hold.changes_the_profile(RESTORE)
    assert not signal_hold.changes_the_profile(["/x/civ4-test", "profile", "plan"]) and not signal_hold.changes_the_profile(["profile"])


@pytest.mark.parametrize("cmd", [APPLY, RESTORE])
def test_a_session_waits_for_the_child_that_changes_the_profile(monkeypatch, cmd):
    """The child has a session of its own and is waited for; the interrupt acts once it has ended."""
    seen = []

    def run(argv, **k):
        signal.raise_signal(signal.SIGINT)
        seen.append(k.get("start_new_session"))
        return subprocess.CompletedProcess(argv, 0, "done", "")

    monkeypatch.setattr(subprocess, "run", run)
    signal.signal(signal.SIGINT, signal.default_int_handler)
    env = game.RealEnv.__new__(game.RealEnv)
    for act in (lambda: env.run(cmd), lambda: lifecycle.run_step(cmd, run)):
        with pytest.raises(KeyboardInterrupt):
            act()
    assert seen == [True, True]


class Quiet:
    game_dir = None

    def game_running(self):
        return False


def test_an_uninstall_is_not_cut_short_by_a_signal():
    ran = []

    def run(argv, **_k):
        ran.append(argv)
        signal.raise_signal(signal.SIGINT)
        return subprocess.CompletedProcess(argv, 0)

    signal.signal(signal.SIGINT, signal.default_int_handler)
    with pytest.raises(KeyboardInterrupt):
        lifecycle.gated_uninstall([["x", "remove-probe"], RESTORE], Quiet(), print, run)
    assert ran == [["x", "remove-probe"], RESTORE]


def test_a_session_interrupted_in_the_apply_launches_nothing_and_takes_it_back(tmp_path):
    ran = []

    def run(argv, **_k):
        ran.append(argv[2])
        if argv[2] == "apply":
            signal.raise_signal(signal.SIGTERM)
        return subprocess.CompletedProcess(argv, 0)

    plan = {"install": [APPLY], "verify": [["/x/civ4-test", "profile", "status"]], "launch": ["never"], "uninstall": [RESTORE]}
    code = sd.run_session("X", plan, [], tmp_path / "v.json", tmp_path / "run", env=Quiet(), run=run,
                          popen=lambda *a, **k: pytest.fail("launched"), say=lambda m: None)
    assert code == 130 and ran == ["apply", "restore"]


def test_the_per_map_phase_takes_the_profile_back_when_it_is_interrupted(monkeypatch, tmp_path):
    ran = []

    def run(argv, **k):
        assert k == {"start_new_session": True}
        if argv[2] == "apply":
            signal.raise_signal(signal.SIGTERM)
        ran.append(argv[2])   # reached only when the signal did not cut the wait short
        return subprocess.CompletedProcess(argv, 0)

    plan = {"install": [APPLY], "verify": [], "launch": [], "uninstall": [RESTORE]}
    monkeypatch.setattr(sd, "lifecycle_plan", lambda *a: plan)
    monkeypatch.setattr(sd, "preflight_live", lambda *a: [])
    monkeypatch.setattr(sd, "new_run_dir", lambda phase: tmp_path)
    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, signal.SIG_DFL)
    with signal_hold.unwind():
        code = phase_a.main(argparse.Namespace(multi=False, group="stock", dry_run=False), run=run, env=Quiet())
    assert code == 130 and ran == ["apply", "restore"]

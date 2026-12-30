"""A passing process of another program is not the game, for any user of the harness's check: one look of the detector counts a pid that goes
away, or changes hands, while it is read, and the vendored detector looks again. The rule itself is the loader's and is tested there; these hold
the harness's users to it. The passing process is made in the fake table while the detector reads it, so the detector's own rule is what counts
it."""

from __future__ import annotations

import itertools
import json

import pytest

import common
import fake_proc as FP
import game_process as GP
import launch as L
import launch_hold as LH
import own_game
import profile_run as pr
import replay
import run_record as rr
import saves_guard as SG
from fake_manager import answer
from test_profile_run import owner_status, world  # noqa: F401
from test_replay import RUN_IDS, argv, launches, rig, script  # noqa: F401
from test_signal_hold import restores

PASSING, GAME, OTHER = 31337, 4242, 999


def passing(monkeypatch, table, looks, how="zombie"):
    """In each look of the detector for which ``looks`` says True, a process of another program passes: a zombie that is reaped while it is
    read, or a pid that is given to another process meanwhile. Returns the looks made."""
    plan, made = iter(looks), []
    real, zombie, names = GP._look, GP._only_zombie_leader, GP._names_exe

    def look(root):
        now = next(plan, False)
        made.append(now)
        if now:
            FP._entry(table.root, PASSING, "make", [] if how == "zombie" else ["make", "all"], state="Z" if how == "zombie" else "S", start="50")
        try:
            return real(root)
        finally:
            table.gone(PASSING)

    def reaped(entry):
        if entry.name == str(PASSING):
            table.gone(PASSING)
            return True
        return zombie(entry)

    def handed_on(argv_, cwd):
        if argv_ == ["make", "all"]:
            FP._entry(table.root, PASSING, "sh", ["sh"], start="51")
        return names(argv_, cwd)

    monkeypatch.setattr(GP, "_look", look)
    monkeypatch.setattr(GP, "_only_zombie_leader", reaped)
    monkeypatch.setattr(GP, "_names_exe", handed_on)
    return made


@pytest.mark.parametrize("how", ["zombie", "pid changes hands"])
def test_one_look_counts_it_and_the_check_does_not(fake_proc, monkeypatch, how):
    passing(monkeypatch, fake_proc, [True], how)
    assert GP._look(common.PROC_ROOT)[0].pids == (PASSING,), "one look alone"
    made = passing(monkeypatch, fake_proc, [True, False, False] * 2, how)
    assert common.game_state().state == common.STATE_ABSENT and common.game_running() is False and made == [True, False, False] * 2


def uninspectable(table):
    table.process(OTHER, "x", ["x"])
    (table.root / str(OTHER) / "cmdline").unlink()
    (table.root / str(OTHER) / "cmdline").mkdir()       # a read that fails, and not because the process is gone


@pytest.mark.parametrize("up,state,says", [
    (lambda t: t.running(GAME), "running", f"pid {GAME} (Civ4BeyondSword): it is the game's program"),
    (lambda t: t.dying(GAME), "running", f"pid {GAME} (Civ4BeyondSword)"),
    (lambda t: t.lingering(OTHER), "lingering", f"reaper (pid {OTHER})"),
    (uninspectable, "running", f"cannot inspect pid {OTHER}"),
    (lambda t: t.unreadable(), "running", "/proc unreadable"),
])
def test_whatever_is_really_there_still_blocks_and_is_named(fake_proc, up, state, says):
    up(fake_proc)
    assert common.game_state().state == state and common.game_running()
    assert says in common.game_up() and says in common.running_text()


def test_a_launcher_beside_a_passing_process_is_answered_at_once(fake_proc, monkeypatch):
    fake_proc.lingering(OTHER)
    made = passing(monkeypatch, fake_proc, [True])
    answer = common.game_state()
    assert (answer.state, answer.pids, made) == ("running", (PASSING,), [True]) and common.game_running()


def test_a_pid_seen_passing_twice_blocks_and_the_refusal_says_what_it_was(fake_proc, monkeypatch):
    passing(monkeypatch, fake_proc, [True, True])
    assert common.game_up() == f"a Civ4 game is running (pid {PASSING} (make): it went away or changed hands while it was looked at, so what it was cannot be told)"


# ------------------------------------------------------------------------------------------------ the watchers of a long run

@pytest.fixture
def held(tmp_path, monkeypatch):
    monkeypatch.setattr(SG, "WATCH_SECONDS", 3600.0)        # its watcher takes none of the planned looks
    saves, run_dir = tmp_path / "docs" / "Saves", tmp_path / "run"
    saves.mkdir(parents=True)
    run_dir.mkdir()
    (saves / "one.CivBeyondSwordSave").write_bytes(b"one")
    return saves, run_dir


def test_it_neither_refuses_a_guard_nor_counts_as_a_foreign_game(fake_proc, held, monkeypatch):
    saves, run_dir = held
    made = passing(monkeypatch, fake_proc, itertools.cycle([True, False, False]))
    with SG.SavesGuard(saves, run_dir, lambda _m: None) as g:
        g.observe()
        assert g.game_running() is False
        (saves / "one.CivBeyondSwordSave").unlink()
    assert g.foreign() == [] and not g.failed and (saves / "one.CivBeyondSwordSave").read_bytes() == b"one" and made.count(True) > 4


def test_beside_the_runs_own_game_it_is_not_another_game(fake_proc, held, monkeypatch):
    run_dir = held[1]
    assert own_game.standing(run_dir).word == own_game.NO_GAME
    FP.record_own_game(run_dir, GAME)
    fake_proc.running(GAME)
    for looks in itertools.product([True, False], repeat=3):
        passing(monkeypatch, fake_proc, [*looks, False])
        assert own_game.standing(run_dir).word == own_game.OWN, looks
    fake_proc.gone(GAME)
    passing(monkeypatch, fake_proc, [True])
    assert own_game.standing(run_dir).word == own_game.NO_GAME


def test_the_launch_watch_records_the_game_with_no_other_seen(fake_proc, held, monkeypatch):
    run_dir = held[1]
    rr.begin_launch(run_dir, 1, 1.0)
    passing(monkeypatch, fake_proc, itertools.cycle([True, False, False]))
    ticks = iter(range(100))
    assert L.watch_game(run_dir, 1, 1.0, timeout=50, sleep=lambda _s: fake_proc.running(GAME), clock=lambda: next(ticks), log=lambda _m: None)
    assert rr.launches(run_dir)[-1]["pid"] == GAME and not rr.launches(run_dir)[-1].get("others")


def test_the_hold_after_a_game_is_not_told_of_a_restart(fake_proc, monkeypatch):
    passing(monkeypatch, fake_proc, itertools.cycle([True, False, False]))
    said, clock = [], itertools.count()
    LH.hold_until_gone(common.game_running, said.append, sleep=lambda _s: None, now=lambda: next(clock), settle=5)
    assert said == []


# ------------------------------------------------------------------------------------------------ the replay

def test_a_whole_replay_with_a_passing_process_at_every_check(rig, monkeypatch):  # noqa: F811
    monkeypatch.setattr(SG, "WATCH_SECONDS", 3600.0)
    made = passing(monkeypatch, rig.proc, itertools.cycle([True, False, False]))
    script(rig, 2)
    assert replay.main(argv(rig)) == 0 and len(launches(rig)) == 2 and made.count(True) > 20


def stopped_before_its_launch(w):
    """The manager's answers for a run that is applied, launches nothing and is restored."""
    name = "test-" + RUN_IDS[0]
    w.fake.add(owner_status(), answer("profile-new-replaced"), answer("profile-apply-dry-run"), answer("profile-apply-performed", when=["--yes"]))
    restores(w, name)


@pytest.mark.parametrize("where", ["prepare", "the saves guard"])
def test_a_game_found_before_the_launch_ends_the_replay_with_code_3(rig, monkeypatch, capsys, where):  # noqa: F811
    """It is gone again when the replay looks for the last time, so its own code must stand, with the pid and the reason."""
    owner = LH if where == "prepare" else SG.SavesGuard
    name = "prepare" if where == "prepare" else "__enter__"
    real = getattr(owner, name)

    def found(*a):
        rig.proc.process(PASSING, "make", ["make"])
        seen = [common.GameState("running", (PASSING,), f"pid {PASSING} (make): it is the game's program")]
        with pytest.MonkeyPatch.context() as m:
            m.setattr(GP, "game_state", lambda _root: seen.pop() if seen else common.GameState("absent"))
            return real(*a)
    monkeypatch.setattr(owner, name, found)
    if where == "prepare":
        stopped_before_its_launch(rig)
    else:
        applied = answer("status-reported", patch={"stdout:installs.0.applied.name": "test-" + RUN_IDS[0]})
        rig.fake.add(owner_status(), answer("profile-new-replaced"), answer("profile-apply-dry-run"),
                     answer("profile-apply-performed", when=["--yes"]), applied, applied)
        restores(rig, "test-" + RUN_IDS[0])
    assert replay.main(argv(rig)) == common.EXIT_RUNNING == 3
    err = capsys.readouterr().err
    assert "STOP (exit 3)" in err and f"pid {PASSING} (make)" in err and not launches(rig)
    assert (rig.out / "a" / pr.RESTORED_FILE).is_file() and json.loads((rig.out / "a" / pr.RESTORE_CHECK_FILE).read_text())["ok"] is True


def test_a_wait_that_found_no_game_after_the_launch_is_still_an_incomplete_run(rig, monkeypatch, capsys):  # noqa: F811
    def early(*_a, **_k):
        rig.proc.reset()
        raise replay.HarnessError("the game ended early", common.EXIT_RUNNING)
    monkeypatch.setattr(replay, "record_pass", early)
    script(rig, 1)
    assert replay.main(argv(rig)) == 2 and "STOP (exit 2)" in capsys.readouterr().err and len(launches(rig)) == 1


@pytest.mark.parametrize("states,code", [(["refused"], 3), (["refused", "refused"], 3), (["refused", "seen"], 2), (["asked"], 2), (["failed"], 2), ([], 2)])
def test_a_launch_the_manager_refused_started_no_game(rig, monkeypatch, states, code):  # noqa: F811
    """`launch_hold.start_game` writes its record before it asks the manager."""
    def ends(_args, run_dir, *_a):
        rr.game_path(run_dir).write_text(json.dumps({"schema": rr.GAME_SCHEMA, "launches": [{"id": str(n), "state": s} for n, s in enumerate(states)]}))
        raise LH.Stop("a Civ4 game is running", common.EXIT_RUNNING)
    monkeypatch.setattr(replay, "play", ends)
    stopped_before_its_launch(rig)
    assert replay.main(argv(rig)) == code


def test_a_profile_run_names_the_pid_too(fake_proc):
    fake_proc.running(GAME)
    with pytest.raises(pr.RunError, match=f"pid {GAME} .*it is the game's program") as got:
        pr.game_down(lambda _m: None)
    assert got.value.code == common.EXIT_RUNNING

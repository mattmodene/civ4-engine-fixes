"""Whose game came up (``saves_guard.judge_game``): the run's own only with the asked words, in the launch window, alone; else the owner is
asked. Synthetic folders and fake process tables only."""

from __future__ import annotations

import time

import pytest
from fake_proc import GAME_EXE
from test_saves_guard import LAUNCHER, WB, contents, end, fill, guard, harm, interrupted
from test_saves_guard_hardening import AFTER, CHANGED_LEFT

import run_lock
import run_record as rr
import saves_guard as SG
import waits

GAME = 4242
EXE = f"Z:\\g\\{GAME_EXE}.exe"
MOD = "mod= mods\\Caveman2Cosmos"
SAVE = "my save.CivBeyondSwordSave"
LOAD = '/FXSLOAD="Z:\\runs\\civml saves\\my save.CivBeyondSwordSave'


@pytest.fixture
def folders(tmp_path):
    saves, run_dir = tmp_path / "profile" / "Saves", tmp_path / "run"
    run_dir.mkdir(parents=True)
    return fill(saves), run_dir


@pytest.fixture
def procs(fake_proc, monkeypatch):
    monkeypatch.setattr(run_lock, "PROC", fake_proc.root)
    fake_proc.process(LAUNCHER, "python3", ["python3"])
    (fake_proc.root / "stat").write_text("btime 1000000\n")
    monkeypatch.setattr(SG, "WATCH_SECONDS", 3600.0)
    return fake_proc


def played(folders, procs, mod, save, words, *, after=5.0, others=False, readable=True):
    """One launch whose game has ``words``, started ``after`` seconds after the manager's reply; it harms the saves and ends."""
    saves, run_dir = folders
    said: list[str] = []
    with guard(saves, run_dir, said) as g:
        launch = SG.begin_launch(run_dir, LAUNCHER, time.time())
        procs.running(GAME, start="500")
        cmdline = procs.root / str(GAME) / "cmdline"
        if readable:
            cmdline.write_bytes(b"".join(w.encode() + b"\0" for w in (EXE, *words)))
        rr.record_game(run_dir, GAME, "500", LAUNCHER, time.time(), others=others)
        if not readable:
            cmdline.unlink()
        why = SG.judge_game(run_dir, launch, mod, save, run_lock.pid_start_epoch(GAME) - after)
        harm(saves)
        end(procs, GAME)
    return g, why, rr.launches(run_dir)[-1], said


@pytest.mark.parametrize(("mod", "save", "words", "seen"), [
    (None, None, [], "none asked"),
    ("Caveman2Cosmos", None, [MOD], "none asked"),
    ("Caveman2Cosmos", None, ["mod=\\Caveman2Cosmos", MOD], "none asked"),     # a stored word naming the same mod
    ("Caveman2Cosmos", SAVE, [MOD, LOAD], "matched"),
    (None, SAVE, [LOAD.split(" ")[0], *LOAD.split(" ")[1:]], "matched"),       # a path with a space, split into words
    (None, SAVE, [], "not seen"),
])
def test_the_runs_own_game_is_proven_and_its_changes_are_put_back(folders, procs, mod, save, words, seen):
    g, why, entry, _said = played(folders, procs, mod, save, words)
    assert why == "" and entry["origin"] == "proven" and entry["save_word"] == seen and entry["argv"] == [EXE, *words]
    assert not g.failed and contents(folders[0]) == AFTER


@pytest.mark.parametrize(("mod", "save", "words", "kw"), [
    ("Caveman2Cosmos", None, [], {}),                                            # the asked word is missing
    ("Caveman2Cosmos", None, ["mod=\\Caveman2Cosmos"], {}),                      # only the stored form
    ("Caveman2Cosmos", None, ["mod= mods\\Other"], {}),
    ("Caveman2Cosmos", None, [MOD, "mod= mods\\Other"], {}),
    (None, None, [MOD], {}),                                                     # no mod asked
    (None, None, [LOAD], {}),                                                    # no save asked
    (None, "other.CivBeyondSwordSave", [LOAD], {}),
    (None, "save.CivBeyondSwordSave", [LOAD], {}),                               # a name that only ends the same
    (None, SAVE, [LOAD + ".bak"], {}),                                           # a name that only begins the same
    (None, SAVE, [LOAD, LOAD.replace("my save", "other")], {}),                  # a second /fxsload word, of another save
    (None, None, [], {"after": waits.LAUNCH_ORIGIN + 1}),
    (None, None, [], {"others": True}),
    (None, None, [], {"readable": False}),
])
def test_an_unproven_game_leaves_every_changed_file_and_says_why(folders, procs, mod, save, words, kw):
    g, why, entry, said = played(folders, procs, mod, save, words, **kw)
    assert why and entry["origin"] == "unproven" and g.foreign() == [GAME] and g.failed and SG.marker_path(folders[0]).is_file()
    assert contents(folders[0]) == CHANGED_LEFT and any(why in line for line in said)


def test_the_window_passes_at_its_end(folders, procs):
    _g, why, _entry, _said = played(folders, procs, None, None, [], after=waits.LAUNCH_ORIGIN)
    assert why == ""


def test_a_game_recorded_and_never_judged_is_not_the_runs(folders, procs):
    saves, run_dir = folders
    with guard(saves, run_dir) as g:
        SG.begin_launch(run_dir, LAUNCHER, time.time())
        rr.record_game(run_dir, GAME, "500", LAUNCHER, time.time())
        harm(saves)
    assert g.foreign() == [GAME] and g.failed and contents(saves) == CHANGED_LEFT


# ---- the window, the record, and what else counts

def test_the_launch_window_is_60_seconds():
    assert waits.LAUNCH_ORIGIN == 60.0


def test_a_pid_that_another_process_has_by_the_judgement_is_unproven(folders, procs):
    saves, run_dir = folders
    with guard(saves, run_dir):
        launch = SG.begin_launch(run_dir, LAUNCHER, time.time())
        procs.running(GAME, start="500")
        rr.record_game(run_dir, GAME, "500", LAUNCHER, time.time())
        procs.running(GAME, start="501")
        why = SG.judge_game(run_dir, launch, None, None, run_lock.pid_start_epoch(GAME))
        end(procs, GAME)
    assert "could not be read" in why and rr.launches(run_dir)[-1]["origin"] == "unproven"


def test_an_unproven_game_of_an_earlier_backup_says_nothing_about_the_next_one(folders, procs):
    saves, run_dir = folders
    first, *_ = played(folders, procs, None, None, [MOD])
    assert first.foreign() == [GAME]
    assert SG.recover(run_dir, yes=True, overwrite_changed=True, say=lambda _m: None) == 0
    second, why, _entry, _said = played(folders, procs, None, None, [])
    assert why == "" and second.foreign() == [] and not second.failed and not SG.marker_path(saves).exists()


# ---- the watch covers the whole time a backup is held

def sighted(g, pid) -> None:
    """Until the guard's own watcher has seen ``pid`` (an event; the bound only fails the test)."""
    bound = time.monotonic() + 20
    while not any(p == pid for p, _start in g._sighted):
        assert time.monotonic() < bound, f"the watcher never saw pid {pid}"
        time.sleep(0.005)


def test_a_game_that_only_the_watcher_sees_while_the_files_are_hashed_counts(folders, procs, monkeypatch):
    saves, run_dir = folders
    monkeypatch.setattr(SG, "WATCH_SECONDS", 0.005)
    real = SG.differences
    with guard(saves, run_dir) as g:
        harm(saves)

        def differences(*a):
            got = real(*a)
            procs.running(9999, start="99")
            sighted(g, 9999)
            end(procs, 9999)
            return got

        monkeypatch.setattr(SG, "differences", differences)
    assert g.foreign() == [9999] and g.left_open and contents(saves) == CHANGED_LEFT


def test_a_game_that_comes_up_after_the_last_file_was_put_back_keeps_the_backup_open(folders, procs, monkeypatch):
    saves, run_dir = folders
    real = SG._put_back

    def put_back(*a):
        got = real(*a)
        procs.running(9999, start="99")
        return got

    monkeypatch.setattr(SG, "_put_back", put_back)
    with guard(saves, run_dir) as g:
        harm(saves)
    assert g.foreign() == [9999] and g.failed and g.left_open and SG.marker_path(saves).is_file()


@pytest.mark.parametrize("game", ["comes and goes", "stays"])
def test_a_game_seen_while_the_files_are_copied_refuses_the_launch_and_leaves_no_backup_open(folders, procs, monkeypatch, game):
    """The watch starts before the first copy, so a game that lives entirely inside the backup is seen."""
    saves, run_dir = folders
    monkeypatch.setattr(SG, "WATCH_SECONDS", 0.005)
    g, seen = guard(saves, run_dir), []
    real = SG.shutil.copy2

    def copy2(src, dest):
        if not seen:
            seen.append(True)
            procs.running(9999, start="99")
            sighted(g, 9999)
            if game == "comes and goes":
                end(procs, 9999)
        return real(src, dest)

    monkeypatch.setattr(SG.shutil, "copy2", copy2)
    with pytest.raises(SG.SavesError, match="pid 9999") as e:
        g.__enter__()
    assert e.value.code == SG.common.EXIT_RUNNING and "nothing was launched" in str(e.value)
    if game == "stays":
        end(procs, 9999)
    said: list[str] = []
    assert not SG.marker_path(saves).exists() and SG.recover(run_dir, say=said.append) == 0 and "no open backup" in said[-1]
    assert g._watcher is None or not g._watcher.is_alive()
    with guard(saves, run_dir):      # and the lock is free: the next launch has its own backup
        pass


# ---- what a put-back and a recovery keep

def test_two_put_backs_of_one_file_in_the_same_second_keep_both_contents(folders, procs, monkeypatch):
    saves, run_dir = folders
    monkeypatch.setattr(SG.time, "strftime", lambda *_a: "20261214-120000")
    g = interrupted(saves, run_dir)
    for content in (b"first later save", b"second later save"):
        (saves / WB).write_bytes(content)
        done, failed = SG._put_back(saves, g.gen, g.manifest, {WB: SG._content(saves / WB)}, lambda: False, lambda _m: None)
        assert (done, failed) == ([WB], []) and (saves / WB).read_bytes() == b"old world"
    assert sorted(p.read_bytes() for p in (g.gen / SG.REPLACED).glob(f"*/{WB}")) == [b"first later save", b"second later save"]


@pytest.mark.parametrize("more", [["--yes"], ["--dry-run"], []])
def test_both_answers_about_the_changed_files_together_are_refused(folders, more, capsys):
    import launch_hold

    saves, run_dir = folders
    interrupted(saves, run_dir)
    harm(saves)
    before = contents(saves)
    code = launch_hold.main(["--run-dir", str(run_dir), "--restore-saves", "--overwrite-changed", "--keep-current", *more])
    assert code == 2 and "give one of them" in capsys.readouterr().err
    assert contents(saves) == before and SG.marker_path(saves).is_file()

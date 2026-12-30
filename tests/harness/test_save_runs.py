"""save_runs.py: ``spike make-save`` and ``spike probe-load`` inside a profile run (CEF-007), over the fake manager and the fake process
table. Covered: the run folder is required and read, the launch's checks come first (``status --json`` shows the run's profile applied
with no drift), write mode off stops make-save before anything is launched or recorded, the dry runs name the manager's
launch and change nothing, a running game stops both, and probe-load's verdict on the mod target's identity. Nothing here starts a game
or writes in a game folder.
"""

from __future__ import annotations

import pytest
from fake_manager import answer
from test_launch_hold import in_place, launches, run  # noqa: F401  (the fixture: a started run over the fake manager)
from test_markers import REPL_NO_WRITE, REPL_OK
from test_profile_run import world  # noqa: F401

import common
import mods
import repl_client
import save_runs
import spike


def argv(w, command: str, *more: str) -> list[str]:
    return [command, "--run-dir", str(w.run_dir), "--work-dir", str(w.tmp / "work"), "--mod-root", str(w.tmp / "mod"),
            "--no-mod", "--poll", "0.01", *more]


def ready(w) -> None:
    w.fake.add(in_place(w), in_place(w))


@pytest.fixture
def repl(monkeypatch):
    state = {"text": REPL_OK}
    monkeypatch.setattr(save_runs, "repl_status_text", lambda a: state["text"])
    return state


def test_make_save_needs_the_profile_run(tmp_path, capsys):
    with pytest.raises(SystemExit) as e:
        spike.main(["make-save", "--work-dir", str(tmp_path)])
    assert e.value.code == 2 and "--run-dir" in capsys.readouterr().err


def test_make_save_in_a_folder_that_is_no_profile_run_stops_before_the_manager_is_asked(world, repl, capsys):
    world.run_dir.mkdir(parents=True)
    assert spike.main(argv(world, "make-save")) != 0
    assert "make-save" in capsys.readouterr().err and world.fake.calls == []


QS_INI = ("[CONFIG]\r\nAutoSaveInterval = 4\r\nHidePythonExceptions = 0\r\nquickstart = 0\r\nmaprandseed = 0\r\n[GAME]\r\n"
          "QuickHandicap = HANDICAP_NOBLE\r\ngametype = singlePlayer\r\nMap = x\r\nWorldSize = WORLDSIZE_GIANT\r\n")


@pytest.mark.parametrize("start", ["quickstart", "operator"])
def test_make_save_dry_run_names_the_managers_launch_and_changes_nothing(run, repl, capsys, start):
    ready(run)
    run.ini.write_bytes(QS_INI.encode())
    ini = run.ini.read_bytes()
    assert spike.main(argv(run, "make-save", "--dry-run", "--start", start)) == 0
    out = capsys.readouterr().out
    assert f"civ4ml-manager launch --profile {run.run.profile} --store steam" in out and "preflight: ok" in out
    assert ("CONFIG.quickstart=1" in out) == (start == "quickstart")
    assert launches(run) == [] and run.ini.read_bytes() == ini and not (run.tmp / "work").exists()


def test_make_save_quickstart_refuses_an_ini_without_the_quickstart_key_before_anything_changes(run, repl, capsys):
    ready(run)
    ini = run.ini.read_bytes()
    assert spike.main(argv(run, "make-save")) == common.EXIT_IO
    assert "quickstart" in capsys.readouterr().err and launches(run) == [] and run.ini.read_bytes() == ini


def test_make_save_with_write_mode_off_stops_at_its_start_launches_nothing_and_records_nothing(run, repl, capsys):
    ready(run)
    repl["text"] = REPL_NO_WRITE
    assert spike.main(argv(run, "make-save")) == repl_client.EXIT_REPL
    err = capsys.readouterr().err
    assert "ENABLE_WRITE" in err and "civ4-test repl on --write" in err
    assert launches(run) == [] and not (run.tmp / "work" / save_runs.SAVES_RECORD_DIR).exists()


@pytest.mark.parametrize("dry", [False, True])
def test_make_save_refuses_at_the_start_when_its_record_already_exists_even_without_a_save(run, repl, capsys, dry):
    """The record is created exclusively at the very end of a run; a record left behind by a deleted save refuses BEFORE any game work
    (no launch, no placed file), not after the game ran and the save was made."""
    ready(run)
    run.ini.write_bytes(QS_INI.encode())
    rec = save_runs.record_path(run.tmp / "work", "spike-main")
    rec.parent.mkdir(parents=True)
    rec.write_text("{}")
    rc = spike.main(argv(run, "make-save", "--start", "operator", "--name", "spike-main", *(["--dry-run"] if dry else [])))
    cap = capsys.readouterr()
    assert rc == save_runs.EXIT_REFUSED                          # a dry run refuses too, as for an existing save
    assert "make-save record is never overwritten" in cap.err and str(rec) in cap.err
    assert launches(run) == [] and rec.read_text() == "{}"


@pytest.mark.parametrize("command", ["make-save", "probe-load"])
def test_a_running_game_stops_both_before_the_manager_is_asked(run, repl, command, fake_proc, capsys):
    fake_proc.running(4242)
    before = len(run.fake.calls)
    assert spike.main(argv(run, command)) == common.EXIT_RUNNING
    assert "the game is running" in capsys.readouterr().err and len(run.fake.calls) == before


def test_nothing_is_launched_unless_the_runs_profile_is_in_place(run, repl, capsys):
    run.fake.add(answer("status-reported", patch={"stdout:installs.0.applied.name": "play"}))
    assert spike.main(argv(run, "make-save")) == save_runs.EXIT_REFUSED
    assert "not the run's" in capsys.readouterr().err and launches(run) == []


def test_probe_load_dry_run_without_a_save_says_the_run_would_stop(run, repl, capsys):
    ready(run)
    assert spike.main(argv(run, "probe-load", "--dry-run")) == 0
    out = capsys.readouterr().out
    assert "a real run would STOP" in out and "--save is needed" in out and launches(run) == []


def test_probe_load_refuses_a_save_that_no_longer_matches_its_make_save_record(run, repl, capsys):
    import json
    ready(run)
    save = run.tmp / "a.CivBeyondSwordSave"
    save.write_bytes(b"changed since")
    rec = run.tmp / "work" / save_runs.SAVES_RECORD_DIR / "a.json"
    rec.parent.mkdir(parents=True)
    rec.write_text(json.dumps({"name": "a", "path": str(save), "sha256": "0" * 64}))
    assert spike.main(argv(run, "probe-load", "--save", str(save))) == save_runs.EXIT_REFUSED
    assert "does not match its make-save record" in capsys.readouterr().err and launches(run) == []
    assert save.read_bytes() == b"changed since"


def test_the_identity_verdict_checks_the_mod_targets_identity_and_the_size(monkeypatch, capsys):
    ok = {"mod_era": 3, "mapscript": "x", "buildings": 10, "grid_w": 8, "grid_h": 4}
    monkeypatch.setattr(mods, "current", lambda: mods.TARGETS["c2c"])
    assert save_runs.identity_verdict(ok, None) == 0 and save_runs.identity_verdict(ok, (8, 4)) == 0
    assert save_runs.identity_verdict(ok, (8, 5)) == 1
    assert save_runs.identity_verdict({**ok, "mod_era": -1}, None) == 1 and save_runs.identity_verdict(None, None) == 1
    monkeypatch.setattr(mods, "current", lambda: mods.TARGETS["bts"])
    assert save_runs.identity_verdict({"mapscript": "x", "buildings": 1}, None) == 0
    assert "has no identity type" in capsys.readouterr().out


def test_the_one_game_watcher_follows_a_pid_or_any_game(monkeypatch):
    """`GameProc` is the only process seam (new-game's `GameAlive` is gone): with a pid it reads the table for that pid, with
    `any_game` it follows the harness's own game check; and `sha256_file` has one definition."""
    import quick_slot
    import saves

    assert quick_slot.sha256_file is saves.sha256_file
    assert not hasattr(__import__("new_game"), "GameAlive")
    monkeypatch.setattr(common, "game_running", lambda: True)
    watcher = save_runs.GameProc(None, any_game=True)
    assert watcher.poll() is None
    monkeypatch.setattr(common, "game_running", lambda: False)
    assert watcher.poll() is not None and "ended" in watcher.returncode
    assert save_runs.GameProc(None).poll() is not None        # no pid, no game

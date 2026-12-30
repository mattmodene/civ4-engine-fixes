"""launch_hold.py: the game of a profile run, started by ``civ4ml-manager launch`` and held around (CEF-007 item 5 step 6), over the fake
manager and the fake process table.

Before the call: the run lock, the game down, the run's profile applied with its digest and no drift (both refusals), the ini
guard (autosave interval 0, ``--ini-set``), the save copy (the Saves guard: test_saves_guard.py). The call: ``start_game`` refuses unless the run lock is held by that run's id (a foreign
run id, a released lock and a missing lock, each with a mutation proof), the argument route only, ``--launch-anyway`` only when the run's first
``profile apply`` recorded it in run.json, ``launch-warnings`` saved and stopped otherwise, ``needs-confirmation`` stopped, a refusal verbatim. After
``started``: the pid recorded, the ini held and restored, the copy checked. And the pieces kept from before: the signals, the restore
recovery, the profile listing and the ini guard's failure message. Nothing here starts a game or writes in a game folder.
"""

from __future__ import annotations

import hashlib
import json
import os
import signal

import pytest
from fake_proc import prove_games
from fake_manager import answer, refusal
from test_profile_run import apply_args, happy, world  # noqa: F401  (the fixture: a synthetic game folder and the fake manager)

import common
import launch as L
import launch_hold as h
import profile_run as pr
import recovery
import run_lock
import run_record as rr
import saves_guard as SG

INI = "[CONFIG]\r\nAutoSaveInterval = 4\r\nHidePythonExceptions = 0\r\n[DEBUG]\r\nLoggingEnabled = 0\r\n[GAME]\r\nMap = x\r\n"
DOCS = "home/.local/share/Steam/steamapps/compatdata/8800/pfx/drive_c/users/steamuser/Documents/My Games/Beyond the Sword"


@pytest.fixture
def run(world, monkeypatch):
    """A started run (its test profile applied), the owner's ini in the docs folder status names, and a game
    watch that finds pid 4242 (the real watch reads the table; it is tested in test_launch*)."""
    return started(world, monkeypatch)


def started(world, monkeypatch, *apply_more: str):
    happy(world)
    assert pr.main(apply_args(world, *apply_more)) == 0
    world.docs = world.sandbox / DOCS
    world.docs.mkdir(parents=True)
    world.ini = world.docs / "CivilizationIV.ini"
    world.ini.write_bytes(INI.encode())
    world.run = pr.Run.load(world.run_dir)
    world.watched = []

    def watch(run_dir, launcher_pid, launched, timeout, log):
        world.watched.append(run_dir)
        rr.record_game(world.run_dir, 4242, "1", launcher_pid, launched)
        return True

    prove_games(monkeypatch)
    monkeypatch.setattr(L, "watch_game", watch)
    return world


def in_place(w, **patch) -> dict:
    """status with the run's profile applied at the digest the run applied (the fixture's own)."""
    return answer("status-reported", patch={"stdout:installs.0.applied.name": w.run.profile, **patch})


def ready(w, *launch) -> None:
    w.fake.add(in_place(w), in_place(w), *launch)


def go(w, *more) -> int:
    return h.main(["--run-dir", str(w.run_dir), "--no-mod", "--settle", "0.01", *more])


def launches(w) -> list[list[str]]:
    return [c for c in w.fake.calls if c and c[0] == "launch"]


def log(w) -> str:
    return (w.run_dir / h.LOG_NAME).read_text()


# ---- the launch

def test_a_started_launch_records_the_pid_holds_the_ini_and_puts_it_back(run):
    seen = {}

    def watch(run_dir, launcher_pid, launched, timeout, log):
        seen["ini"] = run.ini.read_bytes()
        rr.record_game(run.run_dir, 4242, "1", launcher_pid, launched)
        return True

    L.watch_game = watch   # monkeypatched by the fixture: undone at teardown
    ready(run, answer("launch-started"))
    assert go(run, "--ini-set", h.INI_LOGGING) == 0
    (call,) = launches(run)
    assert call == ["launch", "--profile", run.run.profile, "--store", "steam", "--game-dir", str(run.game), "--observe", "0", "--json"]
    assert b"AutoSaveInterval = 0" in seen["ini"] and b"LoggingEnabled = 1" in seen["ini"]
    assert run.ini.read_bytes() == INI.encode() and h.backups(run.ini) == []
    assert rr.read_game(run.run_dir)["pid"] == 4242 and "pid 4242" in log(run)
    assert json.loads((run.run_dir / "launch-started.json").read_text())["outcome"] == "started"
    assert not any("--route" in c or "--launch-anyway" in c for c in call)


def session_log(run, text, mtime=None):
    folder = run.game / "civ4ml"
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / "civ4ml-version-20261214T133000Z-0000000042.log"
    p.write_text(text)
    if mtime is not None:
        os.utime(p, (mtime, mtime))
    return p


def watching(run, text):
    """The game's watch that also leaves the loader's session log the game would have written."""
    def watch(run_dir, launcher_pid, launched, timeout, log):
        session_log(run, text)
        rr.record_game(run.run_dir, 4242, "1", launcher_pid, launched)
        return True

    L.watch_game = watch   # monkeypatched by the fixture: undone at teardown


def test_the_exit_code_is_recorded_beside_the_launch_after_everything_else(run, monkeypatch):
    before: list[str] = []
    real = rr.record_hold_exit

    def record(run_dir, code):
        assert run.ini.read_bytes() == INI.encode() and h.backups(run.ini) == [] and not SG.marker_path(run.docs / "Saves").exists()
        assert "ini restored" in log(run)
        real(run_dir, code)

    monkeypatch.setattr(rr, "record_hold_exit", record)
    for text, code in ((CLEAN, 0), (CRASH, h.EXIT_UNCLEAN)):
        watching(run, text)
        ready(run, answer("launch-started"))
        assert go(run) == code == rr.hold_exit(run.run_dir, before)
        before += [e["id"] for e in rr.launches(run.run_dir)]
    assert rr.hold_exit(run.run_dir, before) is None


@pytest.mark.parametrize("how", ["no game", "refused", "crashed"])
def test_a_launch_that_failed_records_its_exit_code_too(run, monkeypatch, how):
    def broken(*_a, **_kw):
        raise ZeroDivisionError

    if how == "no game":
        monkeypatch.setattr(L, "watch_game", lambda *_a, **_kw: False)
    ready(run, refusal("launch", "game-running") if how == "refused" else answer("launch-started"))
    if how == "crashed":
        monkeypatch.setattr(h, "hold_until_gone", broken)
        with pytest.raises(ZeroDivisionError):
            go(run)
        assert rr.hold_exit(run.run_dir, []) == 1
    else:
        code = go(run)
        assert code != 0 and rr.hold_exit(run.run_dir, []) == code


def test_a_command_that_launched_nothing_records_no_exit_code(run):
    ready(run)
    assert go(run, "--ini-set", "CONFIG.NoSuchKey=1") != 0
    assert rr.launches(run.run_dir) == [] and rr.hold_exit(run.run_dir, []) is None


CLEAN = "INFO version lifecycle: exit-hook via=exit shutdown=delivered code=0\nINFO version ledger: clean-exit marked=1\n"
CRASH = "INFO version ledger: start where=civ4ml loaded=ok previous_session=clean unclean=0 limit=3\nINFO automation tick\n"


def test_a_clean_exit_returns_0(run, capsys):
    watching(run, CLEAN)
    ready(run, answer("launch-started"))
    assert go(run) == 0
    assert "clean-exit marked=1" in log(run) and "without a clean exit" not in capsys.readouterr().err


def test_a_game_that_ended_without_clean_exit_restores_the_ini_and_returns_the_distinct_code(run, capsys):
    watching(run, CRASH)
    ready(run, answer("launch-started"))
    assert go(run) == h.EXIT_UNCLEAN == 18
    assert run.ini.read_bytes() == INI.encode() and h.backups(run.ini) == []
    assert "game ended without a clean exit" in capsys.readouterr().err
    assert "session end: unclean" in log(run)


def test_an_old_loader_log_or_none_at_all_is_not_flagged(run, capsys):
    ready(run, answer("launch-started"))
    assert go(run) == 0   # no loader log
    run.fake.add(in_place(run), in_place(run), answer("launch-started"))
    session_log(run, CRASH, mtime=1_000_000)   # a crash of an earlier launch
    assert go(run) == 0
    assert "session end: unknown" in log(run) and "without a clean exit" not in capsys.readouterr().err


def test_mutation_proof_the_crash_is_seen_only_through_the_missing_clean_exit_line(run):
    watching(run, CRASH + "INFO version ledger: clean-exit marked=1\n")
    ready(run, answer("launch-started"))
    assert go(run) == 0


def test_the_mod_and_the_save_copy_reach_the_manager_and_the_save_is_never_moved(run):
    save = run.tmp / "saves" / "a.CivBeyondSwordSave"
    save.parent.mkdir()
    save.write_bytes(b"save bytes")
    cdir = run.tmp / "savecopies"          # no space: the harness's own subfolder carries the one the game needs
    copies = cdir / h.saves.COPY_SUBDIR
    ready(run, answer("launch-started"))
    assert h.main(["--run-dir", str(run.run_dir), "--mod", "Caveman2Cosmos", "--load-save", str(save), "--save-copy-dir", str(cdir),
                   "--settle", "0.01"]) == 0
    (call,) = launches(run)
    assert call[call.index("--mod") + 1] == "Caveman2Cosmos" and call[call.index("--load-save") + 1] == str(copies / save.name)
    assert save.read_bytes() == b"save bytes" and (copies / save.name).read_bytes() == b"save bytes"
    assert "unchanged (sha256 verified)" in log(run)


@pytest.mark.parametrize("cdir,word", [("repo-inside", "git work tree"), (None, "--save-copy-dir")])
def test_a_save_copy_folder_that_cannot_be_used_stops_before_the_launch(run, cdir, word, capsys, monkeypatch):
    monkeypatch.delenv("CIV4_SAVE_COPY_DIR", raising=False)
    save = run.tmp / "a.sav"
    save.write_bytes(b"s")
    ready(run)
    (run.tmp / "repo-inside" / ".git").mkdir(parents=True, exist_ok=True)
    more = ["--save-copy-dir", str(run.tmp / cdir)] if cdir else []
    assert go(run, "--load-save", str(save), *more) != 0
    assert word in capsys.readouterr().err and launches(run) == [] and run.ini.read_bytes() == INI.encode()


@pytest.mark.parametrize("patch,word", [
    ({"stdout:installs.0.applied.name": "play"}, "not the run's"),
    ({"stdout:installs.0.applied.digest": "profile:" + "e" * 64}, "is not the one the run applied"),
    ({"stdout:installs.0.drift": [{"reason": "file-modified", "subject": "civ4ml/civ4ml.ini", "sentence": "x"}]}, "drift: file-modified"),
])
def test_nothing_is_launched_unless_the_runs_profile_is_in_place_with_no_drift(run, patch, word, capsys):
    run.fake.add(answer("status-reported", patch={"stdout:installs.0.applied.name": run.run.profile, **patch}))
    assert go(run) == h.EXIT_REFUSED
    err = capsys.readouterr().err
    assert word in err and "nothing was launched" in err and launches(run) == []
    assert run.ini.read_bytes() == INI.encode() and h.backups(run.ini) == []


def test_launch_warnings_stop_without_launch_anyway_and_the_findings_are_saved(run, capsys):
    ready(run, answer("refusal-launch-warnings"))
    assert go(run) == h.EXIT_REFUSED
    assert "--launch-anyway" in capsys.readouterr().err and len(launches(run)) == 1
    assert json.loads((run.run_dir / "launch-findings.json").read_text())[0]["reason"] == "module-not-for-this-mod"
    assert run.ini.read_bytes() == INI.encode()


def test_launch_warnings_after_the_manager_applied_the_profile_stop_and_say_the_folder_changed(run, capsys):
    """The frozen refusal-launch-warnings-applied fixture: the stopped launch had applied the profile first (an `applied` detail row). The
    run stops as for any launch-warnings, says the folder holds the run's profile and that restore ends the run, and starts nothing."""
    ready(run, answer("refusal-launch-warnings-applied"))
    assert go(run) == h.EXIT_REFUSED
    out = capsys.readouterr()
    err = out.out + out.err
    assert "applied the profile before it stopped" in err and "profile restore" in err and "minimap: module-not-for-this-mod" in err
    assert json.loads((run.run_dir / "launch-findings.json").read_text())[0]["reason"] == "module-not-for-this-mod"
    assert len(launches(run)) == 1 and run.ini.read_bytes() == INI.encode()


def test_launch_warnings_reasons_are_an_open_list_shown_as_they_are(run, capsys):
    """CMM-011 A.6: `sidecar-unreadable` joined the first three reasons later, and the refusal may carry an `applied` detail row; a reason
    the harness has not met is shown, never a crash."""
    findings = [{"module": "minimap", "reason": "sidecar-unreadable", "required": None},
                {"module": "c2c-latitude", "reason": "a-reason-from-the-future", "required": None}, "not-an-object"]
    ready(run, answer("refusal-launch-warnings", patch={"stderr:findings": findings,
                                                        "stderr:detail": [{"label": "applied", "value": "test-r1"},
                                                                          {"label": "digest", "value": "findings:<HEX>"}]}))
    assert go(run) == h.EXIT_REFUSED
    err = capsys.readouterr().err
    assert "minimap: sidecar-unreadable" in err and "c2c-latitude: a-reason-from-the-future" in err and "not-an-object" in err
    assert json.loads((run.run_dir / "launch-findings.json").read_text()) == findings
    assert len(launches(run)) == 1


def test_launch_anyway_is_passed_only_after_the_warnings_for_a_run_started_with_it(world, monkeypatch):
    """CEF-007 item 9: the manager's override is recorded in run.json by the run's first `profile apply` (the harness's own --launch-anyway);
    every launch of the run reads it from there and passes it after `launch-warnings`, never on the first call."""
    w = started(world, monkeypatch, "--launch-anyway")
    assert pr.Run.load(w.run_dir).launch_anyway is True
    ready(w, answer("refusal-launch-warnings"), answer("launch-started", when=["--launch-anyway"]))
    assert go(w) == 0
    first, second = launches(w)
    assert "--launch-anyway" not in first and "--launch-anyway" in second


def test_launch_anyway_is_never_passed_for_a_run_started_without_it(run, capsys):
    assert pr.Run.load(run.run_dir).launch_anyway is False
    ready(run, answer("refusal-launch-warnings"))
    assert go(run) == h.EXIT_REFUSED
    assert "was not started with --launch-anyway" in capsys.readouterr().err
    assert len(launches(run)) == 1 and "--launch-anyway" not in launches(run)[0]


def test_launch_hold_has_no_launch_anyway_option_of_its_own(run):
    """The flag belongs to the run (run.json), not to a launch: the launcher takes none, so no launch can add it."""
    with pytest.raises(SystemExit):
        h.main(["--run-dir", str(run.run_dir), "--launch-anyway"])


def test_needs_confirmation_stops_and_confirms_nothing(run, capsys):
    ready(run, answer("launch-needs-confirmation"))
    assert go(run) == h.EXIT_REFUSED
    assert "needs-confirmation" in capsys.readouterr().err and (run.run_dir / "launch-needs-confirmation.json").is_file()
    assert not any("--yes" in c for c in run.fake.calls[4:])


@pytest.mark.parametrize("word,code", [("game-running", h.EXIT_RUNNING), ("stored-mod-argument", h.EXIT_REFUSED),
                                       ("load-save-unusable", h.EXIT_REFUSED)])
def test_a_launch_refusal_stops_with_its_document(run, word, code, capsys):
    ready(run, refusal("launch", word))
    assert go(run) == code
    assert word in capsys.readouterr().err and run.ini.read_bytes() == INI.encode()


def start(run, rn=None):
    """`start_game` called directly on the run `rn` (default: the fixture's) with a real client over the fake manager."""
    client = pr.manager_client(None, None)
    return h.start_game(rn or run.run, client, None, None, lambda _m: None, wait=0.01)


def foreign_run(run):
    """A Run whose id is not the one the lock holds: the same folder and root, another run id."""
    import dataclasses

    return dataclasses.replace(run.run, run_id="19990101-000000-ffff")


def test_start_game_launches_when_the_lock_is_held_by_that_run_id(run):
    run.fake.add(answer("launch-started"))
    with SG.SavesGuard(run.docs / "Saves", run.run_dir, lambda _m: None):
        assert start(run) == 4242 and len(launches(run)) == 1


def test_start_game_refuses_when_the_lock_is_held_by_another_run_id_before_it_asks_the_manager(run):
    """The one place the game is started: a foreign run id launches nothing (CEF-007 item 5 step 6)."""
    run.fake.add(answer("launch-started"))
    with pytest.raises(h.Stop, match="is not run 19990101-000000-ffff's"):
        start(run, foreign_run(run))
    assert launches(run) == [] and not (run.run_dir / rr.GAME_NAME).exists()


@pytest.mark.parametrize("how", ["released", "missing", "unreadable"])
def test_start_game_refuses_unless_the_lock_is_held_at_all(run, how):
    lock = run_lock.lock_path(run.run.root)
    if how == "released":
        assert run_lock.release(run.run.root, run.run.run_id)
    elif how == "missing":
        lock.unlink()
    else:
        lock.write_text("not a lock")
    run.fake.add(answer("launch-started"))
    with pytest.raises(h.Stop, match="the run has ended"):
        start(run)
    assert launches(run) == [] and not (run.run_dir / rr.GAME_NAME).exists()


def test_mutation_proof_start_game_without_its_lock_check_would_launch(run, monkeypatch):
    """The refusals above are the lock check's and nothing else's: with the check taken out the same calls launch the game."""
    monkeypatch.setattr(pr, "check_lock_is_ours", lambda _run: None)
    run.fake.add(answer("launch-started"), answer("launch-started"))
    with SG.SavesGuard(run.docs / "Saves", run.run_dir, lambda _m: None):
        assert start(run, foreign_run(run)) == 4242        # a foreign run id launches
        run_lock.release(run.run.root, run.run.run_id)
        assert start(run) == 4242                          # a released lock launches
    assert len(launches(run)) == 2


def test_a_run_whose_lock_is_gone_or_foreign_launches_nothing_through_the_command_line(run, capsys):
    run_lock.release(run.run.root, run.run.run_id)
    assert go(run) == h.EXIT_REFUSED and "the run has ended" in capsys.readouterr().err
    assert launches(run) == [] and run.fake.calls[4:] == []


def test_a_running_game_or_a_released_lock_stops_before_the_manager_is_asked(run, fake_proc, capsys):
    fake_proc.running(4242)
    assert go(run) == h.EXIT_RUNNING
    fake_proc.absent()
    run_lock.release(run.root, run.run.run_id)
    assert go(run) == h.EXIT_REFUSED and "lock" in capsys.readouterr().err
    assert run.fake.calls[4:] == []


def test_dry_run_prints_the_manager_call_and_changes_nothing(run, capsys):
    run.fake.add(in_place(run), in_place(run))
    assert go(run, "--dry-run") == 0
    out = capsys.readouterr().out
    assert f"civ4ml-manager launch --profile {run.run.profile} --store steam" in out
    assert launches(run) == [] and run.ini.read_bytes() == INI.encode() and h.backups(run.ini) == []


def test_the_removed_options_are_gone(run, capsys):
    for gone in (["--no-shim"], ["--env", "A=1"], ["--target", "steam"]):
        with pytest.raises(SystemExit):
            h.main(["--run-dir", str(run.run_dir), *gone])
    capsys.readouterr()


def test_a_leftover_backup_refuses_and_the_recovery_puts_the_ini_back(run, capsys):
    backup = run.docs / f"CivilizationIV.ini.bak-20261203-000000-{h.BACKUP_TAG}"
    backup.write_bytes(b"original")
    recovery.record_ini_backup(run.run_dir, backup)   # as a launch of this run that was killed would have
    run.ini.write_bytes(b"edited")
    ready(run)
    assert go(run) == h.EXIT_REFUSED and "--restore-ini --yes" in capsys.readouterr().err
    run.fake.add(in_place(run))
    assert h.main(["--run-dir", str(run.run_dir), "--restore-ini", "--yes"]) == 0
    assert run.ini.read_bytes() == b"original" and h.backups(run.ini) == []


def test_the_profile_listing_starts_nothing(run, capsys):
    run.fake.add(in_place(run))
    assert h.main(["--run-dir", str(run.run_dir), "--profile-listing"]) == 0
    assert "CivilizationIV.ini" in capsys.readouterr().out and launches(run) == []


# ---- the wait and the signals

def test_hold_until_gone_waits_for_a_quiet_period_and_a_restart_resets_it():
    clock = [0.0]
    seq = iter([True, True, False, False, True, False, False, False, False, False, False])   # a restart in the gap
    told = []

    def sleep(sec):
        clock[0] += sec
    h.hold_until_gone(lambda: next(seq, False), told.append, sleep=sleep, now=lambda: clock[0], settle=3.0, poll=1.0)
    assert any("up again" in t and "restart" in t for t in told)
    assert clock[0] == 8.0


def test_signals_are_told_and_cannot_end_the_wait():
    sig = h.Signals()
    seq = iter([True, True, True, False, False])
    told = []

    def sleep(_s):
        if sig.count < 2:
            sig._handler(signal.SIGTERM, None)
    h.hold_until_gone(lambda: next(seq, False), told.append, sleep=sleep, now=iter(range(100)).__next__, settle=1.0, signals=sig)
    assert sig.count == 2 and told and all("NOT restored" in t and "--restore-ini" in t for t in told)


def test_the_handlers_are_put_back():
    before = signal.getsignal(signal.SIGTERM)
    sig = h.Signals()
    sig.install()
    assert signal.getsignal(signal.SIGTERM) == sig._handler
    sig.restore()
    assert signal.getsignal(signal.SIGTERM) == before


# ---- the restore recovery and the run ini

def test_another_runs_backup_stops_the_launch_and_is_never_put_back(run, capsys):
    other = run.docs / f"CivilizationIV.ini.bak-20261101-000000-{h.BACKUP_TAG}"
    other.write_bytes(b"weeks old")
    ready(run)
    assert go(run) == h.EXIT_REFUSED and launches(run) == []
    err = capsys.readouterr().err
    assert "by hand" in err and "--restore-ini" not in err
    run.fake.add(in_place(run))
    assert h.main(["--run-dir", str(run.run_dir), "--restore-ini", "--yes"]) == h.EXIT_REFUSED   # the run has recorded no backup
    assert run.ini.read_bytes() == INI.encode() and other.read_bytes() == b"weeks old" and "no record" in capsys.readouterr().out


def test_a_launch_records_its_backups_name_before_the_ini_is_edited(run):
    seen = {}

    def watch(run_dir, launcher_pid, launched, timeout, log):
        seen["mine"] = recovery.run_ini_backups(run.run_dir, run.ini)
        rr.record_game(run.run_dir, 4242, "1", launcher_pid, launched)
        return True

    L.watch_game = watch   # monkeypatched by the fixture: undone at teardown
    ready(run, answer("launch-started"))
    assert go(run) == 0 and len(seen["mine"]) == 1 and h.backups(run.ini) == []


def test_a_damaged_record_restores_nothing(tmp_path):
    ini, said = _ini(tmp_path), []
    (tmp_path / recovery.INI_RECORD).write_text("{")
    assert h.restore_ini(ini, tmp_path, True, lambda: False, said.append) == h.EXIT_IO and ini.read_bytes() == b"edited\n"


def test_a_damaged_record_names_the_way_out_and_following_it_ends_the_refusal(tmp_path):
    ini = _ini(tmp_path)
    (tmp_path / recovery.INI_RECORD).write_text("{")
    with pytest.raises(recovery.IniRecordError) as refused:
        recovery.run_ini_backups(tmp_path, ini)
    text = str(refused.value)
    assert "by hand" in text and f"backups out of that folder and {tmp_path / recovery.INI_RECORD} out of the run folder" in text
    for backup in h.backups(ini):    # as the refusal says
        backup.rename(backup.with_name("kept-" + backup.name))
    assert recovery.run_ini_backups(tmp_path, ini) == []    # nothing is beside the ini: the record is not read


def test_an_ini_whose_backup_cannot_be_recorded_is_not_edited(tmp_path):
    ini = tmp_path / "CivilizationIV.ini"
    ini.write_bytes(b"before")
    (tmp_path / recovery.INI_RECORD).write_text("{")
    with pytest.raises(L.RunError), L.IniGuard(ini, tag=h.BACKUP_TAG, log=lambda m: None, run_dir=tmp_path) as guard:
        guard.write(b"the run's")
    assert ini.read_bytes() == b"before" and h.backups(ini) == []


def test_a_guard_with_the_harness_tag_needs_the_run_folder(tmp_path):
    with pytest.raises(ValueError):
        L.IniGuard(tmp_path / "CivilizationIV.ini", tag=h.BACKUP_TAG)


def _ini(tmp_path, with_backups=("20261202-010000", "20261202-020000")):
    ini = tmp_path / "CivilizationIV.ini"
    ini.write_bytes(b"edited\n")
    for i, stamp in enumerate(with_backups):
        backup = tmp_path / f"CivilizationIV.ini.bak-{stamp}-{h.BACKUP_TAG}"
        backup.write_bytes(f"original{i}\n".encode())
        recovery.record_ini_backup(tmp_path, backup)
    (tmp_path / "CivilizationIV.ini.bak-20261202-030000-pre-spike-save").write_bytes(b"other tool\n")
    return ini


def test_restore_lists_first_then_restores_the_newest_of_its_own_backups_only(tmp_path):
    ini, out = _ini(tmp_path), []
    assert h.restore_ini(ini, tmp_path, False, lambda: False, out.append) == 3 and ini.read_bytes() == b"edited\n"
    assert h.restore_ini(ini, tmp_path, True, lambda: False, out.append) == 0
    assert ini.read_bytes() == b"original1\n"
    left = sorted(p.name for p in tmp_path.glob("*.bak-*"))
    assert len(left) == 2 and any("pre-spike-save" in n for n in left) and any("010000" in n for n in left)


def test_restore_refuses_while_the_game_runs_and_with_no_backup(tmp_path):
    ini = _ini(tmp_path)
    assert h.restore_ini(ini, tmp_path, True, lambda: True, lambda m: None) == h.EXIT_RUNNING
    assert ini.read_bytes() == b"edited\n"
    empty = tmp_path / "e"
    empty.mkdir()
    assert h.restore_ini(empty / "CivilizationIV.ini", empty, True, lambda: False, lambda m: None) == 0


def test_ini_sets_parse_and_refuse_bad_forms():
    assert h.parse_ini_sets([h.INI_HIDE_PYTHON_EXCEPTIONS, h.INI_LOGGING]) == [
        ("CONFIG", "HidePythonExceptions", "1"), ("DEBUG", "LoggingEnabled", "1")]
    for bad in ("HidePythonExceptions=1", "CONFIG.=1", ".K=1", "CONFIG.K"):
        with pytest.raises(ValueError):
            h.parse_ini_sets([bad])


def test_the_run_ini_turns_autosave_off_and_sets_each_extra_key_and_names_a_missing_one():
    text, changed = h.edit_run_ini(INI.encode(), h.parse_ini_sets([h.INI_HIDE_PYTHON_EXCEPTIONS, h.INI_LOGGING]))
    assert "AutoSaveInterval = 0" in text and "HidePythonExceptions = 1" in text and "LoggingEnabled = 1" in text
    assert "Map = x" in text and changed["CONFIG.HidePythonExceptions"] == "1"
    with pytest.raises(L.RunError, match="NoSuchKey"):
        h.edit_run_ini(INI.encode(), h.parse_ini_sets(["CONFIG.NoSuchKey=1"]))


def test_the_run_ini_hides_python_exception_popups_unless_asked_otherwise():
    text, changed = h.edit_run_ini(INI.encode(), [])
    assert "HidePythonExceptions = 1" in text and changed["CONFIG.HidePythonExceptions"] == "1"
    bare = "[CONFIG]\r\nAutoSaveInterval = 4\r\n"   # the key is added when the ini has none
    text, changed = h.edit_run_ini(bare.encode(), [])
    assert "HidePythonExceptions = 1" in text
    text, changed = h.edit_run_ini(INI.encode(), h.parse_ini_sets(["CONFIG.HidePythonExceptions=0"]))   # a popup test keeps it on
    assert "HidePythonExceptions = 0" in text and changed["CONFIG.HidePythonExceptions"] == "0"


def test_a_missing_ini_key_refuses_before_the_launch_and_the_ini_is_put_back(run, capsys):
    ready(run)
    assert go(run, "--ini-set", "CONFIG.NoSuchKey=1") != 0
    assert "NoSuchKey" in capsys.readouterr().err and launches(run) == [] and run.ini.read_bytes() == INI.encode()


# ---- the profile listing

def make_profile(root):
    (root / "Saves" / "single").mkdir(parents=True)
    (root / "Logs").mkdir()
    (root / "CivilizationIV.ini").write_bytes(b"ini")
    (root / "Saves" / "single" / "a.sav").write_bytes(b"save")
    (root / "Logs" / "PythonErr.log").write_bytes(b"log")
    (root / "cache").mkdir()
    (root / "cache" / "x.bin").write_bytes(b"12345")
    return root


def test_profile_listing_hashes_ini_saves_logs_and_stats_the_rest(tmp_path):
    root = make_profile(tmp_path / "docs")
    lines = L.profile_listing(root)
    assert f"sha256 {hashlib.sha256(b'ini').hexdigest()} CivilizationIV.ini" in lines
    assert f"sha256 {hashlib.sha256(b'save').hexdigest()} Saves/single/a.sav" in lines
    assert f"sha256 {hashlib.sha256(b'log').hexdigest()} Logs/PythonErr.log" in lines
    st = (root / "cache" / "x.bin").stat()
    assert f"stat 5 {st.st_mtime_ns} cache/x.bin" in lines


def test_profile_listing_is_read_only_and_lists_links_unfollowed(tmp_path):
    root = make_profile(tmp_path / "docs")
    (root / "ln").symlink_to(tmp_path)
    before = {p: p.stat().st_mtime_ns for p in root.rglob("*") if not p.is_symlink()}
    assert "link ln" in L.profile_listing(root)
    assert before == {p: p.stat().st_mtime_ns for p in root.rglob("*") if not p.is_symlink()}


def test_profile_listing_of_an_absent_folder_is_an_error(tmp_path):
    with pytest.raises(common.HarnessError, match="cannot be listed"):
        L.profile_listing(tmp_path / "none")


# ---- profile listing: read only, unreadable files, edges

def test_profile_listing_opens_no_file_for_writing_and_changes_no_mtime(tmp_path, monkeypatch):
    root = make_profile(tmp_path / "docs")
    (root / "ln").symlink_to(tmp_path)
    snap = lambda: {str(p): (p.lstat().st_mtime_ns, p.lstat().st_size, p.lstat().st_mode) for p in [root, *root.rglob("*")]}  # noqa: E731
    before = snap()
    import builtins
    import io
    opened = []
    real_open, real_io, real_os = builtins.open, io.open, os.open

    def spy_open(f, mode="r", *a, **k):
        opened.append(mode)
        return real_open(f, mode, *a, **k)

    def spy_os(path, flags, *a, **k):
        opened.append(flags)
        return real_os(path, flags, *a, **k)

    monkeypatch.setattr(builtins, "open", spy_open)
    monkeypatch.setattr(io, "open", spy_open)
    monkeypatch.setattr(os, "open", spy_os)
    L.profile_listing(root)
    monkeypatch.undo()
    assert snap() == before
    for m in opened:
        if isinstance(m, int):
            assert m & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND) == 0, m
        else:
            assert not set(m) & set("wax+"), m


def test_profile_listing_lists_an_unreadable_file_and_goes_on(tmp_path):
    root = make_profile(tmp_path / "docs")
    bad = root / "Saves" / "single" / "locked.sav"
    bad.write_bytes(b"x")
    bad.chmod(0)
    try:
        lines = L.profile_listing(root)
    finally:
        bad.chmod(0o600)
    assert "unreadable Saves/single/locked.sav" in lines
    assert any(ln.endswith(" Saves/single/a.sav") and ln.startswith("sha256 ") for ln in lines)
    assert any(ln.endswith(" cache/x.bin") for ln in lines)   # later entries are still listed


def test_profile_listing_survives_an_unreadable_folder(tmp_path):
    root = make_profile(tmp_path / "docs")
    sub = root / "cache" / "closed"
    sub.mkdir()
    (sub / "f").write_bytes(b"1")
    sub.chmod(0)
    try:
        lines = L.profile_listing(root)
    finally:
        sub.chmod(0o700)
    assert any(ln.endswith(" CivilizationIV.ini") for ln in lines)
    assert not any("closed/f" in ln for ln in lines)


def test_profile_listing_ignores_a_fifo_without_opening_it(tmp_path):
    root = make_profile(tmp_path / "docs")
    os.mkfifo(root / "Saves" / "pipe")
    lines = L.profile_listing(root)   # an open for read would block forever
    assert not any("pipe" in ln for ln in lines)


def test_profile_listing_hashes_only_the_named_folders_at_the_top(tmp_path):
    root = make_profile(tmp_path / "docs")
    (root / "SavesX").mkdir()
    (root / "SavesX" / "f").write_bytes(b"1")
    (root / "cache" / "Logs").mkdir()
    (root / "cache" / "Logs" / "g").write_bytes(b"2")
    (root / "cache" / "CivilizationIV.ini").write_bytes(b"3")
    lines = L.profile_listing(root)
    for rel in ("SavesX/f", "cache/Logs/g", "cache/CivilizationIV.ini"):
        assert any(ln.startswith("stat ") and ln.endswith(" " + rel) for ln in lines), rel


def test_profile_listing_is_sorted_and_repeatable(tmp_path):
    root = make_profile(tmp_path / "docs")
    a = L.profile_listing(root)
    assert a == L.profile_listing(root)
    assert [ln.rsplit(" ", 1)[-1] for ln in a] == sorted(ln.rsplit(" ", 1)[-1] for ln in a)


def test_profile_listing_of_a_file_instead_of_a_folder_is_an_error(tmp_path):
    f = tmp_path / "docs"
    f.write_bytes(b"x")
    with pytest.raises(common.HarnessError, match="cannot be listed"):
        L.profile_listing(f)


# ---- the ini restore after the profile was moved away while the game ran

def test_ini_guard_names_the_backup_and_the_moved_profile_when_the_restore_fails(tmp_path, capsys):
    prof = tmp_path / "profile"
    prof.mkdir()
    ini = prof / "CivilizationIV.ini"
    ini.write_text("[CONFIG]\n")
    with L.IniGuard(ini, tag="pre-test", log=lambda m: None) as guard:
        moved = tmp_path / "elsewhere"
        prof.rename(moved)   # what /altroot= did: the folder holding the ini (and the backup) moved away
        assert guard.restore() is False
    assert guard.failed is True
    err = capsys.readouterr().err
    assert "NOT restored" in err and str(guard.backup) in err and "moved or removed" in err and "by hand" in err
    assert "its folder is gone" in err and "is NOT there" in err
    assert not (prof / "CivilizationIV.ini").exists()   # no auto-recovery: nothing was written or moved
    assert (moved / guard.backup.name).read_text() == "[CONFIG]\n"


def test_ini_guard_a_good_restore_is_not_failed(tmp_path):
    ini = tmp_path / "CivilizationIV.ini"
    ini.write_text("x")
    with L.IniGuard(ini, tag="pre-test", log=lambda m: None) as guard:
        ini.write_text("y")
        assert guard.restore() is True
    assert guard.failed is False and ini.read_text() == "x"


@pytest.mark.parametrize("by", ["the guard", "--restore-ini"])
def test_an_ini_whose_present_content_cannot_be_kept_is_not_overwritten(tmp_path, monkeypatch, capsys, by):
    ini = tmp_path / "CivilizationIV.ini"
    ini.write_bytes(b"before")

    def full(*_a):
        raise OSError(28, "No space left on device")

    with L.IniGuard(ini, tag=h.BACKUP_TAG, log=lambda m: None, foreign=lambda: True, run_dir=tmp_path) as guard:
        guard.write(b"the run's")
        assert guard.restore() is True and list(tmp_path.glob("*.kept-*")) == [], "the run's own edit is nobody's settings"
        ini.write_bytes(b"the player's")
        monkeypatch.setattr(h.common, "keep_copy", full)
        if by == "--restore-ini":
            guard.leave()
    said = [capsys.readouterr().err]
    if by == "--restore-ini":
        assert h.restore_ini(ini, tmp_path, True, lambda: False, said.append) == h.EXIT_IO
    else:
        assert guard.failed is True
    text = "\n".join(said)
    assert ini.read_bytes() == b"the player's" and guard.backup.read_bytes() == b"before"
    assert "NOT restored" in text and "No space left" in text and guard.backup.name in text


def test_a_process_table_that_stays_unreadable_ends_the_wait_and_restores_nothing(run, fake_proc, monkeypatch, capsys):
    """Fail closed still: a game may be up, so the ini stays edited and both backups stay; the helper stops polling and says how to recover."""
    def watch(*_a, **_kw):
        fake_proc.unreadable()
        return False

    monkeypatch.setattr(L, "watch_game", watch)
    slept: list[float] = []

    def sleep(seconds):
        slept.append(seconds)
        assert len(slept) < 2000, "the hold polls without end"

    real = h.hold_until_gone
    monkeypatch.setattr(h, "hold_until_gone", lambda running, say, **kw: real(running, say, sleep=sleep, now=lambda: float(len(slept)), **kw))   # a second a look
    ready(run, answer("launch-started"))
    assert go(run) == h.EXIT_INI_NOT_RESTORED
    assert 60 <= len(slept) <= 600
    out = capsys.readouterr()
    assert "process table" in out.err and "--restore-ini" in out.err and "--restore-saves" in out.err
    assert run.ini.read_bytes() != INI.encode() and len(h.backups(run.ini)) == 1 and SG.marker_path(run.docs / "Saves").is_file()
    assert "ini restored" not in log(run)


def test_a_table_that_comes_back_after_the_wait_was_given_up_still_writes_nothing(run, fake_proc, monkeypatch):
    """The game was never seen to end: neither guard may put anything back on its way out, whatever the table says by then."""
    save = run.docs / "Saves" / "single" / "one.sav"
    save.parent.mkdir(parents=True)
    save.write_bytes(b"of before")

    def give_up(*_a, **_kw):
        fake_proc.reset()
        save.write_bytes(b"written by the game")
        return "the process table could not be read"

    monkeypatch.setattr(h, "hold_until_gone", give_up)
    ready(run, answer("launch-started"))
    assert go(run) == h.EXIT_INI_NOT_RESTORED
    assert save.read_bytes() == b"written by the game" and run.ini.read_bytes() != INI.encode() and len(h.backups(run.ini)) == 1


def test_a_table_that_comes_back_does_not_count_toward_the_bound(fake_proc):
    looks = iter([True] * 200 + [False] * 10)
    blind = iter(([None] + ["gone"]) * 100)
    clock = [0.0]

    def sleep(_s):
        clock[0] += 100.0

    assert h.hold_until_gone(lambda: next(looks, False), lambda _m: None, sleep=sleep, now=lambda: clock[0], settle=1.0,
                             blind=lambda: next(blind, None)) is None


def test_restore_ini_refuses_while_another_run_holds_the_run_lock(run, capsys):
    backup = run.ini.parent / f"{run.ini.name}.bak-20261224-000000-{h.BACKUP_TAG}"
    backup.write_bytes(b"of before")
    recovery.record_ini_backup(run.run_dir, backup)
    run_lock.release(run.root, run_lock.read_lock(run.root)[1]["run_id"])
    run_lock.acquire(run.root, "20261224-000000-ffff", run.tmp / "other")
    for flags in (["--restore-ini", "--yes"], ["--restore-ini", "--dry-run"]):
        run.fake.add(in_place(run))
        assert go(run, *flags) == h.EXIT_REFUSED
        assert run.ini.read_bytes() == INI.encode() and backup.is_file()
    assert "20261224-000000-ffff" in capsys.readouterr().err


@pytest.mark.parametrize("flags", [(True, False), (False, False), (True, True)])
def test_restore_ini_of_a_run_with_no_backup_record_is_not_taken_for_restored(tmp_path, flags):
    """A run folder that records no backup cannot say which one is its own: the backup is named, nothing is written, and the exit is not 0."""
    ini = tmp_path / "CivilizationIV.ini"
    ini.write_bytes(b"edited\n")
    backup = tmp_path / f"CivilizationIV.ini.bak-20261224-000000-{h.BACKUP_TAG}"
    backup.write_bytes(b"before\n")
    said: list[str] = []
    yes, dry_run = flags
    assert h.restore_ini(ini, tmp_path / "run", yes, lambda: False, said.append, dry_run=dry_run) == h.EXIT_REFUSED
    text = "\n".join(said)
    assert "NOT restored" in text and "no record" in text and backup.name in text and "by hand" in text and "AutoSaveInterval" in text
    assert ini.read_bytes() == b"edited\n" and backup.read_bytes() == b"before\n"

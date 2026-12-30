"""harness/quick_slot.py: the ledgered backup and the restore of the profile's Saves/single/quick/ against a fake profile tree in
a temporary folder. Restore is the safety net for the owner's files, so every way it could touch more than the slot is a test."""

from __future__ import annotations

import hashlib
import json
import os
import pathlib
import subprocess

import pytest
import quick_slot as qs
import spike
from support import ROOT


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class Profile:
    """A fake `My Games/Beyond the Sword` with the owner's files all over it."""

    def __init__(self, tmp_path):
        self.root = tmp_path / "My Games" / "Beyond the Sword"
        self.run = tmp_path / "run"
        self.quick = self.root / "Saves" / "single" / "quick"
        (self.root / "Saves" / "single").mkdir(parents=True)
        (self.root / "Saves" / "multi").mkdir(parents=True)
        (self.root / "Logs").mkdir()
        self.owner = {"CivilizationIV.ini": b"[CONFIG]\n", "Saves/single/Auto.CivBeyondSwordSave": b"auto",
                      "Saves/multi/m.CivBeyondSwordSave": b"multi", "Logs/x.log": b"log"}
        for rel, data in self.owner.items():
            self.put(rel, data)

    def put(self, rel, data):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        return p

    def snapshot(self):
        """Every path and byte of the profile outside the quick folder, and the modification times of its files."""
        out = {}
        for p in sorted(self.root.rglob("*")):
            rel = p.relative_to(self.root).as_posix()
            if rel == "Saves/single/quick" or rel.startswith("Saves/single/quick/"):
                continue
            out[rel] = (None, 0) if p.is_dir() else (p.read_bytes(), p.lstat().st_mtime_ns)   # a folder's own time moves when its child is made
        return out

    def quick_state(self):
        if not self.quick.exists():
            return None
        return {p.relative_to(self.quick).as_posix(): (None if p.is_dir() else p.read_bytes()) for p in sorted(self.quick.rglob("*"))}

    def run_cmd(self, action, *extra, running=False):
        return qs.main([action, "--run-dir", str(self.run), "--profile-dir", str(self.root), *extra], game_running=lambda: running)

    # -- `place`: a run's save, ledgered the way make-save ledgers it (<work>/spike-saves/<stem>.json)
    @property
    def work(self):
        return self.root.parent.parent / "work"

    def run_save(self, stem="civml-spike", data=b"run save", rel_dir="Saves/single", record=True, run="r1"):
        path = self.put(f"{rel_dir}/{stem}.CivBeyondSwordSave", data)
        if record:
            rec = self.work / "spike-saves"
            rec.mkdir(parents=True, exist_ok=True)
            doc = {"name": stem, "path": str(path), "sha256": sha(data)}
            if run:
                doc["run"] = run
            (rec / f"{stem}.json").write_text(json.dumps(doc))
        return path

    def place_cmd(self, save, name="QuickSave.CivBeyondSwordSave", *extra, game_running=None):
        argv = ["place", "--run-dir", str(self.run), "--profile-dir", str(self.root), "--save", str(save), "--work-dir", str(self.work), *extra]
        if name is not None:
            argv += ["--name", name]
        return qs.main(argv, game_running=game_running or (lambda: False))

    def placed_ledger(self):
        return json.loads((self.run / "quick-slot-placed.json").read_text())["placed"]


@pytest.fixture
def prof(tmp_path):
    return Profile(tmp_path)


def test_backup_and_restore_of_a_slot_with_the_owners_file_after_a_run_wrote_into_it(prof, capsys):
    prof.put("Saves/single/quick/QUICKSAVE.CivBeyondSwordSave", b"owner quick save")
    before = prof.snapshot()
    assert prof.run_cmd("backup") == 0
    ledger = json.loads((prof.run / "quick-slot-ledger.json").read_text())
    assert ledger["state"] == "files" and ledger["files"] == [{"path": "QUICKSAVE.CivBeyondSwordSave", "sha256": sha(b"owner quick save"),
                                                              "size": 16}]
    assert (prof.run / "quick-backup" / "QUICKSAVE.CivBeyondSwordSave").read_bytes() == b"owner quick save"
    # the run: the game overwrites the owner's quick save and adds files of its own, one in a new folder
    prof.put("Saves/single/quick/QUICKSAVE.CivBeyondSwordSave", b"the run's quick save")
    prof.put("Saves/single/quick/new.CivBeyondSwordSave", b"extra")
    prof.put("Saves/single/quick/sub/deep/z.bin", b"deep")
    assert prof.run_cmd("restore") == 0
    assert prof.quick_state() == {"QUICKSAVE.CivBeyondSwordSave": b"owner quick save"}
    assert prof.snapshot() == before, "nothing outside the quick folder changed, not even a modification time"
    assert "verified against the ledger" in capsys.readouterr().out


def test_an_empty_slot_is_recorded_and_whatever_the_run_wrote_is_removed(prof):
    prof.quick.mkdir()
    assert prof.run_cmd("backup") == 0
    assert json.loads((prof.run / "quick-slot-ledger.json").read_text())["state"] == "empty"
    prof.put("Saves/single/quick/QUICKSAVE.CivBeyondSwordSave", b"x")
    assert prof.run_cmd("restore") == 0
    assert prof.quick_state() == {}          # the folder the owner had stays, empty


def test_an_absent_slot_is_recorded_as_absent_and_the_folder_the_run_made_is_removed(prof, capsys):
    before = prof.snapshot()
    assert prof.run_cmd("backup") == 0
    assert json.loads((prof.run / "quick-slot-ledger.json").read_text())["state"] == "absent"
    prof.put("Saves/single/quick/QUICKSAVE.CivBeyondSwordSave", b"x")
    assert prof.run_cmd("restore") == 0
    assert not prof.quick.exists() and prof.snapshot() == before


def test_restore_when_nothing_changed_is_a_no_op_and_can_be_repeated(prof):
    prof.put("Saves/single/quick/a.sav", b"a")
    prof.put("Saves/single/quick/d/b.sav", b"b")
    assert prof.run_cmd("backup") == 0
    mtimes = {p: p.stat().st_mtime_ns for p in prof.quick.rglob("*")}
    assert prof.run_cmd("restore") == 0 and prof.run_cmd("restore") == 0
    assert {p: p.stat().st_mtime_ns for p in prof.quick.rglob("*")} == mtimes, "a file that is already right is not rewritten"


def test_a_deleted_ledgered_file_and_folder_are_put_back(prof):
    prof.put("Saves/single/quick/a.sav", b"a")
    prof.put("Saves/single/quick/d/b.sav", b"b")
    assert prof.run_cmd("backup") == 0
    (prof.quick / "a.sav").unlink()
    (prof.quick / "d" / "b.sav").unlink()
    (prof.quick / "d").rmdir()
    assert prof.run_cmd("restore") == 0
    assert prof.quick_state() == {"a.sav": b"a", "d": None, "d/b.sav": b"b"}


def test_a_whole_slot_folder_the_game_removed_is_recreated(prof):
    prof.put("Saves/single/quick/a.sav", b"a")
    assert prof.run_cmd("backup") == 0
    (prof.quick / "a.sav").unlink()
    prof.quick.rmdir()
    assert prof.run_cmd("restore") == 0 and prof.quick_state() == {"a.sav": b"a"}


def test_it_will_not_create_folders_outside_the_slot(prof):
    prof.put("Saves/single/quick/a.sav", b"a")
    assert prof.run_cmd("backup") == 0
    import shutil
    shutil.rmtree(prof.root / "Saves")
    assert prof.run_cmd("restore") == 4
    assert not (prof.root / "Saves").exists()


def test_backup_refuses_while_the_game_runs_and_writes_nothing(prof, capsys):
    prof.put("Saves/single/quick/a.sav", b"a")
    before = prof.quick_state()
    assert prof.run_cmd("backup", running=True) == 3
    assert not prof.run.exists() and prof.quick_state() == before
    assert "game is running" in capsys.readouterr().err


def test_restore_refuses_while_the_game_runs_and_touches_nothing(prof, capsys):
    prof.put("Saves/single/quick/a.sav", b"a")
    assert prof.run_cmd("backup") == 0
    prof.put("Saves/single/quick/a.sav", b"changed")
    prof.put("Saves/single/quick/extra", b"e")
    before = prof.quick_state()
    assert prof.run_cmd("restore", running=True) == 3
    assert prof.quick_state() == before
    assert "game is running" in capsys.readouterr().err


def test_a_symlink_file_in_the_slot_refuses_the_backup(prof, tmp_path):
    outside = tmp_path / "outside.bin"
    outside.write_bytes(b"secret")
    prof.quick.mkdir()
    os.symlink(outside, prof.quick / "link.sav")
    assert prof.run_cmd("backup") == 4
    assert not (prof.run / "quick-slot-ledger.json").exists()


def test_a_symlinked_folder_in_the_slot_refuses_the_backup(prof, tmp_path):
    other = tmp_path / "elsewhere"
    other.mkdir()
    (other / "f").write_bytes(b"f")
    prof.quick.mkdir()
    os.symlink(other, prof.quick / "d")
    assert prof.run_cmd("backup") == 4


def test_the_quick_folder_itself_being_a_link_refuses_both(prof, tmp_path):
    other = tmp_path / "elsewhere"
    other.mkdir()
    (other / "keep").write_bytes(b"keep")
    os.symlink(other, prof.quick)
    assert prof.run_cmd("backup") == 4
    assert (other / "keep").read_bytes() == b"keep"


def test_the_single_folder_being_a_link_refuses(prof, tmp_path):
    other = tmp_path / "elsewhere"
    (other / "quick").mkdir(parents=True)
    (other / "quick" / "keep").write_bytes(b"keep")
    import shutil
    shutil.rmtree(prof.root / "Saves" / "single")
    os.symlink(other, prof.root / "Saves" / "single")
    assert prof.run_cmd("backup") == 4 and (other / "quick" / "keep").read_bytes() == b"keep"


def test_a_link_that_appears_after_the_backup_refuses_the_restore_and_removes_nothing(prof, tmp_path):
    prof.put("Saves/single/quick/a.sav", b"a")
    assert prof.run_cmd("backup") == 0
    victim = tmp_path / "victim.txt"
    victim.write_bytes(b"not yours")
    os.symlink(victim, prof.quick / "evil")
    prof.put("Saves/single/quick/extra", b"e")
    assert prof.run_cmd("restore") == 4
    assert victim.read_bytes() == b"not yours" and (prof.quick / "extra").exists() and os.path.islink(prof.quick / "evil")


def test_a_dangling_link_is_refused_too(prof, tmp_path):
    prof.quick.mkdir()
    os.symlink(tmp_path / "does-not-exist", prof.quick / "dangling")
    assert prof.run_cmd("backup") == 4


def test_a_special_file_in_the_slot_refuses(prof):
    prof.quick.mkdir()
    os.mkfifo(prof.quick / "pipe")
    assert prof.run_cmd("backup") == 4


def test_a_backup_into_a_run_folder_inside_the_profile_is_refused(prof):
    prof.put("Saves/single/quick/a.sav", b"a")
    assert qs.main(["backup", "--run-dir", str(prof.root / "Logs" / "run"), "--profile-dir", str(prof.root)],
                   game_running=lambda: False) == 4
    assert not (prof.root / "Logs" / "run").exists()


def test_a_restore_with_the_run_folder_inside_the_slot_refuses_and_keeps_the_backup(prof):
    """Otherwise the backup and ledger are 'files the run left' and restore would delete them and report success."""
    prof.put("Saves/single/quick/owner.sav", b"owner")
    assert prof.run_cmd("backup") == 0
    moved = prof.quick / "run"
    prof.run.rename(moved)
    assert qs.main(["restore", "--run-dir", str(moved), "--profile-dir", str(prof.root)], game_running=lambda: False) == 4
    assert (moved / qs.LEDGER_NAME).is_file() and (moved / qs.BACKUP_DIR / "owner.sav").read_bytes() == b"owner"


def test_a_file_where_the_ledger_has_a_folder_does_not_block_the_restore(prof):
    prof.put("Saves/single/quick/a/x.sav", b"x")
    assert prof.run_cmd("backup") == 0
    import shutil

    shutil.rmtree(prof.quick / "a")
    prof.put("Saves/single/quick/a", b"now a file")
    assert prof.run_cmd("restore") == 0
    assert prof.quick_state() == {"a": None, "a/x.sav": b"x"}


def test_a_folder_where_the_ledger_has_a_file_does_not_block_the_restore(prof):
    prof.put("Saves/single/quick/a", b"f")
    assert prof.run_cmd("backup") == 0
    (prof.quick / "a").unlink()
    prof.put("Saves/single/quick/a/y.sav", b"y")
    assert prof.run_cmd("restore") == 0
    assert prof.quick_state() == {"a": b"f"}


def test_a_second_backup_never_overwrites_the_first(prof):
    prof.put("Saves/single/quick/a.sav", b"a")
    assert prof.run_cmd("backup") == 0
    ledger = (prof.run / "quick-slot-ledger.json").read_bytes()
    prof.put("Saves/single/quick/a.sav", b"changed")
    assert prof.run_cmd("backup") == 4
    assert (prof.run / "quick-slot-ledger.json").read_bytes() == ledger
    assert (prof.run / "quick-backup" / "a.sav").read_bytes() == b"a"


def test_a_damaged_backup_refuses_and_leaves_the_slot_alone(prof):
    prof.put("Saves/single/quick/a.sav", b"a")
    assert prof.run_cmd("backup") == 0
    (prof.run / "quick-backup" / "a.sav").write_bytes(b"corrupt")
    prof.put("Saves/single/quick/a.sav", b"run's")
    prof.put("Saves/single/quick/extra", b"e")
    assert prof.run_cmd("restore") == 4
    assert prof.quick_state() == {"a.sav": b"run's", "extra": b"e"}


def test_a_missing_backup_file_refuses(prof):
    prof.put("Saves/single/quick/a.sav", b"a")
    assert prof.run_cmd("backup") == 0
    (prof.run / "quick-backup" / "a.sav").unlink()
    prof.put("Saves/single/quick/extra", b"e")
    assert prof.run_cmd("restore") == 4 and (prof.quick / "extra").exists()


def test_a_backup_copy_that_is_a_link_refuses(prof, tmp_path):
    prof.put("Saves/single/quick/a.sav", b"a")
    assert prof.run_cmd("backup") == 0
    copy = prof.run / "quick-backup" / "a.sav"
    copy.unlink()
    twin = tmp_path / "twin"
    twin.write_bytes(b"a")
    os.symlink(twin, copy)
    assert prof.run_cmd("restore") == 4


@pytest.mark.parametrize("name", ["../escape", "/abs", "a/../../b", "", ".", "a//b", "a\\b"])
def test_a_ledger_with_an_unsafe_path_is_refused_before_anything_is_touched(prof, name):
    prof.put("Saves/single/quick/a.sav", b"a")
    assert prof.run_cmd("backup") == 0
    path = prof.run / "quick-slot-ledger.json"
    doc = json.loads(path.read_text())
    doc["files"].append({"path": name, "sha256": sha(b"a"), "size": 1})
    path.write_text(json.dumps(doc))
    prof.put("Saves/single/quick/extra", b"e")
    assert prof.run_cmd("restore") == 4
    assert (prof.quick / "extra").exists()


def test_a_ledger_path_that_climbs_out_cannot_reach_a_real_file_outside_the_slot(prof):
    """`../x` would resolve to `Saves/single/x` in the profile and to `<run>/x` in the backup, where a file with the right hash
    sits: only the path rule stops the restore from writing it outside the slot."""
    prof.put("Saves/single/quick/a.sav", b"a")
    assert prof.run_cmd("backup") == 0
    (prof.run / "x").write_bytes(b"planted")
    path = prof.run / "quick-slot-ledger.json"
    doc = json.loads(path.read_text())
    doc["files"].append({"path": "../x", "sha256": sha(b"planted"), "size": 7})
    doc["state"] = "files"
    path.write_text(json.dumps(doc))
    assert prof.run_cmd("restore") == 4
    assert not (prof.root / "Saves" / "single" / "x").exists()


def test_a_missing_garbled_or_foreign_ledger_refuses(prof, tmp_path):
    prof.put("Saves/single/quick/extra", b"e")
    assert prof.run_cmd("restore") == 4                       # no ledger
    prof.run.mkdir()
    (prof.run / "quick-slot-ledger.json").write_text("{not json")
    assert prof.run_cmd("restore") == 4
    (prof.run / "quick-slot-ledger.json").write_text(json.dumps({"schema": "other", "version": 1}))
    assert prof.run_cmd("restore") == 4
    assert (prof.quick / "extra").exists()


def test_a_ledger_of_another_profile_is_refused(prof, tmp_path):
    prof.put("Saves/single/quick/a.sav", b"a")
    assert prof.run_cmd("backup") == 0
    other = Profile(tmp_path / "other")
    other.put("Saves/single/quick/extra", b"e")
    assert qs.main(["restore", "--run-dir", str(prof.run), "--profile-dir", str(other.root)], game_running=lambda: False) == 4
    assert (other.quick / "extra").exists()


def test_a_forged_hash_in_the_ledger_cannot_make_the_restore_report_success(prof):
    prof.put("Saves/single/quick/a.sav", b"a")
    assert prof.run_cmd("backup") == 0
    path = prof.run / "quick-slot-ledger.json"
    doc = json.loads(path.read_text())
    doc["files"][0]["sha256"] = "0" * 64
    path.write_text(json.dumps(doc))
    assert prof.run_cmd("restore") == 4        # the backup copy does not have that hash


def test_the_verification_failing_is_exit_1(prof, monkeypatch, capsys):
    prof.put("Saves/single/quick/a.sav", b"a")
    assert prof.run_cmd("backup") == 0
    prof.put("Saves/single/quick/a.sav", b"changed")
    real = qs.copy_verified
    monkeypatch.setattr(qs, "copy_verified", lambda *a, **k: None)   # a restore that silently did nothing
    assert prof.run_cmd("restore") == 1
    assert "VERIFY FAILED" in capsys.readouterr().out
    monkeypatch.setattr(qs, "copy_verified", real)
    assert prof.run_cmd("restore") == 0


def test_dry_run_prints_the_plan_and_writes_nothing(prof, capsys):
    prof.put("Saves/single/quick/a.sav", b"a")
    assert prof.run_cmd("backup") == 0
    prof.put("Saves/single/quick/a.sav", b"b")
    prof.put("Saves/single/quick/extra", b"e")
    before = prof.quick_state()
    assert prof.run_cmd("restore", "--dry-run") == 0
    said = capsys.readouterr().out
    assert "would remove   extra" in said and "would replace  a.sav" in said and prof.quick_state() == before
    assert qs.main(["backup", "--dry-run", "--run-dir", str(prof.run)], game_running=lambda: False) == 2


def test_no_write_path_can_leave_the_slot(prof, tmp_path):
    """Everything the restore writes or deletes is inside the slot, whatever the slot holds."""
    prof.put("Saves/single/quick/a.sav", b"a")
    prof.put("Saves/single/quick/d/x.sav", b"x")
    assert prof.run_cmd("backup") == 0
    prof.put("Saves/single/quick/a.sav", b"b")
    prof.put("Saves/single/quick/d/y.sav", b"y")
    prof.put("Saves/single/quick/e/f/g.sav", b"g")
    before = prof.snapshot()
    run_before = {p.relative_to(prof.run).as_posix(): p.read_bytes() for p in prof.run.rglob("*") if p.is_file()}
    assert prof.run_cmd("restore") == 0
    assert prof.snapshot() == before
    assert {p.relative_to(prof.run).as_posix(): p.read_bytes() for p in prof.run.rglob("*") if p.is_file()} == run_before
    assert not list(prof.quick.rglob("*.civml-part")) and not list(prof.root.rglob(".*.tmp"))


def test_a_part_file_the_game_never_made_does_not_survive(prof):
    prof.put("Saves/single/quick/a.sav", b"a")
    assert prof.run_cmd("backup") == 0
    prof.put("Saves/single/quick/a.sav", b"b")
    assert prof.run_cmd("restore") == 0
    assert sorted(p.name for p in prof.quick.iterdir()) == ["a.sav"]


def test_the_driver_and_the_dispatcher_reach_the_command(tmp_path, monkeypatch):
    seen = []
    import quick_slot
    monkeypatch.setattr(quick_slot, "main", lambda argv: seen.append(argv) or 4)
    assert spike.main(["quick-slot", "backup", "--run-dir", "x"]) == 4 and seen == [["backup", "--run-dir", "x"]]
    done = subprocess.run([str(ROOT / "harness" / "civ4-test"), "spike", "quick-slot", "--help"], capture_output=True, text=True)
    assert done.returncode == 0 and "--run-dir" in done.stdout
    done = subprocess.run([str(ROOT / "harness" / "civ4-test"), "help"], capture_output=True, text=True)
    assert "quick-slot backup" in done.stdout and "quick-slot restore" in done.stdout


def test_the_default_profile_is_the_one_launch_hold_resolves():
    text = (ROOT / "harness" / "quick_slot.py").read_text()
    assert "resolve_launch" in text and "add_launch_arguments" in text
    assert pathlib.Path(qs.__file__).name == "quick_slot.py"


# ------------------------------------------------------------------------------------------------ place

QS = "QuickSave.CivBeyondSwordSave"


def test_place_copies_a_ledgered_run_save_over_the_owners_quick_save_and_ledgers_it(prof, capsys):
    prof.put(f"Saves/single/quick/{QS}", b"owner quick save")
    prof.put("Saves/single/quick/other.bin", b"keep")
    save = prof.run_save()
    before = prof.snapshot()
    assert prof.run_cmd("backup") == 0
    assert prof.place_cmd(save) == 0
    assert prof.quick_state() == {QS: b"run save", "other.bin": b"keep"}
    (entry,) = prof.placed_ledger()
    assert entry["name"] == QS and entry["sha256"] == sha(b"run save") and entry["source"] == str(save)
    assert entry["prior_sha256"] == sha(b"owner quick save") and entry["state"] == "verified" and entry["size"] == 8
    assert prof.snapshot() == before, "nothing outside the quick folder changed, and the source save is untouched"
    assert save.read_bytes() == b"run save"
    assert f"placed {save.name} as {QS}" in capsys.readouterr().out


def test_restore_after_place_returns_the_slot_to_the_backup_and_reports_the_file_as_placed(prof, capsys):
    prof.put(f"Saves/single/quick/{QS}", b"owner quick save")
    save = prof.run_save()
    assert prof.run_cmd("backup") == 0
    assert prof.place_cmd(save, "extra.CivBeyondSwordSave") == 0
    assert prof.place_cmd(save) == 0
    assert prof.quick_state() == {QS: b"run save", "extra.CivBeyondSwordSave": b"run save"}
    capsys.readouterr()
    assert prof.run_cmd("restore", "--dry-run") == 0
    out = capsys.readouterr().out
    assert "would remove   extra.CivBeyondSwordSave (placed by quick-slot place)" in out
    assert f"would replace  {QS} (placed by quick-slot place)" in out
    assert prof.run_cmd("restore") == 0
    assert prof.quick_state() == {QS: b"owner quick save"}
    out = capsys.readouterr().out
    assert "2 of them placed by `place`" in out and "verified against the ledger" in out
    assert prof.run_cmd("restore") == 0   # repeatable
    assert prof.quick_state() == {QS: b"owner quick save"}


def test_restore_after_place_into_an_absent_and_into_an_empty_slot(prof, tmp_path):
    save = prof.run_save()
    assert prof.run_cmd("backup") == 0          # absent slot
    assert prof.place_cmd(save) == 0
    assert prof.quick_state() == {QS: b"run save"}
    assert prof.run_cmd("restore") == 0
    assert not prof.quick.exists()
    prof.quick.mkdir()
    second = tmp_path / "run2"
    common = ["--run-dir", str(second), "--profile-dir", str(prof.root)]
    assert qs.main(["backup", *common], game_running=lambda: False) == 0
    assert qs.main(["place", *common, "--save", str(save), "--name", QS, "--work-dir", str(prof.work)], game_running=lambda: False) == 0
    assert qs.main(["restore", *common], game_running=lambda: False) == 0
    assert prof.quick_state() == {}


def _refused(prof, save, name=QS, code=4, **kw):
    before_quick, before = prof.quick_state(), prof.snapshot()
    assert prof.place_cmd(save, name, **kw) == code
    assert prof.quick_state() == before_quick and prof.snapshot() == before
    assert not (prof.run / "quick-slot-placed.json").exists(), "nothing is ledgered for a refused placement"


def test_place_refuses_without_a_backup_ledger(prof, capsys):
    save = prof.run_save()
    _refused(prof, save)
    assert "nothing to restore from" in capsys.readouterr().err


def test_place_refuses_a_damaged_backup(prof):
    prof.put(f"Saves/single/quick/{QS}", b"owner")
    save = prof.run_save()
    assert prof.run_cmd("backup") == 0
    (prof.run / "quick-backup" / QS).write_bytes(b"damaged")
    _refused(prof, save)


def test_place_refuses_a_save_with_no_record(prof, capsys):
    assert prof.run_cmd("backup") == 0
    _refused(prof, prof.run_save(record=False))
    assert "no usable make-save record" in capsys.readouterr().err


def test_place_refuses_a_save_whose_record_is_for_another_path_or_another_hash_or_another_run(prof, capsys):
    assert prof.run_cmd("backup") == 0
    save = prof.run_save()
    rec = prof.work / "spike-saves" / "civml-spike.json"
    good = rec.read_text()
    rec.write_text(json.dumps({"path": str(save) + "x", "sha256": sha(b"run save")}))
    _refused(prof, save)
    assert "not ledgered" in capsys.readouterr().err
    rec.write_text(json.dumps({"path": str(save), "sha256": sha(b"something else")}))
    _refused(prof, save)
    assert "no longer matches its make-save record" in capsys.readouterr().err
    (prof.run / "run.json").write_text(json.dumps({"run_id": "r2"}))
    rec.write_text(good)
    _refused(prof, save)
    assert "made by run r1, not this run (r2)" in capsys.readouterr().err
    (prof.run / "run.json").write_text(json.dumps({"run_id": "r1"}))
    assert prof.place_cmd(save) == 0


def test_place_refuses_a_file_that_is_not_a_save(prof, capsys):
    assert prof.run_cmd("backup") == 0
    path = prof.put("Saves/single/civml-spike.txt", b"x")
    _refused(prof, path)
    assert "does not end in .CivBeyondSwordSave" in capsys.readouterr().err


def test_place_refuses_the_owners_own_save_even_inside_the_saves_tree(prof, capsys):
    assert prof.run_cmd("backup") == 0
    _refused(prof, prof.root / "Saves/single/Auto.CivBeyondSwordSave")
    assert "no usable make-save record" in capsys.readouterr().err
    _refused(prof, prof.root / "Saves/multi/m.CivBeyondSwordSave")
    # a run save's record cannot be borrowed by an owner save of another name
    prof.run_save()
    _refused(prof, prof.put("Saves/single/Auto2.CivBeyondSwordSave", b"run save"))


def test_place_refuses_the_slots_own_content_as_a_source(prof, capsys):
    prof.put(f"Saves/single/quick/{QS}", b"owner quick save")
    assert prof.run_cmd("backup") == 0
    path = prof.quick / QS
    (prof.work / "spike-saves").mkdir(parents=True)
    (prof.work / "spike-saves" / "QuickSave.json").write_text(json.dumps({"path": str(path), "sha256": sha(b"owner quick save")}))
    _refused(prof, path, "other.CivBeyondSwordSave")
    assert "in the quick slot itself" in capsys.readouterr().err


def test_place_refuses_a_symlink_as_the_source_and_a_save_below_a_linked_folder(prof, capsys):
    assert prof.run_cmd("backup") == 0
    real = prof.run_save(stem="real", data=b"real", rel_dir="elsewhere")
    link = prof.root / "Saves/single/link.CivBeyondSwordSave"
    link.symlink_to(real)
    (prof.work / "spike-saves" / "link.json").write_text(json.dumps({"path": str(link), "sha256": sha(b"real")}))
    _refused(prof, link)
    assert "symbolic link" in capsys.readouterr().err
    (prof.root / "Saves/linked").symlink_to(prof.root / "elsewhere")
    behind = prof.root / "Saves/linked/real.CivBeyondSwordSave"
    (prof.work / "spike-saves" / "real.json").write_text(json.dumps({"path": str(behind), "sha256": sha(b"real")}))
    _refused(prof, behind)
    assert "below a symbolic link" in capsys.readouterr().err


def test_place_refuses_a_source_outside_the_profile_and_the_output_root(prof, tmp_path, capsys):
    assert prof.run_cmd("backup") == 0
    outside = tmp_path / "stray" / "s.CivBeyondSwordSave"
    outside.parent.mkdir()
    outside.write_bytes(b"x")
    _refused(prof, outside)
    assert "outside the profile folder and the output root" in capsys.readouterr().err


@pytest.mark.parametrize("name", ["a/b", "../x", "..", ".", ".hidden", "a\\b", " lead", "x" + qs.PART, "/abs", "a" * 201])
def test_place_refuses_a_name_that_is_not_one_plain_file_name(prof, name, capsys):
    assert prof.run_cmd("backup") == 0
    _refused(prof, prof.run_save(), name)
    assert "not a plain file name" in capsys.readouterr().err


def test_place_needs_a_name_until_one_is_configured(prof, monkeypatch, tmp_path, capsys):
    assert prof.run_cmd("backup") == 0
    save = prof.run_save()
    ini = tmp_path / "local.ini"
    monkeypatch.setenv("CIV4_HARNESS_INI", str(ini))
    monkeypatch.delenv("CIV4_QUICK_SLOT_NAME", raising=False)
    _refused(prof, save, None, code=2)
    assert "no quick-save file name" in capsys.readouterr().err
    ini.write_text("[quick_slot]\nname = FromIni.CivBeyondSwordSave\n")
    assert prof.place_cmd(save, None) == 0 and prof.quick_state() == {"FromIni.CivBeyondSwordSave": b"run save"}
    monkeypatch.setenv("CIV4_QUICK_SLOT_NAME", "FromEnv.CivBeyondSwordSave")
    assert prof.place_cmd(save, None) == 0 and "FromEnv.CivBeyondSwordSave" in prof.quick_state()
    ini.write_text("[quick_slot]\nname = a/b\n")
    monkeypatch.delenv("CIV4_QUICK_SLOT_NAME")
    assert prof.place_cmd(save, None) == 4, "a configured name with a separator is refused like a typed one"


def test_place_refuses_while_the_game_runs_on_the_fake_process_table(prof, fake_proc, capsys):
    assert prof.run_cmd("backup") == 0
    save = prof.run_save()
    fake_proc.running(4242)
    before = prof.quick_state()
    argv = ["place", "--run-dir", str(prof.run), "--profile-dir", str(prof.root), "--save", str(save), "--name", QS, "--work-dir", str(prof.work)]
    assert qs.main(argv) == 3   # the reviewed game check, read through common.PROC_ROOT
    assert prof.quick_state() == before and not (prof.run / "quick-slot-placed.json").exists()
    assert "game is running" in capsys.readouterr().err
    fake_proc.absent()
    assert qs.main(argv) == 0 and prof.quick_state() == {QS: b"run save"}


def test_place_checks_the_game_again_immediately_before_it_writes(prof, capsys):
    prof.put(f"Saves/single/quick/{QS}", b"owner")
    assert prof.run_cmd("backup") == 0
    save = prof.run_save()
    calls = []

    def starts_late():
        calls.append(1)
        return len(calls) > 1      # absent at the start of the command, running by the time of the write

    before = prof.quick_state()
    assert prof.place_cmd(save, QS, game_running=starts_late) == 3
    assert len(calls) == 2 and prof.quick_state() == before and not (prof.run / "quick-slot-placed.json").exists()
    assert "game is running" in capsys.readouterr().err


def test_the_placement_is_ledgered_before_the_copy_and_a_failed_copy_is_still_restored(prof, monkeypatch):
    prof.put(f"Saves/single/quick/{QS}", b"owner")
    assert prof.run_cmd("backup") == 0
    save = prof.run_save()
    seen = {}

    def boom(src, dest, sha_, replace):
        seen["ledger"] = prof.placed_ledger()          # what is on disk when the first byte would be copied
        dest.write_bytes(b"half")
        raise qs.QuickError("simulated copy failure", 5)

    monkeypatch.setattr(qs, "copy_verified", boom)
    assert prof.place_cmd(save) == 5
    assert [e["state"] for e in seen["ledger"]] == ["pending"] and seen["ledger"][0]["sha256"] == sha(b"run save")
    assert prof.placed_ledger()[0]["state"] == "pending"
    monkeypatch.undo()
    assert prof.run_cmd("restore") == 0 and prof.quick_state() == {QS: b"owner"}


def test_the_copy_is_verified_after_it_is_written(prof, monkeypatch, capsys):
    assert prof.run_cmd("backup") == 0
    save = prof.run_save()
    real = qs.copy_verified

    def corrupting(src, dest, sha_, replace):
        real(src, dest, sha_, replace)
        dest.write_bytes(b"corrupted after the copy")

    monkeypatch.setattr(qs, "copy_verified", corrupting)
    assert prof.place_cmd(save) == 4
    assert "after the copy" in capsys.readouterr().err
    assert prof.placed_ledger()[0]["state"] == "pending", "an unverified placement is never marked verified"
    monkeypatch.undo()
    assert prof.run_cmd("restore") == 0 and not prof.quick.exists()


def test_place_refuses_a_link_in_the_slot_and_a_folder_where_the_file_goes(prof, tmp_path):
    assert prof.run_cmd("backup") == 0
    save = prof.run_save()
    prof.quick.mkdir()
    (prof.quick / "sub").mkdir()
    _refused(prof, save, "sub")
    outside = tmp_path / "o.bin"
    outside.write_bytes(b"o")
    (prof.quick / "ln").symlink_to(outside)
    _refused(prof, save, "ln")
    assert outside.read_bytes() == b"o"


def test_place_never_creates_folders_above_the_slot(prof):
    assert prof.run_cmd("backup") == 0
    save = prof.run_save()
    single = prof.root / "Saves" / "single"
    moved = prof.root / "Saves" / "single-gone"
    single.rename(moved)
    assert prof.place_cmd(moved / save.name) == 4
    assert not single.exists()


def test_place_flags_belong_to_place_and_save_is_required(prof, capsys):
    assert prof.run_cmd("backup", "--save", "x") == 2
    assert prof.run_cmd("restore", "--name", "x") == 2
    assert qs.main(["place", "--run-dir", str(prof.run), "--profile-dir", str(prof.root)], game_running=lambda: False) == 2
    assert "place needs --save" in capsys.readouterr().err
    assert prof.run_cmd("place", "--dry-run") == 2


def test_the_dispatcher_and_the_help_text_know_place(monkeypatch):
    seen = []
    import quick_slot
    monkeypatch.setattr(quick_slot, "main", lambda argv: seen.append(argv) or 4)
    assert spike.main(["quick-slot", "place", "--run-dir", "x", "--save", "s"]) == 4 and seen == [["place", "--run-dir", "x", "--save", "s"]]
    done = subprocess.run([str(ROOT / "harness" / "civ4-test"), "spike", "quick-slot", "--help"], capture_output=True, text=True)
    assert done.returncode == 0 and "--save" in done.stdout and "--name" in done.stdout
    done = subprocess.run([str(ROOT / "harness" / "civ4-test"), "help"], capture_output=True, text=True)
    assert "quick-slot place" in done.stdout


def test_place_refuses_a_folder_named_like_a_save(prof, capsys):
    assert prof.run_cmd("backup") == 0
    folder = prof.root / "Saves/single/dir.CivBeyondSwordSave"
    folder.mkdir()
    (prof.work / "spike-saves").mkdir(parents=True)
    (prof.work / "spike-saves" / "dir.json").write_text(json.dumps({"path": str(folder), "sha256": sha(b"")}))
    _refused(prof, folder)
    assert "not a regular file" in capsys.readouterr().err


# ------------------------------------------------------------------------------------------------ place: run identity, ordering, part files

def test_with_a_run_id_a_record_that_names_no_run_refuses_and_without_run_json_it_is_accepted(prof, capsys):
    assert prof.run_cmd("backup") == 0
    save = prof.run_save(run=None)                       # a record with no `run`
    (prof.run / "run.json").write_text(json.dumps({"run_id": "r1"}))
    _refused(prof, save)
    assert "names no run" in capsys.readouterr().err
    (prof.run / "run.json").write_text("not json")      # unreadable: nothing to compare either way, as with no run.json
    assert prof.place_cmd(save) == 0
    assert prof.run_cmd("restore") == 0
    (prof.run / "run.json").unlink()
    assert prof.place_cmd(save) == 0, "a run folder with no run.json (a spike run outside the profile flow) has nothing to compare"


def test_with_a_run_id_only_a_record_of_that_run_is_placed(prof, capsys):
    assert prof.run_cmd("backup") == 0
    (prof.run / "run.json").write_text(json.dumps({"run_id": "r1"}))
    assert prof.place_cmd(prof.run_save(run="r1")) == 0
    assert prof.run_cmd("restore") == 0
    assert prof.place_cmd(prof.run_save(run="other")) == 4
    assert "made by run other, not this run (r1)" in capsys.readouterr().err


def test_the_game_is_checked_again_after_the_ledger_write_and_nothing_is_copied(prof, capsys):
    prof.put(f"Saves/single/quick/{QS}", b"owner")
    assert prof.run_cmd("backup") == 0
    save = prof.run_save()
    states = []

    def late():
        states.append(1)
        if len(states) == 3:                              # the entry, the first check of `place`, then the one after the ledger write
            assert prof.placed_ledger()[0]["state"] == "pending"
            return True
        return False

    assert prof.place_cmd(save, QS, game_running=late) == 3
    assert len(states) == 3 and prof.quick_state() == {QS: b"owner"}, "no byte reached the slot"
    assert prof.placed_ledger()[0]["state"] == "not-placed"
    assert "game is running" in capsys.readouterr().err
    assert prof.run_cmd("restore") == 0 and prof.quick_state() == {QS: b"owner"}


def test_a_second_placement_of_the_same_name_keeps_the_owners_hash_as_prior(prof):
    prof.put(f"Saves/single/quick/{QS}", b"owner quick save")
    assert prof.run_cmd("backup") == 0
    assert prof.place_cmd(prof.run_save(data=b"first")) == 0
    assert prof.place_cmd(prof.run_save(stem="second", data=b"second")) == 0
    (entry,) = prof.placed_ledger()
    assert entry["prior_sha256"] == sha(b"owner quick save") and entry["sha256"] == sha(b"second") and entry["state"] == "verified"
    assert prof.run_cmd("restore") == 0 and prof.quick_state() == {QS: b"owner quick save"}


def test_a_file_that_appeared_after_the_backup_is_not_replaced(prof, capsys):
    assert prof.run_cmd("backup") == 0                 # the slot is absent at the backup
    prof.put(f"Saves/single/quick/{QS}", b"appeared later")
    save = prof.run_save()
    _refused(prof, save)
    assert "appeared after the backup" in capsys.readouterr().err and prof.quick_state() == {QS: b"appeared later"}


def test_a_name_this_run_placed_may_be_placed_again(prof):
    assert prof.run_cmd("backup") == 0
    assert prof.place_cmd(prof.run_save(data=b"one")) == 0
    assert prof.place_cmd(prof.run_save(stem="two", data=b"two")) == 0
    assert prof.quick_state() == {QS: b"two"}
    (entry,) = prof.placed_ledger()
    assert entry["prior_sha256"] is None


def test_a_stale_part_file_refuses_and_is_left_exactly_as_it_was(prof, capsys):
    prof.put(f"Saves/single/quick/{QS}{qs.PART}", b"someone else's part")
    assert prof.run_cmd("backup") == 0
    save = prof.run_save()
    before = prof.quick_state()
    assert prof.place_cmd(save) == 4
    assert prof.quick_state() == before, "the stale part is not unlinked"
    err = capsys.readouterr().err
    assert "already exists" in err and "appeared during the copy" not in err


def test_copy_verified_removes_only_a_part_it_created(tmp_path):
    src = tmp_path / "s"
    src.write_bytes(b"data")
    dest = tmp_path / "d"
    stale = tmp_path / f"d{qs.PART}"
    stale.write_bytes(b"stale")
    with pytest.raises(qs.QuickError, match="already exists"):
        qs.copy_verified(src, dest, sha(b"data"), replace=True)
    assert stale.read_bytes() == b"stale" and not dest.exists()
    stale.unlink()
    qs.copy_verified(src, dest, sha(b"data"), replace=True)
    assert dest.read_bytes() == b"data" and not stale.exists()
    with pytest.raises(qs.QuickError, match="does not match its sha256"):
        qs.copy_verified(src, tmp_path / "e", sha(b"other"), replace=True)
    assert not (tmp_path / f"e{qs.PART}").exists(), "a part this call created is removed"


def test_a_record_written_by_the_shared_writer_is_what_check_source_reads(prof):
    """check_source reads the record through saves.read_record, the schema saves.write_record writes (one writer, one reader)."""
    import saves

    path = prof.run_save(record=False)
    prof.run.mkdir(parents=True, exist_ok=True)
    (prof.run / "run.json").write_text(json.dumps({"run_id": "r9"}))
    saves.write_record(prof.work, "civml-spike", path, sha(b"run save"), map_script="Earth", run_id="r9")
    assert qs.check_source(path, prof.root, prof.run, prof.work)[0] == sha(b"run save")
    record = saves.record_path(prof.work, "civml-spike")
    record.write_text(json.dumps({"name": "x", "path": str(path), "sha256": 12345, "run": "r9"}))   # a number is not a hash
    with pytest.raises(qs.QuickError, match="no usable make-save record"):
        qs.check_source(path, prof.root, prof.run, prof.work)

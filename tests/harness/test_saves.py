"""The save copy (`harness/saves.py`): the load-at-launch save is copied, hash-checked, into a folder with a space in its name outside
the mod and every git work tree; a copy that differs or a part file left by someone else is refused and never overwritten.
Synthetic folders only.
"""

from __future__ import annotations

import hashlib
import json
import pathlib

import pytest

import saves as s  # noqa: E402


def log(_m: str) -> None:
    pass


def copy_dir(tmp_path) -> pathlib.Path:
    return tmp_path / "share" / "Civ4" / "civml saves"


def record_save(tmp_path, name: str, data: bytes) -> pathlib.Path:
    """A save plus the record make-save writes for it (<work>/spike-saves/<name>.json with its sha256)."""
    target = tmp_path / "docs" / "Saves" / "single" / f"{name}{s.SAVE_EXT}"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    rec = tmp_path / "work" / s.SAVES_RECORD_DIR / f"{name}.json"
    rec.parent.mkdir(parents=True, exist_ok=True)
    rec.write_text(json.dumps({"name": name, "path": str(target), "sha256": hashlib.sha256(data).hexdigest()}))
    return target


def test_expected_save_sha_is_the_record_for_that_save_else_the_files_own(tmp_path):
    target = record_save(tmp_path, "civml-spike", b"x")
    target.write_bytes(b"changed since the record")
    assert s.expected_save_sha(target, tmp_path / "work") == hashlib.sha256(b"x").hexdigest()
    other = target.with_name("other" + s.SAVE_EXT)
    other.write_bytes(b"y")
    assert s.expected_save_sha(other, tmp_path / "work") == hashlib.sha256(b"y").hexdigest()


def test_the_saves_folder_is_the_single_player_one(tmp_path):
    assert s.saves_folder(tmp_path) == tmp_path / "Saves" / "single"


def made_save(tmp_path, name="civml-spike", data=b"made by make-save") -> tuple[pathlib.Path, str]:
    target = record_save(tmp_path, name, data)
    return target, hashlib.sha256(data).hexdigest()


def test_fp4_prepare_copy_writes_verifies_and_reuses(tmp_path):
    src, sha = made_save(tmp_path)
    cdir = copy_dir(tmp_path)
    copy = s.prepare_save_copy(src, sha, cdir, log)
    assert copy == cdir / "civml-spike.CivBeyondSwordSave" and s.sha256_file(copy) == sha
    assert not list(cdir.glob("*.civml-part"))
    mtime = copy.stat().st_mtime_ns
    assert s.prepare_save_copy(src, sha, cdir, log) == copy and copy.stat().st_mtime_ns == mtime  # reused as is


def test_fp4_a_copy_that_differs_is_refused_never_overwritten(tmp_path):
    src, sha = made_save(tmp_path)
    cdir = copy_dir(tmp_path)
    cdir.mkdir(parents=True)
    (cdir / "civml-spike.CivBeyondSwordSave").write_bytes(b"someone else's file")
    with pytest.raises(s.HarnessError) as exc:
        s.prepare_save_copy(src, sha, cdir, log)
    assert exc.value.code == s.EXIT_REFUSED and "does not match" in str(exc.value)
    assert (cdir / "civml-spike.CivBeyondSwordSave").read_bytes() == b"someone else's file"


def test_fp4_a_left_part_file_is_refused(tmp_path):
    src, sha = made_save(tmp_path)
    cdir = copy_dir(tmp_path)
    cdir.mkdir(parents=True)
    (cdir / "civml-spike.CivBeyondSwordSave.civml-part").write_bytes(b"?")
    with pytest.raises(s.HarnessError):
        s.prepare_save_copy(src, sha, cdir, log)
    assert not (cdir / "civml-spike.CivBeyondSwordSave").exists()


def test_fp4_the_source_must_match_its_record(tmp_path):
    src, _sha = made_save(tmp_path)
    with pytest.raises(s.HarnessError) as exc:
        s.prepare_save_copy(src, "0" * 64, copy_dir(tmp_path), log)
    assert exc.value.code == s.EXIT_REFUSED and not copy_dir(tmp_path).exists()


def test_fp4_a_failed_copy_leaves_no_copy_under_the_real_name(tmp_path, monkeypatch):
    src, sha = made_save(tmp_path)

    def corrupting(fin, fout, length=0):
        fout.write(b"half")

    monkeypatch.setattr(s.shutil, "copyfileobj", corrupting)
    with pytest.raises(s.HarnessError):
        s.prepare_save_copy(src, sha, copy_dir(tmp_path), log)
    assert not (copy_dir(tmp_path) / "civml-spike.CivBeyondSwordSave").exists()
    assert not list(copy_dir(tmp_path).glob("*.civml-part"))  # our own part file, removed


@pytest.mark.parametrize("where", ["mod", "fork", "git"])
def test_fp4_copy_folder_refusals(tmp_path, where):
    share = tmp_path / "share"
    mod = share / "Civ4" / "C2C"
    fork = tmp_path / "c2c-fork"
    for d in (mod, fork):
        d.mkdir(parents=True)
    target = {"mod": mod / "civml-saves", "fork": fork / "saves", "git": share / "repo" / "saves",
              }[where]
    if where == "git":
        (share / "repo" / ".git").mkdir(parents=True)
    problem = s.copy_dir_problem(target, [mod, fork])
    expected = {"mod": "inside", "fork": "inside", "git": "git work tree"}[where]
    assert problem and expected in problem
    assert s.copy_dir_problem(share / "Civ4" / "civml saves", [mod, fork]) is None


def test_a_configured_save_copy_folder_needs_no_space_and_the_copy_lands_in_the_harness_spaced_subfolder(tmp_path):
    cdir = tmp_path / "civml-saves"
    assert s.copy_dir_problem(cdir, []) is None
    copy = s.copy_path(cdir, "a.CivBeyondSwordSave")
    assert copy == cdir / "civml saves" / "a.CivBeyondSwordSave" and " " in str(copy) and s.fxsload_path_problem(copy) is None


def test_the_fxsload_path_guard_refuses_a_path_with_no_space_or_a_trailing_backslash():
    assert "no space" in s.fxsload_path_problem("/x/nospace/a.sav")
    assert "backslash" in s.fxsload_path_problem("/x/a b\\")


# ---------------------------------------------------------------------------------------------------- the make-save record: one writer, one reader

def test_write_record_writes_the_schema_once_and_never_overwrites(tmp_path):
    work = tmp_path / "work"
    target = tmp_path / "Saves" / "a.CivBeyondSwordSave"
    rec = s.write_record(work, "a", target, "ab" * 32, map_script="Earth", run_id="r1", start="quickstart",
                         grid={"grid_w": 6, "grid_h": 5}, requested_size="6x5")
    assert rec["plots"] == 30 and rec["run"] == "r1" and rec["requested_size"] == "6x5" and rec["start"] == "quickstart"
    assert json.loads(s.record_path(work, "a").read_text()) == rec
    assert s.read_record(work, "a") == rec
    with pytest.raises(FileExistsError):
        s.write_record(work, "a", target, "cd" * 32)
    assert s.read_record(work, "a")["sha256"] == "ab" * 32


def test_write_record_leaves_out_what_the_writer_did_not_know(tmp_path):
    rec = s.write_record(tmp_path, "b", tmp_path / "b.CivBeyondSwordSave", "00" * 32)
    assert set(rec) == {"name", "path", "sha256", "created"}


@pytest.mark.parametrize("doc", ["[]", "{", '{"path": 3, "sha256": "x"}', '{"path": "p"}', '{"path": "p", "sha256": 7}', '{"path": "p", "sha256": "x", "run": 5}'])
def test_read_record_refuses_anything_but_the_schema(tmp_path, doc):
    s.record_path(tmp_path, "c").parent.mkdir(parents=True)
    s.record_path(tmp_path, "c").write_text(doc)
    assert s.read_record(tmp_path, "c") is None
    assert s.read_record(tmp_path, "missing") is None

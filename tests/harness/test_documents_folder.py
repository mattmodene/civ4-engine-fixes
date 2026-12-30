"""The game's documents folder is found in any letter case, and a folder that is not there never reads as an empty one (temporary
folders only)."""

from __future__ import annotations

import pathlib
import sys
import types

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "harness"))

import common  # noqa: E402
import launch as L  # noqa: E402
import launch_hold as h  # noqa: E402
import manager as mgr  # noqa: E402
import pack_spikes  # noqa: E402
import profile_run as pr  # noqa: E402
import quick_slot  # noqa: E402
import recovery  # noqa: E402
import saves_guard as SG  # noqa: E402

PARTS = tuple(L.DOCS_REL.split("/"))


def make(root: pathlib.Path, leaf: str, documents: str = "Documents") -> pathlib.Path:
    docs = root / "pfx" / "drive_c" / "users" / "steamuser" / documents / "My Games" / leaf
    docs.mkdir(parents=True)
    return docs


@pytest.mark.parametrize("leaf", ["Beyond the Sword", "Beyond The Sword", "BEYOND THE SWORD"])
def test_the_folder_is_found_in_the_spelling_on_disk(tmp_path, leaf):
    docs = make(tmp_path, leaf)
    assert common.resolve_case(tmp_path, PARTS) == docs
    assert common.documents_spelling(tmp_path / L.DOCS_REL) == docs
    assert pack_spikes.gog_docs_of(tmp_path) == docs


def test_every_part_is_resolved_not_only_the_last(tmp_path):
    docs = make(tmp_path, "Beyond The Sword", documents="documents")
    assert common.resolve_case(tmp_path, PARTS) == docs
    assert common.documents_spelling(tmp_path / L.DOCS_REL) == docs


def test_two_candidates_are_refused_and_both_named(tmp_path):
    one, two = make(tmp_path, "Beyond the Sword"), make(tmp_path, "Beyond The Sword")
    for call in (lambda: common.resolve_case(tmp_path, PARTS), lambda: pack_spikes.gog_docs_of(tmp_path)):
        with pytest.raises(common.HarnessError) as err:
            call()
        assert str(one) in str(err.value) and str(two) in str(err.value)


def test_with_none_the_written_spelling_is_kept(tmp_path):
    assert common.resolve_case(tmp_path, PARTS) == tmp_path / L.DOCS_REL
    (tmp_path / "pfx" / "drive_c").mkdir(parents=True)
    assert common.resolve_case(tmp_path, PARTS) == tmp_path / L.DOCS_REL
    assert pack_spikes.gog_docs_of(tmp_path).name == "Beyond The Sword"
    assert not (tmp_path / "pfx" / "drive_c" / "users").exists()   # nothing was made


def status(docs: pathlib.Path) -> mgr.InstallStatus:
    return mgr.InstallStatus({"install": {"docs_dir": str(docs)}})


def test_the_managers_folder_is_taken_in_the_spelling_on_disk(tmp_path):
    docs = make(tmp_path, "Beyond The Sword")
    assert status(tmp_path / L.DOCS_REL).docs_dir == docs
    assert h.ini_path(status(tmp_path / L.DOCS_REL)) == docs / "CivilizationIV.ini"


def test_status_of_refuses_two_folders_for_every_command(tmp_path):
    make(tmp_path, "Beyond the Sword"), make(tmp_path, "Beyond The Sword")
    client = types.SimpleNamespace(status=lambda store, game_dir: (None, status(tmp_path / L.DOCS_REL)))
    with pytest.raises(pr.RunError, match="differ only in letter case"):
        pr.status_of(client, types.SimpleNamespace(store="gog", game_dir=tmp_path))


def test_a_listing_of_a_folder_that_is_not_there_is_an_error_not_an_empty_list(tmp_path):
    with pytest.raises(common.HarnessError, match="cannot be listed"):
        L.profile_listing(tmp_path / L.DOCS_REL)
    docs = make(tmp_path, "Beyond The Sword")
    with pytest.raises(common.HarnessError):   # the other spelling, unresolved, is such a folder
        L.profile_listing(tmp_path / L.DOCS_REL)
    assert L.profile_listing(docs) == []   # there, and holding nothing
    (docs / "Saves" / "single").mkdir(parents=True)
    (docs / "Saves" / "single" / "a.CivBeyondSwordSave").write_bytes(b"a")
    assert any(ln.endswith(" Saves/single/a.CivBeyondSwordSave") for ln in L.profile_listing(common.documents_spelling(tmp_path / L.DOCS_REL)))


def test_the_saves_guard_refuses_a_documents_folder_that_is_not_there(tmp_path):
    with pytest.raises(SG.SavesError, match="documents folder .* is not there"):
        with SG.SavesGuard(tmp_path / "Beyond the Sword" / "Saves", tmp_path / "run", lambda m: None, running=lambda: False):
            pytest.fail("nothing may be launched under it")


def test_quick_slot_backup_refuses_an_absent_profile_and_finds_another_case(tmp_path, capsys):
    argv = ["backup", "--run-dir", str(tmp_path / "run"), "--profile-dir", str(tmp_path / L.DOCS_REL)]
    assert quick_slot.main(argv, game_running=lambda: False) != 0
    assert "is not there" in capsys.readouterr().err and not (tmp_path / "run").exists()
    docs = make(tmp_path, "Beyond The Sword")
    assert quick_slot.resolve_profile(str(tmp_path / L.DOCS_REL)) == docs


def test_ini_restore_with_no_documents_folder_says_so_and_fails_when_the_run_made_a_backup(tmp_path):
    ini, run_dir, said = tmp_path / "gone" / "CivilizationIV.ini", tmp_path / "run", []
    run_dir.mkdir()
    assert h.restore_ini(ini, run_dir, True, lambda: False, said.append) == 0
    assert "never started" in said[-1]
    (run_dir / recovery.INI_RECORD).write_text("x\n")
    assert h.restore_ini(ini, run_dir, True, lambda: False, said.append) == common.EXIT_IO
    assert said[-1].startswith("NOT restored")

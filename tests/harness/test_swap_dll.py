"""`civ4-test spike swap-dll` and `swap-dll-back` (blocker B4): the owner-approved (standing approval, 2026-12-03) swap of the
installed mod's CvGameCoreDLL.dll and .pdb, and its way back.

A fake mod folder with fake files under a pytest tmp_path: no game, no real DLL, nothing launches. Each refusal test checks
that nothing was written: the pair keeps its bytes, and no backup folder and no ledger appeared.
"""

from __future__ import annotations

import hashlib
import json
import pathlib

import pytest

import dll_swap  # noqa: E402
import markers  # noqa: E402
import placement  # noqa: E402
import spike as s  # noqa: E402

FORK = {"CvGameCoreDLL.dll": b"MZ fork build", "CvGameCoreDLL.pdb": b"fork pdb"}
SHIPPED = {"CvGameCoreDLL.dll": b"MZ shipped r11687", "CvGameCoreDLL.pdb": b"shipped pdb"}


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@pytest.fixture(autouse=True)
def not_running(monkeypatch):
    monkeypatch.setattr(dll_swap, "game_running", lambda: False)


class World:
    def __init__(self, tmp_path: pathlib.Path):
        self.tmp = tmp_path
        self.assets = tmp_path / "mod" / "Assets"
        self.assets.mkdir(parents=True)
        self.src = tmp_path / "src"
        self.src.mkdir()
        self.work = tmp_path / "work"
        for name, data in FORK.items():
            (self.assets / name).write_bytes(data)
        for name, data in SHIPPED.items():
            (self.src / name).write_bytes(data)
        (self.assets / "OtherFile.xml").write_text("untouched")

    def swap_argv(self, *extra: str, **over: str) -> list[str]:
        v = {"source-dll": str(self.src / "CvGameCoreDLL.dll"), "source-pdb": str(self.src / "CvGameCoreDLL.pdb"),
             "expect-source-dll": sha(SHIPPED["CvGameCoreDLL.dll"]), "expect-source-pdb": sha(SHIPPED["CvGameCoreDLL.pdb"]),
             "expect-current-dll": sha(FORK["CvGameCoreDLL.dll"]), "expect-current-pdb": sha(FORK["CvGameCoreDLL.pdb"])}
        v.update({k.replace("_", "-"): val for k, val in over.items()})
        out = ["swap-dll", "--work-dir", str(self.work), "--mod-root", str(self.tmp / "mod")]
        for k, val in v.items():
            out += [f"--{k}", val]
        return [*out, *extra]

    def back_argv(self, *extra: str) -> list[str]:
        return ["swap-dll-back", "--work-dir", str(self.work), "--mod-root", str(self.tmp / "mod"), *extra]

    def pair(self) -> dict[str, bytes]:
        return {n: (self.assets / n).read_bytes() for n in FORK}

    def ledger_path(self) -> pathlib.Path:
        return self.work / dll_swap.SWAP_LEDGER_NAME

    def backups(self) -> list[pathlib.Path]:
        return sorted(self.work.glob(dll_swap.SWAP_BACKUP_PREFIX + "*")) if self.work.exists() else []

    def untouched(self) -> bool:
        return self.pair() == FORK and not self.ledger_path().exists() and not self.backups() and not list(
            self.assets.glob("*" + placement.PART_SUFFIX))


@pytest.fixture
def w(tmp_path) -> World:
    return World(tmp_path)


def test_swap_then_back_round_trip(w, capsys):
    assert s.main(w.swap_argv("--dry-run")) == s.EXIT_OK
    assert "DRY RUN" in capsys.readouterr().out and w.untouched()
    assert s.main(w.swap_argv()) == s.EXIT_OK
    assert w.pair() == SHIPPED
    (backup,) = w.backups()
    assert backup.name.startswith(dll_swap.SWAP_BACKUP_PREFIX + __import__("time").strftime("%Y-%m-%d"))
    assert {n: (backup / n).read_bytes() for n in FORK} == FORK  # the backup is the pair that was installed
    assert (backup / "SHA256SUMS").read_text() == "".join(f"{sha(d)}  {n}\n" for n, d in FORK.items())
    ledger = json.loads(w.ledger_path().read_text())
    assert ledger["state"] == "swapped" and "approval" not in ledger and ledger["backup_dir"] == str(backup)
    assert [e["state"] for e in ledger["files"]] == ["swapped", "swapped"]
    assert (w.assets / "OtherFile.xml").read_text() == "untouched" and not list(w.assets.glob("*.civml-part"))
    capsys.readouterr()
    assert s.main(["status", "--work-dir", str(w.work)]) == s.EXIT_OK
    out = capsys.readouterr().out
    assert "OUTSTANDING" in out and "CvGameCoreDLL.dll: the swapped-in file" in out
    assert s.main(w.back_argv("--dry-run")) == s.EXIT_OK and w.pair() == SHIPPED and w.ledger_path().exists()
    assert s.main(w.back_argv()) == s.EXIT_OK
    assert w.pair() == FORK and not w.ledger_path().exists()
    assert json.loads((backup / "swap-record.json").read_text())["state"] == "restored"
    capsys.readouterr()
    assert s.main(["status", "--work-dir", str(w.work)]) == s.EXIT_OK and "none outstanding" in capsys.readouterr().out


def test_uninstall_refuses_while_a_swap_is_outstanding_and_works_after_swap_back(w, capsys):
    assert s.main(w.swap_argv()) == s.EXIT_OK
    capsys.readouterr()
    for extra in ([], ["--dry-run"]):
        assert s.main(["uninstall", "--work-dir", str(w.work), "--ledger", str(w.work / "probe-ledger.json"), *extra]) == s.EXIT_REFUSED
        assert "swap is outstanding" in capsys.readouterr().err
    assert w.pair() == SHIPPED and w.ledger_path().exists()
    assert s.main(w.back_argv()) == s.EXIT_OK
    assert s.main(["uninstall", "--work-dir", str(w.work), "--ledger", str(w.work / "probe-ledger.json")]) == s.EXIT_OK


def test_a_second_swap_is_refused_while_one_is_outstanding(w):
    assert s.main(w.swap_argv()) == s.EXIT_OK
    assert s.main(w.swap_argv()) == s.EXIT_REFUSED
    assert w.pair() == SHIPPED and len(w.backups()) == 1


def test_a_second_swap_after_swap_back_gets_a_new_backup_folder(w):
    for _ in range(2):
        assert s.main(w.swap_argv()) == s.EXIT_OK
        assert s.main(w.back_argv()) == s.EXIT_OK
    first, second = w.backups()
    assert second.name == first.name + "-2" and w.pair() == FORK


@pytest.mark.parametrize("what", ["source-dll", "source-pdb", "current-dll", "current-pdb"])
def test_a_hash_mismatch_refuses_before_anything_is_written(w, capsys, what):
    side, kind = what.split("-")
    w.swap_argv()
    argv = w.swap_argv(**{f"expect_{side}_{kind}": "0" * 64})
    assert s.main(argv) == s.EXIT_REFUSED
    err = capsys.readouterr().err
    assert "STOP" in err and ("expected " + "0" * 64) in err
    assert w.untouched()


def test_a_source_or_target_changed_by_someone_else_is_refused(w):
    (w.src / "CvGameCoreDLL.dll").write_bytes(b"MZ not what was named")
    assert s.main(w.swap_argv()) == s.EXIT_REFUSED and w.untouched()
    (w.src / "CvGameCoreDLL.dll").write_bytes(SHIPPED["CvGameCoreDLL.dll"])
    (w.assets / "CvGameCoreDLL.pdb").write_bytes(b"the owner rebuilt it")
    assert s.main(w.swap_argv()) == s.EXIT_REFUSED
    assert (w.assets / "CvGameCoreDLL.pdb").read_bytes() == b"the owner rebuilt it" and not w.backups() and not w.ledger_path().exists()


def test_equal_source_and_current_hashes_and_missing_files_and_links_are_refused(w):
    assert s.main(w.swap_argv(expect_source_dll=sha(FORK["CvGameCoreDLL.dll"]))) == s.EXIT_REFUSED
    assert w.untouched()
    (w.src / "CvGameCoreDLL.pdb").unlink()
    assert s.main(w.swap_argv()) == s.EXIT_REFUSED and w.untouched()
    (w.src / "CvGameCoreDLL.pdb").symlink_to(w.src / "CvGameCoreDLL.dll")
    assert s.main(w.swap_argv()) == s.EXIT_REFUSED and w.untouched()
    (w.src / "CvGameCoreDLL.pdb").unlink()
    (w.src / "CvGameCoreDLL.pdb").write_bytes(SHIPPED["CvGameCoreDLL.pdb"])
    (w.assets / "CvGameCoreDLL.dll").unlink()
    (w.assets / "CvGameCoreDLL.dll").symlink_to(w.src / "CvGameCoreDLL.dll")  # a link in the mod's place: not ours to write through
    assert s.main(w.swap_argv()) == s.EXIT_REFUSED and not w.backups() and not w.ledger_path().exists()
    assert (w.src / "CvGameCoreDLL.dll").read_bytes() == SHIPPED["CvGameCoreDLL.dll"]


def test_a_missing_mod_assets_folder_is_refused(w, tmp_path):
    argv = w.swap_argv()
    argv[argv.index("--mod-root") + 1] = str(tmp_path / "no-mod")
    assert s.main(argv) == s.EXIT_REFUSED and w.untouched()


@pytest.mark.parametrize("what", ["expect_source_dll", "expect_current_pdb"])
def test_a_malformed_hash_is_a_usage_error(w, what):
    assert s.main(w.swap_argv(**{what: "ABC"})) == s.EXIT_USAGE
    assert s.main(w.swap_argv(**{what: sha(b"x").upper()})) == s.EXIT_USAGE
    assert w.untouched()


def test_the_swap_takes_no_approval_option(w):
    """The harness holds no approval (owner decision, 2026-12-14): the command has no option for it and no
    replacement flag, and an option of that name is refused by the parser."""
    with pytest.raises(SystemExit):
        s.main(w.swap_argv("--" + "approval", "owner: yes"))
    assert w.untouched()


def test_a_running_game_stops_the_swap_and_the_swap_back(w, monkeypatch):
    monkeypatch.setattr(dll_swap, "game_running", lambda: True)
    assert s.main(w.swap_argv()) == s.EXIT_RUNNING and w.untouched()
    monkeypatch.setattr(dll_swap, "game_running", lambda: False)
    assert s.main(w.swap_argv()) == s.EXIT_OK
    monkeypatch.setattr(dll_swap, "game_running", lambda: True)
    assert s.main(w.back_argv()) == s.EXIT_RUNNING
    assert w.pair() == SHIPPED and w.ledger_path().exists()


def test_the_game_starting_between_the_check_and_the_first_write_stops_the_swap(w, monkeypatch):
    answers = iter([False, True])  # the check that builds the plan, then the check right before the first write
    monkeypatch.setattr(dll_swap, "game_running", lambda: next(answers, True))
    assert s.main(w.swap_argv()) == s.EXIT_RUNNING
    assert w.untouched()


def test_swap_back_with_no_swap_outstanding_is_refused(w, capsys):
    assert s.main(w.back_argv()) == s.EXIT_REFUSED
    assert "no swap is outstanding" in capsys.readouterr().err and w.pair() == FORK


def test_swap_back_refuses_a_file_that_is_neither_the_swapped_in_nor_the_original(w, capsys):
    assert s.main(w.swap_argv()) == s.EXIT_OK
    (w.assets / "CvGameCoreDLL.pdb").write_bytes(b"someone else's pdb")
    capsys.readouterr()
    assert s.main(w.back_argv()) == s.EXIT_REFUSED
    assert "neither the swapped-in file nor the backed-up one" in capsys.readouterr().err
    assert (w.assets / "CvGameCoreDLL.dll").read_bytes() == SHIPPED["CvGameCoreDLL.dll"]  # nothing was restored, not even the good half
    assert (w.assets / "CvGameCoreDLL.pdb").read_bytes() == b"someone else's pdb" and w.ledger_path().exists()


def test_swap_back_refuses_a_damaged_backup(w, capsys):
    assert s.main(w.swap_argv()) == s.EXIT_OK
    (backup,) = w.backups()
    (backup / "CvGameCoreDLL.dll").write_bytes(b"damaged")
    assert s.main(w.back_argv()) == s.EXIT_REFUSED
    assert "backup" in capsys.readouterr().err and w.pair() == SHIPPED and w.ledger_path().exists()
    (backup / "CvGameCoreDLL.dll").unlink()
    assert s.main(w.back_argv()) == s.EXIT_REFUSED and w.pair() == SHIPPED


def test_a_swap_that_stops_half_way_is_recorded_and_swap_back_finishes_the_restore(w, monkeypatch, capsys):
    real = dll_swap.replace_verified

    def fail_on_the_pdb(src, target, sha_):
        if target.name.endswith(".pdb"):
            raise OSError(28, "No space left on device")
        real(src, target, sha_)

    monkeypatch.setattr(dll_swap, "replace_verified", fail_on_the_pdb)
    assert s.main(w.swap_argv()) == s.EXIT_IO
    assert "PARTIAL SWAP" in capsys.readouterr().err
    ledger = json.loads(w.ledger_path().read_text())
    assert ledger["state"] == "partial" and [e["state"] for e in ledger["files"]] == ["swapped", "backed-up"]
    assert w.pair() == {"CvGameCoreDLL.dll": SHIPPED["CvGameCoreDLL.dll"], "CvGameCoreDLL.pdb": FORK["CvGameCoreDLL.pdb"]}
    assert s.main(["uninstall", "--work-dir", str(w.work), "--ledger", str(w.work / "probe-ledger.json")]) == s.EXIT_REFUSED
    monkeypatch.setattr(dll_swap, "replace_verified", real)
    assert s.main(w.back_argv()) == s.EXIT_OK
    assert w.pair() == FORK and not w.ledger_path().exists()


def test_a_copy_that_does_not_match_leaves_the_target_alone_and_no_part_file(w, tmp_path, monkeypatch):
    real = dll_swap.sha256_file
    calls = {"n": 0}

    def lying(path):  # the temporary copy reads back as another file
        if str(path).endswith(placement.PART_SUFFIX):
            calls["n"] += 1
            return "f" * 64
        return real(path)

    monkeypatch.setattr(dll_swap, "sha256_file", lying)
    assert s.main(w.swap_argv()) == s.EXIT_REFUSED
    assert calls["n"] == 1 and w.pair() == FORK and not list(w.assets.glob("*" + placement.PART_SUFFIX))


def test_a_part_file_that_is_not_ours_is_never_overwritten(w, monkeypatch):
    (w.assets / ("CvGameCoreDLL.dll" + placement.PART_SUFFIX)).write_text("not ours")
    assert s.main(w.swap_argv()) == s.EXIT_REFUSED  # refused before the backup or any write: the foreign file survives
    assert (w.assets / ("CvGameCoreDLL.dll" + placement.PART_SUFFIX)).read_text() == "not ours"
    assert w.pair() == FORK and not w.ledger_path().exists() and not w.backups()
    # and a foreign part file that appears after the check (the exclusive create) is recorded and recoverable
    real = markers.os.path.lexists
    monkeypatch.setattr(markers.os.path, "lexists", lambda p: False if str(p).endswith(placement.PART_SUFFIX) else real(p))
    assert s.main(w.swap_argv()) == s.EXIT_IO
    monkeypatch.setattr(markers.os.path, "lexists", real)
    assert (w.assets / ("CvGameCoreDLL.dll" + placement.PART_SUFFIX)).read_text() == "not ours"
    assert w.pair() == FORK
    assert json.loads(w.ledger_path().read_text())["state"] == "partial"  # recorded, so `uninstall` refuses until swap-back
    assert s.main(w.back_argv()) == s.EXIT_OK and not w.ledger_path().exists()
    assert (w.assets / ("CvGameCoreDLL.dll" + placement.PART_SUFFIX)).read_text() == "not ours"


def test_swap_back_can_finish_after_a_run_stopped_between_the_record_and_the_ledger(w):
    assert s.main(w.swap_argv()) == s.EXIT_OK
    (backup,) = w.backups()
    (backup / "swap-record.json").write_text("{}")  # what the stopped run left
    assert s.main(w.back_argv()) == s.EXIT_OK
    assert w.pair() == FORK and not w.ledger_path().exists()
    assert json.loads((backup / "swap-record.json").read_text())["state"] == "restored"


def test_a_garbled_swap_ledger_is_an_error_that_blocks_everything_else(w, capsys):
    w.work.mkdir()
    w.ledger_path().write_text("{not json")
    assert s.main(w.swap_argv()) == s.EXIT_IO
    assert s.main(["uninstall", "--work-dir", str(w.work), "--ledger", str(w.work / "probe-ledger.json")]) == s.EXIT_IO
    assert w.pair() == FORK
    w.ledger_path().write_text(json.dumps({"kind": "other"}))
    assert s.main(w.back_argv()) == s.EXIT_IO

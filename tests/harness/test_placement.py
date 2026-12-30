"""The ledgered placement library (`harness/placement.py`): what the probe map scripts, `uninstall` and the swap ledger share.

A ledger is written before the first copy and updated before each file; a copy is made through a part file and an exclusive link,
hash-checked, and never over a file the harness did not place; uninstall removes only what the ledger lists with the recorded hash
and leaves a changed file and keeps the ledger. Synthetic folders only.
"""

from __future__ import annotations

import hashlib
import json
import os
import pathlib
import shutil

import pytest

import placement as s  # noqa: E402

SHIM_V = ("version/version.dll",)
SHIM_D = ("d3d9/d3d9.dll",)
LOADER = ("version/version.dll", "civ4ml/")
VLOG = "civ4ml-version-20261129T180000Z-0000001234.log"
LEDGER = "placement-ledger.json"
DLOG = "civ4ml-d3d9-20261129T180000Z-0000001235.log"


def put(path: pathlib.Path, text: str) -> None:
    """Write a file the way the loader does: its civ4ml/ folder is made first."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def log(_m: str) -> None:
    pass


def make_stage(root: pathlib.Path, session: str = "B", big: bool = False) -> pathlib.Path:
    """A synthetic stage: the files and a `MANIFEST.sha256` of `<sha256>  ./<rel>` lines."""
    d = root / f"session-{session}"
    files = {"version/version.dll": b"MZversion" + (b"x" * 200_000 if big else b""), "d3d9/d3d9.dll": b"MZd3d9"}
    if session != "A":
        files.update({"civ4ml/core.dll": b"MZcore", "civ4ml/signatures/exe-steam-53869b61/s2-oracle.sighash": b"w\n"})
    lines = []
    for rel, data in sorted(files.items()):
        (d / rel).parent.mkdir(parents=True, exist_ok=True)
        (d / rel).write_bytes(data)
        lines.append(f"{hashlib.sha256(data).hexdigest()}  ./{rel}")
    (d / "MANIFEST.sha256").write_text("\n".join(lines) + "\n")
    return d


def files_for(stage: pathlib.Path, prefixes) -> list:
    """(sha256, source, destination) for the stage's files under ``prefixes``; a shim folder's file goes to the game folder's top."""
    out = []
    for line in (stage / "MANIFEST.sha256").read_text().splitlines():
        sha, rel = line.split("  ./", 1)
        if any(rel == p or (p.endswith("/") and rel.startswith(p)) for p in prefixes):
            out.append((sha, stage / rel, rel.split("/", 1)[1] if rel.startswith(("version/", "d3d9/")) else rel))
    return out


# ------------------------------------------------------------------------------------ install / uninstall

def game(tmp_path: pathlib.Path) -> pathlib.Path:
    g = tmp_path / "game"
    g.mkdir(exist_ok=True)
    (g / "Civ4BeyondSword.exe").write_bytes(b"MZ")
    return g


def test_install_and_uninstall_round_trip(tmp_path):
    stage, g, ledger = make_stage(tmp_path), game(tmp_path), tmp_path / "work" / LEDGER
    s.install(files_for(stage, LOADER), g, ledger, "B", log)
    assert (g / "version.dll").read_bytes() == b"MZversion" and (g / "civ4ml/core.dll").read_bytes() == b"MZcore"
    data = json.loads(ledger.read_text())
    assert data["dirs"] == ["civ4ml", "civ4ml/signatures", "civ4ml/signatures/exe-steam-53869b61"]
    assert {e["state"] for e in data["files"]} == {"installed"}
    assert not list(g.rglob("*.civml-part*"))
    assert s.uninstall(ledger, log) == s.EXIT_OK
    assert sorted(p.name for p in g.iterdir()) == ["Civ4BeyondSword.exe"]
    assert not ledger.exists()


def test_uninstall_never_touches_the_loaders_logs_or_a_folder_it_did_not_make(tmp_path):
    """The loader's own civ4ml/ folder and its logs are not a placement's: only the folders the ledger lists go, and only when empty."""
    stage, g, ledger = make_stage(tmp_path), game(tmp_path), tmp_path / "work" / LEDGER
    s.install(files_for(stage, SHIM_V), g, ledger, "A", log)
    put(g / "civ4ml" / VLOG, "evidence\n")
    assert s.uninstall(ledger, log) == s.EXIT_OK
    assert (g / "civ4ml" / VLOG).read_text() == "evidence\n" and not (g / "version.dll").exists()


def test_install_refuses_a_file_in_the_way(tmp_path):
    stage, g, ledger = make_stage(tmp_path), game(tmp_path), tmp_path / "work" / LEDGER
    (g / "version.dll").write_bytes(b"someone else's")
    with pytest.raises(s.HarnessError) as exc:
        s.install(files_for(stage, SHIM_V), g, ledger, "A", log)
    assert exc.value.code == s.EXIT_REFUSED and "version.dll" in str(exc.value)
    assert not ledger.exists() and (g / "version.dll").read_bytes() == b"someone else's"


def test_install_refuses_an_existing_loader_folder_or_symlink(tmp_path):
    stage, g, ledger = make_stage(tmp_path), game(tmp_path), tmp_path / "work" / LEDGER
    (g / "civ4ml").symlink_to(tmp_path / "nowhere")
    with pytest.raises(s.HarnessError):
        s.install(files_for(stage, LOADER), g, ledger, "B", log)
    assert not ledger.exists()


def test_install_refuses_when_a_ledger_exists(tmp_path):
    stage, g, ledger = make_stage(tmp_path), game(tmp_path), tmp_path / "work" / LEDGER
    ledger.parent.mkdir()
    ledger.write_text("{}")
    with pytest.raises(s.HarnessError) as exc:
        s.install(files_for(stage, SHIM_V), g, ledger, "A", log)
    assert "uninstall" in str(exc.value) and not (g / "version.dll").exists()


def test_install_refuses_a_staged_file_that_does_not_match(tmp_path):
    stage, g, ledger = make_stage(tmp_path), game(tmp_path), tmp_path / "work" / LEDGER
    (stage / "version/version.dll").write_bytes(b"tampered")
    with pytest.raises(s.HarnessError):
        s.install(files_for(stage, SHIM_V), g, ledger, "A", log)
    assert not ledger.exists() and not (g / "version.dll").exists()


def test_m1_a_copy_that_fails_part_way_is_removed_by_uninstall(tmp_path, monkeypatch):
    """M1 (repro_partial): ENOSPC after 1000 bytes. The partial file must not stay in the game folder."""
    stage, g, ledger = make_stage(tmp_path, "A", big=True), game(tmp_path), tmp_path / "work" / LEDGER

    def failing(src, dst, length=0):
        dst.write(src.read(1000))
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(s.shutil, "copyfileobj", failing)
    with pytest.raises(OSError):
        s.install(files_for(stage, SHIM_V), g, ledger, "A", log)
    monkeypatch.setattr(s.shutil, "copyfileobj", shutil.copyfileobj)
    assert not (g / "version.dll").exists()  # the final name is never a partial file
    assert json.loads(ledger.read_text())["files"][0]["state"] == "creating"
    assert s.uninstall(ledger, log) == s.EXIT_OK
    assert sorted(p.name for p in g.iterdir()) == ["Civ4BeyondSword.exe"] and not ledger.exists()


def test_m1_a_copy_whose_hash_is_wrong_is_removed_by_uninstall(tmp_path, monkeypatch):
    """The copy finishes but its bytes are wrong (EIO, bad media). The earlier test restored the real hash function
    before uninstalling, so the file matched again and the defect was hidden; this one keeps the bad bytes."""
    stage, g, ledger = make_stage(tmp_path, "A"), game(tmp_path), tmp_path / "work" / LEDGER

    def corrupting(src, dst, length=0):
        dst.write(b"MZ-corrupted")

    monkeypatch.setattr(s.shutil, "copyfileobj", corrupting)
    with pytest.raises(s.HarnessError):
        s.install(files_for(stage, SHIM_V), g, ledger, "A", log)
    monkeypatch.setattr(s.shutil, "copyfileobj", shutil.copyfileobj)
    assert not (g / "version.dll").exists()
    assert s.uninstall(ledger, log) == s.EXIT_OK
    assert sorted(p.name for p in g.iterdir()) == ["Civ4BeyondSword.exe"]


def test_m1_crash_after_the_rename_before_the_ledger_update(tmp_path):
    """The final file exists, matching, but the ledger still says creating: it is ours and is removed."""
    stage, g, ledger = make_stage(tmp_path, "A"), game(tmp_path), tmp_path / "work" / LEDGER
    s.install(files_for(stage, SHIM_V), g, ledger, "A", log)
    data = json.loads(ledger.read_text())
    data["files"][0]["state"] = "creating"
    ledger.write_text(json.dumps(data))
    assert s.uninstall(ledger, log) == s.EXIT_OK and not (g / "version.dll").exists()


def test_m1_a_creating_entry_never_removes_someone_elses_file(tmp_path):
    stage, g, ledger = make_stage(tmp_path, "A"), game(tmp_path), tmp_path / "work" / LEDGER
    s.install(files_for(stage, SHIM_V), g, ledger, "A", log)
    data = json.loads(ledger.read_text())
    data["files"][0]["state"] = "creating"
    ledger.write_text(json.dumps(data))
    (g / "version.dll").unlink()
    (g / "version.dll").write_bytes(b"the owner's own")  # appeared later: not the bytes we wrote
    assert s.uninstall(ledger, log) == s.EXIT_LEFTOVER and (g / "version.dll").read_bytes() == b"the owner's own"


def test_m7_a_file_appearing_after_the_check_is_never_overwritten(tmp_path, monkeypatch):
    stage, g, ledger = make_stage(tmp_path, "A"), game(tmp_path), tmp_path / "work" / LEDGER
    real_link = os.link

    def racing_link(src, dst, **kw):
        pathlib.Path(dst).write_bytes(b"appeared meanwhile")
        return real_link(src, dst, **kw)

    monkeypatch.setattr(s.os, "link", racing_link)
    with pytest.raises(s.HarnessError) as exc:
        s.install(files_for(stage, SHIM_V), g, ledger, "A", log)
    assert exc.value.code == s.EXIT_REFUSED
    assert (g / "version.dll").read_bytes() == b"appeared meanwhile"
    monkeypatch.setattr(s.os, "link", real_link)
    assert s.uninstall(ledger, log) == s.EXIT_LEFTOVER  # the stranger's file is left, and said so
    assert (g / "version.dll").read_bytes() == b"appeared meanwhile" and not list(g.glob("*.civml-part*"))


def test_uninstall_leaves_a_changed_file_and_keeps_the_ledger(tmp_path):
    stage, g, ledger = make_stage(tmp_path), game(tmp_path), tmp_path / "work" / LEDGER
    s.install(files_for(stage, LOADER), g, ledger, "B", log)
    (g / "civ4ml/core.dll").write_bytes(b"replaced by someone")
    (g / "civ4ml/civ4ml.ini").write_text("[loader]\nenabled=false\n")  # not ours: left alone
    msgs: list[str] = []
    assert s.uninstall(ledger, msgs.append) == s.EXIT_LEFTOVER
    assert (g / "civ4ml/core.dll").read_bytes() == b"replaced by someone" and not (g / "version.dll").exists()
    assert (g / "civ4ml/civ4ml.ini").exists()
    data = json.loads(ledger.read_text())
    assert [e["path"] for e in data["files"]] == ["civ4ml/core.dll"] and data["state"] == "partial"
    assert any("LEFT civ4ml/core.dll" in m for m in msgs)


def test_uninstall_writes_the_final_state_before_the_ledger_goes(tmp_path, monkeypatch):
    stage, g, ledger = make_stage(tmp_path), game(tmp_path), tmp_path / "work" / LEDGER
    s.install(files_for(stage, LOADER), g, ledger, "B", log)
    assert json.loads(ledger.read_text())["state"] == "installed"
    seen: list[tuple[str, int]] = []
    real_write = s._write_ledger

    def spy(path, data, create=False):
        seen.append((data["state"], len(data["files"])))
        real_write(path, data, create)

    monkeypatch.setattr(s, "_write_ledger", spy)
    assert s.uninstall(ledger, log) == s.EXIT_OK and not ledger.exists()
    assert seen[0][0] == "uninstalling" and seen[-1] == ("uninstalled", 0)


def test_uninstall_stopped_part_way_leaves_a_ledger_that_is_not_installed(tmp_path, monkeypatch):
    stage, g, ledger = make_stage(tmp_path), game(tmp_path), tmp_path / "work" / LEDGER
    s.install(files_for(stage, LOADER), g, ledger, "B", log)
    real_unlink = pathlib.Path.unlink

    def failing_unlink(self, *a, **kw):
        if self.name == "core.dll":
            raise OSError("fake: removal stopped")
        return real_unlink(self, *a, **kw)

    monkeypatch.setattr(pathlib.Path, "unlink", failing_unlink)
    with pytest.raises(OSError):
        s.uninstall(ledger, log)
    monkeypatch.setattr(pathlib.Path, "unlink", real_unlink)
    assert json.loads(ledger.read_text())["state"] == "uninstalling"
    assert s.uninstall(ledger, log) == s.EXIT_OK and not ledger.exists()   # and a second run finishes the job


def test_uninstall_without_a_ledger(tmp_path):
    assert s.uninstall(tmp_path / "absent.json", log) == s.EXIT_OK


def test_log_files_only_takes_harness_logs(tmp_path):
    g = game(tmp_path)
    put(g / "civ4ml" / VLOG, "x")
    (g / "other.log").write_text("x")
    (g / "civ4ml" / "civ4ml-link.log").symlink_to(g / "other.log")
    put(g / "civ4ml" / DLOG, "x")
    put(g / "civ4ml" / "notes.txt", "x")
    put(g / "civ4ml-version.log", "x")  # the old spike location, beside the shim: nothing reads it any more
    assert sorted(str(p.relative_to(g)) for p in s.log_files(g)) == [f"civ4ml/{DLOG}", f"civ4ml/{VLOG}"]


def test_log_files_ignores_a_loader_folder_that_is_a_symlink(tmp_path):
    g = game(tmp_path)
    put(tmp_path / "elsewhere" / VLOG, "x")
    (g / "civ4ml").symlink_to(tmp_path / "elsewhere")
    assert s.log_files(g) == []


# ---- R1-1: a .civml-part this tool did not create is never deleted

def test_r1_1_install_refuses_a_part_file_it_did_not_create(tmp_path):
    stage, g, ledger = make_stage(tmp_path, "A"), game(tmp_path), tmp_path / "work" / LEDGER
    (g / "version.dll.civml-part").write_bytes(b"left by someone")
    with pytest.raises(s.HarnessError) as exc:
        s.install(files_for(stage, SHIM_V), g, ledger, "A", log)
    assert exc.value.code == s.EXIT_REFUSED and "civml-part" in str(exc.value)
    assert not ledger.exists() and (g / "version.dll.civml-part").read_bytes() == b"left by someone"


def test_r1_1_uninstall_never_deletes_a_part_file_it_did_not_create(tmp_path):
    """repro_part_name: the exclusive create failed, so the part file was never ours."""
    stage, g, ledger = make_stage(tmp_path, "A"), game(tmp_path), tmp_path / "work" / LEDGER
    s.install(files_for(stage, SHIM_V), g, ledger, "A", log)
    data = json.loads(ledger.read_text())
    data["files"][0].update(state="creating", tmp_created=False)  # the crash came before the exclusive create
    ledger.write_text(json.dumps(data))
    (g / "version.dll.civml-part").write_bytes(b"someone else's")
    s.uninstall(ledger, log)
    assert (g / "version.dll.civml-part").read_bytes() == b"someone else's"
    assert not (g / "version.dll").exists()  # our own file still goes


def _foreign_ledger(tmp_path):
    """Another session's installed shim and its ledger text, as it would appear in work/ between a preflight and an
    install. Returns (the shim, a function that writes the ledger)."""
    foreign_dir = tmp_path / "foreign-game"
    foreign_dir.mkdir()
    shim = foreign_dir / "shim.dll"
    shim.write_bytes(b"another session's installed shim")
    ledger = tmp_path / "work" / LEDGER

    def write():
        ledger.parent.mkdir(parents=True, exist_ok=True)
        ledger.write_text(json.dumps({"schema": 2, "game_dir": str(foreign_dir), "target": "steam",
                                      "state": "installed", "dirs": [],
                                      "files": [{"path": "shim.dll", "state": "installed",
                                                 "sha256": hashlib.sha256(shim.read_bytes()).hexdigest()}]}))
    return shim, write


def test_p3_a_ledger_install_created_is_ours_and_a_stranger_is_not(tmp_path):
    stage, g, ledger = make_stage(tmp_path, "A"), game(tmp_path), tmp_path / "work" / LEDGER
    assert not s.ledger_is_ours(ledger)
    s.install(files_for(stage, SHIM_V), g, ledger, "A", log)
    assert s.ledger_is_ours(ledger) and json.loads(ledger.read_text())["owner"] == s.RUN_OWNER
    data = json.loads(ledger.read_text())
    data["owner"] = "someone else"
    ledger.write_text(json.dumps(data))
    assert not s.ledger_is_ours(ledger)
    ledger.write_text(json.dumps(data | {"owner": s.RUN_OWNER}))
    assert s.uninstall(ledger, log) == s.EXIT_OK and not s.ledger_is_ours(ledger)  # removed: no longer registered


def test_p3_install_never_replaces_a_ledger_that_appears_at_the_first_write(tmp_path, monkeypatch):
    stage, g, ledger = make_stage(tmp_path, "A"), game(tmp_path), tmp_path / "work" / LEDGER
    real_exists = pathlib.Path.exists
    ledger.parent.mkdir(parents=True)
    ledger.write_text("another session's ledger")
    # the check at the top of install() saw no ledger (the race); the exclusive create must still refuse
    monkeypatch.setattr(pathlib.Path, "exists", lambda self: False if self == ledger else real_exists(self))
    with pytest.raises(s.HarnessError) as exc:
        s.install(files_for(stage, SHIM_V), g, ledger, "A", log)
    assert exc.value.code == s.EXIT_REFUSED and ledger.read_text() == "another session's ledger"
    assert not s.ledger_is_ours(ledger)


def test_p2_uninstall_never_removes_a_file_that_was_there_with_identical_bytes(tmp_path, monkeypatch):
    game_d = tmp_path / "game"
    game_d.mkdir()
    srcdir = tmp_path / "stage"
    srcdir.mkdir()
    payload = b"identical bytes"
    src = srcdir / "x.dll"
    src.write_bytes(payload)
    sha = hashlib.sha256(payload).hexdigest()
    ledger = tmp_path / "work" / LEDGER
    real_link = os.link

    def racing_link(a, b, *k, **kw):
        pathlib.Path(b).write_bytes(payload)  # another party places the very same bytes under the real name
        return real_link(a, b, *k, **kw)      # raises FileExistsError, as install() expects

    monkeypatch.setattr(s.os, "link", racing_link)
    with pytest.raises(s.HarnessError, match="appeared in the game folder"):
        s.install([(sha, src, "x.dll")], game_d, ledger, "t", lambda m: None)
    monkeypatch.setattr(s.os, "link", real_link)
    assert json.loads(ledger.read_text())["files"][0]["state"] == "preexisting"
    msgs: list[str] = []
    assert s.uninstall(ledger, msgs.append) == s.EXIT_LEFTOVER
    assert (game_d / "x.dll").read_bytes() == payload, "uninstall removed a file this tool never placed"
    assert any("LEFT x.dll" in m for m in msgs)

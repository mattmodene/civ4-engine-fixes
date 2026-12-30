"""``harness/pak_trace.py``, ``civ4-test spike pak-maps`` (docs/pak-mapping-trace-tooling-design.md sections 2.1, 2.3 and 6).

Everything runs on the fake process table with a fake manager status; the watch runs on an injected clock and sleep, so no test waits
and none reads the real table. Addresses, paths and values are invented.
"""

from __future__ import annotations

import fcntl
import json
import math
import os
import pathlib
import time
import tracemalloc

import pytest
from fake_proc import BOOT_EPOCH, GAME_EXE, _entry, record_own_game

import common
import launch as L
import launch_hold
import manager as mgr
import pak_trace as pt
import profile_run as pr
import recovery
import row_census
import run_lock
import run_record

PID = 4242
MIB = 1024 * 1024
EXE = "/games/civ/Civ4BeyondSword.exe"
ROOT = "/games/civ/Assets"
ARCHIVES = ("Art0.FPK", "UNIT.FPK", "Art_Extra.fpk")
GUARD_INI = "[CONFIG]\nDisablePAKMemoryMapping = 1\nAutoSaveInterval = 0\nHidePythonExceptions = 1\n"
OWNER_INI = "[CONFIG]\nDisablePAKMemoryMapping = 0\nAutoSaveInterval = 4\nHidePythonExceptions = 0\n"


def line(start: int, size: int, path: str = "", inode: int = 0, offset: int = 0, perms: str = "r-xp", dev: str = "08:01") -> str:
    return f"{start:08x}-{start + size:08x} {perms} {offset:08x} {dev} {inode}                          {path}\n"


EXE_LINE = line(0x400000, 0x1000, EXE, inode=5)


def archive(n: int, name: str, size: int = 8192, **kw) -> str:
    return line(0x10000000 + n * MIB, size, f"{ROOT}/{name}", inode=100 + n, **kw)


class Env:
    def __init__(self, tmp: pathlib.Path, proc, monkeypatch) -> None:
        self.tmp, self.proc, self.monkeypatch = tmp, proc, monkeypatch
        self.run_dir = (tmp / "run").resolve()
        self.run_dir.mkdir()
        self.docs = tmp / "docs"
        self.docs.mkdir()
        self.ini = self.docs / "CivilizationIV.ini"
        self.bak = self.docs / "CivilizationIV.ini.bak"
        self.ini.write_text(OWNER_INI)
        self.run = pr.Run(self.run_dir, "20261214-000000-aaaa", "test-20261214-000000-aaaa",
                          pr.Target("steam", tmp / "game", False), tmp / "root", manager_bin="/fake/manager", manager_sha256="0" * 64)
        self.run.save()
        run_lock.acquire(self.run.root, self.run.run_id, self.run_dir)
        self.manager_calls = 0
        monkeypatch.setattr(pr, "run_manager", lambda *a, **k: object())
        monkeypatch.setattr(pr, "status_of", self._status)

    def _status(self, _client, _target) -> mgr.InstallStatus:
        self.manager_calls += 1
        return mgr.InstallStatus({"install": {"docs_dir": str(self.docs)}})

    @property
    def out(self) -> pathlib.Path:
        return self.run_dir / "pak-maps"

    def files(self) -> list[str]:
        return sorted(p.name for p in self.out.iterdir() if p.name != pt.WATCH_LOCK) if self.out.is_dir() else []

    def game(self, maps: str | None = None, pid: int = PID, **record) -> None:
        self.proc.running(pid)
        self.proc.maps(pid, maps if maps is not None else EXE_LINE + archive(1, "Art0.FPK"))
        record_own_game(self.run_dir, pid, **record)

    def snap(self, label: str = "f1-game", sleep=lambda _s: None) -> int:
        return pt.main(["pak-maps", "--run-dir", str(self.run_dir), "--label", label], sleep=sleep)

    def doc(self, name: str = "f1-game.json") -> dict:
        return json.loads((self.out / name).read_text())


@pytest.fixture
def env(tmp_path, fake_proc, monkeypatch) -> Env:
    return Env(tmp_path, fake_proc, monkeypatch)


def refused(capsys, word: str) -> str:
    err = capsys.readouterr().err
    # the detector warns of an unreadable table on lines of its own
    assert [x.split(": ")[1] for x in err.splitlines() if x.startswith("pak-maps: ")] == [word], err
    assert "Traceback" not in err
    return err


# ------------------------------------------------------------------------------------------------ pak-maps: what is read


def test_six_archives_one_of_them_in_three_separate_segments(env, capsys):
    names = ["A.FPK", "B.FPK", "C.FPK", "D.FPK", "E.FPK", "F.FPK"]
    maps = EXE_LINE + "".join(archive(n, name, size=0x3000) for n, name in enumerate(names[:5]))
    maps += line(0x20000000, 0x1000, f"{ROOT}/F.FPK", inode=200) + line(0x30000000, 0x2000, f"{ROOT}/F.FPK", inode=200, offset=0x1000)
    maps += line(0x40000000, 0x4000, f"{ROOT}/F.FPK", inode=200, offset=0x3000)
    env.game(maps)
    assert env.snap() == 0
    doc = env.doc()
    assert [a["name"] for a in doc["archives"]] == names
    assert [a["bytes"] for a in doc["archives"]] == [0x3000] * 5 + [0x7000]
    last = doc["archives"][-1]
    assert (last["views"], len(last["segments"])) == (1, 3)
    assert (doc["schema"], doc["version"], doc["pid"], doc["pid_start"], doc["run_id"]) == ("civ4-pak-maps", 1, PID, "1", env.run.run_id)
    assert (env.out / "f1-game.maps.txt").read_text() == maps
    out = capsys.readouterr().out
    assert out.startswith(f"pak-maps: label=f1-game archives=6 bytes={0x3000 * 5 + 0x7000} below4g=")
    assert "names=A.FPK:12288," in out and out.count("\n") == 1


def test_names_paths_identities_and_permissions(env):
    real = env.tmp / "with space's" / "Real.fpk"
    real.parent.mkdir()
    real.write_bytes(b"x" * 100)
    maps = EXE_LINE
    maps += line(0x10000000, 0x1000, f"{ROOT}/lower.fpk", inode=1) + line(0x11000000, 0x1000, f"{ROOT}/MiXed.Fpk", inode=2)
    maps += line(0x12000000, 0x1000, str(real), inode=real.stat().st_ino)
    maps += line(0x13000000, 0x1000, "/elsewhere/Gone.FPK (deleted)", inode=4, perms="r--p")
    maps += line(0x14000000, 0x1000, f"{ROOT}/Linked.FPK", inode=6) + line(0x15000000, 0x1000, "/elsewhere/Other.FPK", inode=6, offset=0x1000)
    maps += line(0x16000000, 0x1000, f"{ROOT}/Same.FPK", inode=7) + line(0x17000000, 0x1000, "/elsewhere/Same.FPK", inode=8)
    env.game(maps)
    assert env.snap() == 0
    got = {(a["name"], a["inode"]): a for a in env.doc()["archives"]}
    assert set(got) == {("lower.fpk", 1), ("MiXed.Fpk", 2), ("Real.fpk", real.stat().st_ino), ("Gone.FPK", 4), ("Linked.FPK", 6),
                        ("Same.FPK", 7), ("Same.FPK", 8)}
    assert got[("Gone.FPK", 4)]["deleted"] and got[("Gone.FPK", 4)]["segments"][0]["perms"] == "r--p"
    assert got[("Real.fpk", real.stat().st_ino)]["file_bytes"] == 100 and got[("lower.fpk", 1)]["file_bytes"] is None
    assert got[("MiXed.Fpk", 2)]["name_key"] == "mixed.fpk"
    assert (got[("Linked.FPK", 6)]["bytes"], got[("Linked.FPK", 6)]["views"]) == (0x2000, 1)


def test_non_archives_large_files_and_the_address_space_sums(env):
    maps = EXE_LINE
    maps += line(0x10000000, 0x1000, f"{ROOT}/x.fpk.bak", inode=1) + line(0x11000000, 0x1000, f"{ROOT}/fpk.dat", inode=2)
    maps += line(0x12000000, 0x1000)
    maps += line(0x20000000, 16 * MIB, f"{ROOT}/big.dll", inode=3)
    maps += line(0xFFFF0000, 0x20000, "", perms="rw-p") + line(0x200000000, 0x10000, "", perms="rw-p") + line(0x50000000, 0x3000, perms="---p")
    env.game(maps)
    (env.proc.root / str(PID) / "status").write_text("Name:\tg\nVmSize:\t  200 kB\nVmPeak:\t  300 kB\n")
    assert env.snap() == 0
    doc = env.doc()
    assert doc["archives"] == []
    assert doc["other_large"] == [{"name": "big.dll", "bytes": 16 * MIB}]
    accessible = 0x1000 * 4 + 16 * MIB + 0x10000
    assert doc["memory"] == {"below_4g_bytes": accessible + 0x3000, "below_4g_accessible_bytes": accessible, "vm_size_kb": 200,
                             "vm_peak_kb": 300, "vm_rss_kb": None}


def test_ini_and_bak_values_with_mixed_case_keys_and_absences(env, capsys):
    env.ini.write_text("[GAME]\nAutoSaveInterval = 9\n[config]\ndisablePAKMemoryMapping=1\n; quickstart = 1\n")
    env.game()
    assert env.snap() == 0
    doc = env.doc()
    assert doc["ini"]["config"] == {"disablepakmemorymapping": "1", "autosaveinterval": None, "hidepythonexceptions": None, "quickstart": None}
    assert doc["ini"]["present"] and doc["ini"]["inode"] == env.ini.stat().st_ino and len(doc["ini"]["sha256"]) == 64
    assert doc["ini_bak"]["present"] is False and doc["ini_bak"]["sha256"] is None
    assert "ini_flag=1 bak_flag=null bak_is_launch=no" in capsys.readouterr().out
    env.ini.unlink()
    assert env.snap("f1-game-b") == 0
    assert env.doc("f1-game-b.json")["ini"]["present"] is False


def _edited_then_launched(env: Env, text: str = GUARD_INI) -> float:
    env.ini.write_text(text)
    os.utime(env.ini, (time.time() - 100, time.time() - 100))
    launched = time.time()
    time.sleep(0.05)        # the kernel stamps ctime from a coarse clock
    return launched


@pytest.mark.parametrize("case", ["renamed-after-launch", "old-bak", "without-the-guard-edits"])
def test_bak_is_launch(env, capsys, case):
    launched = _edited_then_launched(env, OWNER_INI if case == "without-the-guard-edits" else GUARD_INI)
    if case == "old-bak":
        os.rename(env.ini, env.bak)
        time.sleep(0.05)
        launched = time.time()
    else:
        os.rename(env.ini, env.bak)
    env.game(launched=launched)
    assert env.snap() == 0
    assert env.doc()["ini_bak"]["mtime_ns"] < launched * 1e9
    want = "yes" if case == "renamed-after-launch" else "no"
    assert f"bak_is_launch={want}" in capsys.readouterr().out


# ------------------------------------------------------------------------------------------------ pak-maps: refusals


def _no_game(env):
    record_own_game(env.run_dir)


def _lingering(env):
    record_own_game(env.run_dir)
    env.proc.lingering()


def _waiting(env):
    run_record.begin_launch(env.run_dir, os.getpid(), 1.0)
    env.proc.running(PID)


def _no_record(env):
    env.proc.running(PID)


def _other_pid(env):
    record_own_game(env.run_dir)
    env.proc.running(PID + 1)


def _other_start(env):
    record_own_game(env.run_dir)
    env.proc.running(PID, start="2")


def _two_games(env):
    env.game()
    env.proc.running(PID + 1)


def _unreadable(env):
    env.game()
    env.proc.unreadable()


def _other_lock(env):
    env.game()
    run_lock.release(env.run.root, env.run.run_id)
    run_lock.acquire(env.run.root, "20261215-000000-bbbb", env.tmp / "other")


def _no_run_folder(env):
    env.game()
    (env.run_dir / "run.json").unlink()


@pytest.mark.parametrize("setup, word", [
    (_no_game, "no-game"), (_lingering, "lingering"), (_waiting, "launch-not-finished"), (_no_record, "not-own-game"),
    (_other_pid, "not-own-game"), (_other_start, "not-own-game"), (_two_games, "not-own-game"), (_unreadable, "not-own-game"),
    (_other_lock, "not-our-run"), (_no_run_folder, "not-our-run")])
def test_refusals_write_nothing(env, capsys, setup, word):
    setup(env)
    assert env.snap() == 4
    err = refused(capsys, word)
    assert env.files() == []
    if word == "not-own-game":
        assert "civ4-test profile restore" in err


@pytest.mark.parametrize("suffix", [".maps.txt", ".json", ".maps.unstable.txt", ".watch.json"])
@pytest.mark.parametrize("watch", [False, True])
def test_an_existing_label_is_refused_and_not_touched(env, capsys, suffix, watch):
    env.game()
    env.out.mkdir()
    (env.out / f"f1-game{suffix}").write_text("kept")
    args = ["pak-maps", "--run-dir", str(env.run_dir), "--label", "f1-game"] + (["--watch"] if watch else [])
    assert pt.main(args) == 4
    refused(capsys, "exists")
    assert env.files() == [f"f1-game{suffix}"] and (env.out / f"f1-game{suffix}").read_text() == "kept"


@pytest.mark.parametrize("error, code, said", [
    (pr.RunError("the manager is gone", 6), 6, "the manager is gone"),
    (launch_hold.Stop("no documents folder"), 4, "no documents folder"),
    (mgr.ManagerError("status failed", "usage"), 4, "status failed")])
def test_a_manager_failure_is_a_word_and_a_code(env, capsys, error, code, said):
    env.game()

    def fail(*_a, **_kw):
        raise error

    env.monkeypatch.setattr(pr, "status_of", fail)
    assert env.snap() == code
    assert said in refused(capsys, "manager")
    assert env.files() == []


def test_a_status_without_a_documents_folder_is_refused(env, capsys):
    env.game()
    env.monkeypatch.setattr(pr, "status_of", lambda *_a: mgr.InstallStatus({"install": {}}))
    assert env.snap() == 4
    refused(capsys, "manager")


def test_a_game_that_ended_between_the_detector_and_the_standing(env, capsys):
    env.game()
    env.monkeypatch.setattr(pt.own_game, "standing", lambda *_a: pt.own_game.Standing(pt.own_game.NO_GAME, "it ended"))
    assert env.snap() == 4
    refused(capsys, "no-game")


@pytest.mark.parametrize("args", [["--label", "Bad_Label"], ["--label", ""], ["--label", "a", "--appear-timeout", "5"], []])
def test_usage(env, args):
    assert pt.main(["pak-maps", "--run-dir", str(env.run_dir), *args]) == 2
    assert env.files() == []


# ------------------------------------------------------------------------------------------------ pak-maps: reading


@pytest.mark.parametrize("maps", ["", archive(1, "Art0.FPK"), EXE_LINE + archive(1, "Art0.FPK")[:-1], EXE_LINE + "garbage\n"],
                         ids=["empty", "no-exe", "truncated", "unparseable"])
def test_a_bad_maps_read_writes_nothing(env, capsys, maps):
    env.game(maps)
    pauses = []
    assert env.snap(sleep=pauses.append) == 5
    refused(capsys, "read-failed")
    assert env.files() == [] and pauses == [1.0] * 4


def test_an_unreadable_maps(env, capsys):
    env.game()
    (env.proc.root / str(PID) / "maps").unlink()
    assert env.snap() == 5
    refused(capsys, "read-failed")


def _before_each_read(env: Env, act) -> list[int]:
    """``act(n)`` runs before the n-th read of maps."""
    real, calls = pt.read_maps, []

    def read(pid):
        calls.append(pid)
        act(len(calls))
        return real(pid)

    env.monkeypatch.setattr(pt, "read_maps", read)
    return calls


def test_archive_lines_that_never_agree_are_unstable_and_the_last_read_is_kept(env, capsys):
    env.game()
    calls = _before_each_read(env, lambda n: env.proc.maps(PID, EXE_LINE + archive(n, "Art0.FPK")))
    assert env.snap() == 5
    refused(capsys, "unstable")
    assert len(calls) == 10
    assert env.files() == ["f1-game.maps.unstable.txt"]
    assert (env.out / "f1-game.maps.unstable.txt").read_text() == EXE_LINE + archive(10, "Art0.FPK")


def test_a_pair_that_agrees_after_a_disagreement_is_taken(env):
    env.game()
    _before_each_read(env, lambda n: env.proc.maps(PID, EXE_LINE + archive(min(n, 3), "Art0.FPK")))
    assert env.snap() == 0
    assert env.doc()["archives"][0]["inode"] == 103


@pytest.mark.parametrize("change", ["replaced", "ended"])
def test_a_game_that_changes_during_the_read(env, capsys, change):
    env.game()

    def act(n):
        if n == 2:
            env.proc.gone(PID)
            if change == "replaced":
                env.proc.running(PID, start="2")
                env.proc.maps(PID, EXE_LINE)

    _before_each_read(env, act)
    assert env.snap() == 4
    refused(capsys, "game-changed")
    assert env.files() == []


# ------------------------------------------------------------------------------------------------ --watch


HZ = os.sysconf("SC_CLK_TCK")


class Watch:
    """A clock and a sleep that move only when told; hooks run before the n-th scan and around the n-th maps sample."""

    def __init__(self, env: Env) -> None:
        self.env = env
        self.t0 = self.now = float(math.ceil(time.time()))
        self.timed: list[tuple[float, object]] = []
        self.after: dict[int, object] = {}
        self.before: dict[int, object] = {}
        self.scans: dict[int, object] = {}
        self.ctimes: dict[int, int] = {}
        self.times: list[float] = []     # the time of each sample, in order
        self.views: dict[str, int] = {}
        self.scan_count = 0
        self.launched = 0.0
        real_read, real_games = pt.read_maps, common.games_up

        def read(pid):
            self.times.append(self.now)
            n = len(self.times)
            self._run(self.before.get(n))
            try:
                return real_read(pid)
            finally:
                self._run(self.after.get(n))

        def games(*a):
            self.scan_count += 1
            self._run(self.scans.get(self.scan_count))
            return real_games(*a)

        env.monkeypatch.setattr(pt, "read_maps", read)
        env.monkeypatch.setattr(common, "games_up", games)
        env.monkeypatch.setattr(pt, "_ctime_ns", lambda st: self.ctimes.get(st.st_ino, st.st_ctime_ns))

    @staticmethod
    def _run(hook) -> None:
        if hook is not None:
            hook()

    def clock(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds
        for item in [i for i in self.timed if i[0] <= self.now]:
            self.timed.remove(item)
            item[1]()

    def at(self, offset: float, act) -> None:
        self.timed.append((self.t0 + offset, act))

    def stamp(self, path: pathlib.Path) -> None:
        ns = int(self.now * 1e9)
        self.ctimes[path.stat().st_ino] = ns
        os.utime(path, ns=(ns, ns))

    def write_ini(self, text: str) -> None:
        """A new file, as the guard and the game write it."""
        part = self.env.docs / "part"
        part.write_text(text)
        part.replace(self.env.ini)
        self.stamp(self.env.ini)

    def rename_ini(self) -> None:
        mtime = self.env.ini.stat().st_mtime_ns
        os.rename(self.env.ini, self.env.bak)
        self.stamp(self.env.bak)
        os.utime(self.env.bak, ns=(mtime, mtime))

    def set_views(self, *names: str) -> None:
        for name in names:
            self.views.setdefault(name, len(self.views))
        self.env.proc.maps(PID, EXE_LINE + "".join(archive(self.views[n], n) for n in names))

    def launch(self, *views: str, record: bool = True) -> None:
        self.ticks = str(int((self.now - BOOT_EPOCH) * HZ))
        self.env.proc.running(PID, start=self.ticks)
        self.set_views(*views)
        self.launched = self.now
        if record:
            record_own_game(self.env.run_dir, PID, self.ticks, launched=self.now)

    def end(self) -> None:
        self.env.proc.gone(PID)

    def main(self, label: str = "f1-watch", *extra: str) -> int:
        return pt.main(["pak-maps", "--run-dir", str(self.env.run_dir), "--label", label, "--watch", *extra], clock=self.clock, sleep=self.sleep)

    def doc(self) -> dict:
        return self.env.doc("f1-watch.watch.json")


@pytest.fixture
def w(env) -> Watch:
    return Watch(env)


def _guarded_launch(w: Watch, *views: str, at: float = 2.0, **kw) -> None:
    w.at(at - 1.0, lambda: w.write_ini(GUARD_INI))
    w.at(at, lambda: w.launch(*views, **kw))


def test_the_order_of_each_view_against_the_rename_and_the_new_ini(w, env, capsys):
    _guarded_launch(w, "A.FPK")
    w.after[5] = lambda: (w.rename_ini(), w.set_views("A.FPK", "D.FPK"))     # D first seen within 0.1 s of the rename
    w.after[10] = lambda: w.set_views("A.FPK", "D.FPK", "B.FPK")
    w.after[15] = lambda: w.write_ini("")                                    # an empty new ini does not count
    w.after[16] = lambda: (w.write_ini(OWNER_INI), w.set_views("A.FPK", "D.FPK", "B.FPK", "E.FPK"))
    w.after[20] = lambda: w.set_views("A.FPK", "D.FPK", "B.FPK", "E.FPK", "C.FPK")
    w.after[25] = lambda: w.set_views("D.FPK", "B.FPK", "E.FPK", "C.FPK")    # A disappears
    w.after[30] = w.end
    assert w.main() == 0
    doc = w.doc()
    t = lambda n: w.times[n - 1]                                             # noqa: E731
    assert {o["name"]: o["order"] for o in doc["order"]} == {
        "A.FPK": "before-rename", "D.FPK": "before-rename", "B.FPK": "between", "E.FPK": "between", "C.FPK": "after-write"}
    assert doc["bak_inode_is_start"] is True
    assert doc["ini_renamed_epoch"] == pytest.approx(t(5), abs=1e-3)
    assert doc["ini_written_epoch"] == pytest.approx(t(16), abs=1e-3)
    assert doc["ini_at_start"]["config"]["autosaveinterval"] == "0"
    events = {e["name"]: e for e in doc["archive_events"]}
    assert events["A.FPK"]["last_absent"] is None and events["A.FPK"]["first_seen"] == t(1)
    assert events["A.FPK"]["last_seen"] == t(25)
    assert (events["B.FPK"]["last_absent"], events["B.FPK"]["first_seen"]) == (t(10), t(11))
    assert any(c["file"] == "ini" and not c["present"] for c in doc["ini_changes"])
    assert (doc["pid"], doc["pid_start"], doc["samples_total"]) == (PID, w.ticks, len(w.times) - 1)     # the last read found the game gone
    assert (doc["schema"], doc["version"]) == ("civ4-pak-watch", 1)
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "pak-maps: watching label=f1-watch"
    assert out[1].startswith(f"pak-maps: watch label=f1-watch samples={len(w.times) - 1} archives=5 bak_inode_is_start=yes order=A.FPK:before-rename,")


def test_no_rename_and_no_new_ini(w):
    _guarded_launch(w, "A.FPK")
    w.after[5] = lambda: w.set_views("A.FPK", "B.FPK")
    w.after[10] = w.end
    assert w.main() == 0
    doc = w.doc()
    assert (doc["bak_inode_is_start"], doc["ini_renamed_epoch"], doc["ini_written_epoch"]) == (None, None, None)
    assert [o["order"] for o in doc["order"]] == ["before-rename", "before-rename"]


def test_a_bak_that_is_another_file(w, env):
    _guarded_launch(w, "A.FPK")

    def other_bak():
        env.bak.write_text(OWNER_INI)
        w.stamp(env.bak)

    w.after[5] = other_bak
    w.after[10] = w.end
    assert w.main() == 0
    assert w.doc()["bak_inode_is_start"] is False and w.doc()["ini_renamed_epoch"] is None


def test_without_the_guard_edits_at_the_first_sample_the_inode_test_is_null(w):
    w.at(2.0, lambda: w.launch("A.FPK"))
    w.after[5] = w.rename_ini
    w.after[10] = w.end
    assert w.main() == 0
    assert (w.doc()["ini_at_start"], w.doc()["bak_inode_is_start"], w.doc()["ini_written_epoch"]) == (None, None, None)


def test_a_game_already_up(w, env, capsys):
    env.proc.running(PID)
    assert w.main() == 4
    refused(capsys, "game-already-up")
    assert env.files() == [] and env.manager_calls == 0


def test_a_lingering_launcher_at_the_start(w, env, capsys):
    env.proc.lingering()
    assert w.main() == 4
    refused(capsys, "game-already-up")


def test_the_ready_line_comes_after_the_manager_call_and_before_the_first_wait(w, env, capsys):
    seen = []
    real = w.sleep

    def sleep(seconds):
        if not seen:
            seen.append((env.manager_calls, capsys.readouterr().out))
        real(seconds)

    w.sleep = sleep
    assert w.main("f1-watch", "--appear-timeout", "3") == 4
    assert seen == [(1, "pak-maps: watching label=f1-watch\n")]
    refused(capsys, "no-game")


@pytest.mark.parametrize("state", ["failed", "refused"])
def test_a_launch_that_failed_ends_the_wait(w, env, capsys, state):
    def launch():
        entry = run_record.begin_launch(env.run_dir, os.getpid(), w.now)
        run_record.update_launch(env.run_dir, entry, ("asked",), state=state)

    w.at(3.0, launch)
    assert w.main() == 4
    assert "failed or was refused" in refused(capsys, "no-game")
    assert w.now - w.t0 < 10 and env.files() == []


def test_a_launch_that_failed_before_the_watch_does_not_end_it(w, env, capsys):
    entry = run_record.begin_launch(env.run_dir, os.getpid(), w.t0 - 100)
    run_record.update_launch(env.run_dir, entry, ("asked",), state="failed")
    assert w.main("f1-watch", "--appear-timeout", "7") == 4
    assert "within 7 s" in refused(capsys, "no-game")


def test_unreadable_scans_are_counted_and_end_nothing(w, env):
    _guarded_launch(w, "A.FPK")
    aside = env.tmp / "table-aside"
    w.scans[5] = lambda: env.proc.root.rename(aside)
    w.scans[7] = lambda: aside.rename(env.proc.root)
    w.scans[10] = w.end
    assert w.main() == 0
    doc = w.doc()
    assert doc["scans_unreadable"] == 2 and doc["samples_skipped"] > 0 and doc["samples_total"] > 0


def test_a_record_that_is_proven_only_after_the_game_has_gone(w, env):
    _guarded_launch(w, "A.FPK", record=False)
    w.after[2] = lambda: (run_record.begin_launch(env.run_dir, os.getpid(), w.now),
                          run_record.record_game(env.run_dir, PID, w.ticks, os.getpid(), w.now))

    def end():
        w.end()
        from fake_proc import mark_proven

        w.at(w.now - w.t0 + 3, lambda: mark_proven(env.run_dir))

    w.after[10] = end
    assert w.main() == 0
    assert env.files() == ["f1-watch.watch.json"]


def test_a_record_that_is_never_finished_writes_nothing_after_a_minute(w, env, capsys):
    _guarded_launch(w, "A.FPK", record=False)
    ended = []
    w.after[10] = lambda: (ended.append(w.now), w.end())
    assert w.main() == 4
    refused(capsys, "not-own-game")
    assert env.files() == [] and 60 <= w.now - ended[0] < 63


@pytest.mark.parametrize("case", ["unproven", "another-game"])
def test_an_unproven_or_different_recorded_game_writes_nothing(w, env, capsys, case):
    _guarded_launch(w, "A.FPK", record=False)

    def record():
        start = w.ticks
        pid = PID if case == "unproven" else PID + 1
        entry = run_record.begin_launch(env.run_dir, os.getpid(), w.now)
        run_record.record_game(env.run_dir, pid, start, os.getpid(), w.now)
        if case == "unproven":
            run_record.update_launch(env.run_dir, entry, ("seen",), origin="unknown", origin_why="not this launch's")
        else:
            from fake_proc import mark_proven

            mark_proven(env.run_dir)

    w.after[2] = record
    w.after[10] = w.end
    assert w.main() == 4
    refused(capsys, "not-own-game")
    assert env.files() == []


def test_the_lock_lost_during_the_watch(w, env, capsys):
    _guarded_launch(w, "A.FPK")
    w.after[5] = lambda: run_lock.release(env.run.root, env.run.run_id)
    w.after[10] = w.end
    assert w.main() == 4
    refused(capsys, "not-our-run")
    assert env.files() == []


def test_one_double_sighting_is_counted(w, env):
    _guarded_launch(w, "A.FPK")
    w.scans[6] = lambda: env.proc.running(PID + 1)
    w.scans[7] = lambda: env.proc.gone(PID + 1)
    w.scans[10] = w.end
    assert w.main() == 0
    assert w.doc()["double_sightings"] == 1


def test_two_double_sightings_in_a_row_discard_everything(w, env, capsys):
    _guarded_launch(w, "A.FPK")
    w.scans[6] = lambda: env.proc.running(PID + 1)
    assert w.main() == 4
    assert "two scans in a row" in refused(capsys, "not-own-game")
    assert env.files() == []


def test_a_game_that_ended_before_the_first_sample(w, env, capsys):
    _guarded_launch(w, "A.FPK")
    w.before[1] = w.end
    assert w.main() == 4
    refused(capsys, "no-sample")
    assert env.files() == []


def test_a_partial_maps_sample_is_skipped_and_counted(w, env):
    _guarded_launch(w, "A.FPK")
    w.before[3] = lambda: env.proc.maps(PID, EXE_LINE[:-1])
    w.after[3] = lambda: w.set_views("A.FPK")
    w.after[10] = w.end
    assert w.main() == 0
    doc = w.doc()
    assert (doc["samples_skipped"], doc["samples_total"]) == (1, len(w.times) - 2)


def test_a_second_watch_is_refused_while_the_first_lives(w, env, capsys):
    second = []
    _guarded_launch(w, "A.FPK")
    w.after[3] = lambda: second.append(pt.main(["pak-maps", "--run-dir", str(env.run_dir), "--label", "other", "--watch"]))
    w.after[5] = w.end
    assert w.main() == 0
    assert second == [4] and "pak-maps: watch-running: " in capsys.readouterr().err
    with open(env.out / pt.WATCH_LOCK, "a+b") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)      # free again once the first has ended


def test_delay_gaps_and_the_slow_rate_after_the_startup(w):
    def jump(seconds):
        w.now += seconds

    _guarded_launch(w, "A.FPK")
    w.after[5] = lambda: jump(1.5)
    w.after[650] = lambda: jump(5.0)
    w.after[655] = w.end
    assert w.main() == 0
    doc = w.doc()
    assert doc["first_sample_delay"] == pytest.approx(w.times[0] - doc["process_start_epoch"])
    assert 0 <= doc["first_sample_delay"] <= 1.0
    assert doc["longest_gap_startup"] == pytest.approx(1.5, abs=1e-6)
    assert doc["longest_gap_later"] == pytest.approx(5.0, abs=1e-6)
    assert w.times[-1] - w.times[-2] == pytest.approx(2.0)


@pytest.mark.parametrize("error, code", [(pr.RunError("broken manager", 6), 6), (launch_hold.Stop("no docs folder"), 4)])
def test_a_manager_failure_ends_the_watch_before_the_ready_line(w, env, capsys, error, code):
    def fail(*_a, **_kw):
        raise error

    env.monkeypatch.setattr(pr, "status_of", fail)
    assert w.main() == code
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err.startswith("pak-maps: manager: ")


def test_an_interrupt_writes_nothing(w, env):
    _guarded_launch(w, "A.FPK")

    def interrupt():
        raise KeyboardInterrupt

    w.after[5] = interrupt
    with pytest.raises(KeyboardInterrupt):
        w.main()
    assert env.files() == []


def test_a_failure_while_publishing_leaves_no_file(w, env, capsys):
    _guarded_launch(w, "A.FPK")
    w.after[5] = w.end

    def fail(*_a):
        raise OSError(28, "No space left on device")

    env.monkeypatch.setattr(row_census.os, "link", fail)
    assert w.main() == 5
    refused(capsys, "write-failed")
    assert env.files() == []


# ------------------------------------------------------------------------------------------------ --watch: rules a verdict rests on


def test_a_bak_that_was_there_before_and_never_changes_leaves_the_inode_test_null(w, env):
    env.bak.write_text(OWNER_INI)
    _guarded_launch(w, "A.FPK")
    w.after[10] = w.end
    assert w.main() == 0
    assert w.doc()["ini_at_start"] is not None and w.doc()["bak_inode_is_start"] is None


def test_the_first_rename_and_the_first_new_ini_are_kept(w, env):
    _guarded_launch(w, "A.FPK")
    w.after[5] = w.rename_ini
    w.after[10] = lambda: w.write_ini(OWNER_INI)
    w.after[20] = lambda: (w.stamp(env.bak), w.write_ini(OWNER_INI + "; later\n"))
    w.after[30] = w.end
    assert w.main() == 0
    doc = w.doc()
    assert doc["ini_renamed_epoch"] == pytest.approx(w.times[4], abs=1e-3)
    assert doc["ini_written_epoch"] == pytest.approx(w.times[9], abs=1e-3)


def test_one_double_sighting_and_later_another_are_not_two_in_a_row(w, env):
    _guarded_launch(w, "A.FPK")
    for n, act in ((6, env.proc.running), (7, env.proc.gone), (9, env.proc.running), (10, env.proc.gone)):
        w.scans[n] = lambda act=act: act(PID + 1)
    w.scans[13] = w.end
    assert w.main() == 0
    assert w.doc()["double_sightings"] == 2


def test_a_process_that_started_before_the_watch_is_not_its_game(w, env, capsys):
    w.at(2.0, lambda: env.proc.running(PID, start=str(int((w.t0 - 100 - BOOT_EPOCH) * HZ))))
    w.at(20.0, w.end)     # a watch that took the process would end here and fail below, not wait for ever
    assert w.main("f1-watch", "--appear-timeout", "7") == 4
    assert "within 7 s" in refused(capsys, "no-game")


@pytest.mark.parametrize("how", ["same-pid-another-process", "a-zombie"])
def test_a_scan_that_no_longer_lists_the_game_ends_the_watch_at_once(w, env, how):
    _guarded_launch(w, "A.FPK")
    seen = []

    def change():
        seen.append(len(w.times))
        if how == "a-zombie":
            _entry(env.proc.root, PID, GAME_EXE, [], ppid=1, start=w.ticks, state="Z")
        else:
            env.proc.gone(PID)
            env.proc.running(PID, start=str(int(w.ticks) + 1))
            env.proc.maps(PID, EXE_LINE)

    w.scans[10] = change
    w.scans[20] = w.end
    assert w.main() == 0
    assert len(w.times) == seen[0]     # no sample is read after that scan


def test_a_record_of_another_process_with_the_same_pid_writes_nothing(w, env, capsys):
    _guarded_launch(w, "A.FPK", record=False)
    w.after[2] = lambda: record_own_game(env.run_dir, PID, str(int(w.ticks) + 1), launched=w.now)
    w.after[10] = w.end
    assert w.main() == 4
    refused(capsys, "not-own-game")
    assert env.files() == []


# ------------------------------------------------------------------------------------------------ pak-maps: the same game throughout


def test_archive_reads_that_differ_only_elsewhere_agree(env):
    env.game()
    _before_each_read(env, lambda n: env.proc.maps(PID, EXE_LINE + archive(1, "Art0.FPK") + line(0x60000000 + n * MIB, 0x1000)))
    assert env.snap() == 0


@pytest.mark.parametrize("when", ["maps", "ini"])
def test_another_process_under_the_same_pid_with_its_own_record_is_game_changed(env, capsys, when):
    env.game()

    def replace():
        env.proc.gone(PID)
        env.proc.running(PID, start="2")
        env.proc.maps(PID, EXE_LINE)
        record_own_game(env.run_dir, PID, "2")

    if when == "maps":
        _before_each_read(env, lambda n: n == 2 and replace())
    else:           # after maps was read, while the ini files are: only the last check sees it
        real, done = pt.ini_record, []

        def read(path):
            if not done:
                done.append(True)
                replace()
            return real(path)

        env.monkeypatch.setattr(pt, "ini_record", read)
    assert env.snap() == 4
    refused(capsys, "game-changed")
    assert env.files() == []


# ------------------------------------------------------------------------------------------------ the ini restore onto a missing file


def test_atomic_write_onto_a_missing_target(tmp_path):
    source, target = tmp_path / "source", tmp_path / "target"
    source.write_text("s")
    source.chmod(0o640)
    common.atomic_write(target, b"data", mode_from=source)
    assert target.read_bytes() == b"data" and target.stat().st_mode & 0o777 == 0o640
    target.chmod(0o600)
    common.atomic_write(target, b"more", mode_from=source)     # a target that is there keeps its own mode
    assert target.stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize("mode_from", [None, "missing"])
def test_atomic_write_onto_a_missing_target_without_a_source_raises(tmp_path, mode_from):
    with pytest.raises(FileNotFoundError):
        common.atomic_write(tmp_path / "target", b"data", mode_from=None if mode_from is None else tmp_path / mode_from)
    assert list(tmp_path.iterdir()) == []


def test_the_ini_guard_restores_an_ini_the_game_left_absent(tmp_path):
    ini = tmp_path / "CivilizationIV.ini"
    ini.write_text(OWNER_INI)
    ini.chmod(0o640)
    with L.IniGuard(ini, lambda _m: None) as guard:
        guard.write(GUARD_INI.encode())
        ini.unlink()
    assert ini.read_text() == OWNER_INI and ini.stat().st_mode & 0o777 == 0o640
    assert [p.name for p in tmp_path.iterdir()] == [ini.name]


def test_restore_ini_restores_an_ini_the_game_left_absent(tmp_path):
    ini, run_dir = tmp_path / "CivilizationIV.ini", tmp_path / "run"
    run_dir.mkdir()
    backup = tmp_path / f"{ini.name}.bak-20261214-000000-{recovery.INI_TAG}"
    backup.write_text(OWNER_INI)
    backup.chmod(0o640)
    recovery.record_ini_backup(run_dir, backup)
    said = []
    assert launch_hold.restore_ini(ini, run_dir, True, lambda: False, said.append) == 0, said
    assert ini.read_text() == OWNER_INI and ini.stat().st_mode & 0o777 == 0o640 and not backup.exists()


# ================================================================================================= pak-log
# Log lines in the forms of the format probe (tests/pak-probe/), recorded under GE-Proton11-11 and GE-Proton11-14, with invented
# paths, handles and addresses.

FIXTURES = pathlib.Path(__file__).parent / "fixtures" / "pak-log"
DOCS = "users\\steamuser\\Documents\\My Games\\Beyond the Sword"
INI_WIN = f"C:\\{DOCS}\\CivilizationIV.ini"
GAME_WIN = "C:\\game\\Assets"
CHANNELS = "-all,+timestamp,+pid,+tid,+loaddll,+file,+virtual,+server"
HEADER = f"Effective WINEDEBUG: {CHANNELS}"
GAME, TID = 0x20, 0x24
BASE_A, BASE_B = 0x10000000, 0x11000000
MAP_ARGS = "process=0xffffffff addr=(nil) off=0 size=0x0 alloc_type=0x0 access=0x2"


class Log:
    def __init__(self, header: str | None = HEADER, exe: bool = True) -> None:
        self.lines = [] if header is None else [header]
        self.next_handle = 0x10
        if exe:
            self.client("loaddll", "build_module", 'Loaded L"C:\\\\game\\\\Civ4BeyondSword.exe" at 00400000: native')

    def client(self, channel: str, function: str, args: str, pid: int = GAME, tid: int = TID) -> None:
        self.lines.append(f"100.000:{pid:04x}:{tid:04x}:trace:{channel}:{function} {args}")

    def server(self, text: str, tid: int = TID) -> None:
        self.lines.append(f"{tid:04x}: {text}")

    def handle(self) -> int:
        self.next_handle += 4
        return self.next_handle

    def open_entry(self, path: str, root: str = "(nil)", pid: int = GAME, tid: int = TID) -> None:
        name = path if root != "(nil)" else "\\??\\" + path
        escaped = name.replace("\\", "\\\\")
        self.client("file", "NtCreateFile", f'handle=0x1000 access=80100080 name=L"{escaped}" objattr=00000040 root={root} sec=(nil) '
                    "io=0x2000 alloc_size=(nil) attr=00000080 sharing=00000001 disp=1 options=00000060 ea=(nil).0x00000000", pid, tid)

    def open_result(self, handle: int, tid: int = TID) -> None:
        self.server(f"create_file() = 0 {{ handle={handle:04x} }}", tid)

    def open(self, path: str, root: str = "(nil)", pid: int = GAME, tid: int = TID) -> int:
        handle = self.handle()
        self.open_entry(path, root, pid, tid)
        self.open_result(handle, tid)
        return handle

    def read(self, handle: int, pid: int = GAME, tid: int = TID) -> None:
        self.client("file", "NtReadFile", f"(0x{handle:x},(nil),(nil),(nil),0x3000,0x4000,0x00000040,(nil),(nil))", pid, tid)

    def section(self, file_handle: int, pid: int = GAME, tid: int = TID) -> int:
        handle = self.handle()
        self.client("file", "CreateFileW", f"returning {file_handle:08X}", pid, tid)
        self.server("create_mapping( access=000f0005, flags=08000000, file_access=00000001, size=00000000, "
                    f'file_handle={file_handle:04x}, objattr={{rootdir=0000,attributes=00000080,sd={{}},name=L""}} )', tid)
        self.server(f"create_mapping() = 0 {{ handle={handle:04x} }}", tid)
        return handle

    def view(self, section: int, base: int, size: int = MIB, pid: int = GAME, tid: int = TID) -> None:
        self.client("virtual", "NtMapViewOfSection", f"handle=0x{section:x} {MAP_ARGS}", pid, tid)
        self.client("virtual", "virtual_map_section", f"handle=0x{section:x} size={size:x} offset=0", pid, tid)
        self.server(f"map_view( mapping={section:04x}, access=00000004, base={base:08x}, size={size:08x}, start=00000000 )", tid)
        self.server("map_view() = 0", tid)
        self.client("virtual", "dump_view", f"View: 0x{base:x} - 0x{base + size - 1:x} c-r-- (file)", pid, tid)
        self.client("virtual", "dump_view", f"      0x{base:x} - 0x{base + size - 1:x} c-r--", pid, tid)
        self.client("virtual", "virtual_map_section", "status 0.", pid, tid)

    def archive(self, name: str, base: int, size: int = MIB, pid: int = GAME, tid: int = TID) -> tuple[int, int]:
        fh = self.open(f"{GAME_WIN}\\{name}", pid=pid, tid=tid)
        section = self.section(fh, pid, tid)
        self.view(section, base, size, pid, tid)
        return fh, section

    def unmap(self, base: int, tid: int = TID) -> None:
        self.server(f"unmap_view( base={base:08x} )", tid)
        self.server("unmap_view() = 0", tid)

    def close(self, handle: int, tid: int = TID) -> None:
        self.server(f"close_handle( handle={handle:04x} )", tid)
        self.server("close_handle() = 0", tid)


def snap(*archives: tuple[str, int]) -> dict:
    return {"schema": pt.SCHEMA, "version": pt.VERSION,
            "archives": [{"name": name, "segments": [{"start": base, "end": base + MIB, "perms": "r-xp", "offset": 0}]}
                         for name, base in archives]}


TWO = (("Art0.FPK", BASE_A), ("UNIT.FPK", BASE_B))


class Prefix:
    """A prefix with the edited ini, and the two files pak-log takes besides it."""

    def __init__(self, tmp: pathlib.Path) -> None:
        self.tmp = tmp
        self.root = tmp / "pfx"
        folder = self.root / "drive_c" / pathlib.Path(*DOCS.split("\\"))
        folder.mkdir(parents=True)
        self.ini = folder / "CivilizationIV.ini"
        self.ini.write_text(GUARD_INI)
        self.runs = 0
        self.out = tmp / "out.json"

    def run(self, log: Log | pathlib.Path, maps: dict | pathlib.Path | None = None) -> tuple[int, dict]:
        if isinstance(log, Log):
            (self.tmp / "steam.log").write_text("\n".join(log.lines) + "\n")
            log = self.tmp / "steam.log"
        if not isinstance(maps, pathlib.Path):
            (self.tmp / "maps.json").write_text(json.dumps(snap(*TWO) if maps is None else maps))
            maps = self.tmp / "maps.json"
        self.runs += 1
        self.out = self.tmp / f"out-{self.runs}.json"      # pak-log never writes over a file
        code = pt.main(["pak-log", "--log", str(log), "--maps", str(maps), "--ini-path", str(self.ini), "--out", str(self.out)])
        return code, json.loads(self.out.read_text()) if self.out.exists() else {}


@pytest.fixture
def prefix(tmp_path) -> Prefix:
    return Prefix(tmp_path)


def ordered(ini_first: tuple[bool, bool]) -> Log:
    """A log in which each of the two archives maps after (True) or before (False) the ini's open."""
    log = Log()
    for (name, base), after in zip(TWO, ini_first):
        if not after:
            log.archive(name, base)
    log.read(log.open(INI_WIN))
    for (name, base), after in zip(TWO, ini_first):
        if after:
            log.archive(name, base)
    return log


def test_log_committed_pair(prefix, capsys):
    code, doc = prefix.run(FIXTURES / "ini-first.log.txt", FIXTURES / "ini-first.maps.json")
    assert (code, doc["ini_open"], doc["order"], doc["incomplete"]) == (0, "edited", "ini-first", [])
    assert (doc["schema"], doc["version"], doc["game_pid"]) == ("civ4-pak-log", 1, GAME)
    assert [(a["name"], a["persists"]) for a in doc["archives"]] == [("Art0.FPK", True), ("UNIT.FPK", True)]
    assert doc["ini_first_read"] and doc["archives"][0]["open_args"] and doc["archives"][0]["section_args"]
    assert "pak-log: ini_open=edited order=ini-first archives=2" in capsys.readouterr().out


@pytest.mark.parametrize(("after", "order"), [((True, True), "ini-first"), ((False, False), "maps-first"), ((False, True), "mixed")])
def test_log_order(prefix, after, order):
    code, doc = prefix.run(ordered(after))
    assert (code, doc["order"], doc["ini_open"]) == (0, order, "edited")


def test_log_no_views(prefix):
    log = Log()
    log.open(INI_WIN)
    code, doc = prefix.run(log, snap())
    assert (code, doc["order"], doc["views"]) == (0, "no-views", [])


def test_log_ini_edited_through_a_link_and_without_regard_to_case(prefix):
    user = prefix.root / "drive_c" / "users" / "steamuser"
    (user / "My Documents").symlink_to(user / "Documents")
    log = Log()
    log.open("c:\\USERS\\steamuser\\my documents\\My Games\\Beyond the Sword\\civilizationiv.ini")
    assert prefix.run(log, snap())[1]["ini_open"] == "edited"


def test_log_ini_on_another_drive(prefix):
    (prefix.root / "dosdevices").mkdir()
    (prefix.root / "dosdevices" / "z:").symlink_to(prefix.root / "drive_c")
    log = Log()
    log.open("Z:\\" + DOCS + "\\CivilizationIV.ini")
    assert prefix.run(log, snap())[1]["ini_open"] == "edited"


def test_log_ini_other_file(prefix):
    other = prefix.root / "drive_c" / "other"
    other.mkdir()
    (other / "CivilizationIV.ini").write_text("x")
    log = Log()
    log.open("C:\\other\\CivilizationIV.ini")
    log.archive("Art0.FPK", BASE_A)
    code, doc = prefix.run(log, snap(("Art0.FPK", BASE_A)))
    assert (code, doc["ini_open"], doc["order"], doc["ini_opens"][0]["resolved"]) == (0, "other-file", None, "other-file")


@pytest.mark.parametrize(("path", "root"), [
    ("CivilizationIV.ini", "0x1c"),            # relative
    ("C:\\x\\CIVILI~1.INI", "(nil)"),          # the short form Windows makes
    ("C:\\x\\CIVI~JKY.INI", "(nil)"),          # the short form Wine makes
    ("C:\\missing\\CivilizationIV.ini", "(nil)"),
])
def test_log_ini_unresolved(prefix, path, root):
    log = Log()
    log.open(path, root)
    code, doc = prefix.run(log, snap())
    assert (code, doc["ini_open"], doc["order"]) == (1, "unresolved", "incomplete")


def test_log_no_ini_open(prefix):
    code, doc = prefix.run(Log(), snap())
    assert (code, doc["ini_open"], doc["order"]) == (1, "none", "incomplete")


def test_log_a_failed_open_is_no_open(prefix):
    log = Log()
    log.open_entry(INI_WIN)
    log.server("create_file() = OBJECT_NAME_NOT_FOUND { handle=0000 }")
    assert prefix.run(log, snap())[1]["ini_open"] == "none"


def test_log_handle_reused_after_close(prefix):
    log = Log()
    log.open(INI_WIN)
    fh, section = log.archive("Art0.FPK", BASE_A)
    log.close(section)
    log.close(fh)
    log.next_handle = fh - 4
    log.archive("UNIT.FPK", BASE_B)
    code, doc = prefix.run(log)
    assert (code, doc["link_conflict"]) == (0, [])
    assert [a["name"] for a in doc["archives"]] == ["Art0.FPK", "UNIT.FPK"]


def test_log_interleaved_threads(prefix):
    log = Log()
    log.open(INI_WIN)
    a, b = log.handle(), log.handle()
    log.open_entry(f"{GAME_WIN}\\Art0.FPK", tid=TID)
    log.open_entry(f"{GAME_WIN}\\UNIT.FPK", tid=0x30)
    log.open_result(b, tid=0x30)
    log.open_result(a, tid=TID)
    sa = log.section(a, tid=TID)
    sb = log.section(b, tid=0x30)
    log.view(sb, BASE_B, tid=0x30)
    log.view(sa, BASE_A, tid=TID)
    code, doc = prefix.run(log)
    assert (code, doc["link_conflict"], doc["order"]) == (0, [], "ini-first")


def test_log_another_process_at_the_same_address_is_ignored(prefix):
    log = ordered((True, True))
    log.archive("Other.fpk", BASE_A, pid=0x60, tid=0x64)
    log.open("C:\\other\\CivilizationIV.ini", pid=0x60, tid=0x64)
    code, doc = prefix.run(log)
    assert (code, doc["ini_open"], len(doc["views"])) == (0, "edited", 2)
    assert [o["pid"] for o in doc["ini_opens"]] == [GAME, 0x60]


def test_log_game_pid_from_the_snapshot_addresses_without_the_exe_line(prefix):
    log = Log(exe=False)
    log.open(INI_WIN)
    log.archive("Art0.FPK", BASE_A)
    log.archive("UNIT.FPK", BASE_B)
    assert prefix.run(log)[1]["game_pid"] == GAME


def test_log_the_last_view_at_a_base_wins(prefix):
    log = Log()
    log.archive("Art0.FPK", BASE_A)
    log.unmap(BASE_A)
    log.open(INI_WIN)
    log.archive("Art0.FPK", BASE_A)
    code, doc = prefix.run(log, snap(("Art0.FPK", BASE_A)))
    assert (code, doc["order"]) == (0, "ini-first")
    assert [(v["persists"], v["unmap_line"] is not None) for v in doc["views"]] == [(False, True), (True, False)]


def test_log_a_view_unmapped_before_the_snapshot_decides_when_it_is_the_only_one(prefix):
    log = Log()
    log.archive("Extra.fpk", 0x12000000)
    log.unmap(0x12000000)
    log.open(INI_WIN)
    log.archive("Art0.FPK", BASE_A)
    code, doc = prefix.run(log, snap(("Art0.FPK", BASE_A)))
    assert (code, doc["order"]) == (0, "mixed")
    extra = next(a for a in doc["archives"] if a["name"] == "Extra.fpk")
    view = next(v for v in doc["views"] if v["archive"] == "Extra.fpk")
    assert extra["persists"] is False and extra["deciding_view_line"] == view["view_line"] and view["unmap_line"]


def test_log_a_large_view_tied_to_no_file(prefix):
    log = ordered((True, True))
    log.view(0x900, 0x20000000, 16 * MIB)     # a section the log never showed being made
    log.view(0x904, 0x30000000, MIB)          # small: not listed
    code, doc = prefix.run(log)
    assert (code, doc["order"], doc["views_untied"]) == (1, "incomplete", 1)
    assert [v["archive"] for v in doc["views"]].count(None) == 1


def _no_header() -> Log:
    log = ordered((True, True))
    del log.lines[0]
    return log


def _no_server_channel() -> Log:
    log = ordered((True, True))
    log.lines[0] = "Effective WINEDEBUG: -all,+timestamp,+pid,+tid,+loaddll,+file,+virtual"
    return log


def _base_without_view() -> Log:
    log = Log()
    log.open(INI_WIN)
    log.archive("Art0.FPK", BASE_A)
    return log


def _link_conflict() -> Log:
    log = Log()
    log.open(INI_WIN)
    log.archive("Art0.FPK", BASE_A)
    log.archive("Art0.FPK", BASE_B)
    return log


def _section_without_view() -> Log:
    log = ordered((True, True))
    log.section(log.open(f"{GAME_WIN}\\Extra.fpk"))
    return log


def _maps_first_after_an_unread_line() -> Log:
    log = ordered((False, False))
    log.lines.insert(1, "0024:torn CivilizationIV.ini")
    return log


def _maps_first_with_an_unresolved_open() -> Log:
    log = ordered((False, False))
    log.open("CivilizationIV.ini", root="0x1c")
    return log


@pytest.mark.parametrize(("make", "cause"), [
    (_no_header, "no header"),
    (_no_server_channel, "no header"),
    (_base_without_view, "a base of the snapshot has no view"),
    (_link_conflict, "link_conflict"),
    (_section_without_view, "a section on an archive has no view"),
    (_maps_first_after_an_unread_line, "maps-first"),
    (_maps_first_with_an_unresolved_open, "maps-first"),
])
def test_log_incomplete_causes(prefix, make, cause):
    code, doc = prefix.run(make())
    assert (code, doc["order"]) == (1, "incomplete")
    assert any(cause in c for c in doc["incomplete"]), doc["incomplete"]


def test_log_unparsed_lines_are_counted_and_the_relevant_ones_kept(prefix):
    log = ordered((True, True))
    log.lines += ["wine: a plain line", "torn x.FPK line"] + ["torn civili~1 line"] * 300
    code, doc = prefix.run(log)
    assert (code, doc["unparsed"]) == (0, 302)          # the header is not one of them
    assert len(doc["unparsed_relevant"]) == 200 and doc["unparsed_relevant"][0]["text"] == "torn x.FPK line"


def test_log_refusals(prefix, capsys, tmp_path):
    assert prefix.run(ordered((True, True)))[0] == 0
    log, maps, ini = str(prefix.tmp / "steam.log"), str(prefix.tmp / "maps.json"), str(prefix.ini)

    def call(out, **kw) -> int:
        given = {"log": log, "maps": maps, "ini-path": ini, **kw}
        return pt.main(["pak-log", *(x for k, v in given.items() for x in (f"--{k}", v)), *(["--out", str(out)] if out else [])])

    before = prefix.out.read_bytes()
    assert call(prefix.out) == 5 and prefix.out.read_bytes() == before
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    assert call(repo / "o.json") == 2 and not (repo / "o.json").exists()
    assert call(None) == 2
    loose = tmp_path / "loose.ini"
    loose.write_text("x")
    assert call(tmp_path / "o1.json", log=str(tmp_path / "absent.log")) == 5
    assert call(tmp_path / "o2.json", maps=ini) == 5
    assert call(tmp_path / "o3.json", **{"ini-path": str(loose)}) == 5
    assert not list(tmp_path.glob("o?.json"))
    assert "Traceback" not in capsys.readouterr().err


def test_log_a_million_lines_are_streamed(prefix):
    log = ordered((True, True))
    path = prefix.tmp / "big.log"
    with path.open("w") as fh:
        fh.write("\n".join(log.lines) + "\n")
        for n in range(1_000_000):
            fh.write(f"100.000:0020:0024:trace:file:NtReadFile (0x{n % 512:x},(nil),(nil),(nil),0x3000,0x4000,0x00000040,(nil),(nil))\n")
    tracemalloc.start()
    try:
        code, doc = prefix.run(path)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert peak < 16 * MIB < path.stat().st_size / 4     # streamed: a file read whole would be held whole
    assert (code, doc["order"], doc["unparsed"]) == (0, "ini-first", 0)
    assert doc["lines_total"] == len(log.lines) + 1_000_000


def _views(doc: dict, name: str) -> list[dict]:
    return [v for v in doc["views"] if v["archive"] == name]


def test_log_the_first_unmap_of_a_view_is_kept_and_another_process_does_not_count(prefix):
    log = ordered((True, True))
    log.client("file", "NtReadFile", "(0x999,(nil))", pid=0x60, tid=0x64)     # tells which process tid 0x64 belongs to
    log.unmap(BASE_B, tid=0x64)
    log.unmap(BASE_A)
    first = len(log.lines)     # the reply
    log.unmap(BASE_A)
    doc = prefix.run(log)[1]
    assert _views(doc, "Art0.FPK")[0]["unmap_line"] == first
    assert _views(doc, "UNIT.FPK")[0]["unmap_line"] is None


def test_log_an_unmap_after_another_view_took_the_base_is_not_the_archives(prefix):
    log = ordered((True, True))
    log.archive("Extra.fpk", 0x12000000)
    log.view(log.section(log.open(f"{GAME_WIN}\\other.dat")), 0x12000000)
    log.unmap(0x12000000)
    assert _views(prefix.run(log)[1], "Extra.fpk")[0]["unmap_line"] is None


def test_log_a_closed_handle_ties_nothing(prefix):
    log = ordered((True, True))
    fh = log.open(f"{GAME_WIN}\\Extra.fpk")
    log.close(fh)
    log.view(log.section(fh), 0x20000000, 16 * MIB)     # the same value, now some object the log never showed
    doc = prefix.run(log)[1]
    assert doc["views_untied"] == 1 and not _views(doc, "Extra.fpk")


def test_log_the_same_handle_value_in_two_processes(prefix):
    log = Log()
    log.open(INI_WIN)
    log.next_handle = 0x100
    log.open(f"{GAME_WIN}\\Other.fpk", pid=0x60, tid=0x64)
    log.next_handle = 0x100
    log.archive("Art0.FPK", BASE_A)
    code, doc = prefix.run(log, snap(("Art0.FPK", BASE_A)))
    assert (code, doc["link_conflict"]) == (0, [])


def test_log_another_process_opening_the_ini_first_does_not_decide_the_order(prefix):
    log = Log()
    log.open(INI_WIN, pid=0x60, tid=0x64)
    log.archive("Art0.FPK", BASE_A)
    log.open(INI_WIN)
    assert prefix.run(log, snap(("Art0.FPK", BASE_A)))[1]["order"] == "maps-first"


def test_log_a_mapping_that_failed_is_no_view(prefix):
    log = ordered((True, True))
    log.view(log.section(log.open(f"{GAME_WIN}\\Extra.fpk")), 0x20000000)
    log.lines[-1] = log.lines[-1].replace("status 0.", "status c0000018.")
    code, doc = prefix.run(log)
    assert code == 1 and not _views(doc, "Extra.fpk")


def test_log_the_first_read_of_the_ini_is_kept(prefix):
    log = Log()
    handle = log.open(INI_WIN)
    log.read(handle)
    first = len(log.lines)
    log.read(handle)
    assert prefix.run(log, snap())[1]["ini_first_read"] == first


# ------------------------------------------------------------------------------------------------ pak-log: torn and foreign lines


def test_log_any_line_cut_anywhere_is_read_without_an_error():
    log = ordered((True, True))
    log.client("file", "CreateFileW", 'L"C:\\\\x" GENERIC_READ')
    log.server("init_first_thread( unix_pid=1, unix_tid=1 )")
    log.server("init_first_thread() = 0 { pid=0020, tid=0024 }")
    log.unmap(BASE_A)
    log.close(0x14)
    reader = pt.LogReader({BASE_A, BASE_B})
    for n, whole in enumerate(log.lines):
        for cut in range(len(whole)):
            torn = pt.LogReader({BASE_A, BASE_B})
            for earlier in log.lines[max(0, n - 12):n]:
                torn.feed(earlier)
            torn.feed(whole[:cut])
            for later in log.lines[n + 1:n + 12]:
                torn.feed(later)
        reader.feed(whole)
    assert reader.unparsed == 0


@pytest.mark.parametrize("tail", [
    "trace:file:CreateFileW returning ", "trace:file:CreateFileW returning 0000001z", "trace:file:CreateFileW returning 0000",
    "trace:file:CreateFileW returni", "trace:virtual:virtual_map_section status ", "trace:virtual:virtual_map_section status 0",
    "trace:virtual:virtual_map_section handle=0x3c size=", "trace:virtual:dump_view View: 0x980000 - 0x98ffff c-r-- (fil",
    "trace:virtual:dump_view Vie", "trace:file:NtCreateFile handle=0x1 access=1 name=L\"C:", "trace:file:NtCreateF",
])
def test_log_a_torn_client_line_is_counted(prefix, tail):
    log = ordered((True, True))
    log.lines.append("100.000:0020:0024:" + tail)
    code, doc = prefix.run(log)
    assert (code, doc["unparsed"], doc["order"]) == (0, 1, "ini-first")


@pytest.mark.parametrize("text", ["create_mapping( access=000f0005, flags=08000000, file_ha", "create_mapping() = 0 { handle=00",
                                  "create_file() = 0 { han", "create_file() = ACC", "unmap_view( base=000", "unmap_view() = ",
                                  "close_handle( handle=00", "create_m"])
def test_log_a_torn_server_line_is_counted(prefix, text):
    log = ordered((True, True))
    log.server(text)
    assert prefix.run(log)[1]["unparsed"] == 1


def test_log_a_torn_reply_does_not_lose_the_open(prefix):
    log = Log()
    handle = log.handle()
    log.open_entry(INI_WIN)
    log.server("create_file() = 0 { han")
    log.client("file", "CreateFileW", f"returning {handle:08X}")
    log.open(f"{GAME_WIN}\\x.dat")
    code, doc = prefix.run(log, snap())
    assert (code, doc["ini_open"]) == (0, "edited")


def test_log_a_torn_request_ties_no_section_to_nothing(prefix):
    log = ordered((True, True))
    log.server("create_mapping( access=000f0005, file_ha")
    log.server("create_mapping() = 0 { handle=0900 }")
    log.view(0x900, 0x20000000, 16 * MIB)
    assert prefix.run(log)[1]["views_untied"] == 1


def test_log_a_server_reply_run_into_a_client_line_is_recovered(prefix):
    log = Log()
    handle = log.handle()
    log.open_entry(INI_WIN)
    log.lines.append(f"100.000:0020:0024:trace:file:NtReadFile (0x14,(nil)0024: create_file() = 0 {{ handle={handle:04x} }}")
    log.read(handle)
    code, doc = prefix.run(log, snap())
    assert (code, doc["ini_open"], doc["unparsed"], doc["unparsed_relevant"]) == (0, "edited", 1, [])
    assert doc["ini_first_read"] == len(log.lines)


def test_log_a_client_line_run_into_a_server_line_is_recovered(prefix):
    log = Log()
    log.open_entry(INI_WIN)
    opened = log.lines.pop()
    log.lines.append("0024: create_file() = 0" + opened)
    log.open_result(log.handle())
    code, doc = prefix.run(log, snap())
    assert (code, doc["ini_open"], doc["unparsed"]) == (0, "edited", 1)
    assert [r["text"] for r in doc["unparsed_relevant"]] == ["0024: create_file() = "]     # the digit went with the timestamp


@pytest.mark.parametrize("head, hides", [
    ("100.000:0020:0024:trace:file:NtCreateFile handle=0x1 access=1 name=L\"C:", True),
    ("100.000:0020:0024:trace:file:NtCreateFile handle=0x1 access=1 name=L\"C:\\\\x.dat\" obj", False),
    ("100.000:0020:0024:trace:virtual:virtual_map_section han", True),
    ("100.000:0020:0024:trace:fi", True),
    ("100.000:0020:0024:trace:file:NtReadFile (0x1", False),
])
def test_log_the_cut_piece_of_two_lines_run_together_is_relevant_when_it_could_hide_something(prefix, head, hides):
    log = ordered((True, True))
    log.lines.append(head + "0024: close_handle() = 0")
    doc = prefix.run(log)[1]
    assert (doc["unparsed"], len(doc["unparsed_relevant"])) == (1, int(hides))


def test_log_a_not_found_line_is_a_failed_open(prefix):
    log = ordered((False, False))
    missing = "C:\\gone\\CivilizationIV.ini"
    escaped = ("\\??\\" + missing).replace("\\", "\\\\")
    log.lines.insert(2, f'100.000:0020:0024:warn:file:NtCreateFile L"{escaped}" not found (c0000034)')
    plain = Log()
    plain.open_entry(missing)
    log.lines[2:2] = plain.lines[-1:]
    code, doc = prefix.run(log)
    assert (code, doc["order"], doc["unparsed"], doc["unparsed_relevant"]) == (0, "maps-first", 0, [])
    assert [o["path"] for o in doc["ini_opens"]] == ["\\??\\" + INI_WIN]


def test_log_another_warning_about_the_ini_stays_relevant(prefix):
    log = ordered((True, True))
    log.lines.append('100.000:0020:0024:warn:file:NtCreateFile L"CivilizationIV.ini" not supported')
    assert len(prefix.run(log)[1]["unparsed_relevant"]) == 1


def test_log_a_warning_of_createfile_is_not_a_torn_line(prefix):
    log = ordered((True, True))
    log.lines.append('100.000:0020:0024:warn:file:CreateFileW Unable to create file L"C:\\\\windows" (status c00000ba)')
    assert prefix.run(log)[1]["unparsed"] == 0


def test_log_the_wanted_header_without_a_server_line_is_incomplete(prefix):
    log = ordered((True, True))
    log.lines = [x for x in log.lines if not x.startswith("0024: ")]
    code, doc = prefix.run(log)
    assert code == 1 and "no server reply line" in doc["incomplete"]


def _mixed_with(extra: str, at_start: bool) -> Log:
    log = ordered((False, True))
    more = Log(header=None, exe=False)
    if extra == "unresolved":
        more.open("CivilizationIV.ini", root="0x1c")
    else:
        more.lines = ["torn CivilizationIV.ini line"]
    log.lines[2 if at_start else len(log.lines):2 if at_start else len(log.lines)] = more.lines
    return log


@pytest.mark.parametrize("extra", ["unresolved", "unread"])
def test_log_mixed_is_not_shown_after_a_possibly_missed_open(prefix, extra):
    code, doc = prefix.run(_mixed_with(extra, at_start=True))
    assert (code, doc["order"]) == (1, "incomplete") and any("mixed is not shown" in c for c in doc["incomplete"])
    code, doc = prefix.run(_mixed_with(extra, at_start=False))
    assert (code, doc["order"]) == (0, "mixed")


# ------------------------------------------------------------------------------------------------ pak-log: the edges of the line rules


def _not_found(path: str, after: str = "") -> str:
    name = ("\\??\\" + path).replace("\\", "\\\\")
    return f'100.000:0020:0024:warn:file:NtCreateFile L"{name}" not found (c0000034){after}'


def test_log_no_ini_open_is_its_own_incomplete_cause(prefix):
    log = Log()
    log.open(f"{GAME_WIN}\\x.dat")
    code, doc = prefix.run(log, snap())
    assert (code, doc["incomplete"]) == (1, ["ini_open is none"])


def test_log_a_handle_of_another_width_is_a_torn_line(prefix):
    log = ordered((True, True))
    log.client("file", "CreateFileW", "returning " + "F" * 12)
    assert prefix.run(log)[1]["unparsed"] == 1


def test_log_the_wide_invalid_handle_is_a_failed_open(prefix):
    log = Log()
    log.open(INI_WIN)
    log.open_entry(INI_WIN, pid=0x60, tid=0x64)
    log.client("file", "CreateFileW", "returning " + "F" * 16, pid=0x60, tid=0x64)
    assert [o["pid"] for o in prefix.run(log, snap())[1]["ini_opens"]] == [GAME]


@pytest.mark.parametrize("ending", ["status 0.", "(file)"])
def test_log_a_mapping_line_with_something_after_it_is_torn(prefix, ending):
    log = ordered((True, True))
    last = max(n for n, x in enumerate(log.lines) if x.endswith(ending))
    log.lines[last] += " x"
    code, doc = prefix.run(log)
    assert (code, doc["unparsed"], len(doc["views"])) == (1, 1, 1)


def test_log_a_not_found_line_of_another_path_leaves_the_open(prefix):
    log = Log()
    handle = log.handle()
    log.open_entry(INI_WIN)
    log.lines.append(_not_found("C:\\other\\a.txt"))
    log.open_result(handle)
    doc = prefix.run(log, snap())[1]
    assert (doc["ini_open"], doc["events"]["open"]) == ("edited", 1)


def test_log_a_not_found_line_with_something_after_it_is_not_taken(prefix):
    log = Log()
    log.open(INI_WIN)
    log.lines.append(_not_found("C:\\x\\CivilizationIV.ini", " x"))
    assert len(prefix.run(log, snap())[1]["unparsed_relevant"]) == 1


def test_log_a_failed_open_is_taken_out_of_the_count(prefix):
    log = Log()
    log.open(INI_WIN)
    log.open_entry("C:\\x\\a.txt")
    log.lines.append(_not_found("C:\\x\\a.txt"))
    assert prefix.run(log, snap())[1]["events"]["open"] == 1


@pytest.mark.parametrize("cut, hides", [("crea", True), ("create_m", True), ("map_v", True), ("unmap_v", True),
                                        ("close_h", False), ("get_h", False)])
def test_log_a_server_line_cut_inside_the_request_name(prefix, cut, hides):
    log = ordered((True, True))
    log.server(cut)
    doc = prefix.run(log)[1]
    assert (doc["unparsed"], len(doc["unparsed_relevant"])) == (1, int(hides))

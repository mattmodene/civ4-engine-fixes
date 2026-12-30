"""game_running / game_state against fake /proc trees: the false positives seen on 2026-12-02 and the fail-safe cases.

The detector is the loader's, vendored (vendor/loader/tools/game_process.py); ``common`` re-exports its names. The
loader's own tests (tests/tools/test_game_process.py there) cover the rule in full; these check the re-exports, the
driver-facing behaviour and the 2026-12-02 regression through ``common``."""

from __future__ import annotations

import os
import pathlib

import pytest

import common as C
import game_process as GP



def mk(root: pathlib.Path, pid: int, comm: str, argv: list[str], ppid: int = 1, state: str = "S") -> None:
    d = root / str(pid)
    d.mkdir(parents=True, exist_ok=True)
    (d / "comm").write_text(comm + "\n")
    (d / "cmdline").write_bytes(b"\0".join(a.encode() for a in argv) + (b"\0" if argv else b""))
    (d / "stat").write_text(f"{pid} ({comm}) {state} {ppid} {pid} {pid} 0 -1 4194560 0 0 0 0 0 0 0 0 20 0 1 0 1\n")  # to field 22, the start time the detector re-checks


@pytest.fixture
def proc(tmp_path):
    root = tmp_path / "proc"
    root.mkdir()
    mk(root, 1, "init", ["init"], ppid=0)
    mk(root, os.getpid(), "python3", ["python3", "spike.py", "status"], ppid=500)
    mk(root, 500, "bash", ["bash", "-c", "civ4-test spike status; pgrep -f Civ4BeyondSword.exe"], ppid=1)
    return root


def test_parent_shell_naming_the_exe_is_not_the_game(proc):
    # Reproduces the false positive: the agent's own shell (our parent) carries the exe name in its command line.
    assert GP.game_state(proc).state == C.STATE_ABSENT and not GP.game_running(proc)


def test_unrelated_process_naming_the_exe_is_not_the_game(proc):
    mk(proc, 700, "tail", ["tail", "-f", "/x/Civ4BeyondSword.exe.log"])
    mk(proc, 701, "pgrep", ["pgrep", "-f", "civ4beyondsword"])
    assert not GP.game_running(proc)


def test_zombie_game_is_not_running(proc):
    mk(proc, 800, "Civ4BeyondSword", [], ppid=900, state="Z")  # exited, waiting for its parent to reap it
    assert not GP.game_running(proc)


def test_vanished_process_during_scan_is_ignored(proc):
    (proc / "801").mkdir()  # directory with no files: it exited between listdir and read
    assert not GP.game_running(proc)


@pytest.mark.parametrize("comm,argv", [
    ("Civ4BeyondSword", ["x"]),
    ("wine64-preloader", ["Z:\\g\\Civ4BeyondSword.exe"]),
    ("wine64-preloader", ["/usr/bin/wine64-preloader", "Z:\\g\\Civ4BeyondSword.exe", "mod=x"]),
    ("proc", ["/some/dir/civ4beyondsword.exe"]),
])
def test_real_game_images_are_detected(proc, comm, argv):
    mk(proc, 802, comm, argv, ppid=900)
    st = GP.game_state(proc)
    assert st.state == C.STATE_RUNNING and st.pids == (802,) and GP.game_running(proc)


def test_game_with_no_stat_file_still_counts(proc):
    mk(proc, 803, "Civ4BeyondSword", ["x"])
    (proc / "803" / "stat").unlink()
    assert GP.game_running(proc)


def test_launcher_only_is_a_distinct_lingering_state_that_still_blocks(proc):
    mk(proc, 810, "reaper", ["/steam/reaper", "SteamLaunch", "AppId=8800", "--", "proton", "waitforexitandrun",
                             "/g/Civ4BeyondSword.exe"])
    st = GP.game_state(proc)
    assert st.state == C.STATE_LINGERING and st.pids == (810,)
    assert "shutting down" in st.message and "retry" in st.message
    assert GP.game_running(proc)  # fail-safe: still blocks, but the message says why


def test_image_wins_over_launcher(proc):
    mk(proc, 810, "reaper", ["reaper", "--", "Civ4BeyondSword.exe"])
    mk(proc, 811, "Civ4BeyondSword", ["x"])
    assert GP.game_state(proc).state == C.STATE_RUNNING


@pytest.mark.parametrize("comm,argv", [
    ("steam.exe", ["C:\\windows\\system32\\steam.exe", "Z:\\g\\Civ4BeyondSword.exe"]),
    ("wine64", ["wine64", "c:\\windows\\system32\\steam.exe", "Z:\\g\\Civ4BeyondSword.exe"]),
    ("wine", ["wine", "start", "/unix", "/g/Civ4BeyondSword.exe"]),
    ("sh", ["/bin/sh", "-c", "cd /g && wine Civ4BeyondSword.exe"]),
    ("gamemoderun", ["gamemoderun", "wine", "/g/Civ4BeyondSword.exe"]),
])
def test_wrapper_shapes_naming_the_exe_block_as_lingering(proc, comm, argv):
    mk(proc, 820, comm, argv, ppid=900)
    st = GP.game_state(proc)
    assert st.state == C.STATE_LINGERING and st.pids == (820,) and GP.game_running(proc)


@pytest.mark.parametrize("argv", [
    ["sh", "-c", "wine /g/Civ4BeyondSword.exe; echo done"],
    ["sh", "-c", "wine /g/Civ4BeyondSword.exe;"],
    ["sh", "-c", "wine /g/Civ4BeyondSword.exe >log 2>&1"],
    ["sh", "-c", "(wine /g/Civ4BeyondSword.exe)"],
    ["sh", "-c", "x=$(wine /g/Civ4BeyondSword.exe)"],
    ["wine", "start", "Z:Civ4BeyondSword.exe"],
    ["launcher", "--app=Civ4BeyondSword.exe"],
])
def test_exe_inside_any_argument_blocks(proc, argv):
    mk(proc, 850, "x", argv, ppid=900)
    assert GP.game_state(proc).state == C.STATE_LINGERING


@pytest.mark.parametrize("argv", [["viewer", "/g/Civ4BeyondSword.exe.log"], ["x", "civ4beyondsword"],
                                  ["x", "-f", "Civ4BeyondSword.exe.bak"]])
def test_log_or_bare_pattern_is_not_the_exe(proc, argv):
    mk(proc, 851, "x", argv, ppid=900)
    assert not GP.game_running(proc)


def test_inspection_tools_naming_the_exe_do_not_block(proc):
    mk(proc, 821, "pgrep", ["pgrep", "-f", "/g/Civ4BeyondSword.exe"])
    mk(proc, 822, "tail", ["/usr/bin/tail", "-f", "/g/Civ4BeyondSword.exe"])
    assert not GP.game_running(proc)


def test_game_that_is_our_ancestor_is_still_running(proc):
    mk(proc, 500, "Civ4BeyondSword", ["x"], ppid=1)  # the game is our parent
    assert GP.game_state(proc).state == C.STATE_RUNNING


def test_permission_error_fails_closed(proc, monkeypatch):
    real = pathlib.Path.read_text
    def deny(self, *a, **k):
        if self.parent.name == "830" and self.name == "comm":
            raise PermissionError(13, "denied")
        return real(self, *a, **k)
    mk(proc, 830, "other", ["other"], ppid=1)
    monkeypatch.setattr(pathlib.Path, "read_text", deny)
    st = GP.game_state(proc)
    assert st.state == C.STATE_RUNNING and "cannot inspect pid 830" in st.note


def test_vanished_process_is_skipped_not_fail_closed(proc, monkeypatch):
    real = pathlib.Path.read_text
    def gone(self, *a, **k):
        if self.parent.name == "831" and self.name == "comm":
            raise ProcessLookupError(3, "no such process")
        return real(self, *a, **k)
    mk(proc, 831, "other", ["other"], ppid=1)
    monkeypatch.setattr(pathlib.Path, "read_text", gone)
    assert GP.game_state(proc).state == C.STATE_ABSENT


def test_zombie_leader_with_live_threads_still_counts(proc):
    mk(proc, 840, "Civ4BeyondSword", [], ppid=900, state="Z")
    (proc / "840" / "task" / "840").mkdir(parents=True)
    (proc / "840" / "task" / "841").mkdir()
    assert GP.game_state(proc).state == C.STATE_RUNNING


def test_ancestor_launcher_is_excluded(proc):
    # a tool launched by something whose arguments name the exe (a wrapper script run through umu-run)
    mk(proc, 500, "umu-run", ["umu-run", "Civ4BeyondSword.exe"], ppid=1)
    assert not GP.game_running(proc)


@pytest.mark.parametrize("kind", ["missing", "empty"])
def test_unreadable_proc_fails_closed(tmp_path, kind):
    root = tmp_path / "p"
    if kind == "empty":
        root.mkdir()
    assert GP.game_running(root)


def test_common_reexports_the_vendored_detector():
    # the detector is the vendored one; `common` wraps game_state/game_running only to give them the suite's one seam (PROC_ROOT)
    assert C.GameState is GP.GameState and C.GAME_PROCESS is GP.GAME_PROCESS
    assert C.game_state() == GP.game_state(C.PROC_ROOT)    # `common` reads its one seam; the suite points it at a fake table (conftest)
    assert C.game_running() is (C.game_state().state != C.STATE_ABSENT)
    assert (C.STATE_RUNNING, C.STATE_LINGERING, C.STATE_ABSENT) == ("running", "lingering", "absent")
    assert pathlib.Path(GP.__file__).resolve().parent.name == "tools"
    assert "vendor" in pathlib.Path(GP.__file__).resolve().parts


def test_loader_wine_test_programs_in_a_build_tree_are_not_the_game(proc, tmp_path):
    # 2026-12-02: `make test-wine` in civ4-mod-loader runs programs named Civ4BeyondSword.exe from build/wine/runs/.
    (tmp_path / ".git").mkdir()  # the build tree lies in a git checkout with a Makefile (owner narrowing, 2026-12-02)
    (tmp_path / "Makefile").write_text("all:\n")
    run = str(tmp_path / "build" / "wine" / "runs" / "A-D1-chain-standin")
    mk(proc, 900, "Civ4BeyondSwor", [run + "/Civ4BeyondSword.exe"], ppid=1)
    mk(proc, 901, "Civ4BeyondSwor", ["Civ4BeyondSword.exe", "version"], ppid=1)
    (proc / "901" / "cwd").symlink_to(run)
    assert GP.game_state(proc).state == C.STATE_ABSENT and not GP.game_running(proc)


@pytest.mark.parametrize("argv", [
    ["Z:\\home\\u\\.steam\\steam\\steamapps\\common\\Sid Meier's Civilization IV Beyond the Sword\\Civ4BeyondSword.exe"],
    ["C:\\GOG Games\\Civilization IV Beyond the Sword\\Civ4BeyondSword.exe"],
])
def test_real_steam_and_gog_layouts_are_still_detected(proc, argv):
    mk(proc, 902, "Civ4BeyondSwor", argv, ppid=1)
    assert GP.game_state(proc).state == C.STATE_RUNNING

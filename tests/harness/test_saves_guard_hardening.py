"""The Saves guard where the run is not alone: a game that is not the run's, a game that comes up during the put-back, a recovery that meets a
launch, an interrupted close, and the wiring of the four launching commands. Synthetic folders and fake process tables only."""

from __future__ import annotations

import json
import os
import signal
import threading

import pytest
from fake_proc import mark_proven, prove_games
from fake_manager import answer
from test_launch_hold import go, in_place, launches, ready, run  # noqa: F401  (the fixture: a started run over the fake manager)
from test_markers import REPL_OK
from test_new_game import OBSERVED, QS_INI, FakeRepl, args, operator_exits, qs, result, use  # noqa: F401
from test_profile_run import world  # noqa: F401  (the fixture under `run`)
from test_saves_guard import (AUTO, GAME, INITIAL, LAUNCHER, MINE, NEW, OWNED, WB, clock, contents, end, fill, folders, guard, harm,  # noqa: F401
                              interrupted, procs, states)

import common
import launch as L
import launch_hold as h
import new_game as ng
import run_lock
import run_record as rr
import save_runs
import saves_guard as SG
import spike

OWNERS = 9999
COMMANDS = ["launch-hold", "new-game", "make-save", "probe-load"]
AFTER = {**OWNED, NEW: b"new"}                                                   # everything put back
CHANGED_LEFT = {**OWNED, INITIAL: b"a new start", WB: b"new world", NEW: b"new"}  # only the missing file put back


def owners_game(g, procs):
    """A game no launch of the run recorded, seen once by the guard and gone."""
    procs.running(OWNERS, start="99")
    g.observe()
    end(procs, OWNERS)


def run_game(run_dir, procs):
    """The run's game: launched, recorded, ended."""
    SG.begin_launch(run_dir, LAUNCHER, 1.0)
    rr.record_game(run_dir, GAME, "10", LAUNCHER, 1.0)
    mark_proven(run_dir)


# ---- a game that is not the run's

@pytest.mark.parametrize("ran", ["after the run's game", "with no game of the run", "as a restart of the run's game"])
def test_a_game_that_is_not_the_runs_leaves_every_changed_file_and_fails(folders, procs, ran):
    saves, run_dir = folders
    said: list[str] = []
    with guard(saves, run_dir, said) as g:
        if ran == "with no game of the run":
            launch = SG.begin_launch(run_dir, LAUNCHER, 1.0)
            rr.update_launch(run_dir, launch, ("asked",), state="failed", why="x")
        else:
            run_game(run_dir, procs)
        owners_game(g, procs)     # a Load-a-Mod restart is this too: a new pid that nothing records
        harm(saves)
    assert contents(saves) == CHANGED_LEFT and g.failed and g.left_open and not g.restored and SG.marker_path(saves).is_file()
    text = "\n".join(said)
    assert f"CHANGED and left as it is: {WB}" in text and "--overwrite-changed" in text and "--keep-current" in text and str(OWNERS) in text
    assert SG.recover(run_dir, yes=True, keep_current=True, say=lambda _m: None) == 0 and contents(saves) == CHANGED_LEFT


def test_the_runs_own_recorded_game_is_not_foreign(folders, procs):
    saves, run_dir = folders
    with guard(saves, run_dir) as g:
        run_game(run_dir, procs)
        procs.running(GAME, start="10")
        g.observe()
        end(procs, GAME)
        harm(saves)
    assert g.foreign() == [] and g.restored and contents(saves) == AFTER


def test_a_reused_pid_is_not_the_runs_game(folders, procs):
    saves, run_dir = folders
    with guard(saves, run_dir) as g:
        run_game(run_dir, procs)
        procs.running(GAME, start="11")     # the same pid, another process
        g.observe()
        assert SG.outstanding(run_dir, g.earlier) is None and states(run_dir) == ["ended"]
        end(procs, GAME)
    assert g.foreign() == [GAME] and g.failed


def test_a_seen_game_is_waited_for_until_its_process_ends(folders, procs):
    saves, run_dir = folders
    with guard(saves, run_dir) as g:
        run_game(run_dir, procs)
        procs.running(GAME, start="10")
        assert f"pid {GAME}" in SG.outstanding(run_dir, g.earlier) and g.close_to_launches() is False
        end(procs, GAME)


def test_the_guard_watches_on_its_own_while_it_is_held(folders, procs, monkeypatch):
    saves, run_dir = folders
    looked, real = threading.Event(), common.game_state

    def game_state():
        got = real()
        if OWNERS in got.pids:
            looked.set()
        return got

    monkeypatch.setattr(SG, "WATCH_SECONDS", 0.001)
    monkeypatch.setattr(common, "game_state", game_state)
    with guard(saves, run_dir) as g:
        procs.running(OWNERS, start="99")
        assert looked.wait(5)
        looked.clear()
        assert looked.wait(5)     # a second look, so the first one's note is taken
        end(procs, OWNERS)
        harm(saves)
    assert g.foreign() == [OWNERS] and contents(saves) == CHANGED_LEFT


def test_an_earlier_backups_launches_are_not_this_ones(folders):
    saves, run_dir = folders
    with guard(saves, run_dir):
        SG.begin_launch(run_dir, LAUNCHER, 1.0)     # asked, and no game ever seen: this one stays open
    assert SG.recover(run_dir, yes=True, say=lambda _m: None) == 0
    with guard(saves, run_dir) as g:
        pass
    assert g.restored and not g.left_open


# ---- the put-back against a game that comes up, or a file that moves

@pytest.mark.parametrize("who", ["guard", "recover"])
def test_a_game_that_comes_up_during_the_put_back_stops_it(folders, monkeypatch, who):
    saves, run_dir = folders
    up: list[bool] = []
    written: list[str] = []
    real = os.replace

    def replace(src, dest):
        real(src, dest)
        if SG.pathlib.Path(dest).is_relative_to(saves):
            written.append(str(dest))
            up.append(True)     # a game comes up after the first file

    real_copy2 = SG.shutil.copy2
    staged: list[str] = []

    def copy2(src, dest):
        if dest.is_relative_to(saves):
            staged.append(dest.name)
        real_copy2(src, dest)

    said: list[str] = []
    monkeypatch.setattr(SG.shutil, "copy2", copy2)
    if who == "guard":
        with guard(saves, run_dir, said, running=lambda: bool(up)) as g:
            harm(saves)
            monkeypatch.setattr(SG.os, "replace", replace)
        assert g.failed
    else:
        interrupted(saves, run_dir)
        harm(saves)
        monkeypatch.setattr(SG.os, "replace", replace)
        assert SG.recover(run_dir, yes=True, overwrite_changed=True, running=lambda: bool(up), say=said.append) == common.EXIT_IO
    assert len(written) == 1 and SG.marker_path(saves).is_file() and "a Civ4 game is up" in "\n".join(said)
    assert not list(saves.rglob("*" + SG.PART)) and len(staged) == 1     # not even a temporary file once a game is up


def test_a_file_that_changes_after_it_was_judged_is_left(folders, monkeypatch):
    saves, run_dir = folders
    real = SG.shutil.copy2
    said: list[str] = []

    def copy2(src, dest):
        real(src, dest)
        if dest.name == SG.pathlib.Path(WB).name + SG.PART and dest.is_relative_to(saves):
            (saves / WB).write_bytes(b"written just now")

    with guard(saves, run_dir, said) as g:
        harm(saves)
        monkeypatch.setattr(SG.shutil, "copy2", copy2)
    assert (saves / WB).read_bytes() == b"written just now" and g.failed and (saves / AUTO).read_bytes() == OWNED[AUTO]
    assert "changed after it was judged" in "\n".join(said) and SG.marker_path(saves).is_file()


def test_an_odd_entry_does_not_stop_the_rest(folders, tmp_path):
    saves, run_dir = folders
    said: list[str] = []
    with guard(saves, run_dir, said) as g:
        harm(saves)
        (saves / "single" / "elsewhere").symlink_to(tmp_path)
    assert g.restored and (saves / AUTO).read_bytes() == OWNED[AUTO] and "left alone: single/elsewhere" in "\n".join(said)


def test_nothing_is_written_through_a_folder_turned_into_a_link(folders, tmp_path):
    saves, run_dir = folders
    outside = tmp_path / "outside"
    outside.mkdir()
    with guard(saves, run_dir) as g:
        (saves / "WorldBuilder" / SG.pathlib.Path(WB).name).unlink()
        (saves / "WorldBuilder").rmdir()
        (saves / "WorldBuilder").symlink_to(outside)
        (saves / AUTO).unlink()
    assert g.failed and list(outside.iterdir()) == [] and (saves / AUTO).read_bytes() == OWNED[AUTO]


@pytest.mark.parametrize("when", ["every line", "a failure line"])
def test_a_log_that_raises_stops_nothing(folders, monkeypatch, when):
    saves, run_dir = folders
    broken: list[bool] = []

    def log(text):
        if broken and (when == "every line" or "NOT put back" in text):
            raise BrokenPipeError(32, "Broken pipe")

    real = SG._copy_verified

    def copy_verified(src, dest, sha, before_replace=None):
        if when == "a failure line" and dest == saves / AUTO:
            raise OSError(28, "No space left on device")
        real(src, dest, sha, before_replace)

    with SG.SavesGuard(saves, run_dir, log) as g:
        harm(saves)
        broken.append(True)
        monkeypatch.setattr(SG, "_copy_verified", copy_verified)
    assert (saves / INITIAL).read_bytes() == OWNED[INITIAL] and (saves / WB).read_bytes() == OWNED[WB]
    assert g.restored == (when == "every line") and (g.gen / SG.LOG).read_text()


# ---- recovery and the marker

def test_a_launch_cannot_begin_while_recovery_runs(folders, procs, monkeypatch):
    saves, run_dir = folders
    interrupted(saves, run_dir)
    harm(saves)
    real = SG.differences
    refused: list[str] = []

    def differences(*a):
        with pytest.raises(SG.SavesError) as e:     # recover's own lock is no live guard's
            SG.require_held(run_dir)
        refused.append(str(e.value))
        return real(*a)

    monkeypatch.setattr(SG, "differences", differences)
    assert SG.recover(run_dir, yes=True, overwrite_changed=True, say=lambda _m: None) == 0
    assert refused and contents(saves) == AFTER


def test_the_guard_is_closing_while_it_puts_back(folders, monkeypatch):
    saves, run_dir = folders
    seen: list[bool] = []
    real = SG.differences
    with guard(saves, run_dir) as g:
        monkeypatch.setattr(SG, "differences", lambda *a: (seen.append((g.gen / SG.CLOSING).exists()), real(*a))[1])
    assert seen == [True]


@pytest.mark.parametrize("by", ["the next launch", "--restore-saves"])
def test_killed_between_closing_the_backup_and_removing_its_marker(folders, by):
    saves, run_dir = folders
    with guard(saves, run_dir) as g:
        harm(saves)
    SG.marker_path(saves).write_text(json.dumps({"run_dir": str(run_dir), "generation": str(g.gen.resolve())}))
    assert SG.leftover(saves) is None
    if by == "the next launch":
        with guard(saves, run_dir):
            pass
    else:
        said: list[str] = []
        assert SG.recover(run_dir, say=said.append) == 0 and "removed the marker" in said[0]
    assert not SG.marker_path(saves).exists()


def test_a_full_disk_at_the_marker_leaves_none(folders, monkeypatch):
    saves, run_dir = folders

    def dump(*_a, **_kw):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(SG.json, "dump", dump)
    with pytest.raises(SG.SavesError, match="nothing was launched"):
        guard(saves, run_dir).__enter__()
    assert not SG.marker_path(saves).exists() and SG._open_generation(run_dir) is None   # and `--restore-saves` offers nothing


def test_a_wall_clock_stepped_back_hides_no_launch(folders, clock, procs):
    saves, run_dir = folders
    with guard(saves, run_dir) as g:
        clock.t -= 3600
        SG.begin_launch(run_dir, LAUNCHER, clock())
        assert SG.outstanding(run_dir, g.earlier) and g.close_to_launches() is False
    assert g.left_open and SG.marker_path(saves).is_file()


def test_a_backup_is_not_taken_while_a_game_runs(folders):
    saves, run_dir = folders
    with pytest.raises(SG.SavesError) as e:
        guard(saves, run_dir, running=lambda: True).__enter__()
    assert e.value.code == common.EXIT_RUNNING and not SG.marker_path(saves).exists()


def test_a_damaged_earlier_copy_is_not_linked_into_the_next_backup(folders):
    saves, run_dir = folders
    with guard(saves, run_dir) as first:
        pass
    (first.gen / SG.FILES / MINE).write_bytes(b"damaged")
    with guard(saves, run_dir) as second:
        assert (second.gen / SG.FILES / MINE).read_bytes() == OWNED[MINE]


# ---- the launching commands

def test_start_game_launches_nothing_without_a_held_guard(run):
    client_calls: list[int] = []

    class Client:
        def launch(self, *_a, **_kw):
            client_calls.append(1)

    ready(run)
    with pytest.raises(h.Stop, match="no saves guard holds"):
        h.start_game(run.run, Client(), None, None, lambda _m: None)
    assert client_calls == []


@pytest.mark.parametrize(("reply", "state"), [("launch-warnings", "refused"), ("error", "failed")])
def test_a_refused_and_a_failed_manager_call_are_recorded(run, monkeypatch, reply, state):
    fill(run.docs / "Saves")

    class Client:
        def launch(self, *_a, **_kw):
            if reply == "error":
                raise h.mgr.ManagerError("boom", "io")
            return type("Reply", (), {"exit": h.mgr.EXIT_REFUSED, "reason": "other", "err": {}, "out": {}, "refusal_text": lambda _s: "no"})()

    monkeypatch.setattr(h.pr, "check_lock_is_ours", lambda _r: None)
    with SG.SavesGuard(run.docs / "Saves", run.run_dir, lambda _m: None):
        with pytest.raises(h.Stop):
            h.start_game(run.run, Client(), None, None, lambda _m: None)
        assert states(run.run_dir) == [state]


class Launched:
    """One of the four commands over its fixtures, its run's game harming the saves; ``then`` runs in the game's watch afterwards."""

    def __init__(self, command, request, monkeypatch, then=lambda g: None):
        self.command = command
        self.w = request.getfixturevalue("qs" if command == "new-game" else "run")
        self.procs = request.getfixturevalue("fake_proc")
        self.saves = fill(self.w.docs / "Saves")
        self.guards: list[SG.SavesGuard] = []
        monkeypatch.setattr(run_lock, "PROC", self.procs.root)
        real_enter = SG.SavesGuard.__enter__
        monkeypatch.setattr(SG.SavesGuard, "__enter__", lambda g: (self.guards.append(g), real_enter(g))[1])

        def watch(run_dir, launcher_pid, launched, timeout, log):
            harm(self.saves)
            rr.record_game(self.w.run_dir, GAME, "1", launcher_pid, launched)
            if command != "launch-hold":
                self.procs.running(GAME)
            then(self.guards[-1])
            return True

        prove_games(monkeypatch)
        monkeypatch.setattr(L, "watch_game", watch)
        if command == "new-game":
            use(self.w, monkeypatch, FakeRepl(self.w, self.w.proc, [(0, "game")], OBSERVED))
            operator_exits(monkeypatch, self.w)
        elif command != "launch-hold":
            self.operator(monkeypatch)

    def operator(self, monkeypatch):
        self.w.ini.write_bytes(QS_INI.encode())
        made = self.saves / "single" / "spike-made.CivBeyondSwordSave"

        class Repl:
            def status(self):
                return 0, "before"

            def probe(self):
                return {}

            def identify(self):
                return {"mod_era": 0, "mapscript": "x", "buildings": 1}

            def save_game(self, _win):
                made.write_bytes(b"the run's own save")
                return 0, "saved"

        def banner(_out, _step, action, _lines):
            if action.startswith("Exit Game"):
                self.procs.absent()

        monkeypatch.setattr(save_runs, "repl_status_text", lambda _a: REPL_OK)
        monkeypatch.setattr(save_runs, "make_repl", lambda _a: Repl())
        monkeypatch.setattr(save_runs, "in_game", lambda _repl, _token: "in")
        monkeypatch.setattr(save_runs, "operator_banner", banner)

    def __call__(self) -> int:
        if self.command == "new-game":
            return ng.main(args(self.w))
        if self.command == "launch-hold":
            ready(self.w, answer("launch-started"))
            return go(self.w)
        self.w.fake.add(in_place(self.w), in_place(self.w), answer("launch-started"))
        more = ["--start", "operator", "--name", "spike-made"]
        if self.command == "probe-load":
            other = self.w.tmp / "a.CivBeyondSwordSave"
            other.write_bytes(b"a save")
            more = ["--save", str(other)]
        return spike.main([self.command, "--run-dir", str(self.w.run_dir), "--work-dir", str(self.w.tmp / "work"), "--mod-root",
                           str(self.w.tmp / "mod"), "--no-mod", "--poll", "0.01", "--exit-timeout", "5", *more])

    def kept(self) -> dict:
        got = contents(self.saves)
        got.pop("single/spike-made.CivBeyondSwordSave", None)
        return got


@pytest.mark.parametrize("command", COMMANDS)
def test_every_command_leaves_changed_files_after_a_game_that_is_not_its_own(command, request, monkeypatch):
    def then(g):
        launched.procs.running(OWNERS, start="99")
        g.observe()
        end(launched.procs, OWNERS)

    launched = Launched(command, request, monkeypatch, then)
    assert launched() == common.EXIT_IO
    assert launched.kept() == CHANGED_LEFT and SG.marker_path(launched.saves).is_file()
    if command == "new-game":
        assert result(launched.w)["saves_restored"] is False


@pytest.mark.parametrize("command", COMMANDS)
def test_every_command_returns_non_zero_after_a_failed_put_back(command, request, monkeypatch):
    launched = Launched(command, request, monkeypatch)
    real = SG.shutil.copy2

    def copy2(src, dest):
        if dest.is_relative_to(launched.saves) and dest.name == SG.pathlib.Path(AUTO).name + SG.PART:
            raise OSError(28, "No space left on device")
        real(src, dest)

    monkeypatch.setattr(SG.shutil, "copy2", copy2)
    assert launched() == common.EXIT_IO
    assert not (launched.saves / AUTO).exists() and SG.marker_path(launched.saves).is_file()
    if command == "new-game":
        assert result(launched.w)["saves_restored"] is False


@pytest.mark.parametrize("launch", ["ends", "is interrupted"])
@pytest.mark.parametrize("command", COMMANDS)
def test_signals_only_set_a_flag_or_are_logged_while_every_command_puts_back(command, launch, request, monkeypatch):
    if command == "launch-hold" and launch == "is interrupted":
        pytest.skip("launch-hold's handlers raise nothing from before the launch")

    def then(_g):
        if launch == "is interrupted":
            mark_proven(launched.w.run_dir)   # judged before the interruption (one before it leaves the game unproven)
            launched.procs.absent()
            raise save_runs.Interrupted(int(signal.SIGTERM))

    launched = Launched(command, request, monkeypatch, then)
    before = signal.getsignal(signal.SIGTERM)
    during: list[str] = []
    real = SG.differences

    def differences(*a):
        handler = signal.getsignal(signal.SIGTERM)
        during.append(getattr(handler, "__qualname__", ""))
        if during[-1]:
            os.kill(os.getpid(), signal.SIGTERM)     # a second one, mid put-back (not sent to the default action)
        return real(*a)

    monkeypatch.setattr(SG, "differences", differences)
    launched()
    assert during == ["Signals._handler" if command == "launch-hold" else "cleanup_signal_handlers.<locals>.note"]
    assert launched.kept() == AFTER and signal.getsignal(signal.SIGTERM) is before
    if command == "new-game":
        assert result(launched.w)["saves_restored"] is True


@pytest.mark.parametrize("broken", ["saves", "ini", "both"])
@pytest.mark.parametrize("command", [c for c in COMMANDS if c != "launch-hold"])
def test_an_interrupted_command_says_what_was_not_put_back_and_fails(command, broken, request, monkeypatch, capsys):
    """130 is a stop that left everything as it was. (launch-hold's handlers only set a flag: its own checks of both guards follow.)"""
    def then(_g):
        mark_proven(launched.w.run_dir)
        launched.procs.absent()
        raise save_runs.Interrupted(int(signal.SIGTERM))

    launched = Launched(command, request, monkeypatch, then)
    before, copy, write = launched.w.ini.read_bytes(), SG.shutil.copy2, L.atomic_write

    def copy2(src, dest):
        if broken != "ini" and dest.is_relative_to(launched.saves) and dest.name == SG.pathlib.Path(AUTO).name + SG.PART:
            raise OSError(28, "No space left on device")
        copy(src, dest)

    def atomic_write(path, data, mode_from=None):
        if broken != "saves" and path == launched.w.ini and data == before:
            raise OSError(28, "No space left on device")
        write(path, data, mode_from)

    monkeypatch.setattr(SG.shutil, "copy2", copy2)
    monkeypatch.setattr(L, "atomic_write", atomic_write)
    assert launched() == common.EXIT_IO
    (said,) = [line for line in capsys.readouterr().err.splitlines() if ": interrupted" in line]
    assert ("the Saves folder" in said, "the ini" in said) == (broken != "ini", broken != "saves") and "NOT restored: " in said


@pytest.mark.parametrize("broken", ["saves", "ini", None])
@pytest.mark.parametrize("command", [c for c in COMMANDS if c != "launch-hold"])
def test_an_error_does_not_hide_what_was_not_put_back(command, broken, request, monkeypatch, capsys):
    """The run's own error is printed either way; it is the exit code only when both were put back."""
    def fails(*_a, **_kw):
        raise common.HarnessError("the run's own error", 12)

    launched = Launched(command, request, monkeypatch)
    if command == "new-game":
        monkeypatch.setattr(ng, "await_new_game", fails)
    else:
        monkeypatch.setattr(save_runs, "in_game", fails)
    before, copy, write = launched.w.ini.read_bytes(), SG.shutil.copy2, L.atomic_write

    def copy2(src, dest):
        if broken == "saves" and dest.is_relative_to(launched.saves) and dest.name == SG.pathlib.Path(AUTO).name + SG.PART:
            raise OSError(28, "No space left on device")
        copy(src, dest)

    def atomic_write(path, data, mode_from=None):
        if broken == "ini" and path == launched.w.ini and data == before:
            raise OSError(28, "No space left on device")
        write(path, data, mode_from)

    monkeypatch.setattr(SG.shutil, "copy2", copy2)
    monkeypatch.setattr(L, "atomic_write", atomic_write)
    assert launched() == (common.EXIT_IO if broken else 12)
    assert capsys.readouterr().err.count("the run's own error") == 1
    assert (launched.w.ini.read_bytes() == before, (launched.saves / AUTO).exists()) == (broken != "ini", broken != "saves")


@pytest.mark.parametrize("launch", ["brings no game", "is refused"])
@pytest.mark.parametrize("command", ["new-game", "launch-hold"])
def test_a_deleted_save_that_could_not_be_put_back_wins_over_the_launchs_own_code(command, launch, request, monkeypatch, capsys):
    """Another game ran, so changed files are left and the backup is open; that must not cover for the deleted file."""
    launched = Launched(command, request, monkeypatch)
    real = SG.shutil.copy2

    def no_game(*_a, **_kw):
        harm(launched.saves)
        owners_game(launched.guards[-1], launched.procs)
        if launch == "is refused":
            raise h.Stop("the launch was refused", 4)
        return False

    def copy2(src, dest):
        if dest.is_relative_to(launched.saves) and dest.name == SG.pathlib.Path(AUTO).name + SG.PART:
            raise OSError(28, "No space left on device")
        real(src, dest)

    monkeypatch.setattr(L, "watch_game", no_game)
    monkeypatch.setattr(SG.shutil, "copy2", copy2)
    assert launched() == common.EXIT_IO
    assert launched.guards[-1].failed and not launched.guards[-1].left_open and not (launched.saves / AUTO).exists()
    if launch == "is refused":
        assert "the launch was refused" in capsys.readouterr().err


def test_a_signal_during_launch_hold_does_not_hide_a_failed_put_back(run, monkeypatch):
    fill(run.docs / "Saves")
    ready(run, answer("launch-started"))
    monkeypatch.setattr(h, "hold_until_gone", lambda *_a, **_kw: os.kill(os.getpid(), signal.SIGTERM))
    monkeypatch.setattr(SG.SavesGuard, "restore", lambda self: self.log("saves: NOT restored"))
    assert go(run) == common.EXIT_IO


def test_launch_hold_waits_on_the_runs_launches_and_closes_to_new_ones(run, monkeypatch):
    fill(run.docs / "Saves")
    real = h.hold_until_gone
    asked: list[object] = []

    def hold_until_gone(running, say, **kw):
        announced = rr.announce_launch(run.run_dir, os.getpid(), 900.0)
        asked.extend([kw["waiting"](), kw["may_end"]()])
        rr.update_launch(run.run_dir, announced, ("announced",), state="refused")
        asked.extend([kw["waiting"](), kw["may_end"]()])
        real(running, say, **kw)

    monkeypatch.setattr(h, "hold_until_gone", hold_until_gone)
    ready(run, answer("launch-started"))
    assert go(run) == 0
    assert asked == ["a relaunch has been announced", False, None, True]


def test_launch_hold_fails_when_a_later_launch_left_the_backup_open(run, monkeypatch):
    fill(run.docs / "Saves")

    def watch(run_dir, launcher_pid, launched, timeout, log):
        rr.record_game(run.run_dir, GAME, "1", launcher_pid, launched)
        other = rr.begin_launch(run.run_dir, os.getpid(), launched)
        rr.update_launch(run.run_dir, other, ("asked",), state="failed", why="the manager call failed")
        rr.record_game(run.run_dir, GAME, "1", launcher_pid, launched)   # the record names the first game again
        return True

    prove_games(monkeypatch)
    monkeypatch.setattr(L, "watch_game", watch)
    ready(run, answer("launch-started"))
    assert go(run) == common.EXIT_IO and SG.marker_path(run.docs / "Saves").is_file() and len(launches(run)) == 1


# ---- looks that fail, a watcher that dies, and doubts about what runs

def looks(monkeypatch, *states):
    """``common.game_state`` gives ``states`` one after another, then the last one for good."""
    left = list(states)

    def game_state():
        got = left.pop(0) if len(left) > 1 else left[0]
        if isinstance(got, Exception):
            raise got
        return got

    monkeypatch.setattr(common, "game_state", game_state)


UP = common.GameState(common.STATE_RUNNING, (OWNERS,), "")
UNREADABLE = common.GameState(common.STATE_RUNNING, (), "/proc unreadable")
GONE = common.GameState(common.STATE_ABSENT, (), "")


@pytest.mark.parametrize(("seen", "foreign"), [
    ([OSError(24, "Too many open files"), GONE], [0]),     # a look that fails
    ([UNREADABLE, GONE], [0]),                             # the process table cannot be read
    ([UP, UP, GONE], [OWNERS]),                            # a pid that stays, with no start time to read
    ([UP, UNREADABLE, GONE], [0]),                         # gone from sight because nothing can be seen
    ([UP, GONE], []),                                      # a passing zombie of another program: not there on the second look
])
def test_what_a_doubtful_look_counts_as(folders, procs, monkeypatch, seen, foreign):
    saves, run_dir = folders
    said: list[str] = []
    monkeypatch.setattr(SG, "WATCH_SECONDS", 3600.0)
    with guard(saves, run_dir, said) as g:
        looks(monkeypatch, *seen)
        g.observe()
        g.observe()
        monkeypatch.setattr(common, "game_state", lambda: GONE)
        harm(saves)
    assert g.foreign() == foreign and g.failed == bool(foreign) and contents(saves) == (CHANGED_LEFT if foreign else AFTER)
    assert sum("could not tell what was running" in line for line in said) <= 1


def test_a_running_check_that_fails_reads_as_running(folders):
    saves, run_dir = folders

    def running():
        if armed:
            raise OSError("stderr is gone")
        return False

    armed: list[bool] = []
    with guard(saves, run_dir, running=running) as g:
        harm(saves)
        armed.append(True)
    assert g.failed and not (saves / AUTO).exists() and SG.marker_path(saves).is_file()


def test_the_holders_own_check_notes_what_it_sees(folders, procs, monkeypatch):
    saves, run_dir = folders
    monkeypatch.setattr(SG, "WATCH_SECONDS", 3600.0)
    with guard(saves, run_dir) as g:
        procs.running(OWNERS, start="99")
        assert g.game_running() is True
        end(procs, OWNERS)
    assert g.foreign() == [OWNERS] and g.failed


@pytest.mark.parametrize("how", ["dies", "does not stop"])
def test_a_watcher_that_dies_or_does_not_stop_counts_as_a_game_not_seen(folders, monkeypatch, how):
    saves, run_dir = folders
    release = threading.Event()
    monkeypatch.setattr(SG.SavesGuard, "_watch", (lambda _g: None) if how == "dies" else (lambda _g: release.wait(30)))
    monkeypatch.setattr(SG, "JOIN_SECONDS", 0.01)
    with guard(saves, run_dir) as g:
        harm(saves)
    release.set()
    assert g.failed and g.foreign() == [0] and contents(saves) == CHANGED_LEFT


def test_a_watcher_that_cannot_start_launches_nothing_and_leaves_no_backup_open(folders, monkeypatch):
    saves, run_dir = folders

    def start(_thread):
        raise RuntimeError("can't start new thread")

    monkeypatch.setattr(SG.threading.Thread, "start", start)
    with pytest.raises(SG.SavesError, match="nothing was launched"):
        guard(saves, run_dir).__enter__()
    assert not SG.marker_path(saves).exists() and SG.recover(run_dir, say=lambda _m: None) == 0 and SG._open_generation(run_dir) is None


@pytest.mark.parametrize("when", ["during the hashing", "during the put-back"])
def test_a_game_seen_late_still_counts(folders, procs, monkeypatch, when):
    saves, run_dir = folders
    said: list[str] = []
    real_differences, real_copy2 = SG.differences, SG.shutil.copy2
    with guard(saves, run_dir, said) as g:
        harm(saves)
        if when == "during the hashing":
            def differences(*a):
                got = real_differences(*a)
                owners_game(g, procs)
                return got

            monkeypatch.setattr(SG, "differences", differences)
        else:
            seen: list[bool] = []

            def copy2(src, dest):
                real_copy2(src, dest)
                if dest.is_relative_to(saves) and not seen:
                    seen.append(True)
                    owners_game(g, procs)

            monkeypatch.setattr(SG.shutil, "copy2", copy2)
    assert g.failed and g.left_open and SG.marker_path(saves).is_file()
    if when == "during the hashing":
        assert contents(saves) == CHANGED_LEFT
    else:   # already replaced by then: each line says where what it held is kept
        (line,) = [t for t in said if f"put back {WB} (was changed" in t]
        assert SG.pathlib.Path(line.split("kept in ", 1)[1]).read_bytes() == b"new world"


def test_a_game_that_comes_up_just_before_a_file_is_replaced(folders, monkeypatch):
    saves, run_dir = folders
    up: list[bool] = []
    real = SG.shutil.copy2

    def copy2(src, dest):
        real(src, dest)
        if dest.is_relative_to(saves):
            up.append(True)

    with guard(saves, run_dir, running=lambda: bool(up)) as g:
        harm(saves)
        monkeypatch.setattr(SG.shutil, "copy2", copy2)
    assert g.failed and contents(saves) == {INITIAL: b"a new start", WB: b"new world", MINE: OWNED[MINE], NEW: b"new"}


def test_a_folder_below_a_link_is_not_made(folders, tmp_path):
    saves, run_dir = folders
    (saves / "pbem" / "game").mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    with guard(saves, run_dir):
        (saves / "pbem" / "game").rmdir()
        (saves / "pbem").rmdir()
        (saves / "pbem").symlink_to(outside)
    assert list(outside.iterdir()) == []


def test_a_marker_that_is_held_or_of_another_run_is_not_cleared(folders, tmp_path):
    saves, run_dir = folders
    with guard(saves, run_dir) as g:
        pass
    text = json.dumps({"run_dir": str(run_dir), "generation": str(g.gen.resolve())})
    SG.marker_path(saves).write_text(text)
    with open(g.gen / SG.HELD, "a+b") as held:
        SG.fcntl.flock(held, SG.fcntl.LOCK_EX)
        assert SG.clear_closed_marker(saves) is False and SG.leftover(saves)
    assert SG.clear_closed_marker(saves, tmp_path / "another run") is False and SG.marker_path(saves).read_text() == text


def test_a_relaunch_announced_before_a_new_backup_is_still_waited_for(folders, procs):
    saves, run_dir = folders
    rr.announce_launch(run_dir, LAUNCHER, 900.0)
    with guard(saves, run_dir) as g:
        SG.begin_launch(run_dir, LAUNCHER, SG.time.time())
        assert SG.outstanding(run_dir, g.earlier) and g.close_to_launches() is False


def test_a_signal_before_the_launch_still_fails_when_the_backup_stays_open(run, fake_proc, monkeypatch):
    fill(run.docs / "Saves")
    monkeypatch.setattr(run_lock, "PROC", fake_proc.root)
    guards: list[SG.SavesGuard] = []
    real_enter = SG.SavesGuard.__enter__
    monkeypatch.setattr(SG.SavesGuard, "__enter__", lambda g: (guards.append(g), real_enter(g))[1])

    def install(sig):
        sig.count, sig.last = 1, "SIGTERM"
        fake_proc.running(OWNERS, start="99")
        guards[-1].observe()
        end(fake_proc, OWNERS)

    monkeypatch.setattr(h.Signals, "install", install)
    ready(run, answer("launch-started"))
    assert go(run) == common.EXIT_IO and launches(run) == [] and SG.marker_path(run.docs / "Saves").is_file()

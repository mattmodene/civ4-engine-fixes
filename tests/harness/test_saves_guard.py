"""saves_guard.py: the whole Saves folder is backed up and verified before every launch and put back after the game, over synthetic folders;
and the launching commands use it (launch-hold, new-game, make-save, probe-load), over the fake manager and the fake game. Nothing here
starts a game or reads a real profile.
"""

from __future__ import annotations

import fcntl
import os
import re
import shutil
from types import SimpleNamespace

import pytest
from fake_proc import mark_proven, prove_games
from fake_manager import answer
from test_launch_hold import go, in_place, launches, ready, run  # noqa: F401  (the fixture: a started run over the fake manager)
from test_markers import REPL_OK
from test_new_game import OBSERVED, QS_INI, FakeRepl, args, operator_exits, qs, result, use  # noqa: F401
from test_profile_run import world  # noqa: F401  (the fixture under `run`)

import common
import launch as L
import launch_hold as h
import new_game as ng
import run_record as rr
import save_runs
import run_lock
import saves_guard as SG
import spike
import waits
from guided import lifecycle

AUTO = "single/auto/AutoSave_1239.CivBeyondSwordSave"
INITIAL = "single/auto/AutoSave_Initial_0.CivBeyondSwordSave"
WB = "WorldBuilder/WBQuickSave.CivBeyondSwordWBSave"
MINE = "single/mine.CivBeyondSwordSave"
NEW = "single/auto/AutoSave_Initial_0 - new.CivBeyondSwordSave"
OWNED = {AUTO: b"turn 1239", INITIAL: b"the old start", WB: b"old world", MINE: b"my own save"}


def fill(saves):
    for rel, data in OWNED.items():
        (saves / rel).parent.mkdir(parents=True, exist_ok=True)
        (saves / rel).write_bytes(data)
        os.utime(saves / rel, (1_700_000_000, 1_700_000_000))
    (saves / "pbem").mkdir()
    return saves


def harm(saves):
    """What the new game did: an autosave deleted, two saves overwritten, a new file."""
    (saves / AUTO).unlink()
    (saves / INITIAL).write_bytes(b"a new start")
    (saves / WB).write_bytes(b"new world")
    (saves / NEW).write_bytes(b"new")


def contents(saves):
    return {p.relative_to(saves).as_posix(): p.read_bytes() for p in saves.rglob("*") if p.is_file()}


@pytest.fixture
def folders(tmp_path):
    saves = fill(tmp_path / "docs" / "Saves")
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    return saves, run_dir


def guard(saves, run_dir, said=None, **kw):
    return SG.SavesGuard(saves, run_dir, (said if said is not None else []).append, **kw)


def interrupted(saves, run_dir):
    """A guard whose process died: the backup and the marker are there, the lock is gone and nothing was put back."""
    g = guard(saves, run_dir).__enter__()
    g._stop_watching()   # its watcher died with it, and must not run on beside the later tests
    g._held.close()
    return g


def test_deleted_and_overwritten_saves_are_put_back_verified_and_named_and_new_files_stay(folders):
    saves, run_dir = folders
    said: list[str] = []
    with guard(saves, run_dir, said) as g:
        assert contents(g.gen / SG.FILES) == OWNED and SG.marker_path(saves).is_file()
        harm(saves)
    assert contents(saves) == {**OWNED, NEW: b"new"} and not g.failed
    assert sorted(g.put_back) == sorted([AUTO, INITIAL, WB]) and (saves / AUTO).stat().st_mtime == 1_700_000_000
    text = "\n".join(said)
    assert f"put back {AUTO} (was deleted" in text and f"put back {WB} (was changed" in text and f"left in place: {NEW}" in text
    (kept,) = (g.gen / SG.REPLACED).iterdir()
    assert contents(kept) == {INITIAL: b"a new start", WB: b"new world"}
    assert not SG.marker_path(saves).exists()


def test_a_deleted_folder_comes_back_and_a_folder_in_a_saves_place_is_not_replaced(folders):
    saves, run_dir = folders
    with guard(saves, run_dir) as g:
        shutil.rmtree(saves / "single")
        (saves / "pbem").rmdir()
        (saves / "single" / "mine.CivBeyondSwordSave").mkdir(parents=True)
    assert (saves / AUTO).read_bytes() == OWNED[AUTO] and (saves / "pbem").is_dir()
    assert g.failed and (saves / MINE).is_dir() and SG.marker_path(saves).is_file()


@pytest.mark.parametrize("how", ["error", "corrupt"])
def test_a_copy_that_cannot_be_made_and_verified_refuses(folders, monkeypatch, how):
    saves, run_dir = folders

    def copy2(src, dest):
        if how == "error":
            raise OSError(28, "No space left on device")
        dest.write_bytes(b"short")

    monkeypatch.setattr(SG.shutil, "copy2", copy2)
    with pytest.raises(SG.SavesError, match="not backed up, so nothing was launched"):
        guard(saves, run_dir).__enter__()
    assert contents(saves) == OWNED and not SG.marker_path(saves).exists()
    with pytest.raises(SG.SavesError):
        SG.require_held(run_dir)


def test_a_link_inside_saves_refuses(folders, tmp_path):
    saves, run_dir = folders
    (saves / "single" / "elsewhere").symlink_to(tmp_path)
    with pytest.raises(SG.SavesError, match="link or a special file"):
        guard(saves, run_dir).__enter__()


def test_a_running_game_is_never_written_under_and_the_next_run_refuses(folders):
    saves, run_dir = folders
    running = {"on": False}
    said: list[str] = []
    with guard(saves, run_dir, said, running=lambda: running["on"]) as g:
        harm(saves)
        running["on"] = True     # still up, or an attached developer's game
    assert g.failed and not (saves / AUTO).exists() and (saves / WB).read_bytes() == b"new world"
    assert "--restore-saves" in "\n".join(said)
    with pytest.raises(SG.SavesError, match="Recover first"):
        guard(saves, run_dir.parent / "other").__enter__()


def test_require_held_needs_a_live_guard_of_this_run(folders, tmp_path):
    saves, run_dir = folders
    with pytest.raises(SG.SavesError):
        SG.require_held(run_dir)
    with guard(saves, run_dir):
        SG.require_held(run_dir)
        with pytest.raises(SG.SavesError):
            SG.require_held(tmp_path / "another-run")
    with pytest.raises(SG.SavesError):
        SG.require_held(run_dir)
    interrupted(saves, run_dir)
    with pytest.raises(SG.SavesError):
        SG.require_held(run_dir)


def test_a_second_launch_of_a_run_has_its_own_complete_backup(folders):
    saves, run_dir = folders
    with guard(saves, run_dir) as first:
        pass
    (saves / MINE).write_bytes(b"played since")
    with guard(saves, run_dir) as second:
        harm(saves)
    assert second.gen != first.gen and contents(second.gen / SG.FILES) == {**OWNED, MINE: b"played since"}
    assert contents(first.gen / SG.FILES) == OWNED and (saves / MINE).read_bytes() == b"played since"


def test_recovery_of_an_interrupted_run_lists_asks_and_replaces_changed_files_only_when_told(folders):
    saves, run_dir = folders
    g = interrupted(saves, run_dir)
    harm(saves)
    with pytest.raises(SG.SavesError, match="Recover first"):
        guard(saves, run_dir).__enter__()
    said: list[str] = []
    assert SG.recover(run_dir, say=said.append) == 3 and not (saves / AUTO).exists()
    text = "\n".join(said)
    assert f"missing, would be put back: {AUTO}" in text and "CHANGED, last written" in text and WB in text and "re-run with --yes" in text
    assert SG.recover(run_dir, dry_run=True, yes=True, overwrite_changed=True, say=said.append) == 0 and not (saves / AUTO).exists()
    assert SG.recover(run_dir, yes=True, say=said.append) == 3      # missing back; changed left, asked about
    assert (saves / AUTO).read_bytes() == OWNED[AUTO] and (saves / WB).read_bytes() == b"new world" and SG.marker_path(saves).is_file()
    assert SG.recover(run_dir, yes=True, overwrite_changed=True, say=said.append) == 0
    assert contents(saves) == {**OWNED, NEW: b"new"} and not SG.marker_path(saves).exists()
    (kept,) = (g.gen / SG.REPLACED).iterdir()
    assert contents(kept)[WB] == b"new world"
    assert SG.recover(run_dir, yes=True, say=said.append) == 0 and "nothing to restore" in said[-1]


@pytest.mark.parametrize("kept", [len(OWNED[AUTO]), 3, 0])
def test_a_half_written_copy_a_killed_put_back_left_is_removed_and_nothing_else_of_that_name_is(folders, kept):
    saves, run_dir = folders
    interrupted(saves, run_dir)
    half = saves / (AUTO + SG.PART)
    half.write_bytes(OWNED[AUTO][:kept])
    others = {INITIAL + SG.PART: b"not the backup's bytes", WB + SG.PART: OWNED[WB] + b"and more", "mine" + SG.PART: b""}
    for name, data in others.items():
        (saves / name).write_bytes(data)
    said: list[str] = []
    assert SG.recover(run_dir, say=said.append) == 3 and half.exists()                 # a listing removes nothing
    assert f"would be removed: {AUTO}{SG.PART}" in "\n".join(said) and f"left alone: {AUTO}{SG.PART}" not in "\n".join(said)
    assert SG.recover(run_dir, yes=True, dry_run=True, say=said.append) == 0 and half.exists()
    assert SG.recover(run_dir, yes=True, say=said.append) == 0
    assert contents(saves) == {**OWNED, **others}
    assert f"removed a half-written copy an interrupted put-back left (the whole file is in the backup): {AUTO}{SG.PART}" in "\n".join(said)


def test_the_guard_removes_a_half_written_copy_after_the_game_and_keeps_it_while_one_runs(folders):
    saves, run_dir = folders
    said: list[str] = []
    with guard(saves, run_dir, said):
        (saves / (AUTO + SG.PART)).write_bytes(OWNED[AUTO][:2])
    assert contents(saves) == OWNED and f"left in place: {AUTO}{SG.PART}" not in "\n".join(said)
    part = saves / (AUTO + SG.PART)
    part.write_bytes(OWNED[AUTO][:2])
    SG._remove_half_copies(saves, saves, [AUTO + SG.PART], lambda: True, said.append)
    assert part.exists()


def lose(saves, state):
    """What became of a save when its put-back was killed or a game ran."""
    if state == "missing":
        (saves / AUTO).unlink()
    elif state == "changed":
        (saves / AUTO).write_bytes(b"turn 1300")


@pytest.mark.parametrize("state", ["missing", "changed"])
def test_a_killed_put_back_is_finished_and_its_half_copy_is_said_to_be_removed_once(folders, state):
    saves, run_dir = folders
    interrupted(saves, run_dir)
    lose(saves, state)
    (saves / (AUTO + SG.PART)).write_bytes(OWNED[AUTO][:3])
    said: list[str] = []
    assert SG.recover(run_dir, yes=True, overwrite_changed=True, say=said.append) == 0
    text = "\n".join(said)
    assert contents(saves) == OWNED and "could not be removed" not in text and "no longer a half-written copy" not in text
    assert text.count(f"{SG.REMOVED_HALF}: {AUTO}{SG.PART}") == 1


def test_the_guard_does_not_name_a_half_copy_its_put_back_took_as_left_in_place(folders):
    saves, run_dir = folders
    said: list[str] = []
    with guard(saves, run_dir, said):
        lose(saves, "missing")
        (saves / (AUTO + SG.PART)).write_bytes(OWNED[AUTO][:3])
    text = "\n".join(said)
    assert contents(saves) == OWNED and "could not be removed" not in text and "no longer a half-written copy" not in text and f"left in place: {AUTO}{SG.PART}" not in text
    assert "0 new left in place" in text


@pytest.mark.parametrize("answer_", ["overwrite", "keep"])
@pytest.mark.parametrize("state", ["missing", "changed", "intact"])
@pytest.mark.parametrize("what", ["file", "link"])
def test_another_file_of_the_temporary_name_survives_and_a_put_back_it_blocks_fails_aloud(folders, tmp_path, what, state, answer_):
    saves, run_dir = folders
    interrupted(saves, run_dir)
    lose(saves, state)
    part = saves / (AUTO + SG.PART)
    outside = tmp_path / "outside"
    outside.write_bytes(OWNED[AUTO][:3])          # what a link would show is the backup's first bytes: still not this guard's file
    if what == "link":
        part.symlink_to(outside)
    else:
        part.write_bytes(b"someone else's")
    said: list[str] = []
    code = SG.recover(run_dir, yes=True, overwrite_changed=answer_ == "overwrite", keep_current=answer_ == "keep", say=said.append)
    text = "\n".join(said)
    assert part.is_symlink() if what == "link" else part.read_bytes() == b"someone else's"
    assert outside.read_bytes() == OWNED[AUTO][:3] and SG.REMOVED_HALF not in text
    blocked = state == "missing" or (state == "changed" and answer_ == "overwrite")
    if blocked:
        assert code == common.EXIT_IO and f"NOT put back: {AUTO}" in text and str(part) in text and SG.marker_path(saves).is_file()
        assert not (saves / AUTO).exists() if state == "missing" else (saves / AUTO).read_bytes() == b"turn 1300"
        part.unlink()                             # moved away by hand: the retry puts the save back
        assert SG.recover(run_dir, yes=True, overwrite_changed=True, say=said.append) == 0
        assert (saves / AUTO).read_bytes() == OWNED[AUTO]
    else:
        assert code == 0 and (saves / AUTO).read_bytes() == (b"turn 1300" if state == "changed" else OWNED[AUTO])


def test_a_backed_up_file_of_the_temporary_name_is_never_taken_for_a_half_copy(folders):
    saves, run_dir = folders
    (saves / (AUTO + SG.PART)).write_bytes(OWNED[AUTO][:3])
    interrupted(saves, run_dir)
    lose(saves, "missing")
    said: list[str] = []
    assert SG.recover(run_dir, yes=True, say=said.append) == common.EXIT_IO
    assert (saves / (AUTO + SG.PART)).read_bytes() == OWNED[AUTO][:3] and SG.REMOVED_HALF not in "\n".join(said)


def backed_up_parts(saves):
    """Three saves, each beside a backed-up file of its temporary name, then the run dies: two changed, one deleted."""
    owned = {**OWNED, AUTO + SG.PART: b"an own file", INITIAL + SG.PART: OWNED[INITIAL][:3], WB + SG.PART: b"another own file"}
    for rel in (AUTO, INITIAL, WB):
        (saves / (rel + SG.PART)).write_bytes(owned[rel + SG.PART])
    return owned


def move_parts_away(saves, aside):
    """What the refusal asks for. Returns how many there were."""
    parts = [saves / (rel + SG.PART) for rel in (AUTO, INITIAL, WB)]
    there = [p for p in parts if p.exists()]
    for p in there:
        p.rename(aside / f"{len(list(aside.iterdir()))}")
    return len(there)


def lose_three(saves):
    (saves / AUTO).write_bytes(b"turn 1300")
    (saves / INITIAL).unlink()
    (saves / WB).write_bytes(b"new world")


def test_moving_backed_up_files_of_the_temporary_name_away_once_lets_the_retry_finish(folders, tmp_path):
    saves, run_dir = folders
    owned = backed_up_parts(saves)
    interrupted(saves, run_dir)
    lose_three(saves)
    aside = tmp_path / "aside"
    aside.mkdir()
    assert SG.recover(run_dir, yes=True, overwrite_changed=True, say=lambda _m: None) == common.EXIT_IO
    assert move_parts_away(saves, aside) == 3
    said: list[str] = []
    assert SG.recover(run_dir, yes=True, overwrite_changed=True, say=said.append) == 0, said
    assert contents(saves) == owned and not SG.marker_path(saves).exists()


@pytest.mark.parametrize("checks", range(1, 16))
def test_a_put_back_cut_off_after_any_check_finishes_on_the_next_retry(folders, tmp_path, checks):
    saves, run_dir = folders
    owned = backed_up_parts(saves)
    interrupted(saves, run_dir)
    lose_three(saves)
    aside = tmp_path / "aside"
    aside.mkdir()
    move_parts_away(saves, aside)
    seen = []

    def up():                                   # a game comes up after ``checks`` looks
        seen.append(True)
        return len(seen) > checks

    SG.recover(run_dir, yes=True, overwrite_changed=True, running=up, say=lambda _m: None)
    if SG.marker_path(saves).exists():
        # nothing to move again: no part went back before the cut ahead of its save
        assert SG.recover(run_dir, yes=True, overwrite_changed=True, say=lambda _m: None) == 0
    assert contents(saves) == owned and not SG.marker_path(saves).exists()


@pytest.mark.parametrize("left", [0, 4, len(OWNED[AUTO])])
def test_a_put_back_killed_mid_copy_under_a_backed_up_name_finishes_after_one_move(folders, tmp_path, left):
    saves, run_dir = folders
    owned = backed_up_parts(saves)
    interrupted(saves, run_dir)
    lose_three(saves)
    aside = tmp_path / "aside"
    aside.mkdir()
    move_parts_away(saves, aside)
    (saves / (AUTO + SG.PART)).write_bytes(OWNED[AUTO][:left])      # its own temporary copy, as the kill left it
    assert SG.recover(run_dir, yes=True, overwrite_changed=True, say=lambda _m: None) == common.EXIT_IO
    move_parts_away(saves, aside)
    said: list[str] = []
    assert SG.recover(run_dir, yes=True, overwrite_changed=True, say=said.append) == 0, said
    assert contents(saves) == owned


def test_a_half_copy_rewritten_after_it_was_listed_is_kept(folders):
    saves, run_dir = folders
    interrupted(saves, run_dir)
    part = saves / (AUTO + SG.PART)
    part.write_bytes(OWNED[AUTO][:3])
    said: list[str] = []

    def say(line):
        said.append(line)
        if "would be removed" in line:
            part.write_bytes(b"written since it was judged")

    assert SG.recover(run_dir, yes=True, say=say) == 0
    assert part.read_bytes() == b"written since it was judged" and SG.REMOVED_HALF not in "\n".join(said)
    assert f"no longer a half-written copy: {AUTO}{SG.PART}" in "\n".join(said)


@pytest.mark.parametrize("state", ["missing", "intact"])
def test_a_game_that_comes_up_keeps_the_half_copy(folders, state):
    saves, run_dir = folders
    interrupted(saves, run_dir)
    lose(saves, state)
    part = saves / (AUTO + SG.PART)
    part.write_bytes(OWNED[AUTO][:3])
    said: list[str] = []
    up = []

    def say(line):
        said.append(line)
        if "would be removed" in line:
            up.append(True)

    SG.recover(run_dir, yes=True, say=say, running=lambda: bool(up))
    assert part.read_bytes() == OWNED[AUTO][:3] and SG.REMOVED_HALF not in "\n".join(said)


def test_recovery_can_keep_the_current_files(folders):
    saves, run_dir = folders
    interrupted(saves, run_dir)
    harm(saves)
    assert SG.recover(run_dir, yes=True, keep_current=True, say=lambda _m: None) == 0
    assert (saves / WB).read_bytes() == b"new world" and (saves / AUTO).read_bytes() == OWNED[AUTO]
    assert not SG.marker_path(saves).exists()


def test_recovery_writes_nothing_while_a_game_runs_or_a_run_holds_the_backup(folders):
    saves, run_dir = folders
    with guard(saves, run_dir):
        harm(saves)
        assert SG.recover(run_dir, yes=True, overwrite_changed=True, say=lambda _m: None) == 4 and not (saves / AUTO).exists()
    second = run_dir.parent / "second"
    (saves / AUTO).write_bytes(OWNED[AUTO])
    interrupted(saves, second)
    harm(saves)
    assert SG.recover(second, yes=True, overwrite_changed=True, running=lambda: True, say=lambda _m: None) == 3
    assert not (saves / AUTO).exists()


# ---- the launching commands

def game_that_harms(run, monkeypatch, fake_proc=None):
    """The watch that finds the game, which has by then deleted and overwritten saves."""
    saves = run.docs / "Saves"

    def watch(run_dir, launcher_pid, launched, timeout, log):
        harm(saves)
        rr.record_game(run.run_dir, 4242, "1", launcher_pid, launched)
        if fake_proc is not None:
            fake_proc.running(4242)
        return True

    if fake_proc is not None:   # the guard reads the game's start time from the same table
        monkeypatch.setattr(run_lock, "PROC", fake_proc.root)

    prove_games(monkeypatch)
    monkeypatch.setattr(L, "watch_game", watch)
    return saves


def test_launch_hold_puts_the_saves_back_and_says_so(run, monkeypatch, capsys):
    fill(run.docs / "Saves")
    saves = game_that_harms(run, monkeypatch)
    ready(run, answer("launch-started"))
    assert go(run) == 0
    assert contents(saves) == {**OWNED, NEW: b"new"}
    assert f"put back {AUTO}" in capsys.readouterr().out and f"put back {AUTO}" in (run.run_dir / h.LOG_NAME).read_text()


def test_launch_hold_launches_nothing_when_the_saves_cannot_be_backed_up(run, monkeypatch, capsys):
    saves = fill(run.docs / "Saves")
    ini = run.ini.read_bytes()

    def copy2(_src, _dest):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(SG.shutil, "copy2", copy2)
    ready(run, answer("launch-started"))
    assert go(run) != 0
    assert launches(run) == [] and run.ini.read_bytes() == ini and h.backups(run.ini) == [] and contents(saves) == OWNED
    assert "nothing was launched" in capsys.readouterr().err


def test_launch_hold_restore_saves_is_the_recovery_command(run, capsys):
    saves = fill(run.docs / "Saves")
    interrupted(saves, run.run_dir)
    harm(saves)
    ready(run, answer("launch-started"))
    assert go(run) != 0 and launches(run) == []
    assert "--restore-saves" in capsys.readouterr().err
    assert h.main(["--run-dir", str(run.run_dir), "--restore-saves"]) == 3
    assert h.main(["--run-dir", str(run.run_dir), "--restore-saves", "--yes", "--overwrite-changed"]) == 0
    assert contents(saves) == {**OWNED, NEW: b"new"}


def test_new_game_puts_the_saves_back(qs, monkeypatch, capsys):
    fill(qs.docs / "Saves")
    saves = game_that_harms(qs, monkeypatch, qs.proc)
    use(qs, monkeypatch, FakeRepl(qs, qs.proc, [(0, "game")], OBSERVED))
    operator_exits(monkeypatch, qs)
    assert ng.main(args(qs)) == 0
    assert contents(saves) == {**OWNED, NEW: b"new"} and result(qs)["saves_restored"] is True
    assert f"new-game: saves: put back {AUTO}" in capsys.readouterr().out and qs.ini.read_bytes() == QS_INI.encode()


def test_new_game_refuses_a_saves_folder_it_cannot_protect(qs, monkeypatch, tmp_path):
    fill(qs.docs / "Saves")
    (qs.docs / "Saves" / "link").symlink_to(tmp_path)
    use(qs, monkeypatch, FakeRepl(qs, qs.proc, [(0, "game")], OBSERVED))
    assert ng.main(args(qs)) == 4
    assert launches(qs) == [] and qs.ini.read_bytes() == QS_INI.encode()


def test_every_ini_guard_around_a_launch_has_the_saves_guard_outside_it():
    """``start_game`` refuses without a held saves guard; this names the place a new launching command forgets it. Every harness file that
    calls ``IniGuard`` is found, not listed."""
    root = SG.pathlib.Path(SG.__file__).parent
    found = {}
    for path in sorted(root.rglob("*.py")):
        calls = [ln.strip() for ln in path.read_text().splitlines()
                 if re.search(r"\bIniGuard\(", ln) and not ln.lstrip().startswith("class ")]
        if calls:
            found[path.relative_to(root).as_posix()] = calls
    assert {"launch_hold.py", "new_game.py", "save_runs.py"} <= set(found)   # the scan sees the known ones
    bad = [f"{name}: {ln}" for name, calls in found.items() for ln in calls if not ln.startswith("with saves_guard, ")]
    assert bad == []


@pytest.mark.parametrize("command", ["make-save", "probe-load"])
def test_make_save_by_the_operator_and_probe_load_put_the_saves_back(run, fake_proc, monkeypatch, capsys, command):
    run.ini.write_bytes(QS_INI.encode())
    fill(run.docs / "Saves")
    saves = game_that_harms(run, monkeypatch, fake_proc)
    made = saves / "single" / "spike-made.CivBeyondSwordSave"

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
            fake_proc.absent()

    monkeypatch.setattr(save_runs, "repl_status_text", lambda _a: REPL_OK)
    monkeypatch.setattr(save_runs, "make_repl", lambda _a: Repl())
    monkeypatch.setattr(save_runs, "in_game", lambda _repl, _token: "in")
    monkeypatch.setattr(save_runs, "operator_banner", banner)
    run.fake.add(in_place(run), in_place(run), answer("launch-started"))
    more = ["--start", "operator", "--name", "spike-made"]
    if command == "probe-load":
        other = run.tmp / "a.CivBeyondSwordSave"
        other.write_bytes(b"a save")
        more = ["--save", str(other)]
    assert spike.main([command, "--run-dir", str(run.run_dir), "--work-dir", str(run.tmp / "work"), "--mod-root", str(run.tmp / "mod"),
                       "--no-mod", "--poll", "0.01", "--exit-timeout", "5", *more]) == 0
    expected = {**OWNED, NEW: b"new"}
    if command == "make-save":   # the run's own save, made on purpose: it stays
        expected["single/spike-made.CivBeyondSwordSave"] = b"the run's own save"
    assert contents(saves) == expected
    assert f"{command}: saves: put back {AUTO}" in capsys.readouterr().out


# ---- the finish: every recorded launch has ended, and no game is up

GAME, LAUNCHER = 4242, 777


class Clock:
    def __init__(self):
        self.t = 1_800_000_000.0

    def __call__(self):
        return self.t

    def sleep(self, seconds):
        self.t += seconds


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(SG.time, "time", c)
    return c


@pytest.fixture
def procs(fake_proc, monkeypatch):
    """The processes the record's events are read from: the launcher and the game, in the fake table."""
    monkeypatch.setattr(run_lock, "PROC", fake_proc.root)
    fake_proc.process(LAUNCHER, "python3", ["python3"])
    return fake_proc


def end(procs, pid):
    assert (procs.root / str(pid)).exists()
    procs.gone(pid)


def hold(g, run_dir, clock, running):
    h.hold_until_gone(running, lambda _m: None, sleep=clock.sleep, now=clock, settle=45.0, waiting=lambda: SG.outstanding(run_dir, g.earlier),
                      had_game=lambda: SG.had_game(run_dir, g.earlier), may_end=g.close_to_launches)


def states(run_dir):
    return [e["state"] for e in rr.launches(run_dir)]


def test_a_relaunch_that_takes_longer_than_the_settle_time_is_held_from_before_the_quit(folders, clock, procs):
    saves, run_dir = folders
    with guard(saves, run_dir) as g:
        start = clock()
        SG.begin_launch(run_dir, LAUNCHER, start)
        procs.running(GAME, start="10")
        rr.record_game(run_dir, GAME, "10", LAUNCHER, start)
        mark_proven(run_dir)
        steps = {"announced": False, "back": False, "asked": False}

        def running():
            t = clock() - start
            if t >= 5 and not steps["announced"]:          # before the quit
                steps["announced"] = rr.announce_launch(run_dir, LAUNCHER, 900.0)
                end(procs, GAME)
            if t >= 200 and not steps["asked"]:            # far past the settle time
                steps["asked"] = SG.begin_launch(run_dir, LAUNCHER, clock())
            if t >= 260 and not steps["back"]:
                steps["back"] = True
                procs.running(GAME + 1, start="20")
                rr.record_game(run_dir, GAME + 1, "20", LAUNCHER, start)
                mark_proven(run_dir)
                harm(saves)
            if t >= 300 and (procs.root / str(GAME + 1)).exists():
                end(procs, GAME + 1)
            return any((procs.root / str(pid)).exists() for pid in (GAME, GAME + 1))

        hold(g, run_dir, clock, running)
        assert 300 + 45 <= clock() - start < 300 + 50 and states(run_dir) == ["ended", "ended"]
        with pytest.raises(SG.SavesError):                 # closed: a launch from here on is refused
            SG.begin_launch(run_dir, LAUNCHER, clock())
    assert contents(saves) == {**OWNED, NEW: b"new"} and not g.left_open and not SG.marker_path(saves).exists()


def test_a_relaunch_that_is_given_up_ends_the_wait(folders, clock, procs):
    saves, run_dir = folders
    with guard(saves, run_dir) as g:
        announced = rr.announce_launch(run_dir, LAUNCHER, 900.0)
        assert g.close_to_launches() is False
        rr.update_launch(run_dir, announced, ("announced",), state="refused")
        assert g.close_to_launches() is True
    assert not g.left_open and not SG.marker_path(saves).exists()


@pytest.mark.parametrize("how", ["dies", "silent"])
def test_a_launch_that_never_reports_is_a_failure_that_leaves_the_backup_open(folders, clock, procs, how):
    saves, run_dir = folders
    said: list[str] = []
    with guard(saves, run_dir, said) as g:
        start = clock()
        SG.begin_launch(run_dir, LAUNCHER, start)
        if how == "dies":
            end(procs, LAUNCHER)
        hold(g, run_dir, clock, lambda: False)
        waited = clock() - start
        harm(saves)
    assert (waited == 0) if how == "dies" else (waits.GAME_WATCH <= waited < waits.GAME_WATCH + 5)   # an event, or the failure bound
    assert states(run_dir) == ["failed"] and g.left_open and (saves / AUTO).read_bytes() == OWNED[AUTO]
    assert SG.marker_path(saves).is_file() and "--restore-saves" in "\n".join(said)
    with pytest.raises(SG.SavesError, match="Recover first"):
        guard(saves, run_dir).__enter__()
    assert SG.recover(run_dir, yes=True, say=lambda _m: None) == 0 and not SG.marker_path(saves).exists()


def test_recovery_waits_while_a_launch_of_the_run_is_outstanding(folders, clock, procs):
    saves, run_dir = folders
    interrupted(saves, run_dir)
    rr.begin_launch(run_dir, LAUNCHER, clock())      # its launcher outlived the holder
    harm(saves)
    assert SG.recover(run_dir, yes=True, say=lambda _m: None) == 3 and not (saves / AUTO).exists()
    end(procs, LAUNCHER)
    assert SG.recover(run_dir, yes=True, overwrite_changed=True, say=lambda _m: None) == 0


def record_is_locked(run_dir) -> bool:
    with open(run_dir / rr.LOCK_NAME, "a+b") as fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        return False


def test_a_launch_and_the_close_cannot_interleave(folders, clock, procs, monkeypatch):
    """Both hold the record's lock for their whole check-and-write, so one is wholly before the other; then each order is safe."""
    saves, run_dir = folders
    locked: list[bool] = []
    real_record, real_outstanding = rr.begin_launch, SG.outstanding
    monkeypatch.setattr(rr, "begin_launch", lambda *a: (locked.append(record_is_locked(run_dir)), real_record(*a))[1])
    with guard(saves, run_dir) as g:
        launch = SG.begin_launch(run_dir, LAUNCHER, clock())     # launch first: the holder sees it and keeps holding
        monkeypatch.setattr(SG, "outstanding", lambda *a: (locked.append(record_is_locked(run_dir)), real_outstanding(*a))[1])
        assert g.close_to_launches() is False
        SG.require_held(run_dir)
        rr.update_launch(run_dir, launch, ("asked",), state="refused")
        assert g.close_to_launches() is True                     # close first: the launch sees it and is refused
        with pytest.raises(SG.SavesError):
            SG.begin_launch(run_dir, LAUNCHER, clock())
        monkeypatch.setattr(SG, "outstanding", real_outstanding)
    assert locked == [True, True, True] and not record_is_locked(run_dir)


def test_launch_hold_with_no_game_fails_puts_back_and_leaves_the_backup_open(run, monkeypatch, capsys):
    fill(run.docs / "Saves")
    saves = run.docs / "Saves"

    def watch(run_dir, launcher_pid, launched, timeout, log):
        harm(saves)          # a game the harness never saw
        return False

    slept: list[float] = []
    real = h.hold_until_gone
    prove_games(monkeypatch)
    monkeypatch.setattr(L, "watch_game", watch)
    monkeypatch.setattr(h, "hold_until_gone", lambda running, say, **kw: real(running, say, sleep=slept.append, **kw))
    ready(run, answer("launch-started"))
    assert go(run) == h.EXIT_LAUNCH and slept == []     # nothing to wait for: the failure is recorded, and no game was ever up
    out = capsys.readouterr().out
    assert contents(saves) == {**OWNED, NEW: b"new"} and "stays OPEN" in out and "--restore-saves" in out
    assert SG.marker_path(saves).is_file() and states(run.run_dir) == ["failed"]
    backups = list(run.ini.parent.glob("CivilizationIV.ini.bak-*"))
    assert len(backups) == 1 and backups[0].read_bytes() == run.ini.read_bytes()   # the ini guard finishes the same way
    ready(run, answer("launch-started"))
    assert go(run) != 0 and len(launches(run)) == 1


def test_a_relaunch_is_announced_before_the_old_game_is_told_to_quit(folders, monkeypatch):
    _saves, run_dir = folders
    at_quit: list[str] = []

    def quit_game(*_a, **_kw):
        at_quit.extend(states(run_dir))
        raise RuntimeError("stop here")

    monkeypatch.setattr(lifecycle.hq, "quit_game", quit_game)
    with pytest.raises(RuntimeError):
        lifecycle.quit_and_relaunch(SimpleNamespace(run_dir=run_dir), None, None, None, load_save=None, say=lambda _m: None)
    assert at_quit == ["announced"] and states(run_dir) == ["refused"]


# ---- a damaged backup folder: refused, with the way out

@pytest.mark.parametrize("damage", ["unreadable manifest", "no manifest"])
def test_a_damaged_backup_is_never_nothing_to_restore_and_the_refusal_names_the_way_out(folders, damage):
    saves, run_dir = folders
    g = interrupted(saves, run_dir)
    harm(saves)
    after_harm = contents(saves)
    manifest = g.gen / SG.MANIFEST
    if damage == "no manifest":
        manifest.unlink()
    else:
        manifest.write_text("{cut short")
    with pytest.raises(SG.SavesError) as refused:
        SG.recover(run_dir, yes=True, say=lambda _m: None)
    text = str(refused.value)
    assert refused.value.code == common.EXIT_IO and contents(saves) == after_harm and SG.marker_path(saves).is_file()
    assert str(g.gen) in text and str(g.gen / SG.FILES) in text and f"move {g.gen} out of" in text and SG.MARKER_NAME in text
    with pytest.raises(SG.SavesError):
        SG.open_backup(run_dir)
    g.gen.rename(run_dir / "set-aside")     # as the refusal says
    assert SG.recover(run_dir, yes=True, say=lambda _m: None) == 0
    SG.marker_path(saves).unlink()
    with guard(saves, run_dir):
        pass


@pytest.mark.parametrize("how", ["error", "corrupt"])
def test_a_backup_that_could_not_be_made_leaves_no_folder_that_reads_as_damaged(folders, monkeypatch, how):
    saves, run_dir = folders

    def copy2(src, dest):
        if how == "error":
            raise OSError(28, "No space left on device")
        dest.write_bytes(b"short")

    monkeypatch.setattr(SG.shutil, "copy2", copy2)
    with pytest.raises(SG.SavesError):
        guard(saves, run_dir).__enter__()
    assert list((run_dir / SG.GUARD_DIR).iterdir()) == [] and SG.open_backup(run_dir) is None


def test_a_backup_a_live_launch_is_still_copying_is_not_called_damaged(folders, monkeypatch):
    """A second terminal's recovery while the copy runs: told that a launch holds the folder, never to move it."""
    saves, run_dir = folders
    real = SG._copy_verified
    seen: list[SG.SavesError] = []

    def copy(*args):
        if not seen:
            with pytest.raises(SG.SavesError) as refused:
                SG.recover(run_dir, yes=True, say=lambda _m: None)
            seen.append(refused.value)
        real(*args)

    monkeypatch.setattr(SG, "_copy_verified", copy)
    with guard(saves, run_dir):
        pass
    (said,) = seen
    assert said.code == 4 and "still copying" in str(said) and "damaged" not in str(said) and "move " not in str(said)


def test_the_damaged_refusal_says_first_to_check_that_no_launch_is_running(folders):
    saves, run_dir = folders
    g = interrupted(saves, run_dir)
    (g.gen / SG.MANIFEST).unlink()
    with pytest.raises(SG.SavesError, match="First make sure no launch of this run is still running"):
        SG.recover(run_dir, yes=True, say=lambda _m: None)

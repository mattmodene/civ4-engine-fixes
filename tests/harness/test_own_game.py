"""A run touches only its own, proven game (``own_game``): the rule itself, the gate before every console request, the one launch with the real
judge, and the four launching commands with a game that is not proven to be theirs. The quit and the signals are in ``test_hung_quit.py``, the
guided sessions in ``test_own_game_sessions.py``. Synthetic folders and fake process tables only."""

from __future__ import annotations

import json
import subprocess
import types

import pytest
from fake_proc import BOOT_EPOCH, GAME_EXE, mark_proven, record_own_game
from test_launch_hold import INI, go, in_place, ready, run  # noqa: F401  (the fixture: a started run over the fake manager)
from fake_manager import answer
from test_new_game import QS_INI, qs, result  # noqa: F401
from test_profile_run import world  # noqa: F401  (the fixture under `run`)
from test_saves_guard import contents, fill
from test_saves_guard_hardening import CHANGED_LEFT, COMMANDS, Launched

import attach
import common
import launch as L
import launch_hold as h
import map_shot
import new_game
import own_game as og
import profile_run as pr
import repl_client
import run_lock
import run_record as rr
import save_runs
import saves_guard as SG

GAME, OTHER = 4242, 9999


@pytest.fixture
def run_dir(tmp_path):
    d = tmp_path / "run"
    d.mkdir()
    return d


def unproven(run_dir, why="another mod= word"):
    record_own_game(run_dir)
    rr.update_launch(run_dir, rr.launches(run_dir)[-1]["id"], ("seen",), origin="unproven", origin_why=why)


# ---- the rule

def test_the_runs_own_proven_game_is_own_and_gives_its_record(run_dir, fake_proc):
    record_own_game(run_dir)
    fake_proc.running(GAME)
    found = og.require(run_dir)
    assert found.word == og.OWN and found.record["pid"] == GAME


@pytest.mark.parametrize("before", ["nothing", "own", "unproven"])
def test_no_game_is_no_game_whatever_the_record_says(run_dir, fake_proc, before):
    if before != "nothing":
        (record_own_game if before == "own" else unproven)(run_dir)
    assert og.require(run_dir).word == og.NO_GAME
    fake_proc.lingering()
    assert og.require(run_dir).word == og.NO_GAME


@pytest.mark.parametrize(("case", "words"), [
    ("no record", (f"pid {GAME}", "no launch of this run recorded")),
    ("unproven", (f"pid {GAME}", "NOT proven", "another mod= word")),
    ("unproven, another game up", (f"pid {OTHER}", "no launch of this run recorded")),
    ("a second game", (f"pid {OTHER}", f"launched (pid {GAME}, also running)")),
    ("another game after its own", (f"pid {OTHER}", f"launched (pid {GAME}, which has ended)")),
    ("the pid reused", (f"pid {GAME}", "which has ended")),
    ("damaged record", (f"pid {GAME}", "cannot be read")),
    ("unreadable table", ("process table cannot be read",)),
    ("the launch's process died", (f"pid {GAME}", "no launch of this run recorded")),
])
def test_any_other_game_is_foreign_and_the_stop_names_the_pid_the_reason_and_what_to_do(run_dir, fake_proc, case, words):
    if case.startswith("unproven"):
        unproven(run_dir)
    elif case == "the launch's process died":
        rr.begin_launch(run_dir, 777, 1.0)
        entry = rr.launches(run_dir)[-1]
        assert entry["launcher_pid"] == 777
        fake_proc.process(777, "python3", ["python3"])
        rr.begin_launch(run_dir, 777, 1.0)                     # recorded while it lived
        fake_proc.reset()
    elif case != "no record":
        record_own_game(run_dir)
    if case == "damaged record":
        rr.game_path(run_dir).write_text("{not json")
    fake_proc.running(OTHER if case in ("unproven, another game up", "another game after its own") else GAME,
                      start="55" if case == "the pid reused" else "1")
    if case == "a second game":
        fake_proc.running(OTHER, start="9")
    if case == "unreadable table":
        fake_proc.unreadable()
    with pytest.raises(og.NotOwnGame) as e:
        og.require(run_dir)
    text = str(e.value)
    assert all(w in text for w in words), text
    assert e.value.code == 4 and "left running" in text and "nothing is sent to it" in text and "Saves backup of the run stays open" in text
    assert "--restore-ini --yes" in text and "--restore-saves" in text and "profile restore" in text and str(run_dir) in text


@pytest.mark.parametrize("state", ["announced", "asked", "seen"])
def test_a_launch_that_is_not_finished_is_waited_for_until_its_record_changes(run_dir, fake_proc, state):
    if state == "announced":
        rr.announce_launch(run_dir, 1, 900.0)
    else:
        rr.begin_launch(run_dir, 1, 1.0)
    if state == "seen":
        rr.record_game(run_dir, GAME, "1", 1, 1.0)
    fake_proc.running(GAME)
    assert og.require(run_dir).word == og.WAITING
    if state == "seen":                                         # judged: the event that ends the wait
        mark_proven(run_dir)
        assert og.require(run_dir).word == og.OWN


# ---- the gate before a request to the game

@pytest.fixture
def lock_root(tmp_path, monkeypatch, run_dir):
    root = tmp_path / "root"
    monkeypatch.setattr(pr, "run_root", lambda *_a: root)
    return root


def hold_lock(root, run_dir):
    run_lock.acquire(root, "20261214-000000-aaaa", run_dir)


def client(monkeypatch, tmp_path, **kw):
    sent: list[list[str]] = []

    def fake_run(argv, **_kw):
        sent.append(argv)
        return subprocess.CompletedProcess(argv, 0, "session: s\n", "")

    monkeypatch.setattr(repl_client.subprocess, "run", fake_run)
    return repl_client.Repl(tmp_path / "civ4dbg.py", tmp_path / "exchange", **kw), sent


@pytest.mark.parametrize("by", ["the lock", "the run folder"])
def test_a_request_goes_to_the_runs_own_game_only(monkeypatch, tmp_path, fake_proc, run_dir, lock_root, by):
    if by == "the lock":
        hold_lock(lock_root, run_dir)
    repl, sent = client(monkeypatch, tmp_path, run_dir=run_dir if by == "the run folder" else None)
    fake_proc.running(GAME)
    for write in (False, True):
        with pytest.raises(og.NotOwnGame):
            repl.request("print(1)", write=write)
    assert sent == [] and repl.status()[0] == 0 and len(sent) == 1   # --status reads a file: nothing is asked of the game
    record_own_game(run_dir)
    assert repl.request("print(1)")[0] == 0 and len(sent) == 2


def test_with_no_game_or_a_launch_under_way_a_request_is_no_answer(monkeypatch, tmp_path, fake_proc, run_dir, lock_root):
    hold_lock(lock_root, run_dir)
    repl, sent = client(monkeypatch, tmp_path)
    assert repl.request("print(1)")[0] == 3
    rr.begin_launch(run_dir, 1, 1.0)
    fake_proc.running(GAME)
    rc, _out, err = repl.request("print(1)")
    assert rc == 3 and "not finished" in err and sent == []


def test_an_attached_game_has_no_run_and_is_asked(monkeypatch, tmp_path, fake_proc, run_dir, lock_root):
    """`attach` keeps its meaning: its developer started and named the game, and no run holds the lock (attach refuses while one does)."""
    repl, sent = client(monkeypatch, tmp_path)
    fake_proc.running(GAME)
    assert repl.request("print(1)")[0] == 0 and len(sent) == 1


def test_a_lock_that_cannot_be_read_stops_a_request_while_a_game_is_up(monkeypatch, tmp_path, fake_proc, lock_root):
    lock_root.mkdir()
    run_lock.lock_path(lock_root).write_text("{not json")
    repl, sent = client(monkeypatch, tmp_path)
    assert repl.request("print(1)")[0] == 3
    fake_proc.running(GAME)
    with pytest.raises(common.HarnessError, match="not a readable run lock"):
        repl.request("print(1)")
    assert sent == []


def test_a_command_with_a_run_folder_gives_it_to_its_console_client(tmp_path):
    args = types.SimpleNamespace(debug_tools=str(tmp_path), mod_root=str(tmp_path / "mod"), mod_name=None, repl_timeout=1.0, run_dir=str(tmp_path / "r"))
    assert repl_client.make_repl(args).run_dir == tmp_path / "r"
    del args.run_dir
    assert repl_client.make_repl(args).run_dir is None


def test_map_shot_takes_no_attach_record_while_a_harness_run_holds_the_lock(tmp_path, lock_root, run_dir):
    """The check read the lock of the game folder, where there never is one: it looks in the run root."""
    folder = tmp_path / "attached"
    folder.mkdir()
    record = folder / attach.RECORD_NAME
    record.write_text(json.dumps({"schema": 1, "started-by": "user", "go-ahead": "user-launch", "game_dir": str(tmp_path / "game")}))
    hold_lock(lock_root, run_dir)
    env = map_shot.RealEnv(types.SimpleNamespace(attach_record=str(record), run_dir=None))
    with pytest.raises(map_shot.ShotStop) as e:
        env.go_ahead()
    assert "run lock" in str(e.value) and "20261214-000000-aaaa" in str(e.value)


# ---- the launch, with the real watch and the real judge

MOD, SAVE = "Caveman2Cosmos", "my save.CivBeyondSwordSave"
WORDS = [f"Z:\\g\\{GAME_EXE}.exe", f"mod= mods\\{MOD}", f'/FXSLOAD="Z:\\runs\\civml saves\\{SAVE}']


def ticks(epoch: float) -> str:
    return str(int((epoch - BOOT_EPOCH) * L.os.sysconf("SC_CLK_TCK")))


def start_with_the_real_judge(run, fake_proc, monkeypatch, tmp_path, *, words=WORDS, manager=0.0, after=5.0, before=lambda: None):
    """``start_game`` with only the manager and the clock faked: the call takes ``manager`` seconds, the game starts ``after`` seconds after
    the reply with ``words``."""
    clock = {"t": BOOT_EPOCH + 10_000.0}
    monkeypatch.setattr(h.time, "time", lambda: clock["t"])
    fill(run.docs / "Saves")
    replies = {"start": None}

    class Client:
        def launch(self, *_a, **_kw):
            clock["t"] += manager
            replies["start"] = clock["t"] + after
            return types.SimpleNamespace(exit=h.mgr.EXIT_DONE, out={"applied": False}, reason=None)

    def appear(_seconds):
        before()
        clock["t"] += after
        fake_proc.running(GAME, start=ticks(replies["start"]))
        (fake_proc.root / str(GAME) / "cmdline").write_bytes(b"".join(w.encode() + b"\0" for w in words))

    real_watch = L.watch_game
    monkeypatch.setattr(h.L, "watch_game", lambda *a, **kw: real_watch(*a, **{**kw, "sleep": appear}))
    monkeypatch.setattr(h.mgr, "profile_ref", lambda _r: {"name": "p"})
    copy = tmp_path / "civml saves" / SAVE
    copy.parent.mkdir()
    copy.write_bytes(b"a save")
    said: list[str] = []
    with SG.SavesGuard(run.docs / "Saves", run.run_dir, said.append):
        try:
            return h.start_game(run.run, Client(), MOD, copy, said.append), None
        except h.NotOurGame as exc:
            return None, exc
        finally:
            fake_proc.absent()


@pytest.fixture
def real_judge(world, monkeypatch):  # noqa: F811
    """The started run of ``test_launch_hold`` with nothing of the launch replaced."""
    import test_launch_hold

    watch, judge = L.watch_game, SG.judge_game
    w = test_launch_hold.started(world, monkeypatch)
    monkeypatch.setattr(L, "watch_game", watch)
    monkeypatch.setattr(SG, "judge_game", judge)
    return w


def test_the_launch_asks_for_the_mod_and_the_save_and_its_own_game_is_proven(real_judge, fake_proc, monkeypatch, tmp_path):
    """The manager takes 300 s to answer: the window runs from its reply, not from the call."""
    pid, stopped = start_with_the_real_judge(real_judge, fake_proc, monkeypatch, tmp_path, manager=300.0)
    entry = rr.launches(real_judge.run_dir)[-1]
    assert stopped is None and pid == GAME and entry["origin"] == "proven" and entry["save_word"] == "matched" and entry["argv"] == WORDS


@pytest.mark.parametrize(("words", "after", "why"), [
    (WORDS[:1], 5.0, "mod"),
    ([WORDS[0], "mod= mods\\Other"], 5.0, "mod"),
    (WORDS, 90.0, "after the manager's reply"),
])
def test_a_game_that_is_not_proven_stops_the_launch_and_no_caller_gets_a_pid(real_judge, fake_proc, monkeypatch, tmp_path, words, after, why):
    pid, stopped = start_with_the_real_judge(real_judge, fake_proc, monkeypatch, tmp_path, words=words, after=after)
    assert pid is None and stopped.code == og.EXIT_NOT_OWN and f"pid {GAME}" in str(stopped) and why in str(stopped) and "NEXT" in str(stopped)
    assert rr.launches(real_judge.run_dir)[-1]["origin"] == "unproven"


def test_a_passing_zombie_of_another_program_leaves_the_runs_own_game_proven(real_judge, fake_proc, monkeypatch, tmp_path):
    """The detector lists a pid that is gone at the second look (follow-up 2): it is no game, so it says nothing against the run's own."""
    real = common.game_state
    zombie = [common.GameState(common.STATE_RUNNING, (31337,), "")]
    armed: list[bool] = []

    def game_state(*a, **kw):
        return zombie.pop() if armed and zombie else real(*a, **kw)

    monkeypatch.setattr(common, "game_state", game_state)
    real_begin = SG.begin_launch
    monkeypatch.setattr(SG, "begin_launch", lambda *a: (real_begin(*a), armed.append(True))[0])
    monkeypatch.setattr(SG, "WATCH_SECONDS", 3600.0)           # the guard's own watcher takes none of the scripted looks
    pid, stopped = start_with_the_real_judge(real_judge, fake_proc, monkeypatch, tmp_path)
    assert zombie == [] and stopped is None and pid == GAME and not rr.launches(real_judge.run_dir)[-1].get("others")


@pytest.mark.parametrize("before", ["an older game", "two games", "an unreadable table"])
def test_a_game_seen_up_before_the_record_is_noted_and_makes_it_unproven(run_dir, fake_proc, before):
    launched = BOOT_EPOCH + 1000.0
    rr.begin_launch(run_dir, 1, launched)
    if before == "an older game":
        fake_proc.running(OTHER, start=ticks(launched - 100))
    elif before == "two games":
        fake_proc.running(OTHER, OTHER + 1, start=ticks(launched + 1))
    else:
        fake_proc.unreadable()

    def sleep(_s):
        fake_proc.reset()
        fake_proc.running(GAME, start=ticks(launched + 2))

    assert L.watch_game(run_dir, 1, launched, sleep=sleep, log=lambda _m: None)
    assert rr.launches(run_dir)[-1]["others"] is True
    assert "another game was seen" in SG.judge_game(run_dir, rr.launches(run_dir)[-1]["id"], None, None, launched)


# ---- the launching commands

class SilentRepl:
    """A console client whose status file may be read (before the launch) and that is never asked anything of the game."""

    def status(self):
        return 0, "before"

    def __getattr__(self, name):
        raise AssertionError(f"the game was asked: {name}")


@pytest.mark.parametrize("command", COMMANDS)
def test_every_command_stops_at_a_game_that_is_not_proven_to_be_its_own(command, request, monkeypatch, capsys):
    """Nothing is asked of the game or the operator, the ini is not written under it, the backup stays open, and the exit code is 4."""
    launched = Launched(command, request, monkeypatch)
    w, asked = launched.w, []
    fake_proc = launched.procs
    before = QS_INI if command != "launch-hold" else INI

    def judge(run_dir, launch_id, *_a):
        fake_proc.running(GAME)
        rr.update_launch(run_dir, launch_id, ("seen",), origin="unproven", origin_why="another mod= word")
        return "another mod= word"

    monkeypatch.setattr(SG, "judge_game", judge)
    monkeypatch.setattr(h.pr, "check_lock_is_ours", lambda _r: None)
    monkeypatch.setattr(save_runs, "make_repl", lambda _a: SilentRepl())
    monkeypatch.setattr(save_runs, "operator_banner", lambda *a: asked.append(a))
    held: list[bytes] = []
    if command == "launch-hold":    # it only holds the ini until that game has ended
        real_hold = h.hold_until_gone

        def hold(running, say, **kw):
            assert running()
            held.append(w.ini.read_bytes())
            fake_proc.absent()
            return real_hold(running, say, **kw)

        monkeypatch.setattr(h, "hold_until_gone", hold)
    assert launched() == og.EXIT_NOT_OWN
    err = capsys.readouterr()
    text = err.out + err.err
    assert f"pid {GAME}" in text and "another mod= word" in text and "NEXT" in text and "--restore-saves" in text
    assert SG.marker_path(launched.saves).is_file()
    if command == "launch-hold":
        assert rr.hold_exit(w.run_dir, []) == og.EXIT_NOT_OWN
        assert held != [before.encode()] and w.ini.read_bytes() == before.encode() and contents(launched.saves) == CHANGED_LEFT
    else:
        assert [a for a in asked if a[2].startswith("Exit Game")] == []
        (backup,) = h.backups(w.ini)          # the one `--restore-ini` puts back
        assert w.ini.read_bytes() != before.encode() and backup.read_bytes() == before.encode()
    if command == "new-game":
        assert result(w)["ini_restored"] is False


def test_the_owners_game_started_after_a_failed_launch_is_never_the_runs(run, fake_proc, monkeypatch):  # noqa: F811
    """The launch brought no game; the player's own is up when the run looks again."""
    monkeypatch.setattr(L, "watch_game", lambda *_a, **_kw: False)
    fill(run.docs / "Saves")
    ready(run, answer("launch-started"))
    assert go(run) != 0
    fake_proc.running(GAME)
    assert og.standing(run.run_dir).word == og.FOREIGN


def test_the_wait_for_the_operators_exit_is_not_shown_for_another_game(run_dir, fake_proc, monkeypatch):
    shown: list[object] = []
    monkeypatch.setattr(save_runs, "operator_banner", lambda *a: shown.append(a))
    fake_proc.running(OTHER)
    with pytest.raises(og.NotOwnGame):
        save_runs.await_operator_exit(1.0, "make-save", run_dir)
    assert shown == []


@pytest.mark.parametrize("when, said, restored", [
    ("before the launch", "no game was ended; the Saves folder and the ini are as they were before", True),
    ("in the launch", "a game is still running and was not ended; NOT restored: the Saves folder (see above) and the ini (its backup is", False),
    ("in the game", "the game was ended; the Saves folder and the ini are as they were before", True)])
@pytest.mark.parametrize("command", ["make-save", "probe-load"])
def test_an_interrupted_save_run_says_what_it_really_left(command, when, said, restored, request, monkeypatch, capsys):
    def interrupt(*_a, **_kw):
        raise KeyboardInterrupt

    launched = Launched(command, request, monkeypatch, interrupt if when == "in the launch" else lambda _g: None)
    if when == "before the launch":
        monkeypatch.setattr(save_runs, "_launch", interrupt)
    elif when == "in the game":
        monkeypatch.setattr(save_runs, "in_game", interrupt)
    assert launched() == (save_runs.EXIT_INTERRUPTED if restored else common.EXIT_IO)
    assert said in capsys.readouterr().err and (launched.w.ini.read_bytes() == QS_INI.encode()) == restored


OWNER_INI = b"[CONFIG]\r\nthe owner's own settings, saved in their game\r\n"


@pytest.mark.parametrize("command", COMMANDS)
def test_settings_saved_in_another_game_are_kept_when_the_ini_is_put_back(command, request, monkeypatch, capsys):
    """The player's own game writes the ini while a run holds it. launch-hold waits for its end and puts the ini back; the others leave the ini
    under that game, and ``--restore-ini`` puts it back later. Either way what the player saved is copied to a file that is named."""
    def owners_game():
        launched.procs.absent()
        launched.procs.running(OTHER, start="99")
        launched.w.ini.write_bytes(OWNER_INI)

    def then(guard):
        if command == "launch-hold":
            owners_game()
            guard.observe()
            launched.procs.absent()

    launched = Launched(command, request, monkeypatch, then)
    w, before = launched.w, (INI if command == "launch-hold" else QS_INI).encode()
    if command == "new-game":     # the run's own game was up, and the player's is in its place when the run comes to end it
        real = new_game.await_new_game
        monkeypatch.setattr(new_game, "await_new_game", lambda *a, **kw: (real(*a, **kw), owners_game())[0])
    elif command != "launch-hold":
        monkeypatch.setattr(save_runs, "in_game", lambda _repl, _token: (owners_game(), "in")[1])
    code = launched()
    text = capsys.readouterr().out
    if command == "launch-hold":
        assert code == common.EXIT_IO and h.backups(w.ini) == []
    else:
        assert code == og.EXIT_NOT_OWN and w.ini.read_bytes() == OWNER_INI, "the ini is left alone under a game that is not the run's"
        (backup,) = h.backups(w.ini)
        assert backup.read_bytes() == before
        launched.procs.absent()
        said: list[str] = []
        assert h.restore_ini(w.ini, w.run_dir, True, common.game_running, said.append) == 0
        text = "\n".join(said)
    (kept,) = w.ini.parent.glob("*.kept-*")
    assert w.ini.read_bytes() == before and kept.read_bytes() == OWNER_INI and str(kept) in text and h.backups(w.ini) == []

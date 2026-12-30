"""new_game.py (``civ4-test new-game``) and ``make-save --start quickstart`` over the fake manager, the fake process table and a fake console:
every exit path of the unattended new game. Covered: the game detected through a NEW session's ``context: game``; the read-back of what
it honours in the result JSON; the end through the automation module's quit (accepted and ``result=called`` in the loader log) and each
fallback to the operator's Exit Game block (the quit not staged, refused, unanswered, or the game not ending); ``quickstart-not-honoured``
for a menu that lasts and for no session (exit 16, nothing saved, the ini restored, the wrapper removed); the game ending early; the size
check (new-game exit 1, make-save refuses to save) with its mutation proof; the ini restore with its mutation proof; the save recorded by
exclusive create with its sha256. Nothing here starts a game or writes in a game folder.
"""

from __future__ import annotations

import json
import pathlib

import pytest
from fake_proc import prove_games
from fake_manager import answer
from game_python import GamePython
from test_launch_hold import in_place, launches, run  # noqa: F401  (the fixture: a started run over the fake manager)
from test_markers import REPL_NO_WRITE, REPL_OK
from test_profile_run import world  # noqa: F401

import automation_log as AL
import launch as L
import mapscript_wrapper as mw
import new_game as ng
import run_record as rr
import save_runs
import spike
from saves import SAVE_EXT, SAVES_RECORD_DIR, saves_folder

QS_INI = ("[CONFIG]\r\nAutoSaveInterval = 4\r\nHidePythonExceptions = 0\r\nquickstart = 0\r\nmaprandseed = 0\r\n[GAME]\r\n"
          "QuickHandicap = HANDICAP_NOBLE\r\ngametype = singlePlayer\r\nMap = C2C_FlexibleSpace\r\nWorldSize = WORLDSIZE_GIANT\r\n"
          "SeaLevel = SEALEVEL_MEDIUM\r\nClimate = CLIMATE_TEMPERATE\r\nGameSpeed = GAMESPEED_LONG\r\nEra = C2C_ERA_PREHISTORIC\r\n")
LOG_NAME = "civ4ml-game-20261214T100000Z-0000000001.log"
MODULE = "seq=0000000001 10:00:00 tid=1 INFO core mod: level=info module=automation automation: "


class FakeRepl:
    """The console of the run's game: a scripted list of status answers, the read-back, the module's quit (its log lines and the game's end),
    the save."""

    def __init__(self, w, fake_proc, statuses, observed=None, quit_mode="ok", save_target=None):
        self.w, self.proc = w, fake_proc
        self.statuses = list(statuses)
        self.observed = observed or {}
        self.quit_mode = quit_mode
        self.dismiss_mode = "ok"        # ok | python-error | write-off | silent
        self.dismiss_lefts: list[int] = []   # what successive asks report as left (the Dawn of Man needed three, run 5); empty: left=0 at once
        self.save_target = save_target
        self.loaded = 0                 # the launches whose map script was imported
        self.late_logs = False          # True: the game's Python logs are written only as it ends
        self.requests: list[tuple[str, bool]] = []
        self.saves: list[str] = []
        self.seen_during_game: dict = {}

    def status(self):
        return 0, "token-before"

    def load_map_script(self) -> None:
        """What the engine does before a new game is up: import the ini's map script (``game_python``), and start its two Python logs anew."""
        maps = self.w.tmp / "mod" / "PrivateMaps"
        self.python, name = GamePython(maps), ng.ini_value(self.w.ini.read_text(), "GAME", "Map")
        self.script = self.python.start(name) if name in self.python.scripts else None
        if not self.late_logs:
            self.write_logs()

    def write_logs(self) -> None:
        logs = self.w.docs / "Logs"
        logs.mkdir(exist_ok=True)
        for name, lines in ((mw.GameLogs.DBG, self.python.out), (mw.GameLogs.ERR, self.python.err)):
            (logs / name).write_text("".join(line + "\n\n" for line in lines))

    def status_fields(self):
        if len(launches(self.w)) > self.loaded:
            self.loaded = len(launches(self.w))
            self.load_map_script()
        if not self.statuses:
            return 3, {}
        item = self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]
        if item == "exit":
            self.proc.absent()
            return 3, {}
        rc, ctx = item
        return rc, {"session": "token-new", "context": ctx, "ENABLE": "present", "ENABLE_WRITE": "present"}

    def log(self, text: str) -> None:
        folder = self.w.game / "civ4ml"
        folder.mkdir(parents=True, exist_ok=True)
        with open(folder / LOG_NAME, "a") as fh:
            fh.write(text)

    def request(self, code, write=False, timeout=None, **_kw):
        self.requests.append((code, write))
        if "automationStage('dismiss-popups')" in code:
            self.dismissed = getattr(self, "dismissed", 0) + 1
            if self.dismiss_mode == "ok":
                left = self.dismiss_lefts.pop(0) if self.dismiss_lefts else 0
                n = self.dismissed
                self.log(MODULE + f"accepted command=dismiss-popups seq={n}\n" + MODULE + f"command=dismiss-popups seq={n} result=called closed=1 cleared=1 left={left}\n")
            elif self.dismiss_mode == "python-error":
                self.log(MODULE + "accepted command=dismiss-popups seq=1\n" + MODULE + "command=dismiss-popups seq=1 result=python-error\n")
            elif self.dismiss_mode == "write-off":
                return 5, "", "refused: no ENABLE_WRITE"
            return 0, f"staged={self.dismissed}\n", ""
        if "automationStage('quit')" in code:
            if self.quit_mode == "write-off":
                return 5, "", "refused: no ENABLE_WRITE"
            if self.quit_mode == "refused":
                self.log(MODULE + "command=quit seq=1 result=gate-kind kind=hotseat\n")
            elif self.quit_mode in ("ok", "hang"):
                if self.late_logs:
                    self.write_logs()
                self.log(MODULE + "accepted command=quit seq=1\n" + MODULE + "command=quit seq=1 result=called\n")
                if self.quit_mode == "ok":
                    self.proc.absent()
            return 0, "staged=1\n", ""
        if code == ng.readback_code():
            self.seen_during_game["wrapper"] = sorted(p.name for p in (self.w.tmp / "mod" / "PrivateMaps").glob("*"))
            self.seen_during_game["ini"] = self.w.ini.read_text()
            return 0, "".join(f"{k}={v}\n" for k, v in self.observed.items()), ""
        raise AssertionError(f"unexpected request {code!r}")

    def save_game(self, win):
        self.saves.append(win)
        self.save_target.parent.mkdir(parents=True, exist_ok=True)
        self.save_target.write_bytes(b"a saved game")
        return 0, "saved"


OBSERVED = {"mapscript": "C2C_FlexibleSpace", "grid_w": "64", "grid_h": "48", "worldsize": "WORLDSIZE_GIANT", "sealevel": "SEALEVEL_MEDIUM",
            "climate": "CLIMATE_TEMPERATE", "gamespeed": "GAMESPEED_LONG", "era": "C2C_ERA_PREHISTORIC", "handicap": "HANDICAP_NOBLE",
            "players": "7", "humans": "1", "turn": "0", "network": "0", "hotseat": "0", "pbem": "0", "options": "0,2"}


@pytest.fixture
def qs(run, fake_proc, monkeypatch):
    """The run with a quickstart-capable ini, the installed mod's map folder, the console switched on with write mode, and a launch that
    makes the fake game (pid 4242) appear in the fake process table."""
    run.ini.write_bytes(QS_INI.encode())
    (run.tmp / "mod" / "PrivateMaps").mkdir(parents=True)
    (run.tmp / "mod" / "PrivateMaps" / "C2C_Target.py").write_text("def getGridSize(argsList):\n    return (10, 6)\n")
    state = {"text": REPL_OK}
    monkeypatch.setattr(save_runs, "repl_status_text", lambda a: state["text"])
    run.repl_state = state

    def watch(run_dir, launcher_pid, launched, timeout, log):
        rr.record_game(run.run_dir, 4242, "1", launcher_pid, launched)
        fake_proc.running(4242)
        return True

    prove_games(monkeypatch)
    monkeypatch.setattr(L, "watch_game", watch)
    run.fake.add(in_place(run), in_place(run), answer("launch-started"))
    run.proc = fake_proc
    return run


def use(w, monkeypatch, repl) -> FakeRepl:
    monkeypatch.setattr(save_runs, "make_repl", lambda a: repl)
    return repl


def args(w, *more: str) -> list[str]:
    return ["--run-dir", str(w.run_dir), "--work-dir", str(w.tmp / "work"), "--mod-root", str(w.tmp / "mod"), "--no-mod", "--poll", "0.01", "--quit-notice", "0",
            "--menu-timeout", "0.05", "--load-timeout", "5", "--quit-accept-timeout", "0.2", "--command-timeout", "0.2", "--exit-timeout", "1", *more]


def result(w) -> dict:
    (path,) = sorted(w.run_dir.glob("new-game-*.json"))
    return json.loads(path.read_text())


def operator_exits(monkeypatch, w) -> list[str]:
    """The operator's Exit Game block, seen: the fake game ends when it is shown."""
    shown: list[str] = []

    def banner(_out, step, action, _lines):
        shown.append(action)
        w.proc.absent()

    monkeypatch.setattr(save_runs, "operator_banner", banner)
    return shown


# ---- the happy path

def test_a_new_game_is_detected_read_back_and_ended_through_the_modules_quit(qs, monkeypatch, capsys):
    repl = use(qs, monkeypatch, FakeRepl(qs, qs.proc, [(0, "menu"), (0, "game")], OBSERVED))
    shown = operator_exits(monkeypatch, qs)
    assert ng.main(args(qs, "--world-size", "WORLDSIZE_SMALL", "--map-seed", "7")) == 0
    r = result(qs)
    assert r["outcome"] == "started" and r["ended_by"] == "module" and r["ini_restored"] is True and shown == []
    assert r["ini_set"]["CONFIG.quickstart"] == "1" and r["ini_set"]["GAME.gametype"] == "singlePlayer"
    assert r["ini_set"]["GAME.WorldSize"] == "WORLDSIZE_SMALL" and r["ini_set"]["CONFIG.maprandseed"] == "7"
    h = r["honoured"]
    assert h["worldsize"] == {"ini": "WORLDSIZE_SMALL", "observed": "WORLDSIZE_GIANT", "honoured": False}
    assert h["climate"]["honoured"] is True and h["script"]["honoured"] is True and h["players"]["observed"] == "7"
    assert h["single_player"]["honoured"] is True and h["map_seed"]["honoured"] is None
    assert "quickstart = 1" in repl.seen_during_game["ini"] and qs.ini.read_bytes() == QS_INI.encode()
    stage = [w for c, w in repl.requests if "automationStage('quit')" in c]
    read = [w for c, w in repl.requests if c == ng.readback_code()]
    assert stage == [True] and read == [False]                  # the quit is the one write; the read-back is read only
    assert len(launches(qs)) == 1


def test_a_size_and_options_place_a_wrapper_for_the_launch_only(qs, monkeypatch):
    obs = {**OBSERVED, "mapscript": mw.WRAPPER_NAME, "grid_w": "64", "grid_h": "48", "options": "0,3"}
    repl = use(qs, monkeypatch, FakeRepl(qs, qs.proc, [(0, "game")], obs))
    assert ng.main(args(qs, "--map-script", "C2C_Target", "--size", "64x48", "--map-option", "1=3")) == 0
    assert repl.seen_during_game["wrapper"] == ["C2C_Target.py", "CefNewGame.py"]
    assert sorted(p.name for p in (qs.tmp / "mod" / "PrivateMaps").iterdir()) == ["C2C_Target.py"]
    assert not (qs.run_dir / ng.MAPSCRIPT_LEDGER).exists()
    r = result(qs)
    assert r["map"]["kind"] == "wrapper" and r["honoured"]["grid"]["honoured"] is True and r["honoured"]["map_options"]["honoured"] is True
    assert "Map = CefNewGame" in repl.seen_during_game["ini"]


# ---- a map script the game could not load: the game starts a map of its own

BROKEN = "raise ValueError('no such thing')\n"


@pytest.mark.parametrize("late", [False, True])
@pytest.mark.parametrize("script, more", [("C2C_Target", ("--size", "64x48")), ("C2C_Broken", ())])
def test_a_map_script_that_did_not_load_is_a_failure_that_quotes_the_games_log(qs, monkeypatch, capsys, script, more, late):
    (qs.tmp / "mod" / "PrivateMaps" / f"{script}.py").write_text(BROKEN)
    repl = use(qs, monkeypatch, FakeRepl(qs, qs.proc, [(0, "game")], OBSERVED))
    repl.late_logs = late
    assert ng.main(args(qs, "--map-script", script, *more)) == ng.EXIT_FAILED
    r, err = result(qs), capsys.readouterr().err
    name = "CefNewGame" if more else script
    assert (r["outcome"], r["ended_by"], r["ini_restored"]) == ("map-script-failed", "module", True)
    assert f"`ValueError: no such thing` / `Failed to load python module {name}.`" in err and err.count("map-script-failed") == 1
    assert ("[CefNewGame] ERROR: the target C2C_Target could not be loaded: ValueError" in err) is bool(more)
    assert any(c == ng.readback_code() for c, _w in repl.requests) is late             # nothing is asked of a game that is not the one wanted


def test_a_failure_an_older_session_logged_does_not_count(qs, monkeypatch):
    (qs.docs / "Logs").mkdir(exist_ok=True)
    (qs.docs / "Logs" / mw.GameLogs.ERR).write_text("Failed to load python module C2C_FlexibleSpace.\n")
    monkeypatch.setattr(FakeRepl, "write_logs", lambda self: None)                     # this session logs nothing
    use(qs, monkeypatch, FakeRepl(qs, qs.proc, [(0, "game")], OBSERVED))
    assert ng.main(args(qs)) == 0


def test_a_game_that_stays_at_the_menu_after_its_map_script_failed_names_the_script(qs, monkeypatch, capsys):
    (qs.tmp / "mod" / "PrivateMaps" / "C2C_Broken.py").write_text(BROKEN)
    use(qs, monkeypatch, FakeRepl(qs, qs.proc, [(0, "menu")], OBSERVED))
    assert ng.main(args(qs, "--map-script", "C2C_Broken")) == ng.EXIT_FAILED
    assert result(qs)["outcome"] == "map-script-failed" and "Failed to load python module C2C_Broken." in capsys.readouterr().err


def test_make_save_saves_nothing_of_a_game_whose_map_script_failed(qs, monkeypatch):
    (qs.tmp / "mod" / "PrivateMaps" / "C2C_Target.py").write_text(BROKEN)
    repl = use(qs, monkeypatch, FakeRepl(qs, qs.proc, [(0, "game")], OBSERVED, save_target=save_path(qs, "never")))
    assert spike.main(["make-save", "--name", "never", "--map-script", "C2C_Target", "--size", "64x48", *args(qs)]) == ng.EXIT_FAILED
    assert repl.saves == [] and result(qs)["outcome"] == "map-script-failed"


def test_a_script_failure_seen_only_as_the_game_ends_takes_the_record_back_and_never_the_save(qs, monkeypatch, capsys):
    (qs.tmp / "mod" / "PrivateMaps" / "C2C_Target.py").write_text(BROKEN)
    target = save_path(qs, "late")
    repl = use(qs, monkeypatch, FakeRepl(qs, qs.proc, [(0, "game")], OBSERVED, save_target=target))
    repl.late_logs = True
    assert spike.main(["make-save", "--name", "late", "--map-script", "C2C_Target", "--size", "64x48", *args(qs)]) == ng.EXIT_FAILED
    assert target.read_bytes() == b"a saved game" and not (qs.tmp / "work" / SAVES_RECORD_DIR / "late.json").exists()
    assert str(target) in capsys.readouterr().err and result(qs)["save"]["path"] == str(target) and result(qs)["save"]["record"] is None


# ---- quickstart-not-honoured, and the game ending early

def test_a_menu_that_lasts_is_quickstart_not_honoured_with_nothing_saved_the_ini_restored_and_the_wrapper_removed(qs, monkeypatch, capsys):
    repl = use(qs, monkeypatch, FakeRepl(qs, qs.proc, [(0, "menu")], OBSERVED))
    assert ng.main(args(qs, "--map-script", "C2C_Target", "--size", "64x48")) == ng.EXIT_NOT_HONOURED
    assert ng.NOT_HONOURED in capsys.readouterr().err
    r = result(qs)
    assert r["outcome"] == ng.NOT_HONOURED and r["ended_by"] == "module" and r["ini_restored"] is True
    assert qs.ini.read_bytes() == QS_INI.encode()
    assert sorted(p.name for p in (qs.tmp / "mod" / "PrivateMaps").iterdir()) == ["C2C_Target.py"]
    assert not any(c == ng.readback_code() for c, _w in repl.requests)


def test_no_session_from_the_new_game_is_quickstart_not_honoured(qs, monkeypatch):
    use(qs, monkeypatch, FakeRepl(qs, qs.proc, [(3, None)], OBSERVED))
    assert ng.main([*args(qs), "--load-timeout", "0.05"]) == ng.EXIT_NOT_HONOURED
    assert result(qs)["outcome"] == ng.NOT_HONOURED and qs.ini.read_bytes() == QS_INI.encode()


def test_the_game_ending_before_a_game_started_is_game_exited(qs, monkeypatch):
    use(qs, monkeypatch, FakeRepl(qs, qs.proc, ["exit"], OBSERVED))
    assert ng.main(args(qs)) == ng.EXIT_FAILED
    r = result(qs)
    assert r["outcome"] == "game-exited" and r["ended_by"] == "gone" and qs.ini.read_bytes() == QS_INI.encode()


def test_a_new_game_of_another_size_is_exit_1_and_still_ended(qs, monkeypatch):
    use(qs, monkeypatch, FakeRepl(qs, qs.proc, [(0, "game")], {**OBSERVED, "grid_w": "60"}))
    assert ng.main(args(qs, "--map-script", "C2C_Target", "--size", "64x48")) == ng.EXIT_FAILED
    r = result(qs)
    assert r["outcome"] == "size-not-honoured" and r["honoured"]["grid"]["honoured"] is False and r["ended_by"] == "module"


# ---- the quit and its fallback

@pytest.mark.parametrize("mode,why", [("refused", "refused the quit"), ("write-off", "was not staged")])
def test_a_quit_that_does_not_end_the_game_falls_back_to_the_operators_exit_game_block(qs, monkeypatch, capsys, mode, why):
    use(qs, monkeypatch, FakeRepl(qs, qs.proc, [(0, "game")], OBSERVED, quit_mode=mode))
    shown = operator_exits(monkeypatch, qs)
    assert ng.main(args(qs)) == 0
    assert shown == ["Exit Game (quit to the desktop)"] and result(qs)["ended_by"] == "operator"
    assert why in capsys.readouterr().out


def test_a_quit_that_hangs_after_the_module_took_it_is_the_ladder_a_fail_hung_quit_and_never_the_operator(qs, monkeypatch, capsys):
    """The module accepted the quit and the game stays up: after the (here shortened) 120 s the escalation sends SIGTERM to the recorded
    pid only; the run's result is a FAIL with the reason hung-quit and exit 1, and the operator's block is not shown."""
    import hung_quit as hq

    sent: list[tuple[int, int]] = []
    monkeypatch.setattr(hq, "SEND", lambda pid, sig, fd=None: (sent.append((pid, int(sig))), qs.proc.absent()))
    monkeypatch.setattr(hq, "ACCEPTED_WAIT", 0.05)
    use(qs, monkeypatch, FakeRepl(qs, qs.proc, [(0, "game")], OBSERVED, quit_mode="hang"))
    shown = operator_exits(monkeypatch, qs)
    assert ng.main(args(qs)) == ng.EXIT_FAILED
    r = result(qs)
    assert sent == [(4242, 15)] and shown == []
    assert (r["outcome"], r["verdict"], r["reason"], r["ended_by"]) == ("hung-quit", "FAIL", "hung-quit", "hung-quit")
    assert r["hung_quit"]["outcome"] == "terminated" and r["ini_restored"] is True
    assert list(qs.run_dir.glob("hung-quit-1.json"))


def test_a_hung_quit_the_ladder_refused_and_the_operator_never_ends_is_still_recorded_as_the_fail_hung_quit(qs, monkeypatch, capsys):
    """The ladder's signal fails (the game stays up) and the operator never exits: the Exit Game wait times out (exit 3, the game is still up),
    and the result file STILL holds the FAIL ``hung-quit`` with the ladder's record; nothing is relaunched."""
    import errno

    import hung_quit as hq

    sent: list[int] = []

    def refuse(pid, sig, fd=None):
        sent.append(int(sig))
        raise OSError(errno.EPERM, "Operation not permitted")

    monkeypatch.setattr(hq, "SEND", refuse)
    monkeypatch.setattr(hq, "ACCEPTED_WAIT", 0.05)
    use(qs, monkeypatch, FakeRepl(qs, qs.proc, [(0, "game")], OBSERVED, quit_mode="hang"))
    shown: list[str] = []
    monkeypatch.setattr(save_runs, "operator_banner", lambda _o, _s, action, _l: shown.append(action))   # the operator never exits
    rc = ng.main(args(qs, "--exit-timeout=-1"))
    assert rc == 3 and shown == ["Exit Game (quit to the desktop)"] and sent == [15]
    assert "still running" in capsys.readouterr().err
    r = result(qs)
    assert (r["outcome"], r["verdict"], r["reason"]) == ("hung-quit", "FAIL", "hung-quit")
    assert r["ended_by"] == "still-running" and r["hung_quit"]["outcome"] == "refused" and list(qs.run_dir.glob("hung-quit-1.json"))


def test_a_hung_quit_stays_a_fail_when_another_game_is_up_before_the_operators_block(qs, monkeypatch):
    import hung_quit as hq

    real = hq.settle_quit

    def settle(*a):
        qs.proc.running(777, start="9")
        return real(*a)

    def refuse(_pid, _sig, _fd=None):
        raise OSError(1, "Operation not permitted")

    monkeypatch.setattr(hq, "SEND", refuse)
    monkeypatch.setattr(hq, "ACCEPTED_WAIT", 0.05)
    monkeypatch.setattr(hq, "settle_quit", settle)
    use(qs, monkeypatch, FakeRepl(qs, qs.proc, [(0, "game")], OBSERVED, quit_mode="hang"))
    shown = operator_exits(monkeypatch, qs)
    assert ng.main(args(qs)) == 4 and shown == []
    r = result(qs)
    assert (r["outcome"], r["verdict"], r["reason"], r["ended_by"]) == ("hung-quit", "FAIL", "hung-quit", "left-running")


def test_a_quit_unanswered_by_an_absent_module_falls_back_to_the_operator(qs, monkeypatch, capsys):
    """No `module=automation` line in the session log at all (the module is absent or disabled): the operator, never the ladder."""
    repl = FakeRepl(qs, qs.proc, [(0, "game")], OBSERVED, quit_mode="silent")
    repl.log("seq=0000000001 10:00:00 tid=1 INFO core: loader up\n")      # a session log exists, the module writes nothing to it
    use(qs, monkeypatch, repl)
    shown = operator_exits(monkeypatch, qs)
    assert ng.main(args(qs, "--keep-popups")) == 0
    assert shown and "did not answer the quit" in capsys.readouterr().out and result(qs)["ended_by"] == "operator"


def test_a_loaded_module_that_never_answers_the_quit_is_the_300_second_ladder_not_the_operator(qs, monkeypatch):
    import hung_quit as hq

    sent: list[tuple[int, int]] = []
    monkeypatch.setattr(hq, "SEND", lambda pid, sig, fd=None: (sent.append((pid, int(sig))), qs.proc.absent()))
    monkeypatch.setattr(hq, "NO_ACCEPT_WAIT", 0.3)     # the module answers other commands (dismiss-popups) but never the quit
    repl = FakeRepl(qs, qs.proc, [(0, "game")], OBSERVED, quit_mode="silent")
    repl.log(MODULE + "menu pump on\n")
    use(qs, monkeypatch, repl)
    shown = operator_exits(monkeypatch, qs)
    assert ng.main(args(qs)) == ng.EXIT_FAILED
    r = result(qs)
    assert sent == [(4242, 15)] and shown == [] and (r["verdict"], r["reason"]) == ("FAIL", "hung-quit") and r["hung_quit"]["accepted"] is False


def test_with_no_session_log_the_quit_is_judged_by_the_game_ending(qs, monkeypatch):
    class NoLog(FakeRepl):
        def log(self, text):
            pass

    use(qs, monkeypatch, NoLog(qs, qs.proc, [(0, "game")], OBSERVED))
    shown = operator_exits(monkeypatch, qs)
    assert ng.main(args(qs)) == ng.EXIT_FAILED and shown == [] and result(qs)["ended_by"] == "unattributed"   # no log: `called` is unseen, so the end is not credited to the module quit; and the run is a FAIL, never clean
    assert (result(qs)["verdict"], result(qs)["reason"]) == ("FAIL", "quit-unattributed")


# ---- the start screen

def test_the_start_popup_is_dismissed_through_the_module_before_the_read_back(qs, monkeypatch):
    fake = FakeRepl(qs, qs.proc, [(0, "game")], OBSERVED)
    fake.log("")                                      # the loader's session log of the launch exists
    repl = use(qs, monkeypatch, fake)
    assert ng.main(args(qs)) == 0
    order = [("dismiss" if "dismiss-popups" in c else "readback" if c == ng.readback_code() else "quit" if "'quit'" in c else "other")
             for c, _w in repl.requests]
    assert order == ["dismiss", "readback", "quit"]
    assert [w for c, w in repl.requests if "dismiss-popups" in c] == [True]               # a `#@ write` request, like every stage
    assert result(qs)["popups"] == {"command": "dismiss-popups", "done": True, "word": "called", "closed": 1, "cleared": 1, "left": 0}


def test_the_dismiss_is_asked_again_until_nothing_is_left(qs, monkeypatch):
    fake = FakeRepl(qs, qs.proc, [(0, "game")], OBSERVED)
    fake.dismiss_lefts = [1, 1, 0]
    fake.log("")
    repl = use(qs, monkeypatch, fake)
    assert ng.main(args(qs, "--dismiss-gap", "0")) == 0
    assert sum("dismiss-popups" in c for c, _w in repl.requests) == 3
    pop = result(qs)["popups"]
    assert pop["left"] == 0 and pop["asks"] == 3 and pop["done"] is True


def test_the_dismiss_repeat_in_new_game_is_bounded(qs, monkeypatch):
    fake = FakeRepl(qs, qs.proc, [(0, "game")], OBSERVED)
    fake.dismiss_lefts = [1] * 20
    fake.log("")
    repl = use(qs, monkeypatch, fake)
    assert ng.main(args(qs, "--dismiss-gap", "0", "--dismiss-repeats", "2")) == 0
    assert sum("dismiss-popups" in c for c, _w in repl.requests) == 2 and result(qs)["popups"]["left"] == 1


def test_keep_popups_sends_no_dismiss(qs, monkeypatch):
    repl = use(qs, monkeypatch, FakeRepl(qs, qs.proc, [(0, "game")], OBSERVED))
    assert ng.main(args(qs, "--keep-popups")) == 0
    assert not any("dismiss-popups" in c for c, _w in repl.requests) and "popups" not in result(qs)


@pytest.mark.parametrize("mode,key", [("python-error", "word"), ("write-off", "error"), ("silent", "done")])
def test_a_dismiss_that_fails_is_recorded_and_never_stops_the_run(qs, monkeypatch, mode, key):
    repl = FakeRepl(qs, qs.proc, [(0, "game")], OBSERVED)
    repl.dismiss_mode = mode
    repl.log("")
    use(qs, monkeypatch, repl)
    assert ng.main(args(qs)) == 0
    rec = result(qs)["popups"]
    assert key in rec and rec.get("word") != "called" and result(qs)["outcome"] == "started"


# ---- refusals before anything changes

def test_write_mode_off_stops_new_game_at_its_start(qs, monkeypatch, capsys):
    qs.repl_state["text"] = REPL_NO_WRITE
    assert ng.main(args(qs)) == ng.EXIT_REPL
    assert "civ4-test repl on --write" in capsys.readouterr().err and launches(qs) == [] and qs.ini.read_bytes() == QS_INI.encode()


def test_the_dry_run_names_the_wrapper_and_the_ini_and_places_nothing(qs, capsys):
    assert ng.main(args(qs, "--map-script", "C2C_Target", "--size", "64x48", "--dry-run")) == 0
    out = capsys.readouterr().out
    assert "wrapper CefNewGame.py over C2C_Target" in out and "CONFIG.quickstart=1" in out and "GAME.Map=CefNewGame" in out
    assert launches(qs) == [] and not (qs.run_dir / "mapscript").exists()


def test_a_type_name_that_is_not_one_is_a_usage_error(qs, capsys):
    assert ng.main(args(qs, "--era", "prehistoric; rm")) == ng.EXIT_USAGE


# ---- make-save on new-game

def save_path(w, name):
    return saves_folder(w.docs) / (name + SAVE_EXT)


def test_make_save_saves_the_new_game_and_records_its_sha256_by_exclusive_create(qs, monkeypatch):
    target = save_path(qs, "civml-spike-64x48")
    repl = use(qs, monkeypatch, FakeRepl(qs, qs.proc, [(0, "game")], OBSERVED, save_target=target))
    assert spike.main(["make-save", "--name", "civml-spike-64x48", "--map-script", "C2C_Target", "--size", "64x48", *args(qs)]) == 0
    rec = json.loads((qs.tmp / "work" / SAVES_RECORD_DIR / "civml-spike-64x48.json").read_text())
    import hashlib
    assert rec["sha256"] == hashlib.sha256(b"a saved game").hexdigest() and rec["start"] == "quickstart" and rec["plots"] == 64 * 48
    assert len(repl.saves) == 1 and result(qs)["save"]["sha256"] == rec["sha256"]


def test_make_save_refuses_a_save_that_exists_before_anything_is_launched(qs, monkeypatch):
    target = save_path(qs, "taken")
    target.parent.mkdir(parents=True)
    target.write_bytes(b"the owner's")
    use(qs, monkeypatch, FakeRepl(qs, qs.proc, [(0, "game")], OBSERVED, save_target=target))
    assert spike.main(["make-save", "--name", "taken", *args(qs)]) == ng.EXIT_REFUSED
    assert launches(qs) == [] and target.read_bytes() == b"the owner's"


def test_make_save_refuses_to_save_a_game_of_another_size(qs, monkeypatch):
    target = save_path(qs, "sized")
    repl = use(qs, monkeypatch, FakeRepl(qs, qs.proc, [(0, "game")], {**OBSERVED, "grid_h": "52"}, save_target=target))
    assert spike.main(["make-save", "--name", "sized", "--map-script", "C2C_Target", "--size", "64x48", *args(qs)]) == ng.EXIT_REFUSED
    assert repl.saves == [] and not target.exists() and result(qs)["outcome"] == "size-not-honoured"


def test_mutation_proof_a_save_without_the_size_check_would_save_the_wrong_map(qs, monkeypatch):
    """The refusal above is the size check's and nothing else's: with it taken out the same run saves the 64x52 map as 64x48."""
    monkeypatch.setattr(ng, "size_problem", lambda size, observed: None)
    target = save_path(qs, "sized")
    repl = use(qs, monkeypatch, FakeRepl(qs, qs.proc, [(0, "game")], {**OBSERVED, "grid_h": "52"}, save_target=target))
    assert spike.main(["make-save", "--name", "sized", "--map-script", "C2C_Target", "--size", "64x48", *args(qs)]) == 0
    assert len(repl.saves) == 1 and target.exists()


def test_mutation_proof_without_the_ini_restore_the_launch_ini_stays(qs, monkeypatch):
    """The restored ini checked above is the guard's restore and nothing else's: with it taken out the quickstart ini is left behind."""
    monkeypatch.setattr(L.IniGuard, "restore", lambda self: True)
    use(qs, monkeypatch, FakeRepl(qs, qs.proc, [(0, "menu")], OBSERVED))
    assert ng.main(args(qs)) == ng.EXIT_NOT_HONOURED
    assert qs.ini.read_bytes() != QS_INI.encode() and b"quickstart = 1" in qs.ini.read_bytes()


def test_make_save_operator_refuses_the_quickstart_only_options(qs, capsys):
    assert spike.main(["make-save", "--start", "operator", "--name", "x", "--size", "64x48", *args(qs)]) == ng.EXIT_USAGE
    assert "--size" in capsys.readouterr().err and launches(qs) == []


# ---- the pieces

def test_ini_value_and_the_launch_ini_keep_the_files_spelling():
    text, changed = ng.ini_for_launch(QS_INI, [("CONFIG", "quickstart", "1"), ("GAME", "map", "X")])
    assert ng.ini_value(text, "config", "QUICKSTART") == "1" and ng.ini_value(text, "GAME", "Map") == "X"
    assert changed == {"CONFIG.AutoSaveInterval": "0", "CONFIG.quickstart": "1", "GAME.Map": "X"}
    with pytest.raises(L.RunError, match="Bogus"):
        ng.ini_for_launch(QS_INI, [("GAME", "Bogus", "1")])


def test_the_readback_uses_only_reads_and_parses_each_line():
    code = ng.readback_code()
    assert "#@" not in code and "set" not in code.replace("getType", "")
    assert ng.parse_readback("grid_w=64\nera=?\nnoise\n") == {"grid_w": "64", "era": "?"}


def test_end_game_does_nothing_when_the_game_is_already_gone(tmp_path, fake_proc):
    class R:
        def request(self, *a, **k):
            raise AssertionError("nothing is sent")

    assert ng.end_game(R(), AL.LogTail(tmp_path), None, "new-game", print).route == "gone"


def test_a_result_is_never_overwritten(tmp_path):
    a = ng.write_result(tmp_path, {"n": 1})
    b = ng.write_result(tmp_path, {"n": 2})
    assert a != b and json.loads(a.read_text()) == {"n": 1}


def test_a_launch_that_fails_leaves_no_wrapper_and_the_ini_restored(qs, monkeypatch, capsys):
    """The launch itself refused or never produced a game (none runs): nothing of ours is up, so the placed wrapper is removed and the ini
    is put back; it is not left behind for a game that does not exist."""
    use(qs, monkeypatch, FakeRepl(qs, qs.proc, [(0, "game")], OBSERVED))

    def no_game(run_dir, launcher_pid, launched, timeout, log):
        raise ng.HarnessError("the launch did not produce a game", ng.EXIT_REFUSED)

    monkeypatch.setattr(L, "watch_game", no_game)
    rc = ng.main(args(qs, "--map-script", "C2C_Target", "--size", "64x48"))
    assert rc != 0
    assert qs.ini.read_bytes() == QS_INI.encode()
    assert sorted(p.name for p in (qs.tmp / "mod" / "PrivateMaps").iterdir()) == ["C2C_Target.py"]
    assert not (qs.run_dir / ng.MAPSCRIPT_LEDGER).exists()

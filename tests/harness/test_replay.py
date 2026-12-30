"""replay.py (``civ4-test replay``, AUT-006) over the fake manager, the fake process table and a synthetic engine that answers the console:
two clean runs of one save compared turn by turn, the first difference with mapdiff, the two controls, every incomplete run, and the refusals
before anything is applied. The real console client runs (only its one exchange with the game is replaced by executing the request in
Python 3 against the engine), so the requests sent are the ones a game would get. Nothing here starts a game or writes in a game folder."""

from __future__ import annotations

import contextlib
import copy
import importlib.util
import io
import json
import os
import pathlib
import re
import shutil
import sys
import types
from unittest import mock

import hung_quit as HQ
import module_state
import new_game as ng
import pytest
from fake_manager import answer
from fake_proc import prove_games
from game_api import strict
from test_launch_hold import DOCS, INI
from test_map_tools import FakeGc, FakeMap, PlotTypes, World, dump_of
from test_markers import REPL_NO_WRITE, REPL_OK
from test_profile_run import owner_status, world  # noqa: F401  (the fixture: a synthetic game folder and the fake manager)

import common
import launch as L
import profile_run as pr
import recovery
import repl_client
import replay
import replay_digest as rd
import replay_dump as dp
import run_record as rr
import save_runs
from support import DEBUG_TOOLS

MODULE = "seq=0000000001 10:00:00 tid=1 INFO core mod: level=info module=automation automation: "
LOG_NAME = "civ4ml-game-20261214T10000{0}Z-000000000{0}.log"
RUN_IDS = [f"20260101-000000-000{c}" for c in "abcdef"]


# ------------------------------------------------------------------------------------------------ a synthetic engine

@strict("CyUnit")
class Unit:
    def __init__(self, owner, uid, utype, x, y, moves=0, damage=0):
        self.v = {"owner": owner, "id": uid, "type": utype, "x": x, "y": y, "moves": moves, "damage": damage}

    def getOwner(self):
        return self.v["owner"]

    def getID(self):
        return self.v["id"]

    def getUnitType(self):
        return self.v["type"]

    def getX(self):
        return self.v["x"]

    def getY(self):
        return self.v["y"]

    def getMoves(self):
        return self.v["moves"]

    def getDamage(self):
        return self.v["damage"]


@strict("CyCity")
class City:
    def __init__(self, owner, cid, x, y, population=1, production=0):
        self.v = {"owner": owner, "id": cid, "x": x, "y": y, "population": population, "production": production}

    getOwner, getID, getX, getY = Unit.getOwner, Unit.getID, Unit.getX, Unit.getY

    def getPopulation(self):
        return self.v["population"]

    def getProductionProgress(self):
        return self.v["production"]


def at(items, it):
    return (items[it] if it < len(items) else None), it


@strict("CyPlayer")
class Player:
    def __init__(self, units, cities):
        self.units, self.cities = units, cities

    def firstUnit(self, _reverse):
        return at(self.units, 0)

    def nextUnit(self, it, _reverse):
        return at(self.units, it + 1)

    def firstCity(self, _reverse):
        return at(self.cities, 0)

    def nextCity(self, it, _reverse):
        return at(self.cities, it + 1)

    def isEverAlive(self):
        return bool(self.units or self.cities)

    def getNumUnits(self):
        return len(self.units)

    def getNumCities(self):
        return len(self.cities)


def set_terrain(plot, terrain, _recalculate, _rebuild):
    plot.c["terrain"] = terrain


class Saved:
    """What the save holds: the map, the turn, each player's units and cities."""

    def __init__(self):
        self.map = World(8, 6)
        for p in self.map.plots.values():
            p.setTerrainType = types.MethodType(set_terrain, p)   # a bound method follows its plot through a load's deep copy
        self.turn = 100
        self.units = {0: [Unit(0, 7, 3, 1, 1), Unit(0, 2, 4, 2, 1, moves=60, damage=25)], 1: [Unit(1, 1, 3, 4, 2)]}
        self.cities = {0: [City(0, 1, 1, 1, 4, 10)], 1: [City(1, 1, 5, 2, 2, 3)]}


@strict("CyGlobalContext CyGame", "load", "tick")
class Engine(FakeGc):
    """The game the console answers for: a loaded copy of ``Saved``, turns played by autoplay (deterministic unless ``drift`` says
    otherwise), loaded again by a launch and by the console load."""

    def __init__(self):
        self.saved = Saved()
        self.drift = None            # drift(engine, launch) after each turn: a nondeterminism
        self.stuck = False           # autoplay is set and no turn comes
        self.reload_stale = False    # a console load that leaves units where the last turn put them
        self.kind = {"network": 0, "hotseat": 0, "pbem": 0}
        self.at_menu = False         # the status says `context: menu`
        self.new_seed = False        # the game option "new random seed on reload"
        self.launch, self.epoch, self.loads = 0, 0, 0
        self.load()

    def load(self):
        stale = self.units if self.reload_stale and self.loads else None
        self.live = copy.deepcopy(self.saved)
        if stale is not None:
            self.live.units = stale
        self.autoplay = 0
        self.loads += 1
        super().__init__(self.live.map)

    @property
    def units(self):
        return self.live.units

    def tick(self):
        if self.autoplay and not self.stuck:
            self.autoplay -= 1
            self.live.turn += 1
            for unit in (u for us in self.live.units.values() for u in us):
                unit.v["x"] = (unit.v["x"] + 1) % self.live.map.w
            self.live.cities[0][0].v["production"] += 5
            if self.drift:
                self.drift(self)

    # ---- the interface the requests use
    def getGame(self):
        return self

    def getGameTurn(self):
        return self.live.turn

    def getInfoTypeForString(self, name):
        return 2 if name == "GAMEOPTION_COMBAT_NEW_RANDOM_SEED" else super().getInfoTypeForString(name)

    def isOption(self, option):
        return int(option == 2 and self.new_seed)

    def getActivePlayer(self):
        return 0

    def getAIAutoPlay(self, _p):
        return self.autoplay

    def setAIAutoPlay(self, _p, n):
        self.autoplay = n

    def isNetworkMultiPlayer(self):
        return self.kind["network"]

    def isHotSeat(self):
        return self.kind["hotseat"]

    def isPbem(self):
        return self.kind["pbem"]

    def getMAX_PLAYERS(self):
        return 4

    def getPlayer(self, p):
        return Player(self.live.units.get(p, []), self.live.cities.get(p, []))


class Console(repl_client.Repl):
    """The real client; its one exchange with the game executes the request against the engine."""

    def __init__(self, w, engine):
        super().__init__(w.tmp / "civ4dbg.py", w.tmp / "exchange", 30.0)
        self.w, self.engine = w, engine
        self.sent: list[tuple[str, bool]] = []
        self.quits = 0
        self.cut_pages = 0            # this many unit pages lose a row
        self.clean_exit = True        # the loader's exit hook runs when the game quits
        self.kind_wait, self.kind_poll = 0.1, 0.01

    def shares(self, win):
        """The host file of a game path, or None: the game's container has the prefix and the save-copy folder, and not the output root."""
        host = pathlib.Path(win[2:].replace("\\", "/"))
        return host if win.startswith("Z:") and host.is_relative_to(self.w.tmp / "copies") else None

    def console_load(self, code):
        """The template itself, run against the engine: what it refuses is not loaded."""
        engine, calls, out = self.engine, [], io.StringIO()
        module = types.ModuleType("CvPythonExtensions")
        module.CyInterface = lambda: types.SimpleNamespace(isInMainMenu=lambda: engine.at_menu, exitingToMainMenu=lambda *a: calls.append(a))

        def there(test):
            return lambda win: (host := self.shares(win)) is not None and test(str(host))

        with (mock.patch.dict(sys.modules, CvPythonExtensions=module), mock.patch.object(os.path, "isfile", there(os.path.isfile)),
              mock.patch.object(os.path, "isdir", there(os.path.isdir)), contextlib.redirect_stdout(out)):
            exec(compile(code, "<request>", "exec"), {"gc": engine})
        if calls:
            engine.load()
            engine.epoch += 1
        return out.getvalue()

    def _send(self, *extra, wait=None):
        e = self.engine
        if extra == ("--status",):
            if e.launch == 0 or e.at_menu:
                return 0, "session: before\ncontext: menu\n", ""
            return 0, (f"session: s{e.launch}\ncontext: game\ngame_epoch: {e.epoch}\nENABLE: present\nENABLE_WRITE: present\n"), ""
        code, write = extra[extra.index("-c") + 1], "--write" in extra
        self.sent.append((code, write))
        if "automationStage('quit')" in code:
            self.quits += 1
            self.w.log(MODULE + f"accepted command=quit seq={self.quits}\n" + MODULE + f"command=quit seq={self.quits} result=called\n"
                       + ("seq=0000000009 10:09:00 tid=1 INFO core ledger: clean-exit marked=1\n" if self.clean_exit else ""))
            self.w.proc.reset()
            return 0, "staged=1\n", ""
        if "exitingToMainMenu" in code:
            return 0, self.console_load(code), ""
        if code == repl_client.Repl.PROBE:
            e.tick()
        out = io.StringIO()
        try:
            with contextlib.redirect_stdout(out):
                exec(compile(code, "<request>", "exec"), {"gc": e, "PlotTypes": PlotTypes, "note": []})
        except Exception as exc:  # noqa: BLE001 - what the game would answer with
            return common.RAISED, out.getvalue(), str(exc)
        if self.cut_pages and code.startswith("W = ") and "print('units " in code:
            self.cut_pages -= 1
            return 0, "".join(out.getvalue().splitlines(keepends=True)[1:]), ""   # a row lost, the closing line still there
        return 0, out.getvalue(), ""


# ------------------------------------------------------------------------------------------------ the rig

@pytest.fixture
def rig(world, fake_proc, monkeypatch):
    w = world
    ids = iter(RUN_IDS)
    monkeypatch.setattr(pr, "new_run_id", lambda now=None: next(ids))
    w.docs = w.sandbox / DOCS
    (w.docs / "Saves" / "single").mkdir(parents=True)
    w.ini = w.docs / "CivilizationIV.ini"
    w.ini.write_bytes(INI.encode())
    w.work = pr.config.work_dir()
    w.save = w.tmp / "start.CivBeyondSwordSave"
    w.save.write_bytes(b"the one save of both runs")
    for name in ("loader", "fixes"):
        (w.tmp / "stages" / name).mkdir(parents=True)
        (w.tmp / "stages" / name / "MANIFEST.sha256").write_text(f"{name} build 1\n")
    w.commands = w.tmp / "commands.txt"
    w.commands.write_text("# two turns\nturns 2\n")
    w.out = w.work / "replay" / w.tmp.name
    w.proc = fake_proc
    w.engine = Engine()
    w.console = Console(w, w.engine)
    w.repl_status = REPL_OK
    monkeypatch.setattr(rd, "comparison_problem", lambda root=None: None)   # the record's gate has its own tests
    w.loaded = {}   # launch number -> what its loader log says of the modules

    def add_to_log(text):
        """More text of this launch's loader log (one log a launch, as the loader writes them)."""
        folder = w.game / "civ4ml"
        folder.mkdir(parents=True, exist_ok=True)
        with open(folder / LOG_NAME.format(w.engine.launch), "a") as fh:
            fh.write(text)

    def make_repl(a):
        w.console.run_dir = pathlib.Path(a.run_dir)   # as the real one: the run whose game this client is for
        return w.console

    w.log = add_to_log
    monkeypatch.setattr(save_runs, "make_repl", make_repl)
    monkeypatch.setattr(save_runs, "repl_status_text", lambda a: w.repl_status)

    def watch(run_dir, launcher_pid, launched, timeout, log):
        w.engine.launch += 1
        w.engine.load()
        w.log("seq=0000000001 10:00:00 tid=1 INFO core session start\n" + w.loaded.get(w.engine.launch, ""))
        rr.record_game(run_dir, 4242, "1", launcher_pid, launched)
        fake_proc.running(4242)
        return True

    prove_games(monkeypatch)
    monkeypatch.setattr(L, "watch_game", watch)
    return w


def script(w, runs: int) -> None:
    """The manager's answers for ``runs`` whole runs, in the order the harness asks."""
    for n in range(runs):
        name = "test-" + RUN_IDS[n]
        applied = answer("status-reported", patch={"stdout:installs.0.applied.name": name})
        w.fake.add(owner_status(), answer("profile-new-replaced"), answer("profile-apply-dry-run"),
                   answer("profile-apply-performed", when=["--yes"]),
                   applied, applied, answer("launch-started"),
                   applied, answer("profile-apply-dry-run", patch={"stdout:profile.name": "play"}),
                   answer("profile-apply-performed", when=["--yes"], patch={"stdout:profile.name": "play"}),
                   answer("profile-delete-deleted", patch={"stdout:name": name}), owner_status())


def argv(w, *more: str) -> list[str]:
    return ["run", "--save", str(w.save), "--commands", str(w.commands), "--work-dir", str(w.work), "--out-dir", str(w.out),
            "--game-dir", str(w.game), "--stage", str(w.tmp / "stages" / "loader"), "--stage", str(w.tmp / "stages" / "fixes"), "--loader",
            "--module", f"minimap@{w.tmp / 'stages' / 'fixes'}:order=5",
            "--save-copy-dir", str(w.tmp / "copies"), "--mod-root", str(w.tmp / "mod"), "--no-mod", "--poll", "0.01", "--quit-notice", "0",
            "--load-timeout", "5", "--turn-timeout", "1", "--quit-accept-timeout", "0.5", "--exit-timeout", "1", *more]


def launches(w) -> list[list[str]]:
    return [c for c in w.fake.calls if c and c[0] == "launch"]


def verdict(w) -> dict:
    return json.loads((w.out / replay.VERDICT).read_text())


# ------------------------------------------------------------------------------------------------ two runs

def test_two_runs_of_one_save_are_equal(rig, capsys):
    script(rig, 2)
    assert replay.main(argv(rig)) == 0, capsys.readouterr()
    assert "EQUAL" in capsys.readouterr().out
    assert len(launches(rig)) == 2 and all("--load-save" in c for c in launches(rig))
    for name in ("a", "b"):
        run = rig.out / name
        assert (run / pr.RESTORED_FILE).is_file() and (run / "run.json").is_file(), name   # its own profile run, ended
        turns = rd.read_dump(run / "replay" / "digests.txt")
        assert [t.turn for t in turns] == [100, 101, 102]
        assert (run / "replay" / "turn-102" / "map.json").is_file()
        assert turns[0].digests["units"][0] == 3 and turns[0].digests["projects"] == (0, rd.digest(""))
    assert (rig.out / "a" / "replay" / "digests.txt").read_bytes().startswith(b"digest-format: 2\nturn 100\nplots 48 ")
    assert rig.ini.read_bytes() == INI.encode() and rig.console.quits == 2
    assert verdict(rig)["exit"] == 0 and verdict(rig)["first_difference"] is None


def test_the_read_requests_never_ask_for_write_mode(rig):
    script(rig, 2)
    assert replay.main(argv(rig)) == 0
    writes = [code for code, write in rig.console.sent if write]
    # the project read is in write mode only because read-only mode refuses `import`
    assert writes and all("setAIAutoPlay" in c or "automationStage('quit')" in c or c == dp.PROJECTS for c in writes)


def test_a_nondeterminism_is_reported_with_the_turn_and_the_digest(rig, capsys):
    """The second run moves one unit elsewhere after its second turn."""
    def drift(engine):
        if engine.launch == 2 and engine.live.turn == 102:
            engine.units[1][0].v["y"] = 3

    rig.engine.drift = drift
    script(rig, 2)
    assert replay.main(argv(rig)) == 1
    out = capsys.readouterr().out
    assert "DIFFERS at turn 102 (step 2) in: units" in out and "units: first at line 3" in out and "RESULT: EQUAL" in out  # mapdiff: no plot
    assert verdict(rig)["first_difference"] == {"step": 2, "turn": 102, "kinds": ["units"]}


def test_a_plot_difference_shows_the_plots_from_the_kept_dumps(rig, capsys):
    def drift(engine):
        if engine.launch == 2:
            engine.live.map.set(5, 2, owner=1)

    rig.engine.drift = drift
    script(rig, 2)
    assert replay.main(argv(rig)) == 1
    out = capsys.readouterr().out
    assert "DIFFERS at turn 101 (step 1) in: plots" in out and "owner: 1 plot(s), first at x=5 y=2" in out
    assert (rig.out / "diff-turn-101.png").is_file() and (rig.out / "diff-turn-101.json").is_file()


def test_exec_runs_the_same_write_request_in_both_runs(rig):
    (rig.tmp / "push.py").write_text("gc.getGame().setAIAutoPlay(0, 0)\nprint('pushed')\n")
    rig.commands.write_text("exec push.py\nturns 1\n")
    script(rig, 2)
    assert replay.main(argv(rig)) == 0
    pushes = [(c, w) for c, w in rig.console.sent if "pushed" in c]
    assert len(pushes) == 2 and pushes[0] == pushes[1] and pushes[0][1] is True


# ------------------------------------------------------------------------------------------------ the controls

def test_the_planted_control_is_reported(rig, capsys):
    script(rig, 2)
    assert replay.main(argv(rig, "--control", "planted")) == 1, capsys.readouterr()
    out = capsys.readouterr().out
    assert "DIFFERS at turn 101 (step 1) in: plots" in out and "terrain: 1 plot(s)" in out
    assert "CONTROL planted: the planted difference was reported" in out
    assert sum(1 for c, _w in rig.console.sent if c == replay.PLANT) == 1   # one run only


def test_a_planted_control_that_crashes_has_its_own_exit_code(rig, monkeypatch, capsys):
    """Python's own code for an uncaught error is 1, which is also how a planted difference that was reported ends."""
    monkeypatch.setattr(replay.map_diff, "render_diff_png", mock.Mock(side_effect=TypeError("planted")))
    script(rig, 2)
    assert replay.main(argv(rig, "--control", "planted")) == 70 and not (rig.out / replay.VERDICT).exists()
    assert "TypeError: planted" in capsys.readouterr().err


def test_the_verdict_names_the_runs_it_compared(rig):
    script(rig, 2)
    replay.main(argv(rig))
    assert verdict(rig)["runs"] == RUN_IDS[:2] and verdict(rig)["control"] is None


def test_the_reload_controls_verdict_names_its_one_run(rig):
    script(rig, 1)
    replay.main(argv(rig, "--control", "reload"))
    assert verdict(rig)["runs"] == RUN_IDS[:1] * 2 and verdict(rig)["control"] == "reload"


def test_a_planted_control_that_reports_nothing_is_not_a_pass(rig, monkeypatch, capsys):
    """The planted change reported as made but not in the state the digests read: the harness never calls that equal."""
    monkeypatch.setattr(replay, "PLANT", "print('planted 0 0 1 2')\n")
    script(rig, 2)
    assert replay.main(argv(rig, "--control", "planted")) == replay.EXIT_CONTROL
    assert "did NOT behave" in capsys.readouterr().err


def test_a_planted_control_that_another_plot_answers_is_not_a_pass(rig, monkeypatch, capsys):
    """The planted plot did not change and another one did, at the same turn: the control is about the planted plot."""
    monkeypatch.setattr(replay, "PLANT", "print('planted 0 0 1 2')\n")

    def drift(engine):
        if engine.launch == 2:
            engine.live.map.set(5, 2, owner=1)

    rig.engine.drift = drift
    script(rig, 2)
    assert replay.main(argv(rig, "--control", "planted")) == replay.EXIT_CONTROL
    assert "did NOT behave" in capsys.readouterr().err


def test_a_perturbation_that_changes_nothing_is_an_incomplete_run(rig, monkeypatch):
    monkeypatch.setattr(replay, "PLANT", "print('planted 0 0 1 1')\n")
    script(rig, 2)
    assert replay.main(argv(rig, "--control", "planted")) == 2
    assert (rig.out / "b" / pr.RESTORED_FILE).is_file()


def test_the_reload_control_compares_a_run_with_itself_loaded_again(rig, capsys):
    script(rig, 1)
    assert replay.main(argv(rig, "--control", "reload")) == 0, capsys.readouterr()
    assert "CONTROL reload: the run equals itself reloaded" in capsys.readouterr().out
    assert len(launches(rig)) == 1 and not (rig.out / "b").exists()
    assert [p.name for p in (rig.tmp / "copies").rglob("*.CivBeyondSwordSave")] == [rig.save.name]   # the control's own copy is gone
    assert rd.read_dump(rig.out / "a" / "replay-reload" / "digests.txt") == rd.read_dump(rig.out / "a" / "replay" / "digests.txt")
    assert list((rig.docs / "Saves").rglob("*.CivBeyondSwordSave")) == []   # nothing is written among the player's saves


def test_a_reload_copy_the_game_does_not_see_is_refused_by_name(rig, monkeypatch, capsys):
    """The run folder is on the host and not in the game's container."""
    monkeypatch.setattr(replay, "reload_copy", lambda run, load: run.run_dir / f"replay-{run.run_id}.CivBeyondSwordSave")
    script(rig, 1)
    assert replay.main(argv(rig, "--control", "reload")) == 2 and rig.engine.epoch == 0
    said = capsys.readouterr().err
    assert "not-run-save: folder: the game does not see the folder" in said and "file: the game sees no such file" in said


def copies(w) -> list[str]:
    """The files in the save-copy folder besides the launch's own copy."""
    return sorted(p.name for p in (w.tmp / "copies").rglob("*") if p.is_file() and p.name != w.save.name)


def in_the_second_pass(monkeypatch, act):
    """``act()`` in place of the pass after the reload."""
    real = replay.record_pass

    def record(repl, args, recording, *a, **k):
        return act() if recording.name == replay.RELOAD_DIR else real(repl, args, recording, *a, **k)

    monkeypatch.setattr(replay, "record_pass", record)


def own_copy(w) -> pathlib.Path:
    return next((w.tmp / "copies").rglob("replay-*.CivBeyondSwordSave"))


@pytest.mark.parametrize("stop, code", [(replay.Incomplete("planted"), 2), (KeyboardInterrupt(), 130), (ValueError("planted"), 70)])
def test_the_reload_copy_is_removed_when_the_second_pass_does_not_finish(rig, monkeypatch, stop, code):
    seen = []

    def act():
        seen.extend(copies(rig))
        raise stop

    in_the_second_pass(monkeypatch, act)
    script(rig, 1)
    assert replay.main(argv(rig, "--control", "reload")) == code
    assert seen == [f"replay-{RUN_IDS[0]}.CivBeyondSwordSave"] and copies(rig) == []


def test_the_reload_copy_is_removed_after_a_refused_reload(rig, monkeypatch, capsys):
    monkeypatch.setattr(rig.console, "shares", lambda win: None)
    script(rig, 1)
    assert replay.main(argv(rig, "--control", "reload")) == 2 and "not-run-save" in capsys.readouterr().err
    assert copies(rig) == []


def test_a_reload_copy_that_cannot_be_removed_takes_no_verdict_back(rig, monkeypatch, capsys):
    real = pathlib.Path.unlink

    def refuse(self, *a, **k):
        if self.name.startswith("replay-") and self.suffix == ".CivBeyondSwordSave":
            raise PermissionError(13, "planted")
        return real(self, *a, **k)

    monkeypatch.setattr(pathlib.Path, "unlink", refuse)
    script(rig, 1)
    assert replay.main(argv(rig, "--control", "reload")) == 0 and verdict(rig)["exit"] == 0
    assert (rig.out / "a" / "replay" / "ended.json").is_file()
    assert f"save copy {own_copy(rig)} is left, not removed" in capsys.readouterr().err


def change_record(w, **fields):
    path = w.work / "spike-saves" / f"replay-{RUN_IDS[0]}.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), **fields}))


@pytest.mark.parametrize("act, why", [
    (lambda w: own_copy(w).write_bytes(b"another file"), "sha256 differs"),
    (lambda w: change_record(w, run="another"), "was made by run another"),
    (lambda w: (own_copy(w).rename(w.tmp / "moved"), own_copy_link(w)), "symbolic link")])
def test_a_reload_copy_that_is_not_provably_the_runs_own_is_kept_and_named(rig, monkeypatch, capsys, act, why):
    in_the_second_pass(monkeypatch, lambda: act(rig))
    script(rig, 1)
    replay.main(argv(rig, "--control", "reload"))
    said = capsys.readouterr().err
    assert "is left, not removed" in said and why in said and copies(rig) == [f"replay-{RUN_IDS[0]}.CivBeyondSwordSave"]


def own_copy_link(w):
    folder = next(p.parent for p in (w.tmp / "copies").rglob(w.save.name))
    (folder / f"replay-{RUN_IDS[0]}.CivBeyondSwordSave").symlink_to(w.tmp / "moved")


def test_the_reload_copy_is_left_and_named_while_a_game_is_up(rig, monkeypatch, capsys):
    in_the_second_pass(monkeypatch, lambda: rig.proc.running(999))
    script(rig, 1)
    assert replay.main(argv(rig, "--control", "reload")) == 3
    said = capsys.readouterr().err
    assert f"save copy {own_copy(rig)} is left, not removed: a Civ4 game is running" in said
    rig.proc.reset()   # and once it is gone, the same rule removes it
    assert replay.drop_reload_copy(rig.out / "a", rig.work) == [] and copies(rig) == []


def test_a_record_that_names_another_save_removes_nothing(rig):
    """The run's own save under another name, recorded and unchanged: it is not the reload control's copy."""
    run_dir, other = rig.out / "a", rig.tmp / "map.CivBeyondSwordSave"
    run_dir.mkdir(parents=True)
    (run_dir / "run.json").write_text(json.dumps({"run_id": RUN_IDS[0]}))
    other.write_bytes(b"the map save")
    for name in ("map", f"replay-{RUN_IDS[0]}"):
        replay.saves.write_record(rig.work, name, other, replay.saves.sha256_file(other), run_id=RUN_IDS[0])
    (line,) = replay.drop_reload_copy(run_dir, rig.work)
    assert "not have the name" in line and other.is_file()


def test_a_cut_short_reload_copy_is_named(rig):
    run_dir, target = rig.out / "a", rig.tmp / f"replay-{RUN_IDS[0]}.CivBeyondSwordSave"
    run_dir.mkdir(parents=True)
    (run_dir / "run.json").write_text(json.dumps({"run_id": RUN_IDS[0]}))
    replay.saves.write_record(rig.work, target.stem, target, "0" * 64, run_id=RUN_IDS[0])
    part = target.with_name(target.name + replay.saves.PART_SUFFIX)
    part.write_bytes(b"half")
    (line,) = replay.drop_reload_copy(run_dir, rig.work)
    assert str(part) in line and part.is_file()


def test_a_reload_copy_in_the_quick_save_slot_is_refused(rig, monkeypatch, capsys):
    slot = replay.qs.quick_dir(rig.docs)
    monkeypatch.setattr(replay, "reload_copy", lambda run, load: slot / f"replay-{run.run_id}.CivBeyondSwordSave")
    script(rig, 1)
    assert replay.main(argv(rig, "--control", "reload")) == 4 and rig.engine.epoch == 0
    assert "quick-save slot" in capsys.readouterr().err and list(slot.glob("*")) == []


def test_a_page_that_raises_in_the_game_is_asked_once(rig, monkeypatch, capsys):
    monkeypatch.delattr(City, "getPopulation")
    script(rig, 1)
    assert replay.main(argv(rig)) == 2 and "getPopulation" in capsys.readouterr().err
    assert sum("print('cities " in c for c, _w in rig.console.sent) == 1


def test_the_reload_control_reports_state_that_survives_a_reload(rig):
    """A stand-in for a module that keeps something across a load: here the units stay where the first pass left them."""
    rig.engine.reload_stale = True
    script(rig, 1)
    # the console load is judged by the map, which is back; the units are not
    assert replay.main(argv(rig, "--control", "reload")) == 1
    assert verdict(rig)["first_difference"]["kinds"] == ["units"]


# ------------------------------------------------------------------------------------------------ incomplete runs and refusals

def test_a_turn_that_never_ends_is_incomplete_and_the_second_run_is_not_started(rig, capsys):
    rig.engine.stuck = True
    script(rig, 1)
    assert replay.main(argv(rig)) == 2
    assert "did not advance" in capsys.readouterr().err
    assert len(launches(rig)) == 1 and not (rig.out / "b").exists()
    assert (rig.out / "a" / pr.RESTORED_FILE).is_file() and rig.ini.read_bytes() == INI.encode()
    with pytest.raises(rd.Unreadable):
        rd.read_dump(rig.out / "a" / "replay" / "digests.txt")


def exits_at_the_prompt(rig, monkeypatch, clean=True):
    """An operator who exits the game when the Exit Game block asks for it."""
    def operator(*_a, **_k):
        if clean:
            rig.log("seq=0000000009 10:09:00 tid=1 INFO core ledger: clean-exit marked=1\n")
        rig.proc.reset()

    monkeypatch.setattr(save_runs, "await_operator_exit", operator)


@pytest.mark.parametrize("kind", ["hotseat", "pbem", "network"])
def test_no_write_reaches_a_game_that_is_not_single_player(rig, monkeypatch, capsys, kind):
    """Whatever the command list starts with, and the module's quit included: the operator is asked to exit instead."""
    rig.engine.kind[kind] = 1
    (rig.tmp / "push.py").write_text("print('pushed')\n")
    rig.commands.write_text("exec push.py\nturns 1\n")
    exits_at_the_prompt(rig, monkeypatch)
    script(rig, 1)
    assert replay.main(argv(rig)) == 2
    assert f"not a single-player game (kind {kind})" in capsys.readouterr().err
    assert not [c for c, write in rig.console.sent if write]
    assert not (rig.out / "a" / "replay").exists() and (rig.out / "a" / pr.RESTORED_FILE).is_file()


def test_the_kind_is_asked_again_before_every_write(rig, monkeypatch, capsys):
    """A game that turns into a hotseat one after the first turn gets no further write, from the exec, the reload or the quit."""
    (rig.tmp / "push.py").write_text("print('pushed')\n")
    rig.commands.write_text("turns 1\nexec push.py\nturns 1\n")
    rig.engine.drift = lambda engine: engine.kind.update(hotseat=1)
    exits_at_the_prompt(rig, monkeypatch)
    script(rig, 1)
    assert replay.main(argv(rig)) == 2
    # the next write is the project read, so nothing after it is sent either
    assert "project table could not be read" in capsys.readouterr().err and not any("pushed" in c for c, _w in rig.console.sent)
    assert [("setAIAutoPlay" in c) for c, write in rig.console.sent if write and c != dp.PROJECTS] == [True]


def test_a_kind_that_cannot_be_told_is_refused(rig, monkeypatch, capsys):
    monkeypatch.setattr(repl_client, "kind_code", lambda: "print('network=0')\nprint('hotseat=0')\n")   # one answer is missing
    exits_at_the_prompt(rig, monkeypatch)
    script(rig, 1)
    assert replay.main(argv(rig)) == 2
    assert "kind unknown" in capsys.readouterr().err and not [c for c, write in rig.console.sent if write]


def kinds(rig, monkeypatch, *answers: str) -> list[str]:
    """The game's kind as it is told, one answer an ask, the last one from then on; returns the answers given."""
    given: list[str] = []
    monkeypatch.setattr(rig.console, "kind", lambda: (given.append(answers[min(len(given), len(answers) - 1)]), given[-1])[1])
    return given


def test_one_missed_answer_before_the_quit_does_not_refuse_the_quit(rig, monkeypatch):
    real = ng.end_game

    def end(repl, *a, **k):
        kinds(rig, monkeypatch, "unknown", "single")
        return real(repl, *a, **k)

    monkeypatch.setattr(ng, "end_game", end)
    script(rig, 2)
    assert replay.main(argv(rig)) == 0 and rig.console.quits == 2


def test_an_unknown_kind_is_asked_again_for_a_bounded_time_and_any_other_kind_is_the_answer(rig, monkeypatch):
    rig.engine.launch = 1
    rig.proc.running(4242)
    given = kinds(rig, monkeypatch, "unknown")
    assert "kind unknown" in rig.console.write_refusal("x") and 1 < len(given) < 50
    for kind in ("hotseat", "pbem", "network"):
        given = kinds(rig, monkeypatch, kind, "single")
        assert f"kind {kind}" in rig.console.write_refusal("x") and given == [kind]
    rig.proc.reset()   # no game is up any more: nobody is left to ask
    given = kinds(rig, monkeypatch, "unknown")
    assert "kind unknown" in rig.console.write_refusal("x") and given == ["unknown"]


def test_the_console_client_runs_in_a_session_of_its_own(tmp_path):
    """A Ctrl-C at the terminal goes to the whole process group: it must not cut the client off while it sends the quit."""
    tool = tmp_path / "civ4dbg.py"
    tool.write_text("import os\nprint('own' if os.getsid(0) == os.getpid() else 'shared')\n")
    assert repl_client.Repl(tool, tmp_path, 5.0)._send("-c", "x")[:2] == (0, "own\n")


@pytest.mark.parametrize("text, kind", [("network=0\nhotseat=0\npbem=0\n", "single"), ("network=1\nhotseat=0\npbem=0\n", "network"),
                                        ("network=0\nhotseat=0\npbem=1\n", "pbem"), ("network=0\nhotseat=0\n", "unknown"),
                                        ("network=0\nhotseat=2\npbem=0\n", "unknown"), ("pbem=0\n", "unknown"), ("", "unknown")])
def test_the_kind_needs_all_three_answers(text, kind):
    assert repl_client.parse_kind(text) == kind


def test_at_the_main_menu_only_the_quit_may_be_written(rig):
    rig.engine.launch, rig.engine.at_menu = 1, True
    rig.console.single_player_only, rig.console.menu_write = True, "print('the quit')\n"
    assert rig.console.request("print('the quit')\n", write=True)[0] == 0
    status, _out, err = rig.console.request("print('push')\n", write=True)
    assert status == 3 and "main menu" in err and [c for c, _w in rig.console.sent] == ["print('the quit')\n"]


# ------------------------------------------------------------------------------------------------ how the game ended

def ends(monkeypatch, rig, outcome):
    def end(*_a, **_k):
        rig.log("seq=0000000009 10:09:00 tid=1 INFO core ledger: clean-exit marked=1\n")   # so the outcome alone decides
        rig.proc.reset()
        return outcome

    monkeypatch.setattr(ng, "end_game", end)


@pytest.mark.parametrize("outcome, says", [
    (HQ.QuitOutcome("hung-quit", "planted", HQ.Result(outcome="terminated")), "FAIL hung-quit"),
    (HQ.QuitOutcome("operator", "planted", HQ.Result(outcome="refused")), "FAIL hung-quit"),
    (HQ.QuitOutcome("unattributed"), "did not end cleanly (unattributed)"),
    (HQ.QuitOutcome("gone"), "did not end cleanly (gone)")])
def test_a_run_whose_game_did_not_end_by_its_quit_gives_no_verdict(rig, monkeypatch, capsys, outcome, says):
    ends(monkeypatch, rig, outcome)
    script(rig, 2)
    assert replay.main(argv(rig)) == 2 and len(launches(rig)) == 1   # and nothing is launched after a hung quit
    assert says in capsys.readouterr().err
    assert (rig.out / "a" / pr.RESTORED_FILE).is_file() and not (rig.out / replay.VERDICT).exists()


@pytest.mark.parametrize("ladder", [HQ.Result(outcome="refused"), None])
def test_a_hung_quit_is_called_a_fail_when_the_game_stays_up_too(rig, monkeypatch, capsys, ladder):
    """Nobody ended it in the Exit Game block's time. A quit that was only refused (no ladder) hung nothing."""
    def end(*_a, **_k):
        exc = L.RunError("the game is still running", 3)
        exc.quit_outcome = HQ.QuitOutcome("operator", "planted", ladder)
        raise exc

    monkeypatch.setattr(ng, "end_game", end)
    script(rig, 1)
    assert replay.main(argv(rig)) == 3 and len(launches(rig)) == 1
    assert ("FAIL hung-quit" in capsys.readouterr().err) is (ladder is not None)
    assert not (rig.out / "a" / "replay" / "ended.json").exists()   # so `compare` gives no verdict on it


def after_the_pass(monkeypatch, act):
    """``act()`` once the last digest of a pass is recorded."""
    real = replay.record_pass

    def record(*a, **k):
        out = real(*a, **k)
        act()
        return out

    monkeypatch.setattr(replay, "record_pass", record)


def test_a_game_that_dies_after_the_last_digest_gives_no_verdict(rig, monkeypatch, capsys):
    after_the_pass(monkeypatch, rig.proc.reset)
    script(rig, 2)
    assert replay.main(argv(rig)) == 2 and len(launches(rig)) == 1
    assert "did not end cleanly (gone)" in capsys.readouterr().err and rig.console.quits == 0


def test_a_game_that_crashes_while_quitting_gives_no_verdict(rig, capsys):
    rig.console.clean_exit = False
    script(rig, 2)
    assert replay.main(argv(rig)) == 2 and len(launches(rig)) == 1
    assert "the game's end is unclean by the loader log" in capsys.readouterr().err


def test_a_profile_without_the_loader_is_refused(rig, capsys):
    words = argv(rig)
    del words[words.index("--module"):words.index("--module") + 2]
    words.remove("--loader")
    assert replay.main(words) == 2 and rig.fake.calls == []
    assert "no --loader" in capsys.readouterr().err


# ------------------------------------------------------------------------------------------------ what a run must notice

def test_a_folder_that_was_not_put_back_is_a_file_error(rig, monkeypatch):
    real = replay.SG.SavesGuard.__exit__

    def leave(self, *a):
        out = real(self, *a)
        self.failed = True
        return out

    monkeypatch.setattr(replay.SG.SavesGuard, "__exit__", leave)
    script(rig, 2)
    assert replay.main(argv(rig)) == 5 and len(launches(rig)) == 1


def test_a_foreign_game_is_left_alone_with_the_ini_and_the_profile(rig, monkeypatch, capsys):
    after_the_pass(monkeypatch, lambda: rig.proc.running(999))
    left = []
    real_leave = replay.L.IniGuard.leave
    monkeypatch.setattr(replay.L.IniGuard, "leave", lambda self: (left.append(1), real_leave(self))[1])
    script(rig, 1)
    assert replay.main(argv(rig)) == 3
    err = capsys.readouterr().err
    assert left and rig.console.quits == 0 and not (rig.out / "a" / pr.RESTORED_FILE).exists()
    assert f"a game is running; the run is not restored. End it {recovery.steps(rig.out / 'a')}" in err


def test_a_save_copy_the_game_changed_is_refused(rig, monkeypatch, capsys):
    after_the_pass(monkeypatch, lambda: [p.write_bytes(b"other") for p in (rig.tmp / "copies").rglob("*.CivBeyondSwordSave")])
    script(rig, 2)
    assert replay.main(argv(rig)) == 4 and len(launches(rig)) == 1
    assert "changed during the run" in capsys.readouterr().err


def test_a_save_that_changes_between_the_runs_is_refused(rig, monkeypatch, capsys):
    real = replay.run_once

    def once(*a):
        code = real(*a)
        rig.save.write_bytes(b"another save")
        return code

    monkeypatch.setattr(replay, "run_once", once)
    script(rig, 2)
    assert replay.main(argv(rig)) == 4 and len(launches(rig)) == 1
    assert "changed since the replay started" in capsys.readouterr().err


def test_a_turn_that_is_not_the_one_just_ended_is_incomplete(rig, monkeypatch, capsys):
    real, calls = dp.read_state, []

    def read(repl, **k):
        calls.append(1)
        rig.engine.live.turn += len(calls) == 2
        return real(repl, **k)

    monkeypatch.setattr(dp, "read_state", read)
    script(rig, 1)
    assert replay.main(argv(rig)) == 2
    assert "the game is at turn 102, 101 was expected" in capsys.readouterr().err


def test_two_turns_for_one_autoplay_are_incomplete(rig, capsys):
    rig.engine.drift = lambda e: setattr(e.live, "turn", e.live.turn + 1)
    script(rig, 1)
    assert replay.main(argv(rig)) == 2
    assert "the turn went from 100 to 102" in capsys.readouterr().err


def test_a_failed_exec_is_incomplete(rig, capsys):
    (rig.tmp / "push.py").write_text("raise ValueError('no')\n")
    rig.commands.write_text("exec push.py\nturns 1\n")
    script(rig, 1)
    assert replay.main(argv(rig)) == 2 and "exec push.py failed" in capsys.readouterr().err


# ------------------------------------------------------------------------------------------------ a step the loader refused

REFUSED = -2147483645   # CIVML_SERVICE_ERR_PHASE


class Service:
    """A module's service behind the loader: each call answers with the next of ``answers`` (0 when there is none left). ``ran`` holds the calls
    that reached the module; the loader refuses a call before it does."""

    def __init__(self, answers=()):
        self.answers, self.asked, self.ran = list(answers), 0, []

    def call(self, op):
        self.asked += 1
        answer = self.answers.pop(0) if self.answers else 0
        if answer != REFUSED:
            self.ran.append(op)
        return answer


def with_service(w, monkeypatch, steps: dict[str, str], answers) -> list[Service]:
    """The command list ``steps`` and then one turn; launch N of the game has a service of its own with the Nth of ``answers``."""
    services = [Service(a) for a in answers]
    w.engine.civ4ml = lambda op: services[w.engine.launch - 1].call(op)
    for name, code in steps.items():
        (w.tmp / f"{name}.py").write_text(code)
    w.commands.write_text("".join(f"exec {name}.py\n" for name in steps) + "turns 1\n")
    monkeypatch.setattr(replay, "EXEC_PAUSE", 0)
    script(w, len(services))
    return services


def step_code(op: str) -> str:
    return f"print('answer=%s:%d' % ('{op}', gc.civ4ml('{op}')))\n"


STEPS = {op: step_code(op) for op in ("config", "push", "commit")}


@pytest.mark.parametrize("answers, said", [
    ([REFUSED], "command 1 config.py: 2 tries"),
    ([REFUSED] * 5, "command 1 config.py: 6 tries"),
    ([0, REFUSED, REFUSED, 0, REFUSED], "command 2 push.py: 3 tries; command 3 commit.py: 2 tries"),
    ([REFUSED] * 39, "command 1 config.py: 40 tries"),
])
def test_a_step_the_loader_refused_is_sent_again_and_the_passes_stay_equal(rig, monkeypatch, capsys, answers, said):
    first, second = with_service(rig, monkeypatch, STEPS, [[], answers])
    assert replay.main(argv(rig)) == 0
    assert first.ran == second.ran == ["config", "push", "commit"]          # what reached the module is the same, in the same order
    assert (first.asked, second.asked) == (3, 3 + answers.count(REFUSED))
    out = capsys.readouterr().out
    assert "steps sent again in the first pass: none\n" in out and f"steps sent again in the second pass: {said}\n" in out
    assert re.findall(r"exec (\w+)\.py: answer=(\w+):(-?\d+)", out) == [(op, op, "0") for op in STEPS] * 2   # a refusal is never shown as an answer
    assert [json.loads((rig.out / s / "replay/repeats.json").read_text()) for s in "ab"] == [{"repeated": []}, {"repeated": said.split("; ")}]
    assert (rig.out / "a/replay/digests.txt").read_bytes() == (rig.out / "b/replay/digests.txt").read_bytes()
    assert replay.main(["compare", str(rig.out / "a"), str(rig.out / "b")]) == 0
    assert f"steps sent again in the second pass: {said}\n" in capsys.readouterr().out


def test_a_step_refused_to_the_bound_is_incomplete(rig, monkeypatch, capsys):
    only, = with_service(rig, monkeypatch, STEPS, [[REFUSED] * 100])
    assert replay.main(argv(rig)) == 2
    got = capsys.readouterr()
    assert only.asked == 40 and only.ran == []                               # and no later step was sent
    assert "exec config.py: the loader refused its service call at each of 40 tries" in got.err and "answer=" not in got.out
    assert not (rig.out / "b").exists() and not (rig.out / replay.VERDICT).exists()


def test_the_tries_are_half_a_second_apart(monkeypatch):
    slept = []
    monkeypatch.setattr(replay, "time", types.SimpleNamespace(sleep=slept.append))
    repl = types.SimpleNamespace(request=lambda *a, **k: (0, f"answer=config:{REFUSED}\n", ""))
    with pytest.raises(replay.Incomplete):
        replay.play_exec(repl, replay.Command("exec", code="", name="config.py"), 1.0)
    assert slept == [0.5] * 39


@pytest.mark.parametrize("reply", [
    (0, f"changed\nanswer=config:{REFUSED}\n", ""), (0, f"answer=config:{REFUSED}\nchanged\n", ""), (0, f"answer=config:{REFUSED} changed\n", ""),
    (0, f"answer=config:{REFUSED}\nanswer=push:{REFUSED}\n", ""), (0, f"answer=config:{REFUSED}\n\n", ""), (0, f"config:{REFUSED}\n", ""),
    *((0, f"answer=config:{code}\n", "") for code in (-2147483647, -2147483646, -2147483644, -21474836450, -6, -1, 0, 2, 2147483645)), (0, "", "")])
def test_any_other_answer_is_taken_as_it_is(capsys, reply):
    sent = []
    repl = types.SimpleNamespace(request=lambda *a, **k: sent.append(a) or reply)
    assert replay.play_exec(repl, replay.Command("exec", code="", name="config.py"), 1.0) == 1 and len(sent) == 1
    assert "sent again" not in capsys.readouterr().out


def test_a_step_that_failed_is_never_sent_again():
    sent = []
    repl = types.SimpleNamespace(request=lambda *a, **k: sent.append(a) or (3, f"answer=config:{REFUSED}\n", "timed out"))
    with pytest.raises(replay.Incomplete, match="failed at try 1 .*timed out"):
        replay.play_exec(repl, replay.Command("exec", code="", name="config.py"), 1.0)
    assert len(sent) == 1


@pytest.mark.parametrize("says, sent", [("print('terrain changed')\n", 1), ("", 2)])
def test_a_step_that_says_what_it_changed_before_its_call_is_not_sent_again(rig, monkeypatch, says, sent):
    """The output is all the harness sees: a change that is not printed (the second case) does not keep the step from being sent again."""
    code = "p = gc.getMap().plot(2, 2)\np.setTerrainType(p.getTerrainType() + 1, True, True)\n" + says + step_code("push")
    with_service(rig, monkeypatch, {"push": code}, [[REFUSED]])
    before = rig.engine.saved.map.plots[(2, 2)].c["terrain"]
    replay.main(argv(rig, "--control", "reload"))
    dump = replay.md.load_dump(rig.out / "a/replay/turn-101/map.json")
    assert dump["rows"][2][2][replay.md.FIELDS.index("terrain")] == before + sent


def test_a_recording_without_a_record_of_repeats_says_so(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(rd, "comparison_problem", lambda root=None: None)
    a, b = (recording(tmp_path / n, [(1, World(6, 5))]) for n in "ab")
    (b / "repeats.json").write_text('{"repeated": 3}')
    assert replay.main(["compare", str(a), str(b)]) == 0
    assert capsys.readouterr().out.count("pass: not recorded\n") == 2


def test_a_reload_that_is_not_proven_is_incomplete(rig, monkeypatch, capsys):
    monkeypatch.setattr(replay.CL, "load_and_verify", lambda *a, **k: (types.SimpleNamespace(word="x", detail="x"),
                                                                       types.SimpleNamespace(code=1, word="other-game", detail="x")))
    script(rig, 1)
    assert replay.main(argv(rig, "--control", "reload")) == 2
    assert "the reload did not load the save: other-game" in capsys.readouterr().err


def test_a_failed_restore_is_the_exit_code_and_ends_the_replay(rig, monkeypatch):
    monkeypatch.setattr(pr, "cmd_restore", lambda opts: 5)
    script(rig, 2)
    assert replay.main(argv(rig)) == 5 and len(launches(rig)) == 1


def test_an_out_folder_that_holds_an_earlier_run_is_refused(rig, capsys):
    (rig.out / "b").mkdir(parents=True)
    assert replay.main(argv(rig)) == 2 and rig.fake.calls == [] and "already holds" in capsys.readouterr().err


def test_the_texts_hold_what_the_game_holds(rig):
    script(rig, 2)
    assert replay.main(argv(rig)) == 0
    turn = rig.out / "a" / replay.PASS_DIR / "turn-100"
    assert (turn / "units.txt").read_text() == "4 0 10 60 25\n3 0 9 0 0\n3 1 20 0 0\n"
    assert (turn / "cities.txt").read_text() == "0 9 4 10\n1 21 2 3\n"


@pytest.mark.parametrize("fields, seen", [({"session": "new", "context": "game"}, "ingame"), ({"session": "new", "context": "menu"}, None),
                                          ({"session": "old", "context": "game"}, None), ({"context": "game"}, None)])
def test_only_a_new_session_with_a_game_is_the_loaded_game(fields, seen):
    assert repl_client.in_loaded_game(types.SimpleNamespace(status_fields=lambda: (0, fields)), "old") == seen


class Answers:
    """A console that gives the scripted replies in order."""

    def __init__(self, *replies):
        self.replies = list(replies)

    def request(self, _code, **_k):
        return 0, self.replies.pop(0), ""


def test_a_count_that_moves_during_the_read_is_never_accepted():
    with pytest.raises(dp.ReadFailed, match="the state is moving"):
        dp._walk(Answers("end units 2\n"), "units", 0, 3, 1.0, 1.0)


def test_a_turn_that_moves_during_the_read_is_never_accepted(rig, monkeypatch, capsys):
    monkeypatch.setattr(dp, "TURN", "gc.live.turn += 1\n" + dp.TURN)
    script(rig, 1)
    assert replay.main(argv(rig)) == 2
    assert "the turn moved or could not be read" in capsys.readouterr().err


# ------------------------------------------------------------------------------------------------ the modules, beside the verdict

ON, OFF = "INFO core mod: module=minimap applied plan=exe items=4\n", "WARN core module=minimap disabled target=exe site=x reason=no-match\n"


@pytest.mark.parametrize("first, second, says", [
    (ON, ON, "module minimap: active in both passes"), (OFF, OFF, "module minimap: inactive in both passes"),
    (ON, OFF, "module minimap: active in the first pass, inactive in the second"), ("", "", "module minimap: unknown in both passes")])
def test_the_verdict_names_the_modules_that_were_active(rig, capsys, first, second, says):
    """The verdict stays what the digests say; what the loader logs say of the modules stands beside it, in the output and the file."""
    rig.loaded = {1: first, 2: second}
    script(rig, 2)
    assert replay.main(argv(rig)) == 0
    out = capsys.readouterr().out
    assert "EQUAL" in out and says in out and "projects NOT compared" in out
    assert ("does not show that this module replays" in out) is ((first, second) != (ON, ON))
    states = [verdict(rig)["modules"][k]["minimap"]["state"] for k in ("first", "second")]
    assert states == [{ON: "active", OFF: "inactive", "": "unknown"}[t] for t in (first, second)]
    assert replay.main(["compare", str(rig.out / "a"), str(rig.out / "b")]) == 0 and says in capsys.readouterr().out


@pytest.mark.parametrize("log, state", [
    ("module=m not-loaded reason=held\n", "inactive"), ("module=m held-impossible\n", "inactive"),
    ("module=m applied plan=exe items=1\nmodule=m disabling reason=late\n", "inactive"),
    ("module=m applied plan=exe items=1\nmodule=m gate verdict=inert\n", "inactive"),
    ("module=m applied plan=exe items=2\nmodule=m reverted undone=2 skipped=0\n", "inactive"),
    ("module=m applied plan=exe items=2\nmodule=m fault entry=module_on_phase code=0xc0000005\n", "partly"),
    ("module=m applied plan=exe items=2\nmodule=m shutdown-fault code=0xc0000005\n", "partly"),
    ("module=m applied plan=mod-dll items=6\nmodule=m mod-dll-hooks-dropped dropped=6 slots_restored=0 module_state=running\n", "partly"),
    ("module=m fault entry=module_on_phase code=0xc0000005\n", "inactive"),
    ("module=m gate verdict=inert\nmodule=m gate verdict=active\n", "active"),
    ("module=m feature=passage verified build=x\nmodule=m disabled reason=late-phase phase=gamedll-ready\n", "inactive"),
    ("module=m feature=passage verified build=x\nmodule=m feature=y not applied reason=z notice=fix-not-applied\n", "partly"),
    ("module=m feature=passage not applied reason=z notice=fix-not-applied\n", "inactive"),
    ("module=m automation: menu pump on\n", "active"), ("module=m hello\n", "unknown"), ("module=mm applied plan=exe items=1\n", "unknown")])
def test_the_state_of_a_module_is_what_its_lines_say(log, state):
    assert module_state.state_of(log, "m")["state"] == state


def test_a_log_from_before_the_launch_says_nothing(tmp_path):
    (tmp_path / "civ4ml").mkdir()
    log = tmp_path / "civ4ml" / LOG_NAME.format(1)
    log.write_text("module=m applied plan=exe items=1\n")
    assert module_state.launch_log(tmp_path, log.stat().st_mtime) and module_state.launch_log(tmp_path, log.stat().st_mtime + 60) == ""


def test_a_cut_reply_is_asked_again_with_a_smaller_page(rig):
    rig.console.cut_pages = 1
    script(rig, 2)
    assert replay.main(argv(rig)) == 0
    assert rd.read_dump(rig.out / "a" / "replay" / "digests.txt")[0].digests["units"][0] == 3


def test_a_unit_that_cannot_be_read_is_an_incomplete_run(rig, capsys):
    rig.console.cut_pages = 10_000
    script(rig, 1)
    assert replay.main(argv(rig)) == 2
    assert "could not be read" in capsys.readouterr().err


@pytest.mark.parametrize("case, code", [("gate", 4), ("write-off", 12), ("bad-commands", 2), ("running", 3)])
def test_a_refusal_applies_and_launches_nothing(rig, monkeypatch, case, code):
    if case == "gate":
        monkeypatch.setattr(rd, "comparison_problem", lambda root=None: "the amendment is not accepted")
    elif case == "write-off":
        rig.repl_status = REPL_NO_WRITE
    elif case == "bad-commands":
        rig.commands.write_text("turns 0\n")
    else:
        rig.proc.running(99)
    assert replay.main(argv(rig)) == code
    assert rig.fake.calls == [] and not rig.out.exists()


def test_a_dry_run_changes_nothing(rig, capsys):
    assert replay.main(argv(rig, "--dry-run")) == 0
    assert "preflight: ok" in capsys.readouterr().out and rig.fake.calls == [] and not rig.out.exists()


def test_an_out_folder_outside_the_output_root_is_refused(rig, tmp_path):
    assert replay.main(argv(rig, "--out-dir", str(tmp_path / "elsewhere"))) == 2
    assert rig.fake.calls == []


def test_the_command_list_is_read_once_and_hashed_by_content(tmp_path):
    (tmp_path / "x.py").write_text("print(1)\n")
    path = tmp_path / "c.txt"
    path.write_text("turns 1 # one\n\nexec x.py\nturns 4\n")
    first = replay.load_commands(path)
    assert first.turns == 5 and [c.word for c in first.items] == ["turns", "exec", "turns"]
    (tmp_path / "x.py").write_text("print(2)\n")
    assert replay.load_commands(path).sha256 != first.sha256
    path.write_text("turns 1\nexec x.py\n")
    with pytest.raises(replay.HarnessError, match="comes after the last `turns`") as refused:   # no state is recorded after it
        replay.load_commands(path)
    assert refused.value.code == 2
    for bad in ("", "exec x.py\n", "turns\n", "turns -1\n", "wait 3\n", "exec nowhere.py\nturns 1\n"):
        path.write_text(bad)
        with pytest.raises(replay.HarnessError):
            replay.load_commands(path)


# ------------------------------------------------------------------------------------------------ compare, offline

def recording(folder, turns, save="s", commands="c"):
    """A recording as a run leaves it, from synthetic dumps: ``turns`` is a list of (turn, World)."""
    folder.mkdir(parents=True)
    (folder / "replay.json").write_text(json.dumps({"schema": replay.META_SCHEMA, "save_sha256": save, "commands_sha256": commands,
                                                    "stages": {"/s": "1"}}))
    (folder / "projects.json").write_text('{"compared": false}\n')
    blocks = []
    for turn, game in turns:
        doc = dump_of(game, label="x")
        texts = {"plots": rd.plots_text(doc), "units": "", "cities": "", "projects": ""}
        sub = folder / f"turn-{turn}"
        sub.mkdir()
        replay.md.write_dump(doc, sub / "map.json")
        for kind, text in texts.items():
            (sub / f"{kind}.txt").write_text(text)
        blocks.append(rd.turn_block(rd.turn_of(turn, texts)))
    (folder / "digests.txt").write_text("".join(blocks) + rd.end_line(len(blocks)))
    (folder / "ended.json").write_text('{"end": "clean"}\n')
    return folder


@pytest.mark.parametrize("side", ["a", "b"])
@pytest.mark.parametrize("ended, says", [('{"end": "unclean"}', "did not end cleanly (unclean)"), (None, "no record of how"), ("[]", "no record of how")])
def test_compare_gives_no_verdict_on_a_recording_whose_game_did_not_end_cleanly(tmp_path, monkeypatch, capsys, side, ended, says):
    monkeypatch.setattr(rd, "comparison_problem", lambda root=None: None)
    for name in "ab":
        recording(tmp_path / name, [(1, World(6, 5))])
    record = tmp_path / side / "ended.json"
    record.unlink() if ended is None else record.write_text(ended)
    assert replay.main(["compare", str(tmp_path / "a"), str(tmp_path / "b")]) == 2
    got = capsys.readouterr()
    assert says in got.err and str(tmp_path / side) in got.err and "EQUAL" not in got.out


@pytest.mark.parametrize("fault, word, code", [("unclean", "unclean", 2), ("hung", "hung-quit", 2), ("copy", "save-copy-changed", 4), (None, "clean", 0)])
def test_every_pass_of_a_run_records_how_its_game_ended(rig, monkeypatch, fault, word, code):
    if fault == "unclean":
        rig.console.clean_exit = False
    elif fault == "hung":
        ends(monkeypatch, rig, HQ.QuitOutcome("hung-quit", "planted", HQ.Result(outcome="terminated")))
    elif fault == "copy":
        after_the_pass(monkeypatch, lambda: [p.write_bytes(b"other") for p in (rig.tmp / "copies").rglob("*.CivBeyondSwordSave")])
    script(rig, 1)
    assert replay.main(argv(rig, "--control", "reload")) == code
    kept = [json.loads(p.read_text()) for p in sorted((rig.out / "a").glob("replay*/ended.json"))]
    assert kept == [{"end": word}] * 2


def test_compare_two_recordings(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(rd, "comparison_problem", lambda root=None: None)
    same, other = World(6, 5), World(6, 5).set(2, 2, terrain=4)
    a = recording(tmp_path / "a", [(1, same), (2, same)])
    b = recording(tmp_path / "b", [(1, same), (2, other)])
    assert replay.main(["compare", str(a), str(recording(tmp_path / "twin", [(1, same), (2, same)]))]) == 0
    assert replay.main(["compare", str(a), str(a)]) == 2   # a recording is always equal to itself: no verdict
    assert "no verdict: both are the same recording" in capsys.readouterr().out
    assert replay.main(["compare", str(a), str(b)]) == 1
    out = capsys.readouterr().out
    assert "DIFFERS at turn 2 (step 1) in: plots" in out and "terrain: 1 plot(s), first at x=2 y=2" in out
    for broken in (recording(tmp_path / "c", [(1, same), (2, same)], save="t"), recording(tmp_path / "d", [(1, same)]), tmp_path / "none"):
        assert replay.main(["compare", str(a), str(broken)]) == 2
    text = (b / "digests.txt").read_text()
    (b / "digests.txt").write_text(text.replace("digest-format: 2", "digest-format: 3"))
    assert replay.main(["compare", str(a), str(b)]) == 2
    (b / "digests.txt").write_text(text.replace("end 2\n", ""))
    assert replay.main(["compare", str(a), str(b)]) == 2


def test_a_copy_of_one_recording_is_the_same_recording(rig, capsys):
    script(rig, 2)
    assert replay.main(argv(rig)) == 0
    shutil.copytree(rig.out / "a", rig.tmp / "copy")
    assert replay.main(["compare", str(rig.out / "a"), str(rig.tmp / "copy")]) == 2


def test_a_detail_that_cannot_be_read_takes_no_verdict_back(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(rd, "comparison_problem", lambda root=None: None)
    a = recording(tmp_path / "a", [(1, World(6, 5))])
    b = recording(tmp_path / "b", [(1, World(6, 5).set(2, 2, terrain=4))])
    (b / "turn-1" / "map.json").unlink()
    assert replay.main(["compare", str(a), str(b)]) == 1
    got = capsys.readouterr()
    assert "DIFFERS at turn 1" in got.out and "the verdict stands" in got.err


def test_compare_is_refused_while_the_record_allows_no_comparison(tmp_path, monkeypatch):
    monkeypatch.setattr(rd, "comparison_problem", lambda root=None: "not accepted")
    a = recording(tmp_path / "a", [(1, World(4, 4))])
    assert replay.main(["compare", str(a), str(a)]) == 4


def test_a_project_table_that_differs_alone_has_no_plot_list(tmp_path, capsys):
    a = recording(tmp_path / "a", [(1, World(4, 4))])
    replay.report_difference(a, a, rd.Difference(0, 1, ("projects",)), None)
    out = capsys.readouterr().out
    assert "projects: the project table differs" in out and "mapdiff" not in out


# ------------------------------------------------------------------------------------------------ what the game would accept

def test_the_read_requests_pass_the_consoles_read_only_check():
    agent = DEBUG_TOOLS / "ingame" / "AgentRepl.py"
    spec = importlib.util.spec_from_file_location("agentrepl_for_replay", agent)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    for code in (dp.HEADER, dp.TURN, dp.page_request("units", 3, 500, 500), dp.page_request("cities", 0, 0, 1), repl_client.kind_code()):
        ok, why = mod.check_readonly(code)
        assert ok, why
    assert not mod.check_readonly(replay.PLANT)[0]   # the control's perturbation is a write and is sent as one


def test_no_request_uses_syntax_the_games_python_lacks():
    for code in (dp.HEADER, dp.TURN, dp.page_request("units", 1, 0, 9), replay.PLANT):
        assert not re.search(r"\bwith\b|\bas\b| if .+ else |f'", code)


def test_a_replay_of_a_profile_with_modules_and_no_listed_loader_runs(rig, capsys):
    """The modules pull the loader in (CMM-014 item 12), so its log will say how each game ended."""
    script(rig, 2)
    assert replay.main([a for a in argv(rig) if a != "--loader"]) == 0, capsys.readouterr()


def test_a_replay_of_a_profile_with_neither_loader_nor_module_is_still_refused(rig, capsys):
    words = argv(rig)
    del words[words.index("--module"):words.index("--module") + 2]
    words.remove("--loader")
    assert replay.main(words) == 2 and "no --loader and no --module" in capsys.readouterr().err and rig.fake.calls == []


def test_a_fault_while_the_game_quits_is_in_the_module_states(rig, monkeypatch, capsys):
    """The states are read again once the game has ended: a module that faults during the quit was not wholly active."""
    rig.loaded = {1: ON, 2: ON}
    real = ng.end_game

    def end_game(*args, **kwargs):
        ended = real(*args, **kwargs)
        rig.log("seq=0000000099 10:09:01 tid=1 ERROR module module=minimap shutdown-fault code=0xc0000005\n")
        return ended

    monkeypatch.setattr(ng, "end_game", end_game)
    script(rig, 2)
    assert replay.main(argv(rig)) == 0
    doc = json.loads((rig.out / "a" / replay.PASS_DIR / replay.MODULES).read_text())
    assert doc["minimap"]["state"] == "partly" and "shutdown-fault" in doc["minimap"]["why"]


# ------------------------------------------------------------------------------------------------ modules under test

UNDER = ("--under-test", "minimap")


@pytest.mark.parametrize("first, second, words", [
    (ON, OFF, ("active", "inactive")), (OFF, ON, ("inactive", "active")), (OFF, OFF, ("inactive", "inactive")), ("", ON, ("unknown", "active")),
    (ON, "", ("active", "unknown")), ("module=minimap fault entry=module_on_phase code=0xc0000005\n", ON, ("inactive", "active")),
    (ON, "module=minimap applied plan=exe items=2\nmodule=minimap shutdown-fault code=0xc0000005\n", ("active", "partly"))])
def test_no_verdict_when_a_module_under_test_was_not_active_in_both_passes(rig, capsys, first, second, words):
    rig.loaded = {1: first, 2: second}
    script(rig, 2)
    assert replay.main(argv(rig, *UNDER)) == 2
    out = capsys.readouterr().out
    assert f"replay: no verdict: module minimap was {words[0]} in the first pass, {words[1]} in the second" in out
    assert "EQUAL" not in out and "DIFFERS" not in out and not (rig.out / replay.VERDICT).exists()
    assert (rig.out / "a" / "replay" / "digests.txt").is_file() and (rig.out / "b" / "replay" / "digests.txt").is_file()
    assert replay.main(["compare", str(rig.out / "a"), str(rig.out / "b"), *UNDER]) == 2
    out = capsys.readouterr().out
    assert "no verdict: module minimap" in out and "EQUAL" not in out


def test_a_module_under_test_that_was_active_in_both_passes_gets_its_verdict(rig, capsys):
    rig.loaded = {1: ON, 2: ON}
    script(rig, 2)
    assert replay.main(argv(rig, *UNDER)) == 0
    assert verdict(rig)["under_test"] == ["minimap"] and "EQUAL" in capsys.readouterr().out
    assert replay.main(["compare", str(rig.out / "a"), str(rig.out / "b"), *UNDER]) == 0


@pytest.mark.parametrize("control, runs", [("planted", 2), ("reload", 1)])
def test_a_control_with_an_inactive_module_under_test_is_not_judged(rig, capsys, control, runs):
    rig.loaded = {1: OFF, 2: OFF}
    script(rig, runs)
    assert replay.main(argv(rig, "--control", control, *UNDER)) == 2
    got = capsys.readouterr()
    assert "no verdict: module minimap" in got.out and "CONTROL" not in got.out + got.err and not (rig.out / replay.VERDICT).exists()


@pytest.mark.parametrize("control, runs, code", [("planted", 2, 1), ("reload", 1, 0)])
def test_a_control_with_an_active_module_under_test_is_judged(rig, capsys, control, runs, code):
    rig.loaded = {1: ON, 2: ON}
    script(rig, runs)
    assert replay.main(argv(rig, "--control", control, *UNDER)) == code


def test_an_unknown_name_under_test_is_refused_before_anything_starts(rig, capsys):
    assert replay.main(argv(rig, "--under-test", "minimpa")) == 2
    assert "not a module of the profile" in capsys.readouterr().err and rig.fake.calls == [] and not rig.out.exists()


def test_compare_with_a_wrong_name_or_no_module_states(rig, capsys):
    rig.loaded = {1: ON, 2: ON}
    script(rig, 2)
    assert replay.main(argv(rig)) == 0
    a, b = str(rig.out / "a"), str(rig.out / "b")
    assert replay.main(["compare", a, b, "--under-test", "minimpa"]) == 2
    assert "not a module of the recordings' profile" in capsys.readouterr().err
    (rig.out / "b" / "replay" / replay.MODULES).unlink()
    capsys.readouterr()
    assert replay.main(["compare", a, b, *UNDER]) == 2
    out = capsys.readouterr().out
    assert "was active in the first pass, unknown in the second" in out and "EQUAL" not in out
    assert replay.main(["compare", a, b]) == 0   # no name given: as before


# ------------------------------------------------------------------------------------------------ the seed option and the stages

@pytest.mark.parametrize("control", [None, "reload", "planted"])
def test_a_game_that_takes_a_new_seed_on_reload_is_refused_before_a_turn(rig, capsys, control):
    rig.engine.new_seed = True
    script(rig, 1)
    assert replay.main(argv(rig, *(["--control", control] if control else []))) == 4
    assert "new random seed on each reload" in capsys.readouterr().err
    assert not any("setAIAutoPlay" in c for c, _w in rig.console.sent) and not (rig.out / replay.VERDICT).exists()
    assert rig.ini.read_bytes() == INI.encode()


def test_a_seed_option_that_cannot_be_read_is_an_incomplete_run(rig, monkeypatch, capsys):
    monkeypatch.setattr(dp, "SEED_OPTION", "print('?')\n")
    script(rig, 1)
    assert replay.main(argv(rig)) == 2
    assert "new random seed on reload could not be read" in capsys.readouterr().err


def test_no_verdict_when_a_stage_was_rebuilt_between_the_runs(rig, monkeypatch, capsys):
    real = replay.run_once

    def run_then_rebuild(args, run_dir, *rest):
        code = real(args, run_dir, *rest)
        if run_dir.name == "a":
            (rig.tmp / "stages" / "fixes" / "MANIFEST.sha256").write_text("fixes build 2\n")
        return code

    monkeypatch.setattr(replay, "run_once", run_then_rebuild)
    script(rig, 2)
    assert replay.main(argv(rig)) == 2
    got = capsys.readouterr()
    assert "manifests changed between the two runs" in got.out and "EQUAL" not in got.out and not (rig.out / replay.VERDICT).exists()
    assert replay.main(["compare", str(rig.out / "a"), str(rig.out / "b")]) == 2


def test_a_stage_without_a_manifest_gives_no_verdict(rig, capsys):
    (rig.tmp / "stages" / "fixes" / "MANIFEST.sha256").unlink()
    script(rig, 1)
    assert replay.main(argv(rig)) == 2
    assert "cannot be read" in capsys.readouterr().err


# ------------------------------------------------------------------------------------------------ the project table

@pytest.fixture
def framework(rig, monkeypatch):
    """The project framework's functions in the game: ``rows`` is what the first lines are, ``details`` the second (``-`` for a project not
    in it), ``fail`` what they raise."""
    state = types.SimpleNamespace(rows=[(3, ["250 4,0 1"]), (7, ["0 - 2"])], details={}, fail=None, change=None, second=None)

    def project_lines():
        if state.fail:
            raise ValueError(state.fail)
        return state.change(rig.engine) if state.change else state.rows

    def project_detail_lines():
        details = state.second(rig.engine) if state.second else state.details
        return [(i, [details.get(i, "-")]) for i, _lines in project_lines()]

    module = types.ModuleType(dp.PROJECT_MODULE)
    module.project_lines = project_lines
    module.project_detail_lines = project_detail_lines
    monkeypatch.setitem(sys.modules, dp.PROJECT_MODULE, module)
    return state


def test_the_project_lines_fill_the_fourth_digest(rig, framework, capsys):
    script(rig, 2)
    assert replay.main(argv(rig, "--expect-projects")) == 0
    out = capsys.readouterr().out
    assert "plots, units, cities and projects; 2 project(s) at the last turn)" in out and "NOT compared" not in out
    turns = rd.read_dump(rig.out / "a" / "replay" / "digests.txt")
    assert turns[0].digests["projects"] == (2, rd.digest("250 4,0 1\n-\n0 - 2\n-\n"))
    assert verdict(rig)["projects_compared"] is True


def test_a_planted_difference_in_one_project_is_named(rig, framework, capsys):
    def rows(engine):
        late = engine.launch == 2 and engine.live.turn == 102
        return [(3, ["250 4,0 1"]), (7, ["1 - 2" if late else "0 - 2"])]

    framework.change = rows
    script(rig, 2)
    assert replay.main(argv(rig)) == 1
    out = capsys.readouterr().out
    assert "DIFFERS at turn 102 (step 2) in: projects" in out and "project 7 differs" in out and "'0 - 2' against '1 - 2'" in out


@pytest.mark.parametrize("present", [True, False])
def test_an_empty_table_is_not_a_pass_where_projects_are_expected(rig, monkeypatch, capsys, request, present):
    if present:
        request.getfixturevalue("framework").rows = []
    script(rig, 2)
    assert replay.main(argv(rig, "--expect-projects")) == 2
    got = capsys.readouterr()
    assert "no verdict: --expect-projects" in got.out and "EQUAL" not in got.out and not (rig.out / replay.VERDICT).exists()
    assert f"\nreplay: recordings in {rig.out}; no verdict file\n" in got.out
    assert replay.main(["compare", str(rig.out / "a"), str(rig.out / "b"), "--expect-projects"]) == 2
    assert replay.main(["compare", str(rig.out / "a"), str(rig.out / "b")]) == 0


def test_a_framework_that_cannot_give_its_table_makes_no_verdict(rig, framework, capsys):
    framework.fail = "the framework is degraded"
    script(rig, 1)
    assert replay.main(argv(rig)) == 2
    assert "project table could not be read" in capsys.readouterr().err and not (rig.out / replay.VERDICT).exists()


def test_another_import_failure_is_not_a_game_without_the_framework():
    with mock.patch.dict(sys.modules, {dp.PROJECT_MODULE: None}):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            exec(compile(dp.PROJECTS, "<request>", "exec"), {})
        assert out.getvalue() == "projects absent\n"
    broken = "raise ImportError('No module named civgp_core')"
    code = dp.PROJECTS.replace("    import civgp_c2c_replaytext\n", f"    {broken}\n")
    with pytest.raises(ImportError, match="civgp_core"):
        exec(compile(code, "<request>", "exec"), {})


ONE = "project 1 0 - 1\nend projects 1\n"


@pytest.mark.parametrize("reply", [
    "", "project 1 0 - 1\n", "project 1 0 - 1\nend projects 2\n", "project 2 0 - 1\nproject 1 0 - 1\nend projects 2\n",
    "project 1 x - 1\nend projects 1\n",
    ONE,                                                                   # no second line at all
    ONE + "end details 0\n",                                              # a project without its second line
    ONE + "detail 1 -\n",                                                 # the second list is cut
    ONE + "detail 1 -\nend details 2\n",                                  # one more project that has no line
    ONE + "detail 2 -\nend details 1\n",                                  # another id
    ONE + "detail 1 -\ndetail 1 -\nend details 2\n",                       # two lines for one project
    ONE + "detail 1 0:1:2 \nend details 1\n",
    ONE + "detail 1 0 x\nend details 1\n",
    ONE + "detail 1 1:0:0:0,0:0:0:0\nend details 1\n",                        # players out of order
])
def test_a_table_that_did_not_arrive_whole_is_never_accepted(reply):
    with pytest.raises(dp.ReadFailed, match="project table could not be read"):
        dp.read_projects(Answers(reply), timeout=1.0, budget=1.0)


@pytest.mark.parametrize("second", ["-", "7 -", "0 1 -1 3 -", "1 2 3 4 5 6 0:130000:0:0,3:0:5:0"])
def test_a_type_with_any_count_of_numbers_is_taken(second):
    reply = f"noise\n{ONE}detail 1 {second}\nend details 1\n"
    assert dp.read_projects(Answers(reply), timeout=1.0, budget=1.0) == (True, [(1, 0, (), 1, second)])


def test_a_framework_without_the_second_lines_makes_the_run_incomplete_and_names_the_function(rig, framework, monkeypatch, capsys):
    monkeypatch.delattr(sys.modules[dp.PROJECT_MODULE], "project_detail_lines")
    script(rig, 1)
    assert replay.main(argv(rig)) == 2
    err = capsys.readouterr().err
    assert "civgp_c2c_replaytext.project_detail_lines" in err and not (rig.out / replay.VERDICT).exists()


def test_the_project_request_is_sent_as_a_write(rig, framework):
    script(rig, 2)
    assert replay.main(argv(rig)) == 0
    assert {write for code, write in rig.console.sent if code == dp.PROJECTS} == {True}


CANAL = "0 0 0 -1 0:52:0:0"


@pytest.mark.parametrize("second, says", [
    ("2 0 0 -1 0:52:0:0", ["mode: 0 against 2"]),
    ("0 1 0 -1 0:52:0:0", ["direction: 0 against 1"]),
    ("0 0 2 -1 0:52:0:0", ["holder of the first end: 0 against 2"]),
    ("0 0 0 3 0:52:0:0", ["holder of the last end: -1 against 3"]),
    ("0 0 0 -1 0:53:0:0", ["contribution of player 0, production: 52 against 53"]),
    ("0 0 0 -1 0:52:0:0,1:0:1250:0", ["contribution of player 1, production: absent against 0",
                                      "contribution of player 1, gold: absent against 1250",
                                      "contribution of player 1, labour: absent against 0"]),
], ids=["mode", "direction", "first-end", "last-end", "amount", "contributor"])
def test_a_planted_difference_in_a_second_line_is_found_and_named(rig, framework, capsys, second, says):
    framework.second = lambda engine: {7: second if engine.launch == 2 and engine.live.turn == 102 else CANAL}
    script(rig, 2)
    assert replay.main(argv(rig)) == 1
    out = capsys.readouterr().out
    assert "DIFFERS at turn 102 (step 2) in: projects\n" in out
    said = [line.removeprefix("replay: projects: ") for line in out.splitlines() if line.startswith("replay: projects: ")]
    assert said == ["project 7 differs", *[f"project 7, {s}" for s in says],
                    f"project 7, first recording: '0 - 2' / {CANAL!r}", f"project 7, second recording: '0 - 2' / {second!r}"]
    capsys.readouterr()
    assert replay.main(["compare", str(rig.out / "a"), str(rig.out / "b")]) == 1   # offline, the same names
    again = capsys.readouterr().out
    assert [line.removeprefix("replay: projects: ") for line in again.splitlines() if line.startswith("replay: projects: ")] == said


def parts_of(tmp_path, a: dict, b: dict, version: int = 2) -> list[str]:
    """What the report says of two turns' project tables: id -> its lines."""
    for name, table_ in (("x", a), ("y", b)):
        folder = tmp_path / name
        folder.mkdir()
        (folder / replay.PROJECT_IDS).write_text("".join(f"{i}\n" for i in table_))
        (folder / "projects.txt").write_text("".join(line + "\n" for lines in table_.values() for line in lines))
    return replay._first_project(tmp_path / "x", tmp_path / "y", version)


def test_every_difference_of_one_project_is_listed(tmp_path):
    said = parts_of(tmp_path, {7: ("1 - 1", "0 0 0 -1 0:1:0:0")}, {7: ("2 - 1", "1 1 0 2 0:1:5:0")})
    assert said[:-2] == ["project 7 differs (pool progress state): '1 - 1' against '2 - 1'", "project 7, mode: 0 against 1",
                         "project 7, direction: 0 against 1", "project 7, holder of the last end: -1 against 2",
                         "project 7, contribution of player 0, gold: 0 against 5"]


def test_a_count_of_numbers_other_than_four_is_named_by_position(tmp_path):
    said = parts_of(tmp_path, {7: ("1 - 1", "5 6 -")}, {7: ("1 - 1", "5 8 -")})
    assert said[1] == "project 7, number 2 of 2: 6 against 8" and len(said) == 4


def test_two_different_counts_of_numbers_are_both_said(tmp_path):
    said = parts_of(tmp_path, {7: ("1 - 1", "0 0 0 -1 -")}, {7: ("1 - 1", "0 -")})
    assert said[1:5] == ["project 7, count of numbers: 4 against 1", "project 7, number 2: 0 against absent",
                         "project 7, number 3: 0 against absent", "project 7, number 4: -1 against absent"]


def test_a_project_on_one_side_only_is_said_absent_and_the_first_by_id_is_named(tmp_path):
    said = parts_of(tmp_path, {7: ("1 - 1", "-")}, {7: ("2 - 1", "-"), 3: ("0 - 1", "0 -")})
    assert said == ["project 3 differs (pool progress state): 'absent' against '0 - 1'", "project 3, first recording: absent",
                    "project 3, second recording: '0 - 1' / '0 -'"]


def test_a_table_of_version_1_has_one_line_a_project(tmp_path):
    said = parts_of(tmp_path, {3: ("1 - 1",), 7: ("0 - 2",)}, {3: ("1 - 1",), 7: ("1 - 2",)}, version=1)
    assert said == ["project 7 differs (pool progress state): '0 - 2' against '1 - 2'"]
    with pytest.raises(ValueError, match="2 project lines for 2 projects of digest format 2"):
        replay.project_table(tmp_path / "x")


def old_recording(folder, pool: int):
    """A recording of digest-format 1 with a project table of two projects, one line each, as the harness of that version left it."""
    folder.mkdir(parents=True)
    (folder / "replay.json").write_text(json.dumps({"schema": replay.META_SCHEMA, "save_sha256": "s", "commands_sha256": "c",
                                                    "stages": {"/s": "1"}, "format": 1}))
    (folder / "projects.json").write_text('{"compared": true}\n')
    (folder / "ended.json").write_text('{"end": "clean"}\n')
    texts = {"plots": "1\n", "units": "", "cities": "", "projects": f"250 4,0 1\n{pool} - 2\n"}
    sub = folder / "turn-1"
    sub.mkdir()
    for kind, text in texts.items():
        (sub / f"{kind}.txt").write_text(text)
    (sub / replay.PROJECT_IDS).write_text("3\n7\n")
    block = "digest-format: 1\nturn 1\n" + "".join(f"{k} {v.count(chr(10))} {rd.digest(v)}\n" for k, v in texts.items())
    (folder / "digests.txt").write_text(block + rd.end_line(1))
    return folder


def test_two_recordings_of_version_1_compare_as_before(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(rd, "comparison_problem", lambda root=None: None)
    a, b, c = (str(old_recording(tmp_path / n, p)) for n, p in (("a", 0), ("b", 0), ("c", 9)))
    assert replay.main(["compare", a, b, "--expect-projects"]) == 0
    said = capsys.readouterr().out
    assert "2 project(s) at the last turn; digest-format 1: a project's mode, direction, holders and contributions NOT compared)\n" in said
    assert replay.main(["compare", a, c]) == 1
    out = capsys.readouterr().out
    assert "replay: projects: project 7 differs (pool progress state): '0 - 2' against '9 - 2'\n" in out and "recording:" not in out


def test_recordings_of_different_formats_give_no_verdict(rig, framework, tmp_path, capsys):
    script(rig, 2)
    assert replay.main(argv(rig)) == 0
    old = str(old_recording(tmp_path / "old", 0))
    new = rig.out / "a" / replay.PASS_DIR
    meta = json.loads((new / replay.META).read_text())
    meta_old = json.loads((tmp_path / "old" / replay.META).read_text())
    meta_old.update({key: meta[key] for key in ("save_sha256", "commands_sha256", "stages")})
    (tmp_path / "old" / replay.META).write_text(json.dumps(meta_old))
    (tmp_path / "old" / replay.MODULES).write_text((new / replay.MODULES).read_text())
    capsys.readouterr()
    for pair, formats in (((old, str(new)), "1 and 2"), ((str(new), old), "2 and 1")):
        assert replay.main(["compare", *pair]) == 2
        got = capsys.readouterr()
        assert f"replay: no verdict: the two recordings are of different digest formats ({formats})\n" in got.out
        assert "EQUAL" not in got.out and "DIFFERS" not in got.out




def test_no_verdict_when_a_stage_is_rebuilt_after_a_run_read_its_manifest(rig, capsys):
    """The second run has read the manifest; the stage is then rebuilt, and the launch would install what the recording does not name."""
    def rebuild(engine):
        if engine.launch == 2:
            (rig.tmp / "stages" / "fixes" / "MANIFEST.sha256").write_text("fixes build 2\n")

    rig.engine.drift = rebuild
    script(rig, 2)
    assert replay.main(argv(rig)) == 2
    got = capsys.readouterr()
    assert "manifests changed during the run" in got.out and "EQUAL" not in got.out and not (rig.out / replay.VERDICT).exists()
    assert replay.main(["compare", str(rig.out / "a"), str(rig.out / "b")]) == 2


def test_no_verdict_when_the_framework_answered_in_one_run_only(rig, framework, capsys):
    framework.rows = []
    script(rig, 2)
    assert replay.main(argv(rig)) == 0, capsys.readouterr()
    (rig.out / "b" / replay.PASS_DIR / replay.PROJECTS).write_text('{"compared": false}\n')
    capsys.readouterr()
    assert replay.main(["compare", str(rig.out / "a"), str(rig.out / "b")]) == 2
    got = capsys.readouterr()
    assert "one pass and not in the other" in got.out and "EQUAL" not in got.out


# The interface a caller matches (replay.py's docstring; civ4-great-projects' ``replay_no_verdict`` in civgp_m3_decide.py). The strings are
# written out: a change of wording must fail here.
NO_VERDICT = r"^replay: no verdict: "
DRIVER_MATCH = r"^replay: (no verdict: |recordings in .*; no verdict file)|the stages' manifests changed between the two runs"


def no_verdict_said(capsys, what: str) -> None:
    out = capsys.readouterr().out
    assert re.search(NO_VERDICT + re.escape(what), out, re.M), out
    assert re.search(DRIVER_MATCH, out, re.M), out


def test_the_no_verdict_lines_for_stages_and_the_framework_are_the_documented_ones(rig, framework, monkeypatch, capsys):
    framework.rows = []
    script(rig, 2)
    assert replay.main(argv(rig)) == 0
    capsys.readouterr()
    a, b = str(rig.out / "a"), str(rig.out / "b")
    second = rig.out / "b" / replay.PASS_DIR

    (second / replay.PROJECTS).write_text('{"compared": false}\n')
    assert replay.main(["compare", a, b]) == 2
    no_verdict_said(capsys, "the project framework answered in one pass and not in the other")
    (second / replay.PROJECTS).write_text('{"compared": true}\n')

    assert replay.main(["compare", a, b, "--expect-projects"]) == 2
    no_verdict_said(capsys, "--expect-projects, ")

    meta = json.loads((second / replay.META).read_text())
    (second / replay.META).write_text(json.dumps({**meta, "stages": {"other": "0"}}))
    assert replay.main(["compare", a, b]) == 2
    no_verdict_said(capsys, "the stages' manifests changed between the two runs")
    (second / replay.META).write_text(json.dumps(meta))

    (second / replay.ENDED).write_text('{"end": "stages-changed"}\n')
    assert replay.main(["compare", a, b]) == 2
    no_verdict_said(capsys, "the stages' manifests changed during the run")


def test_the_no_verdict_line_for_a_stage_rebuilt_during_a_run(rig, capsys):
    rig.engine.drift = lambda engine: (rig.tmp / "stages" / "fixes" / "MANIFEST.sha256").write_text("fixes build 2\n")
    script(rig, 1)
    assert replay.main(argv(rig)) == 2
    no_verdict_said(capsys, "the stages' manifests changed during the run")


def not_said(capsys) -> None:
    got = capsys.readouterr()
    assert not re.search(NO_VERDICT, got.out + got.err, re.M), got


def test_compare_says_the_line_for_clean_recordings_it_may_not_compare(rig, capsys):
    script(rig, 2)
    assert replay.main(argv(rig)) == 0
    capsys.readouterr()
    a, b = str(rig.out / "a"), str(rig.out / "b")
    second = rig.out / "b" / replay.PASS_DIR
    meta = json.loads((second / replay.META).read_text())

    assert replay.main(["compare", a, a]) == 2
    no_verdict_said(capsys, "both are the same recording")
    (second / replay.META).write_text(json.dumps({**meta, "save_sha256": "0" * 64}))
    assert replay.main(["compare", a, b]) == 2
    no_verdict_said(capsys, "the two recordings are not of the same inputs")
    (second / replay.META).write_text(json.dumps({k: v for k, v in meta.items() if k != "stages"}))
    assert replay.main(["compare", a, b]) == 2
    no_verdict_said(capsys, f"{second} holds no stage manifests")
    (second / replay.META).write_text(json.dumps(meta))
    (second / replay.PROJECTS).unlink()
    assert replay.main(["compare", a, b]) == 2
    no_verdict_said(capsys, f"{second} has no record of whether the project table was read")


@pytest.mark.parametrize("name, text", [
    ("ENDED", '{"end": "hung-quit"}'), ("ENDED", None), ("ENDED", "[]"), ("META", "{"), ("PROJECTS", "{"),
    ("DIGESTS", "digest-format: 2\n"), ("DIGESTS", "")])
def test_compare_does_not_say_the_line_for_an_unclean_or_damaged_recording(rig, capsys, name, text):
    script(rig, 2)
    assert replay.main(argv(rig)) == 0
    capsys.readouterr()
    second = rig.out / "b" / replay.PASS_DIR
    # also with the other recording's stage rebuilt: the unclean end is said first, not the line
    first_end = rig.out / "a" / replay.PASS_DIR / replay.ENDED
    if name == "ENDED":
        first_end.write_text('{"end": "stages-changed"}')
    target = second / getattr(replay, name)
    target.unlink() if text is None else target.write_text(text)
    assert replay.main(["compare", str(rig.out / "a"), str(rig.out / "b")]) == 2
    not_said(capsys)


def test_a_manifest_that_cannot_be_read_after_the_recording_is_a_changed_one(rig, capsys):
    rig.engine.drift = lambda engine: (rig.tmp / "stages" / "fixes" / "MANIFEST.sha256").unlink(missing_ok=True)
    script(rig, 1)
    assert replay.main(argv(rig)) == 2
    no_verdict_said(capsys, "the stages' manifests changed during the run")


@pytest.mark.parametrize("ended", [HQ.QuitOutcome("hung-quit", "planted", HQ.Result(outcome="terminated")), HQ.QuitOutcome("gone")])
def test_a_run_that_did_not_end_cleanly_does_not_say_the_line(rig, monkeypatch, capsys, ended):
    ends(monkeypatch, rig, ended)
    rig.engine.drift = lambda engine: (rig.tmp / "stages" / "fixes" / "MANIFEST.sha256").write_text("fixes build 2\n")
    script(rig, 1)
    assert replay.main(argv(rig)) == 2
    not_said(capsys)


def test_a_run_that_did_not_finish_or_was_refused_does_not_say_the_line(rig, monkeypatch, capsys):
    assert replay.main(argv(rig, "--under-test", "nothing-of-that-name")) == 2
    not_said(capsys)
    monkeypatch.setattr(dp, "SEED_OPTION", "print('?')\n")
    script(rig, 1)
    assert replay.main(argv(rig)) == 2
    not_said(capsys)


def test_the_interface_lines_are_documented():
    text = " ".join(replay.__doc__.split())
    for line in ("``replay: no verdict: ``", "``replay: recordings in DIR; no verdict file``", "the runs ended cleanly"):
        assert line in text
    index = (pathlib.Path(replay.__file__).parent / "INDEX.md").read_text(encoding="utf-8")
    assert "`replay: no verdict: `" in index


# ------------------------------------------------------------------------------------------------ the planted project control

class Record:
    """A project as the plant reads it: ``need`` is the work its segments still lack beyond the pool."""

    def __init__(self, ident, state, pool, need):
        self.id, self.state, self.pool, self.need, self.sponsor = ident, state, pool, need, 0

    def copy(self):
        return copy.copy(self)


@pytest.fixture
def table(rig, monkeypatch):
    """A stand-in for the four framework modules the plant imports, over a table the save holds. Project 3 is complete, 7 and 9 are under
    construction."""
    rig.engine.saved.projects = {3: Record(3, 3, 0, 0), 7: Record(7, 1, 20, 500), 9: Record(9, 1, 0, 500)}
    state = types.SimpleNamespace(takes=True)
    rig.engine.load()

    class Framework:
        clock = types.SimpleNamespace(turn=lambda: rig.engine.live.turn)

        @property
        def table(self):
            records = rig.engine.live.projects
            return types.SimpleNamespace(projects=records, ids=lambda: sorted(records))

        def update(self, record):
            if state.takes:
                rig.engine.live.projects[record.id] = record
                print(f"civgp: event gpChanged ({record.id},)")   # the adapter's report prints, and the reply holds every print
            return state.takes

    def add_work(record, _player, _source, work, _turn, _events):
        record.pool += work
        record.need -= work

    modules = {
        dp.PROJECT_MODULE: {"project_lines": lambda: [(i, [f"{r.pool} 0 {r.state}"]) for i, r in sorted(rig.engine.live.projects.items())],
                            "project_detail_lines": lambda: [(i, [f"0 0 -1 -1 0:{r.pool}:0:0"])
                                                             for i, r in sorted(rig.engine.live.projects.items())]},
        "civgp_c2c_storage": {"live_session": lambda: types.SimpleNamespace(framework=Framework())},
        "civgp_core_progress": {"work_needed": lambda record: record.need, "add_work": add_work},
        "civgp_core_records": {"STATE_UNDER_CONSTRUCTION": 1},
    }
    for name, members in modules.items():
        module = types.ModuleType(name)
        module.__dict__.update(members)
        monkeypatch.setitem(sys.modules, name, module)
    return state


def planted_project(rig, *more: str) -> int:
    script(rig, 2)
    return replay.main(argv(rig, "--control", "planted-project", *more))


def test_the_planted_project_control_behaves(rig, table, capsys):
    assert planted_project(rig, "--expect-projects") == 1, capsys.readouterr()
    out = capsys.readouterr().out
    assert "DIFFERS at turn 101 (step 1) in: projects" in out and "project 7 differs" in out and "'20 0 1' against '120 0 1'" in out
    assert "CONTROL planted-project: the planted difference was reported" in out
    assert json.loads((rig.out / "b" / replay.PASS_DIR / replay.PLANTED).read_text()) == {"project": 7, "before": "20 0 1", "after": "120 0 1"}
    assert sum(1 for c, write in rig.console.sent if c == dp.PLANT_PROJECT and write) == 1   # one run only, as a write
    assert not any(c == replay.PLANT for c, _w in rig.console.sent) and verdict(rig)["control"] == "planted-project"


@pytest.mark.parametrize("records", [{}, {3: (3, 0), 4: (0, 500), 5: (2, 500)}], ids=["empty", "none-under-construction"])
def test_a_save_with_no_project_under_construction_stops_the_first_run(rig, table, capsys, records):
    rig.engine.saved.projects = {i: Record(i, state, 0, need) for i, (state, need) in records.items()}
    assert planted_project(rig) == 2
    got = capsys.readouterr()
    assert "no project is under construction after the first turn" in got.err and "run a did not finish" in got.err
    assert len(launches(rig)) == 1 and not (rig.out / "b").exists() and (rig.out / "a" / pr.RESTORED_FILE).is_file()
    assert "recorded turn 102" not in got.out and not any(c == dp.PLANT_PROJECT for c, _w in rig.console.sent)


def test_a_project_that_starts_in_the_first_turn_is_planted_in(rig, table, capsys):
    """The first run is judged after its first turn, where the second plants, not at the loaded save."""
    rig.engine.saved.projects = {7: Record(7, 0, 20, 500)}

    def start(engine):
        if engine.live.turn == 101:
            engine.live.projects[7].state = 1

    rig.engine.drift = start
    assert planted_project(rig) == 1, capsys.readouterr()


def test_a_project_that_needs_no_more_work_is_not_planted_in(rig, table, capsys):
    rig.engine.saved.projects = {7: Record(7, 1, 0, 0)}
    assert planted_project(rig) == 2
    got = capsys.readouterr()
    assert "the planted perturbation was not made" in got.err and "no project under construction still needs work, of 1" in got.err
    assert (rig.out / "b" / pr.RESTORED_FILE).is_file() and not (rig.out / replay.VERDICT).exists()


def test_the_planted_terrain_control_does_not_ask_for_a_project(rig, capsys):
    script(rig, 2)
    assert replay.main(argv(rig, "--control", "planted")) == 1, capsys.readouterr()


def test_a_change_the_framework_does_not_take_makes_the_run_incomplete(rig, table, capsys):
    table.takes = False
    assert planted_project(rig) == 2
    assert "did not take the change" in capsys.readouterr().err


def test_the_planted_project_control_without_the_framework_makes_the_run_incomplete(rig, monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, dp.PROJECT_MODULE, None)   # an import of it fails as in a game without it
    assert planted_project(rig) == 2
    err = capsys.readouterr().err
    assert "the project framework is not in the game (civgp_c2c_replaytext cannot be imported)" in err and "the save cannot" not in err
    assert "no project is under construction" not in err and len(launches(rig)) == 1 and not (rig.out / replay.VERDICT).exists()


def claimed(monkeypatch):
    """A plant that says it changed project 7 and changed nothing: what differs is then the test's own doing."""
    monkeypatch.setattr(dp, "PLANT_PROJECT", "print('planted project 7 before 20 0 1 after 120 0 1')\n")


def second_run(change, turn: int):
    def drift(engine):
        if engine.launch == 2 and engine.live.turn == turn:
            change(engine)

    return drift


def pool(*idents):
    def change(engine):
        for ident in idents:
            engine.live.projects[ident].pool = 120

    return change


@pytest.mark.parametrize("change,turn", [
    (None, 101),                                                       # nothing differs at all
    (pool(9), 101),                                                    # another project
    (pool(3, 7), 101),                                                 # the planted one is not the one named
    (pool(7, 9), 101),                                                 # and another beside it
    (pool(7), 102),                                                    # another turn
    (lambda engine: engine.units[1][0].v.update(y=3), 101),            # another kind
], ids=["nothing", "another-project", "named-another", "two-projects", "another-turn", "another-kind"])
def test_any_other_report_is_a_planted_project_control_that_did_not_behave(rig, table, monkeypatch, capsys, change, turn):
    claimed(monkeypatch)
    if change:
        rig.engine.drift = second_run(change, turn)
    assert planted_project(rig) == replay.EXIT_CONTROL
    assert "CONTROL planted-project: did NOT behave (the planted project" in capsys.readouterr().err
    assert verdict(rig)["exit"] == replay.EXIT_CONTROL


def test_a_planted_project_with_another_line_than_the_plant_gave_did_not_behave(rig, table, monkeypatch, capsys):
    claimed(monkeypatch)
    rig.engine.drift = second_run(lambda engine: setattr(engine.live.projects[7], "pool", 90), 101)
    assert planted_project(rig) == replay.EXIT_CONTROL, capsys.readouterr()


def test_a_planted_project_control_with_a_module_not_active_gives_no_verdict(rig, table, capsys):
    assert planted_project(rig, "--under-test", "minimap") == 2
    got = capsys.readouterr()
    assert re.search(NO_VERDICT + "module minimap was ", got.out, re.M), got.out
    assert "CONTROL" not in got.out + got.err and not (rig.out / replay.VERDICT).exists()


def test_a_planted_project_control_is_refused_as_any_run_is(rig, table, capsys):
    rig.engine.new_seed = True
    assert planted_project(rig) == replay.EXIT_REFUSED
    assert not any(c == dp.PLANT_PROJECT for c, _w in rig.console.sent)


ANSWERS = {"planted-project": "planted project 7 before 20 0 1 after 120 0 1", "planted": "planted 0 0 1 2"}
NOISE = "civgp: event gpChanged (7,)\n"


@pytest.mark.parametrize("control", ANSWERS)
def test_the_answer_line_is_found_among_what_else_the_game_printed(control):
    line = ANSWERS[control]
    assert planted_from(f"{NOISE}{line}\nplanted by a mod, or not\n", control) == planted_from(f"{line}\n", control)


@pytest.mark.parametrize("control", ANSWERS)
@pytest.mark.parametrize("lines", [0, 2])
def test_no_answer_line_or_two_is_a_plant_that_failed(control, lines):
    with pytest.raises(replay.Incomplete, match="the planted perturbation was not made"):
        planted_from(NOISE + f"{ANSWERS[control]}\n" * lines, control)


def test_the_planted_project_control_behaves_with_extra_lines_in_the_reply(rig, table, monkeypatch, capsys):
    monkeypatch.setattr(dp, "PLANT_PROJECT", "print('civgp: a line before')\n" + dp.PLANT_PROJECT + "print('civgp: a line after')\n")
    assert planted_project(rig) == 1, capsys.readouterr()
    assert "CONTROL planted-project: the planted difference was reported" in capsys.readouterr().out


# ---------------------------------------------------------------- the plant against the framework's own code, when its checkout is beside

GREAT_PROJECTS = pathlib.Path(__file__).resolve().parents[3] / "civ4-great-projects"


@pytest.fixture
def real_framework(monkeypatch):
    """A Framework of civ4-great-projects with one project of a type of this test's own, wired where the console finds it."""
    folders = [GREAT_PROJECTS / part / "Python" for part in (
        "framework/civ4ml/content/civgp_core", "canals/civ4ml/content/civgp_canals", "adapters/c2c/content/civ4ml/content/civgp_c2c")]
    if not all(f.is_dir() for f in folders):
        pytest.skip(f"no civ4-great-projects checkout at {GREAT_PROJECTS}")
    before = set(sys.modules)
    monkeypatch.setattr(sys, "dont_write_bytecode", True)   # nothing is written into that checkout
    for folder in folders:
        monkeypatch.syspath_prepend(str(folder))
    import civgp_c2c_storage as storage
    import civgp_c2c_wiring as wiring
    import civgp_core_engine as engine
    import civgp_core_records as records
    import civgp_core_rules as rules
    import civgp_core_turns as turns

    class Type:
        type_key, type_code, first_segment_plot, stage_count, opcodes = "GP_TEST", 7, 1, 4, ()
        buildable_plots = staticmethod(lambda path: path[1:-1])
        segment_fits = staticmethod(lambda env, record, index: True)      # any ground of the map serves this type
        check = staticmethod(lambda record: [])
        replay_numbers = staticmethod(lambda data: [])
        encode = staticmethod(lambda data: [])
        decode = staticmethod(lambda raw: {})
        clear_ground = staticmethod(lambda env, effects, record, first: None)      # nothing stands on this type's ground

    clock = types.SimpleNamespace(turn=lambda: 101)
    world = types.SimpleNamespace(grid=lambda: records.Grid(8, 6), plot_owner=lambda plot: 0)      # the sponsor: unowned dig plots pause work (G4)
    values = types.SimpleNamespace(number=lambda role: {rules.ABANDON_TURNS: 50, rules.FILL_TURNS: 5}.get(role),
                                   speed_ups=lambda: [])      # no technology discounts
    # the report the adapter's App gives its framework: the turn steps' report over the adapter's own log line, a print
    report = turns.TurnSteps(clock, wiring.write_log, turns.Later()).report
    framework = engine.Framework(rules.Env(world, values, (Type(),)), clock, None, report)
    record = records.GreatProject(1, "GP_TEST")
    record.path, record.sponsor, record.state = [0, 1, 2, 3], 0, records.STATE_UNDER_CONSTRUCTION
    record.segments = [records.Segment(0, 1, 1000), records.Segment(1, 2, 1000)]
    framework.table.nextId, framework.table.projects[1] = 2, record
    monkeypatch.setattr(storage, "_live", [types.SimpleNamespace(framework=framework)])
    yield framework
    for name in set(sys.modules) - before:
        if name.startswith("civgp_"):
            del sys.modules[name]


def test_the_state_the_harness_takes_for_under_construction_is_the_frameworks(real_framework):
    import civgp_core_records

    assert dp.UNDER_CONSTRUCTION == str(civgp_core_records.STATE_UNDER_CONSTRUCTION)


def test_the_project_request_reads_the_frameworks_own_lines(real_framework):
    class Game:
        def request(self, code, **_kwargs):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                exec(compile(code, "<request>", "exec"), {})
            return 0, out.getvalue(), ""

    assert dp.read_projects(Game(), timeout=1.0, budget=1.0) == (True, [(1, 0, (0, 0), 1, "-")])
    run_plant()
    assert dp.read_projects(Game(), timeout=1.0, budget=1.0) == (True, [(1, 100, (0, 0), 1, "0:100:0:0")])


def run_plant() -> str:
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        exec(compile(dp.PLANT_PROJECT, "<request>", "exec"), {})
    return out.getvalue()


def planted_from(output: str, control: str = "planted-project") -> dict:
    """What the harness makes of a reply of the game."""
    repl = types.SimpleNamespace(request=lambda code, write, timeout: (0, output, ""))
    return replay.plant_difference(repl, types.SimpleNamespace(control=control, repl_timeout=1.0))


def test_the_plant_is_a_change_the_framework_keeps_through_its_turn_step(real_framework):
    unplanted = copy.copy(real_framework)
    unplanted.table = copy.deepcopy(real_framework.table)
    output = run_plant()
    assert output.startswith("civgp: event gpChanged (1,)\n"), output   # the framework's report is in the reply
    assert planted_from(output) == {"project": 1, "before": "0 0,0 1", "after": "100 0,0 1"}
    real_framework.end_game_turn()
    unplanted.end_game_turn()
    planted, plain = (f.table.projects[1] for f in (real_framework, unplanted))
    assert [s.progress for s in planted.segments] == [100, 0] and [s.progress for s in plain.segments] == [0, 0]


def test_the_framework_refuses_a_pool_changed_alone_which_is_why_the_plant_adds_work(real_framework):
    changed = real_framework.table.projects[1].copy()
    changed.pool += 100
    with pytest.raises(ValueError, match="contributions 0, spent 0 and pool 100"):
        real_framework.update(changed)

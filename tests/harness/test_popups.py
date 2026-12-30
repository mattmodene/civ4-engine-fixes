"""The popup policy of a test run (``popups.py`` and its in-game half): off by default, refused outside a run, every kind prevented or
answered in advance with a named choice, and put back. The in-game script runs here under Python 3 over fake game modules."""

from __future__ import annotations

import contextlib
import io
import re
import sys
import types

import game_api
import pytest

import common
import own_game
import popups
import profile_run
import run_lock


# ---- the fake game --------------------------------------------------------------------------------------------------------------------
class Options:
    GAMEOPTION_NO_EVENTS, GAMEOPTION_NO_CITY_RAZING = 1, 2


class FakeCity:
    def __init__(self, ident, name, orders=0):
        self.ident, self.name, self.orders, self.automated = ident, name, orders, False

    def getID(self):
        return self.ident

    def getName(self):
        return self.name

    def getOrderQueueLength(self):
        return self.orders

    def isProductionAutomated(self):
        return self.automated

    def setProductionAutomated(self, on):
        self.automated = on


class FakeTech:
    def __init__(self, cost, free=0):
        self.cost, self.free = cost, free

    def getType(self):
        return f"TECH_{self.cost}"

    def getFirstFreeTechs(self):
        return self.free


class World:
    def __init__(self):
        self.options, self.multiplayer, self.research, self.closed, self.screens, self.popups = set(), False, -1, 0, set(), []
        self.cities = [FakeCity(1, "Uruk"), FakeCity(2, "Ur", orders=1)]
        self.techs = [FakeTech(10), FakeTech(90, free=1), FakeTech(50)]
        self.clock = 100.0

    def isOption(self, o):
        return o in self.options

    def setOption(self, o, on):
        (self.options.add if on else self.options.discard)(o)

    def isNetworkMultiPlayer(self):
        return self.multiplayer

    def isHotSeat(self):
        return False

    def isPbem(self):
        return False

    def getActivePlayer(self):
        return 0

    def getActiveTeam(self):
        return 0

    # player
    def getCurrentResearch(self):
        return self.research

    def canResearch(self, i, now, special):
        return True

    def pushResearch(self, i, clear):
        self.research = i

    def firstCity(self, rev):
        return (self.cities[0], 1) if self.cities else (None, 0)

    def nextCity(self, i, rev):
        return (self.cities[i], i + 1) if i < len(self.cities) else (None, i)

    # gc
    def getGame(self):
        return self

    def getPlayer(self, i):
        return self

    def getTeam(self, i):
        return types.SimpleNamespace(getResearchCost=lambda t: self.techs[t].cost)

    def getNumTechInfos(self):
        return len(self.techs)

    def getTechInfo(self, i):
        return self.techs[i]


@pytest.fixture
def game(monkeypatch):
    world = World()

    class CyPopup:
        def launch(self, ok, state):
            world.popups.append("popup")

    class CyPopupInfo:
        def getText(self):
            return "showDawnOfMan"

        def addPopup(self, player):
            world.popups.append("info")

    class CvEventManager:
        def __eventEditCityNameBegin(self, args):
            CyPopup().launch(True, 0)

        def built(self, city, rename=False):
            self.__eventEditCityNameBegin((city, rename))

    class CvDiplomacy:
        def setAIComment(self, comment, *args):
            world.popups.append("diplomacy")

    class CyDiplomacy:
        def closeScreen(self):
            world.closed += 1

    def born(args):
        world.popups.append("born")

    born.__module__ = "GreatPersonBornDisplay"
    handlers = {"greatPersonBorn": [born], "gameUpdate": [], "OnLoad": [], "GameStart": []}
    manager = types.SimpleNamespace(EventHandlerMap=handlers, addEventHandler=lambda name, fn: handlers[name].append(fn))
    screens = types.ModuleType("CvScreensInterface")
    screens.showEraMovie = lambda args: world.popups.append("era")
    screens.DAWN_OF_MAN, screens.DOMESTIC_ADVISOR = 5, 0
    cpe = types.ModuleType("CvPythonExtensions")
    cpe.CyGlobalContext, cpe.GameOptionTypes = (lambda: world), Options
    cpe.CyPopup, cpe.CyPopupInfo, cpe.CyDiplomacy = CyPopup, CyPopupInfo, CyDiplomacy
    cpe.CyInterface = lambda: types.SimpleNamespace(isScreenUp=lambda sid: sid in world.screens)
    modules = {"CvPythonExtensions": cpe, "CvScreensInterface": screens,
               "CvEventManager": types.SimpleNamespace(CvEventManager=CvEventManager), "CvDiplomacy": types.SimpleNamespace(CvDiplomacy=CvDiplomacy),
               "BugEventManager": types.SimpleNamespace(g_eventManager=manager)}
    for name, module in modules.items():
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.setitem(sys.modules, "civ4_popup_policy", None)
    monkeypatch.setattr("time.clock", lambda: world.clock, raising=False)
    world.CyPopup, world.CyPopupInfo, world.manager, world.screen_functions = CyPopup, CyPopupInfo, CvEventManager(), screens
    world.diplomacy, world.handlers = CvDiplomacy(), handlers
    return world


class Env:
    """The console: runs a write request's code as the game would, and returns what it printed."""

    def __init__(self):
        self.sent = []

    def request(self, code, write=False, timeout=30.0):
        assert write
        self.sent.append(code)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            exec(compile(code, "<repl>", "exec"), {"__name__": "__agentrepl__"})
        return 0, out.getvalue(), ""


def policy(tmp_path, env=None, **kw):
    said = []
    p = popups.PopupPolicy(tmp_path / "run1", env or Env(), said.append, gate=kw.pop("gate", lambda d: None), **kw)
    p.said = said
    return p


def fire_everything(world):
    world.manager.built(FakeCity(3, "Lagash"))
    world.CyPopup().launch(True, 0)
    world.CyPopupInfo().addPopup(0)
    world.screen_functions.showEraMovie([1])
    for handler in world.handlers["greatPersonBorn"]:
        handler([None])


# ---- off by default -------------------------------------------------------------------------------------------------------------------
def test_building_a_policy_touches_nothing(tmp_path, game):
    env = Env()
    policy(tmp_path, env)
    fire_everything(game)
    assert env.sent == [] and game.popups == ["popup", "popup", "info", "era", "born"] and game.options == set()


def test_an_unknown_kind_to_keep_is_refused(tmp_path, game):
    with pytest.raises(ValueError):
        policy(tmp_path, keep=("city_name",))


# ---- the gate -------------------------------------------------------------------------------------------------------------------------
def test_refused_without_the_run_lock(tmp_path, game):
    env = Env()
    with pytest.raises(popups.PopupsRefused, match="run lock"):
        policy(tmp_path, env, gate=popups.require_run).prepare()
    assert env.sent == []


def lock(tmp_path, run_dir):
    run_dir.mkdir(exist_ok=True)
    run_lock.acquire(profile_run.run_root(), run_dir.name, run_dir)


def test_refused_for_a_game_this_run_did_not_launch(tmp_path, monkeypatch, game):
    monkeypatch.setattr(profile_run, "run_root", lambda: tmp_path / "root")
    (tmp_path / "root").mkdir()
    lock(tmp_path, tmp_path / "run1")
    monkeypatch.setattr(own_game, "standing", lambda d: own_game.Standing(own_game.FOREIGN, "the owner's game"))
    env = Env()
    with pytest.raises(popups.PopupsRefused, match="the owner's game"):
        policy(tmp_path, env, gate=popups.require_run).prepare()
    assert env.sent == []


def test_the_runs_own_game_passes_and_another_runs_lock_does_not(tmp_path, monkeypatch, game):
    monkeypatch.setattr(profile_run, "run_root", lambda: tmp_path / "root")
    (tmp_path / "root").mkdir()
    lock(tmp_path, tmp_path / "run1")
    monkeypatch.setattr(own_game, "standing", lambda d: own_game.Standing(own_game.OWN))
    popups.require_run(tmp_path / "run1")
    with pytest.raises(popups.PopupsRefused):
        popups.require_run(tmp_path / "other")


def test_every_send_is_gated_again(tmp_path, game):
    allowed = [True]

    def gate(d):
        if not allowed[0]:
            raise popups.PopupsRefused("no", 4)

    p = policy(tmp_path, gate=gate)
    p.prepare()
    allowed[0] = False
    with pytest.raises(popups.PopupsRefused):
        p.prepare()


def test_the_game_refuses_a_multiplayer_game(tmp_path, game):
    game.multiplayer = True
    with pytest.raises(popups.PopupsRefused, match="single player"):
        policy(tmp_path).prepare()
    assert game.options == set()


# ---- prevented and answered -----------------------------------------------------------------------------------------------------------
def test_prevents_and_answers_and_logs_each_choice(tmp_path, game):
    p = policy(tmp_path)
    report = p.prepare("B.05")
    assert all(state == "on" for state in report.kinds.values()) and set(report.kinds) == set(popups.KINDS), report.kinds
    assert game.options == {Options.GAMEOPTION_NO_EVENTS, Options.GAMEOPTION_NO_CITY_RAZING}
    assert game.research == 2                                     # the dearest that gives no free technology
    assert [c.automated for c in game.cities] == [True, False]    # only the city with no order
    fire_everything(game)
    assert game.popups == []
    p.prepare()
    kinds = {k for k, _c, _d in p.handled}
    assert {"events", "city_names", "city_capture", "python_popups", "screens", "great_person", "research", "production"} <= kinds
    assert ("city_names", "default name kept", "Lagash") in p.handled
    assert any("Lagash" in line for line in p.said)
    assert report.blockers == []


def test_a_rename_the_player_asks_for_still_shows(tmp_path, game):
    policy(tmp_path).prepare()
    game.manager.built(FakeCity(3, "Lagash"), rename=True)
    assert game.popups == ["popup"]


def test_kept_kinds_are_left_alone(tmp_path, game):
    p = policy(tmp_path, keep=("events", "city_names", "research"))
    report = p.prepare()
    assert report.kinds["events"] == "kept" and Options.GAMEOPTION_NO_EVENTS not in game.options and game.research == -1
    game.manager.built(FakeCity(3, "Lagash"))
    assert game.popups == ["popup"]             # the naming popup shows although other Python popups are dropped
    assert "no research queued" in report.blockers


def test_preparing_twice_wraps_once(tmp_path, game):
    p = policy(tmp_path)
    p.prepare()
    wrapped = game.CyPopup.__dict__["launch"]
    p.prepare()
    assert game.CyPopup.__dict__["launch"] is wrapped


def test_a_diplomacy_screen_is_closed_on_the_next_update(tmp_path, game):
    p = policy(tmp_path)
    p.prepare()
    game.diplomacy.setAIComment(1)
    assert game.closed == 0
    for handler in game.handlers["gameUpdate"]:
        handler([0])
    assert game.closed == 1
    assert p.prepare().log == [("diplomacy", "screen closed, nothing accepted", "CyDiplomacy().closeScreen()")]


# ---- it ends --------------------------------------------------------------------------------------------------------------------------
def test_disarm_puts_everything_back(tmp_path, monkeypatch, game):
    originals = (game.CyPopup.__dict__["launch"], game.screen_functions.showEraMovie, game.handlers["greatPersonBorn"][0])
    p = policy(tmp_path)
    p.prepare()
    monkeypatch.setattr(common, "game_running", lambda: True)
    p.disarm()
    assert game.options == set() and [c.automated for c in game.cities] == [False, False]
    assert (game.CyPopup.__dict__["launch"], game.screen_functions.showEraMovie, game.handlers["greatPersonBorn"][0]) == originals
    fire_everything(game)
    assert game.popups == ["popup", "popup", "info", "era", "born"]


def test_the_lease_ends_it_without_the_harness(tmp_path, game):
    policy(tmp_path, lease=60.0).prepare()
    game.clock += 61.0
    fire_everything(game)                        # already passes through before any update
    assert game.popups == ["popup", "popup", "info", "era", "born"]
    for handler in game.handlers["gameUpdate"]:
        handler([0])
    assert game.options == set()


@pytest.mark.parametrize("event", ["OnLoad", "GameStart"])
def test_another_game_ends_it_and_nothing_is_written_into_that_game(tmp_path, monkeypatch, game, event):
    p = policy(tmp_path)
    p.prepare()
    game.options = {Options.GAMEOPTION_NO_EVENTS}                              # the loaded game's own options and cities
    game.cities = [FakeCity(1, "Kish"), FakeCity(2, "Nippur")]
    game.cities[0].automated = True
    for handler in game.handlers[event]:
        handler([0])
    assert game.options == {Options.GAMEOPTION_NO_EVENTS} and [c.automated for c in game.cities] == [True, False]
    fire_everything(game)
    assert game.popups == ["popup", "popup", "info", "era", "born"]            # nothing of the policy acts on it
    monkeypatch.setattr(common, "game_running", lambda: True)
    p.disarm()
    assert game.options == {Options.GAMEOPTION_NO_EVENTS} and game.cities[0].automated


def test_a_prepare_after_a_load_arms_it_again(tmp_path, game):
    p = policy(tmp_path)
    p.prepare()
    for handler in game.handlers["OnLoad"]:
        handler([0])
    p.prepare()
    fire_everything(game)
    assert game.popups == [] and len(game.handlers["OnLoad"]) == 1


def test_an_option_the_game_had_stays(tmp_path, monkeypatch, game):
    game.options.add(Options.GAMEOPTION_NO_EVENTS)
    p = policy(tmp_path)
    p.prepare()
    monkeypatch.setattr(common, "game_running", lambda: True)
    p.disarm()
    assert game.options == {Options.GAMEOPTION_NO_EVENTS}


# ---- what is left is named ------------------------------------------------------------------------------------------------------------
def test_what_is_left_is_named(tmp_path, game):
    game.screens.add(5)
    p = policy(tmp_path, keep=("events",))
    p.prepare()
    named = p.name_left(2)
    assert named[0] == "screen up: DAWN_OF_MAN" and "cannot name" in named[1] and "events" in named[1]
    assert p.name_left(1) == ["screen up: DAWN_OF_MAN"]


def test_a_kind_that_fails_is_reported_and_the_rest_goes_on(tmp_path, monkeypatch, game):
    monkeypatch.delitem(sys.modules, "CvDiplomacy")
    monkeypatch.setitem(sys.modules, "CvDiplomacy", None)
    report = policy(tmp_path).prepare()
    assert report.kinds["diplomacy"].startswith("failed:") and report.kinds["production"] == "on"


def test_a_request_that_did_not_finish_is_an_error(tmp_path, game):
    env = types.SimpleNamespace(request=lambda code, write=False, timeout=30.0: (1, "", "Traceback"))
    with pytest.raises(popups.PopupError, match="exit 1"):
        policy(tmp_path, env).prepare()



# ---- the names the game has -----------------------------------------------------------------------------------------------------------
# Method -> the class the in-game script asks it of. ``game-api.txt`` is held to the mod's source by ``make check-game-api``.
ASKED = {"CyGame": "getActivePlayer getActiveTeam isHotSeat isNetworkMultiPlayer isOption isPbem setOption", "CyCity": "getID getName "
         "getOrderQueueLength isProductionAutomated setProductionAutomated", "CyGlobalContext": "getGame getNumTechInfos getPlayer getTeam "
         "getTechInfo", "CyPlayer": "canResearch firstCity getCurrentResearch nextCity pushResearch", "CyTeam": "getResearchCost",
         "CvTechInfo": "getFirstFreeTechs getType", "CyInterface": "isScreenUp"}


def test_every_game_method_the_script_calls_is_on_the_list():
    listed = game_api.names()
    text = popups.SNIPPET.read_text(encoding="utf-8")
    for cls, names in ASKED.items():
        for name in names.split():
            assert name in listed.classes.get(cls, {}), f"{cls}.{name} is not in game-api.txt"
            assert re.search(rf"\.{name}\b", text), f"{name} is listed here and no longer called"
    known = {n for names in ASKED.values() for n in names.split()}
    local = {"addEventHandler", "addPopup", "closeScreen", "g_eventManager", "getText", "get", "getattr"}
    called = set(re.findall(r"\.((?:get|is|set|can|push|first|next)[A-Z]\w*)\(", text))
    assert called - known - local == set()

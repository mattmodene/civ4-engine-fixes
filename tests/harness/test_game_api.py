"""Every script the harness sends to the game uses only names the game has (``game-api.txt``, read by ``game_api.py``). The replay's first live run
stopped on a method C2C does not have, and the tests had passed because the fake city answered to the same wrong name."""

from __future__ import annotations

import ast
import importlib.util
import pathlib
import re

import game_api
import pytest
from support import ROOT

import automation_log
import console_load
import device_reset
import map_dump
import map_shot
import new_game
import repl_client
import replay
import replay_dump
import row_census
from guided import flow, reads, settings
from guided import game as guided_game

HARNESS = ROOT / "harness"
GAME_SIDE = ("LatitudeRowsProbe.py", "SizeProbe.py", "CmlSpikeStub.py", "MapScriptWrapper.py")   # files of harness/probe the game itself runs


class Recorder(repl_client.Repl):
    """The console client with its one exchange replaced: it keeps each request and answers nothing."""

    def __init__(self):
        super().__init__(pathlib.Path("civ4dbg.py"), pathlib.Path("exchange"))
        self.sent: list[str] = []

    def _run(self, *extra, wait=None):
        self.sent.append(extra[extra.index("-c") + 1])
        return 0, "", ""


def console_requests() -> dict[str, str]:
    """What each method of the console client sends."""
    repl, plots = Recorder(), [(1, 2)]
    calls = {"kind": repl.kind, "probe": repl.probe, "identify": repl.identify, "autoplay": lambda: repl.autoplay(1),
             "save_game": lambda: repl.save_game("X:\\a.CivBeyondSwordSave"), "land_around": lambda: repl.land_around(plots, 2),
             "unit_type": lambda: repl.unit_type("UNIT_A"), "reveal": lambda: repl.reveal(plots), "create_units": lambda: repl.create_units(1, plots)}
    out = {}
    for name, call in calls.items():
        call()
        out[f"repl_client.{name}"] = repl.sent[-1]
    assert len(repl.sent) == len(calls)
    return out


def shot_requests() -> dict[str, str]:
    m = map_shot
    plain = (m.t_read_state, m.t_read_flags, m.t_yields_off, m.t_read_camera, m.t_read_first_unit, m.t_clear_selection, m.t_read_selection,
             m.t_read_head, m.t_hide_interface, m.t_sight_on, m.t_fog_off, m.t_fog_on, m.t_poll)
    out = {f.__name__: f() for f in plain}
    out |= {"t_sleep_unit": m.t_sleep_unit(1, 2), "t_read_unit": m.t_read_unit(1), "t_reveal": m.t_reveal(0, 0, 8, 6), "t_look": m.t_look(1, 2, 8, 6),
            "t_read_revealed": m.t_read_revealed(0, 0, 2, 8), "restore_sleep": m.restore_sleep_body(1, 2), "restore_select": m.restore_select_body(1),
            "restore_selection": m.RESTORE_SELECTION_BODY, "restore_sight": m.restore_sight_body(0), "restore_yields": m.restore_yields_body(1),
            "restore_interface": m.restore_interface_body(1), "restore_ortho": m.RESTORE_ORTHO_BODY, "restore_look": m.restore_look_body(1, 2, 8, 6)}
    out["restore_camera"] = m.restore_camera_body(m.ZOOM_RANGE[1], m.PITCH_RANGE[1], m.TURN_RANGE[1])
    out["t_camera_setup"] = m.t_camera_setup(m.ZOOM_RANGE[1], m.PITCH_RANGE[1], m.TURN_RANGE[1], True)
    out |= {"t_set_zoom": m.t_set_zoom(m.ZOOM_RANGE[1]), "t_set_pitch": m.t_set_pitch(m.PITCH_RANGE[1])}
    return {f"map_shot.{name}": code for name, code in out.items()}


def scripts() -> dict[str, str]:
    """Every request the harness builds, by the name of what builds it, and the files the game itself runs."""
    header = repl_client.Repl.identify_code()
    out = {
        "replay_dump.HEADER": replay_dump.HEADER, "replay_dump.TURN": replay_dump.TURN,
        "replay_dump.SEED_OPTION": replay_dump.SEED_OPTION, "replay_dump.PROJECTS": replay_dump.PROJECTS, "replay_dump.PLANT_PROJECT": replay_dump.PLANT_PROJECT,
        "replay.PLANT": replay.PLANT,
        "map_dump.tables": map_dump.build_tables_request(), "map_dump.rows": map_dump.build_request(0, 2),
        "row_census.header": header + row_census.HEADER_EXTRA, "row_census.rows": row_census.build_request(0, 2, bonuses=True),
        "console_load": console_load.build_request("X:\\a.CivBeyondSwordSave", ["X:\\a.CivBeyondSwordSave"]),
        "automation_log.stage": automation_log.stage_code("quit"), "new_game.readback": new_game.readback_code(),
        "device_reset.read": device_reset.READ_CODE, "device_reset.kind": device_reset.KIND_CODE,
        "guided.reads": reads.MAP_CODE, "guided.settings": settings.SETTINGS_CODE, "guided.probe": guided_game.probe_code([(1, 2)]),
        "guided.regenerate": flow.REGENERATE_CODE, "guided.fingerprint": flow.fingerprint_chunk_code(8, 0, 2),
    }
    out |= {f"replay_dump.{kind}": replay_dump.page_request(kind, 0, 0, 5) for kind in replay_dump.WALKS}
    out |= {f"device_reset.set_{via}": device_reset.set_code(via, 1) for via in device_reset.SETTERS}
    out |= console_requests() | shot_requests()
    out |= {f"probe/{name}": (HARNESS / "probe" / name).read_text(encoding="utf-8") for name in GAME_SIDE}
    return out


# What the reader cannot follow, script by script, each looked at: the wrapper calls the map script it wraps, a module it is handed, and hands its
# source on; two probes ask for names a game may not have, each in its own `try`; the interface values are taken from `dir` of the enum itself.
NO_CLASS, COMPUTED = ": the class of what it is asked of cannot be told", "getattr: the name it asks for is computed"
UNREAD = {
    "map_shot.restore_interface": {COMPUTED},
    # the project framework's objects, not the game's: the plant is run against the framework's own code by test_replay.py
    "replay_dump.PLANT_PROJECT": {attr + NO_CLASS for attr in (".framework", ".table", ".ids", ".projects", ".state", ".sponsor", ".clock", ".turn",
                                                              ".id")} | {"civgp_core_records.STATE_UNDER_CONSTRUCTION: civgp_core_records is not a module the list knows"},
    "probe/LatitudeRowsProbe.py": {"civ4ml.has: civ4ml is not a module the list knows"},
    "probe/CmlSpikeStub.py": {COMPUTED, "eval: what it runs cannot be read", "civ4ml.target: civ4ml is not a module the list knows"},
    "probe/MapScriptWrapper.py": {COMPUTED, "eval: what it runs cannot be read", "compile: what it runs cannot be read"} | {
        attr + NO_CLASS for attr in (".module", ".getGridSize", ".getCustomMapOptionDefault", ".__name__", ".__file__", ".__dict__")},
}


@pytest.mark.parametrize("name,code", scripts().items(), ids=scripts())
def test_a_script_uses_only_names_the_game_has(name, code):
    assert {p.split(": ", 1)[1] for p in game_api.problems(code)} == UNREAD.get(name, set()), game_api.problems(code)


# ------------------------------------------------------------------------------------------------ the scripts nobody listed above

CODE = re.compile(r"\bgc\.|\bCy[A-Z]\w+\(|\bCvPythonExtensions\b|\b[A-Z]\w+Types\.[A-Z]")

FILLED = re.compile(r"%[a-z]|\{\w+\}")
# Literals that name the game's Python and are not sent to it: a stand-in for the game's module in a host process, and two warnings to a person.
NOT_SENT = {"map_census.py": ("import contextlib, json, sys, types",), "map_shot.py": ("'WARNING ",)}


def literals(tree: ast.AST) -> list[tuple[int, str]]:
    """The string literals of a module (the fixed parts of its f-strings too), its docstrings left out."""
    prose = {id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant)}
    return [(n.lineno, n.value) for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in prose]


def unread(text: str, read: list[str]) -> list[str]:
    """The pieces of game code in a module's literals (cut where a value is filled in) that are in none of the scripts ``read``: a script the
    tests above do not hold."""
    pieces = [(line, piece) for line, part in literals(ast.parse(text)) for piece in FILLED.split(part)]
    return [f"line {line}: {piece[:80]!r}" for line, piece in pieces if CODE.search(piece) and not any(piece in code for code in read)]


# A program of functions the reader cannot type: its game names are held to the list by test_popups.py.
HELD_ELSEWHERE = ("popup_policy_ingame.py",)


@pytest.mark.parametrize("path", sorted(HARNESS.rglob("*.py")), ids=lambda p: p.name)
def test_every_piece_of_game_code_is_in_a_script_read_above(path):
    if path.name not in GAME_SIDE + HELD_ELSEWHERE:
        found = unread(path.read_text(encoding="utf-8"), list(scripts().values()))
        assert [f for f in found if not any(words in f for words in NOT_SENT.get(path.name, ()))] == []


# ------------------------------------------------------------------------------------------------ the check itself

@pytest.mark.parametrize("code,says", [
    ("o, it = gc.getPlayer(0).firstCity(False)\nwhile o:\n    print(o.getProduction())\n    o, it = gc.getPlayer(0).nextCity(it, False)\n",
     "CyCity.getProduction is not on the list"),
    ("p = gc.getMap().plot(1)\n", "CyMap.plot takes 2 argument(s), 1 given"),
    ("print(PlotTypes.PLOT_LAKE)\n", "PlotTypes.PLOT_LAKE is not on the list"),
    ("print(NOT_A_GAME_NAME)\n", "the name NOT_A_GAME_NAME is not on the list"),
    ("from CvPythonExtensions import *\nprint(CyNothing().a())\n", "the name CyNothing is not on the list"),
    ("def f(u):\n    return u.getDamage()\n", ".getDamage: the class of what it is asked of cannot be told"),
    ("units = []\nfor i in range(3):\n    units.append(gc.getPlayer(i).firstUnit(False)[0])\nfor u in units:\n    print(u.getCargoes())\n",
     "CyUnit.getCargoes is not on the list"),
    ("if hasattr(gc, 'getNothing'):\n    pass\n", "CyGlobalContext.getNothing is not on the list"),
])
def test_a_name_the_game_does_not_have_is_reported(code, says):
    assert any(says in p for p in game_api.problems(code)), game_api.problems(code)


C = "c = gc.getPlayer(0).getCapitalCity()\nu = gc.getPlayer(0).getUnit(1)\n"
MIXED = "what it is asked of is CyCity or CyUnit"


@pytest.mark.parametrize("code,says", [
    (C + "for o in [c, u]:\n    print(o.getPopulation())\n", MIXED), (C + "for o in (c, u):\n    print(o.getPopulation())\n", MIXED),
    (C + "l = []\nl.append(u)\nl.append(c)\nfor o in l:\n    print(o.getPopulation())\n", MIXED),
    (C + "if gc.getMAX_PLAYERS():\n    o = u\nelse:\n    o = c\nprint(o.getPopulation())\n", MIXED), (C + "o = c or u\nprint(o.getPopulation())\n", MIXED),
    (C + "o = u\ntry:\n    o = c\nexcept:\n    pass\nprint(o.getPopulation())\n", MIXED),
    (C + "o = u\nfor i in range(2):\n    print(o.getDamage())\n    o = c\n", MIXED),
    (C + "def f(c):\n    return c.getPopulation()\nprint(f(u))\n", "cannot be told"), (C + "c = 5\nprint(c.getPopulation())\n", "cannot be told"),
    ("print(gc.getPlayer(iPlayer=0).getID())\n", "keyword or starred"), ("a = (1, 2)\nprint(gc.getMap().plot(*a))\n", "keyword or starred"),
    ("print(any([1]))\n", "the name any"), ("print('{0}'.format(1))\n", ".format"), ("print('a=b'.partition('='))\n", ".partition"),
    ("import CvUtil\nCvUtil.noSuchThing()\n", "CvUtil is not a module"), ("from CvUtil import noSuchThing\n", "CvUtil is not a module"),
    ("print(getattr(gc, 'get' + 'Nothing')())\n", "is computed"), ("print(zz)\nzz = 1\n", "the name zz"), ("exec('gc.getNothing()')\n", "cannot be read"),
])
def test_what_the_reader_cannot_follow_is_reported_and_not_passed(code, says):
    assert any(says in p for p in game_api.problems(code)), game_api.problems(code)


@pytest.mark.parametrize("code", [
    C + "o = None\nif gc.getMAX_PLAYERS():\n    o = c\nif o is not None:\n    print(o.getPopulation())\n",
    C + "p = c\nprint(p.getPopulation())\np = u\nprint(p.getDamage())\n", "def f():\n    return m.getGridWidth()\nm = gc.getMap()\nprint(f())\n",
])
def test_an_ordinary_script_is_not_reported(code):
    assert game_api.problems(code) == []


def test_a_script_nobody_listed_is_reported():
    sent = ["x = 1\nprint(gc.getMap().getGridWidth())\n"]
    assert unread('X = "print(gc.getMap().getGridWidth())\\n"\n', sent) == []
    assert unread('X = "print(gc.getMap().getGridHeight())\\n"\n', sent) and unread('X = "print(PlotTypes.PLOT_LAKE)"\n', sent)
    assert unread('"""gc.getMap().getNothing() in a docstring"""\n', sent) == []


def test_a_fake_cannot_answer_to_a_name_the_game_does_not_have():
    with pytest.raises(TypeError, match="knows no such method of the game's CyCity"):
        @game_api.strict("CyCity")
        class _City:
            def getProduction(self):
                return 1
    with pytest.raises(TypeError, match="takes 0 argument"):
        @game_api.strict("CyMap")
        class _Map:
            def plot(self):
                return None

    @game_api.strict("CyCity", "fill")
    class _Fine:
        def getPopulation(self):
            return 1

        def fill(self, *_a):
            pass
    assert _Fine().getPopulation() == 1


# ------------------------------------------------------------------------------------------------ the tool that holds the list to the mod's source

def tool():
    spec = importlib.util.spec_from_file_location("check_game_api", ROOT / "tools" / "check-game-api.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


SOURCE = """void f() { python::class_<CyThing>("CyThing", python::no_init)
    .def("getOne", &CyThing::getOne, "int ()")
    .def("getSome", &CyThing::getSome, some_overloads())
    .def("getAll", &CyThing::getAll, "int (int, int)")
    // .def("getGone", &CyThing::getGone, "int ()")
    .def("getOther", &CyThing::getOther, python::return_value_policy<python::manage_new_object>(), "CyOther* (int, int)")
    ;
  python::enum_<Kinds>("Kinds").value("KIND_A", KIND_A); }
void g(python::class_<CyOther>& inst) { inst.def("getPair", &CyOther::getPair, "tuple (int)"); }
"""
HEADER = """class CyThing
{
    int getOne() const;
    int getSome(int iA, int iB = 0) const;
    int getAll(int iA, int iB = 0) const;
    CyOther* getOther(int iX, int iY) const;
};
class CyOther
{
    python::tuple getPair(int iFrom) const;
};
"""
GOOD = """CyThing getOne 0
CyThing getSome 1-2
CyThing getAll 2
CyThing getOther 2 CyOther
CyOther getPair 1 CyOther,-
enum Kinds KIND_A
engine CyScreen
CyScreen show 1
"""


@pytest.mark.parametrize("extra,says", [
    ("", None), ("CyThing getAll 1-2", "it takes 2 argument(s), the list says 1-2"), ("CyThing getGone 0", "CyThing.getGone: the class does not register it"), ("CyThing getOne 1", "it takes 0 argument(s), the list says 1"),
    ("CyThing getOther 2", "the list says -"), ("CyOther getPair 1", "the list says -"), ("CyNone a 0", "no such class is registered"),
    ("enum Kinds KIND_B", "Kinds.KIND_B: not a registered value"), ("CyScreen hide 0", "the mod's own Python never uses it"),
    ("CyScreen hide 0\nlive CyScreen.hide", None),
])
def test_the_tool_holds_the_list_to_a_source(monkeypatch, extra, says):
    """The checkout is made up: `git` answers from these texts, so no repository is made."""
    module = tool()
    files = {"Sources/a.cpp": SOURCE, "Sources/a.h": HEADER, "Assets/Python/s.py": "CyScreen().show(1)\n"}

    def git(_repo, *args):
        if args[0] == "show":
            return files[args[1].split(":", 1)[1]]
        pattern, where = args[2], args[-1].split("*")[0]
        suffix = args[-1].split("*")[1] if "*" in args[-1] else ""
        return "\n".join(f"HEAD:{n}" for n, t in files.items() if n.startswith(where) and n.endswith(suffix) and re.search(pattern, t, re.M))

    monkeypatch.setattr(module, "git", git)
    bad, held, engine = module.misses(game_api.Names(GOOD + extra + "\n"), pathlib.Path("x"), "HEAD")
    assert engine == 1 and held == 6 - (extra.startswith(("CyThing getAll", "CyThing getOne", "CyThing getOther", "CyOther getPair")))
    assert (bad == []) if says is None else (len(bad) == 1 and says in bad[0]), bad

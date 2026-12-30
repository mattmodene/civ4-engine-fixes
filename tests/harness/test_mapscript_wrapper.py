"""mapscript_wrapper.py and its template probe/MapScriptWrapper.py: the run-scoped map script a new game starts with.

Covered: the plan (direct, the size probe, the wrapper; the refusals); the wrapper's text (only the setting lines change, plain
literals); the wrapper RUN against a fake target by a stand-in for the game's own importer (``game_python``): the target found by name, or
by its path when the importer does not know it, never from ``__file__``; every public callable of the target delegated by name, getGridSize
and getCustomMapOptionDefault pinned (and absent when the target lacks them and nothing is pinned); the census found by the import the
pack makes, its own imports working while the pack is not loaded; ``GameLogs`` telling this session's lines from older ones; a scan that the
template copies no map-script code; placement through the ledger; the Python 2.4 lint of a generated copy (civ4-debug-tools' checker).
"""

from __future__ import annotations

import os
import pathlib
import subprocess
import sys
import types

import pytest
from game_python import GamePython

import mapscript_wrapper as mw
import placement
import probe_size as ps
from common import HarnessError

TARGET_SRC = '''
def getDescription():
    return "a target"
def getGridSize(argsList):
    return (10, 6)
def getCustomMapOptionDefault(argsList):
    return 9
def generatePlotTypes():
    return "target plots"
def _private():
    return 1
NOT_CALLABLE = 3
'''


@pytest.fixture
def mod(tmp_path):
    root = tmp_path / "mod"
    (root / "PrivateMaps").mkdir(parents=True)
    (root / "PrivateMaps" / "Target.py").write_text(TARGET_SRC)
    return root


def start(mod, plan, known: bool = True) -> tuple[types.ModuleType | None, GamePython]:
    """Place the copy and import it the way the game does. ``known``: the game knows the target by name."""
    placed(mod, plan)
    game = GamePython(mod / "PrivateMaps")
    if not known:
        game.scripts.pop(plan.target, None)
    return game.start(mw.WRAPPER_NAME), game


def said(game: GamePython, text: str) -> bool:
    return any(text in line for line in game.out)


def placed(mod, plan) -> pathlib.Path:
    dest = mod / "PrivateMaps" / plan.dest
    dest.write_text(plan.place.read_text())
    return dest


# ---- the plan

def test_a_script_with_no_size_and_no_option_is_used_directly(mod, tmp_path):
    p = mw.plan("Target", None, {}, mod, tmp_path / "out")
    assert (p.kind, p.ini_map, p.place) == ("direct", "Target", None) and mw.files(p, mod / "PrivateMaps") == []


def test_the_size_probe_is_its_own_copy_with_the_size_set(mod, tmp_path):
    p = mw.plan("SizeProbe", (232, 224), {}, mod, tmp_path / "out")
    assert p.kind == "probe" and p.ini_map == ps.PROBE_PROFILE and 'FIXED_PLOTS = "232x224"' in p.place.read_text()
    with pytest.raises(HarnessError, match="--map-option"):
        mw.plan("SizeProbe", (64, 64), {0: 1}, mod, tmp_path / "out")


def test_a_wrapper_needs_its_target_in_the_installed_mod_and_never_wraps_itself(mod, tmp_path):
    with pytest.raises(HarnessError, match="no map script Missing.py"):
        mw.plan("Missing", (64, 64), {}, mod, tmp_path / "out")
    with pytest.raises(HarnessError, match="wrapper's own name"):
        mw.plan("CefNewGame", (64, 64), {}, mod, tmp_path / "out")
    with pytest.raises(HarnessError, match="module name"):
        mw.plan("../evil", (64, 64), {}, mod, tmp_path / "out")


def test_options_parse_strictly():
    assert mw.parse_options(["0=2", "3=1"]) == {0: 2, 3: 1}
    for bad in (["x=1"], ["1=2", "1=3"], ["64=0"], ["0=256"]):
        with pytest.raises(HarnessError):
            mw.parse_options(bad)


# ---- the text

def test_only_the_setting_lines_change_and_they_are_plain_literals(mod, tmp_path):
    p = mw.plan("Target", (64, 48), {1: 3, 0: 2}, mod, tmp_path / "out")
    made = p.place.read_text().splitlines()
    source = mw.TEMPLATE.read_text().splitlines()
    assert len(made) == len(source)
    changed = [(a, b) for a, b in zip(source, made, strict=True) if a != b]
    assert changed == [('TARGET = ""', 'TARGET = "Target"'), ('TARGET_PATH = ""', f"TARGET_PATH = {mw.game_path(mod / 'PrivateMaps' / 'Target.py')!r}"),
                       ("GRID_CELLS = None", "GRID_CELLS = (16, 12)"), ("OPTION_DEFAULTS = {}", "OPTION_DEFAULTS = {0: 2, 1: 3}"),
                       ("    pass  # import TARGET", "    import Target")]


CENSUS_SRC = 'import os\nTEXT = "a \'quoted\' \\\\ line"\n\ndef run():\n    import math\n    return os.environ.get("CEF_TEST_OUT"), os.environ.get("CEF_TEST_OLD"), TEXT, math.floor(1.5)'


def census(source=CENSUS_SRC, out="C:\\users\\a b\\census.json"):
    return mw.Census("cef_test_pkg.strip.census", source, {"CEF_TEST_OUT": out, "CEF_TEST_OLD": None})


def test_a_census_makes_a_wrapper_of_a_script_that_needs_none(mod, tmp_path):
    p = mw.plan("Target", None, {}, mod, tmp_path / "out", census=census())
    assert p.kind == "wrapper" and "with the census" in p.describe()
    made, source = p.place.read_text().splitlines(), mw.TEMPLATE.read_text().splitlines()
    changed = [a for a, b in zip(source, made, strict=True) if a != b]
    assert changed == ['TARGET = ""', 'TARGET_PATH = ""', "CENSUS_ENV = {}", 'CENSUS_MODULE = ""', 'CENSUS_SOURCE = ""', "    pass  # import TARGET"]
    with pytest.raises(HarnessError, match="no census"):
        mw.plan("SizeProbe", (64, 64), {}, mod, tmp_path / "out", census=census())


PACK_CORE = '''_PKG = __name__.rsplit(".", 1)[0]
def go():
    return __import__(_PKG + ".census", globals(), locals(), ["census"]).run()
'''
PACK_TARGET = '''import os, sys
SEEN = os.environ.get("CEF_TEST_OUT")
def beforeInit():
    sys.path.insert(0, PACKS)
    core = __import__("cef_test_pkg.strip.core", {}, {}, ["core"])
    from cef_test_pkg import strip
    return SEEN, core.go(), strip.census.run()
'''


def test_the_census_is_ready_before_the_target_is_loaded_and_the_packs_own_import_finds_it(mod, tmp_path, monkeypatch):
    """As in the game: the pack is not loaded when the census is made (its ``import os`` must still work), and is a real package later."""
    monkeypatch.setenv("CEF_TEST_OLD", "inherited")
    monkeypatch.setenv("CEF_TEST_OUT", "inherited")
    strip = tmp_path / "packs" / "cef_test_pkg" / "strip"
    strip.mkdir(parents=True)
    for path, text in ((strip.parent / "__init__.py", ""), (strip / "__init__.py", ""), (strip / "core.py", PACK_CORE)):
        path.write_text(text)
    (mod / "PrivateMaps" / "Target.py").write_text(PACK_TARGET.replace("PACKS", repr(str(tmp_path / "packs"))))
    w, game = start(mod, mw.plan("Target", None, {}, mod, tmp_path / "out", census=census()))
    out = "C:\\users\\a b\\census.json"
    ran = (out, None, "a 'quoted' \\ line", 1)
    assert w.beforeInit() == (out, ran, ran)
    assert said(game, "census module cef_test_pkg.strip.census ready") and not said(game, "ERROR")


def test_the_stand_in_fails_as_the_game_did(mod, tmp_path, monkeypatch):
    """What the wrapper must not do: import in a module of a package that is not loaded, or look for a file beside its own ``__file__``."""
    monkeypatch.chdir(tmp_path)
    maps = mod / "PrivateMaps"
    (maps / "Dotted.py").write_text("exec(compile('import os', 'x', 'exec'), {'__name__': 'pkg.strip.census', '__builtins__': __builtins__})\n")
    (maps / "Beside.py").write_text("import imp, os\nimp.load_source('Target', os.path.join(os.path.dirname(os.path.realpath(__file__)), 'Target.py'))\n")
    game = GamePython(maps)
    assert game.start("Dotted") is None and "pkg.strip.os import failed" in game.out and "ImportError: No module named os" in game.err
    assert game.start("Beside") is None and game.err[-2] == "IOError: [Errno 2] No such file or directory"
    assert game.err[-1] == "Failed to load python module Beside."


def test_a_census_hook_behind_the_games_own_would_never_be_asked(mod, tmp_path, monkeypatch):
    """Why the wrapper puts its hook first: the game's own takes every name, and takes off the last entry, which would be this one."""
    monkeypatch.setenv("CEF_TEST_OUT", "")
    (mod / "PrivateMaps" / "Target.py").write_text(
        "import sys\ndef beforeInit():\n    import cef_test_pkg.strip.census\n    return sys.modules['cef_test_pkg.strip.census'].run()\n")
    strip = tmp_path / "packs" / "cef_test_pkg" / "strip"
    strip.mkdir(parents=True)
    (strip.parent / "__init__.py").write_text("")
    (strip / "__init__.py").write_text("")
    plan = mw.plan("Target", None, {}, mod, tmp_path / "out", census=census())
    for first in (True, False):
        if not first:
            text = plan.place.read_text()
            assert text.count("sys.meta_path.insert(0, ") == 1
            plan.place.write_text(text.replace("sys.meta_path.insert(0, ", "sys.meta_path.append("))
        w, game = start(mod, plan)
        game.sys.path.insert(0, str(tmp_path / "packs"))
        if first:
            assert w.beforeInit()[3] == 1
        else:
            with pytest.raises(ImportError, match="census"):
                w.beforeInit()


def test_a_census_that_does_not_load_is_logged_and_the_map_script_works(mod, tmp_path, monkeypatch):
    monkeypatch.setenv("CEF_TEST_OUT", "")
    w, game = start(mod, mw.plan("Target", None, {}, mod, tmp_path / "out", census=census("raise ValueError('broken')\n")))
    assert w.generatePlotTypes() == "target plots" and said(game, "[CefNewGame] ERROR: the census could not be installed: ValueError: broken")


def test_a_census_that_the_games_python_cannot_read_as_bytes_makes_nothing(mod, tmp_path):
    for bad in (census("# \u00e9\n"), census(out="C:\\\u00e9\\census.json")):
        with pytest.raises(HarnessError, match="ASCII"):
            mw.plan("Target", None, {}, mod, tmp_path / "out", census=bad)


def test_a_template_without_its_setting_line_makes_nothing():
    with pytest.raises(HarnessError, match="TARGET_PATH"):
        mw.wrapper_text('TARGET = ""\nGRID_CELLS = None\nOPTION_DEFAULTS = {}\n', "T", "Z:\\T.py", None, {})


# ---- the wrapper, run

@pytest.mark.parametrize("known, how", [(True, "imported by name"), (False, "loaded by path")])
def test_the_wrapper_delegates_every_public_callable_and_pins_size_and_options(mod, tmp_path, monkeypatch, known, how):
    monkeypatch.chdir(tmp_path)
    w, game = start(mod, mw.plan("Target", (64, 48), {1: 3}, mod, tmp_path / "out"), known)
    assert w.getDescription() == "a target" and w.generatePlotTypes() == "target plots"
    assert w.getDescription.__globals__ is vars(game.sys.modules["Target"])          # the target's own function, not a copy
    assert not hasattr(w, "_private") and not hasattr(w, "NOT_CALLABLE")
    assert w.getGridSize((3,)) == (16, 12) and w.getGridSize((-1,)) == []
    assert w.getCustomMapOptionDefault((1,)) == 3 and w.getCustomMapOptionDefault((0,)) == 9
    assert f"[CefNewGame] target Target: {how}; __name__ 'CefNewGame', __file__ 'assets/CefNewGame.py', working directory {str(tmp_path)!r}" in game.out
    assert not said(game, "ERROR") and sorted(p.name for p in (mod / "PrivateMaps").iterdir()) == ["CefNewGame.py", "Target.py"]


def test_a_target_that_cannot_be_loaded_is_an_error_line_and_a_failed_import(mod, tmp_path):
    plan = mw.plan("Target", (64, 48), {}, mod, tmp_path / "out")
    (mod / "PrivateMaps" / "Target.py").write_text("raise ValueError('no such thing')\n")
    w, game = start(mod, plan)
    assert w is None and game.err[-1] == "Failed to load python module CefNewGame."
    assert said(game, "[CefNewGame] ERROR: the target Target could not be loaded: ValueError: no such thing") and said(game, "target Target: NOT LOADED")
    (mod / "PrivateMaps" / "Target.py").unlink()
    w, game = start(mod, plan, known=False)
    assert w is None and said(game, "not importable by name (ImportError: No module named Target); trying Z:\\")


def test_with_nothing_pinned_the_targets_own_functions_answer(mod, tmp_path):
    w, _game = start(mod, mw.plan("Target", None, {0: 1}, mod, tmp_path / "out"))      # an option only: the size stays the target's
    assert w.getGridSize((3,)) == (10, 6) and w.getCustomMapOptionDefault((0,)) == 1


def test_a_function_the_target_lacks_is_not_defined_by_the_wrapper(tmp_path):
    root = tmp_path / "mod"
    (root / "PrivateMaps").mkdir(parents=True)
    (root / "PrivateMaps" / "Bare.py").write_text("def generatePlotTypes():\n    return 1\n")
    w, _game = start(root, mw.plan("Bare", None, {0: 1}, root, tmp_path / "out"))
    assert not hasattr(w, "getGridSize") and w.getCustomMapOptionDefault((5,)) == 0 and w.generatePlotTypes() == 1


def test_a_target_whose_name_cannot_stand_in_an_import_statement_is_loaded_by_its_path(mod, tmp_path):
    (mod / "PrivateMaps" / "Old-Map_v1.2.py").write_text(TARGET_SRC)
    w, game = start(mod, mw.plan("Old-Map_v1.2", (64, 48), {}, mod, tmp_path / "out"))
    assert w.getDescription() == "a target" and said(game, "target Old-Map_v1.2: loaded by path")


def test_the_targets_path_is_absolute_in_the_games_form_with_links_resolved(tmp_path):
    (tmp_path / "real" / "PublicMaps").mkdir(parents=True)
    (tmp_path / "real" / "PublicMaps" / "Pub.py").write_text("")
    (tmp_path / "Mods").symlink_to(tmp_path / "real")
    p = mw.plan("Pub", (64, 48), {}, tmp_path / "Mods", tmp_path / "out")
    want = "Z:" + str(tmp_path.resolve() / "real" / "PublicMaps" / "Pub.py").replace("/", "\\")
    assert f"TARGET_PATH = {want!r}" in p.place.read_text().splitlines()
    assert mw.game_path(tmp_path / "caf\u00e9.py") == ""


# ---- the game's logs

ERR = "Traceback (most recent call last):\n\nIOError: gone\nFailed to load python module CefNewGame.\nERR: Call function x failed. Can't find module CefNewGame\n"


def test_only_this_sessions_lines_say_that_the_map_script_failed(tmp_path):
    err, dbg = tmp_path / mw.GameLogs.ERR, tmp_path / mw.GameLogs.DBG
    assert mw.GameLogs(tmp_path / "absent").failure("CefNewGame") is None
    err.write_text(ERR)
    dbg.write_text("20:00:01 start\n[CefNewGame] ERROR: old\n")
    logs = mw.GameLogs(tmp_path)
    assert logs.failure("CefNewGame") is None                                     # not written since: an older session's
    with open(err, "a") as fh:
        fh.write("ERR: something else\n")
    assert logs.failure("CefNewGame") is None                                     # added to, with nothing of the kind
    with open(err, "a") as fh:
        fh.write(ERR)
    assert logs.failure("CefNewGame") == "`IOError: gone` / `Failed to load python module CefNewGame.`"
    assert logs.failure("SizeProbe") is None


def test_logs_that_the_game_started_anew_count_whole_even_when_one_begins_as_it_did(tmp_path):
    err, dbg = tmp_path / mw.GameLogs.ERR, tmp_path / mw.GameLogs.DBG
    err.write_text(ERR)
    dbg.write_text("20:00:01 start\n")
    logs = mw.GameLogs(tmp_path)
    err.write_text(ERR + "ERR: more\n")                                           # the same failure again, and more after it
    dbg.write_text("20:09:09 start\n[CefNewGame] ERROR: the census could not be installed: x\n")
    assert logs.failure("CefNewGame") == ("`[CefNewGame] ERROR: the census could not be installed: x` / `IOError: gone` / "
                                          "`Failed to load python module CefNewGame.`")


def test_the_template_copies_no_map_script_code():
    """The wrapper holds only its own helpers and the two pinned answers: no map-generation entry point is defined in it and no engine
    module is imported (everything else comes from the target at run time)."""
    text = mw.TEMPLATE.read_text()
    defs = sorted(line.split("(")[0].split()[-1] for line in text.splitlines() if line.lstrip().startswith("def "))
    assert defs == ["__init__", "_find_target", "_import_target", "_install_census", "_load_target", "_make_module", "_reason", "_say", "find_module",
                    "getCustomMapOptionDefault", "getGridSize", "load_module"]
    for word in ("CvPythonExtensions", "CyMap", "generatePlotTypes", "addRivers", "CvMapGeneratorUtil", "Caveman"):
        assert word not in text


# ---- placement and lint

def test_the_wrapper_is_placed_and_removed_through_the_ledger(mod, tmp_path):
    p = mw.plan("Target", (64, 48), {}, mod, tmp_path / "out")
    ledger = tmp_path / "ledger.json"
    placement.install(mw.files(p, mod / "PrivateMaps"), mod / "PrivateMaps", ledger, "test", print)
    assert (mod / "PrivateMaps" / mw.WRAPPER_FILE).is_file()
    with pytest.raises(HarnessError, match="already in"):
        mw.files(p, mod / "PrivateMaps")
    assert placement.uninstall(ledger, print) == 0 and not (mod / "PrivateMaps" / mw.WRAPPER_FILE).exists()


def test_a_generated_copy_passes_the_python_2_4_lint(mod, tmp_path):
    from support import py24_file

    checker = py24_file()
    p = mw.plan("Target", (64, 48), {0: 2, 7: 1}, mod, tmp_path / "out", census=census())
    done = subprocess.run([sys.executable, "-I", "-B", str(checker), str(p.place)], capture_output=True, text=True,
                          env={k: v for k, v in os.environ.items() if k != "PYTHONPATH"})
    assert done.returncode == 0, done.stdout + done.stderr

"""The size probe map script (harness/probe/SizeProbe.py): grid math, option labels, a valid trivial map, the size from the
environment."""

from __future__ import annotations

import importlib.util
import pathlib
import sys

import probe_fakes as fakes
import pytest

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent.parent.parent  # the civ4-engine-fixes checkout
PROBE = ROOT / "harness" / "probe" / "SizeProbe.py"


@pytest.fixture
def make_env(monkeypatch):
    """Factory: make_env(width, height, options) -> Env, with the fake engine installed as CvPythonExtensions."""

    def factory(width: int = 16, height: int = 84, seed: int = 1, options=None):
        world = fakes.FakeWorld(width, height, options)
        cpe = fakes.build_module(world)
        monkeypatch.setitem(sys.modules, "CvPythonExtensions", cpe)
        return fakes.Env(world, cpe)

    return factory


def load(make_env, width=96, height=136, options=None):
    env = make_env(width=width, height=height, options=options)
    spec = importlib.util.spec_from_file_location("size_probe_under_test", PROBE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return env, module


def labels(module, index):
    count = module.getNumCustomMapOptionValues([index])
    return [module.getCustomMapOptionDescAt([index, v]) for v in range(count)]


def test_two_options_with_the_documented_ranges_and_defaults(make_env):
    _, module = load(make_env)
    assert module.getNumCustomMapOptions() == 2
    assert module.getCustomMapOptionName([0]) == "Width (cells)"
    assert module.getCustomMapOptionName([1]) == "Height (cells)"
    widths, heights = labels(module, 0), labels(module, 1)
    assert widths[0] == "16 cells (64 plots)" and widths[-1] == "128 cells (512 plots)"
    assert heights[0] == "16 cells (64 plots)" and heights[-1] == "64 cells (256 plots)"
    assert widths[module.getCustomMapOptionDefault([0])] == "24 cells (96 plots)"
    assert heights[module.getCustomMapOptionDefault([1])] == "34 cells (136 plots)"


WIDTHS = [16, 20, 24, 28, 32, 36, 40, 44, 48, 56, 64, 80, 96, 112, 128]


def test_width_values_are_exactly_the_documented_list(make_env):
    _, module = load(make_env)
    assert labels(module, 0) == [f"{c} cells ({c * 4} plots)" for c in WIDTHS]
    assert module.getNumCustomMapOptionValues([0]) == len(WIDTHS)


@pytest.mark.parametrize("index,cells", list(enumerate(WIDTHS)))
def test_every_width_option_value_maps_to_its_grid(make_env, index, cells):
    _, module = load(make_env, options={0: index, 1: 35})
    assert tuple(module.getGridSize([3])) == (cells, 51)


@pytest.mark.parametrize("cells", [34, 48, 50, 51, 52, 56, 64])
def test_exact_height_values_exist(make_env, cells):
    _, module = load(make_env)
    assert f"{cells} cells ({cells * 4} plots)" in labels(module, 1)


@pytest.mark.parametrize("w,h", [(24, 34), (32, 50), (24, 52), (40, 34), (16, 16), (48, 64), (128, 51)])
def test_grid_size_follows_the_options_and_is_logged(make_env, capsys, w, h):
    env, module = load(make_env, options={0: WIDTHS.index(w), 1: h - 16})
    assert tuple(module.getGridSize([3])) == (w, h)
    out = capsys.readouterr().out
    assert "[SizeProbe] " in out
    assert f"grid {w} x {h} cells = {w * 4} x {h * 4} plots ({w * h * 16} plots)" in out


@pytest.mark.parametrize(
    "text,cells",
    [
        ("256x204", (64, 51)),
        ("232x204", (58, 51)),
        (" 128X400 ", (32, 100)),
        ("512x512", (128, 128)),
        ("16x16", (4, 4)),
    ],
)
def test_the_environment_sets_an_exact_size_beyond_the_option_lists(make_env, monkeypatch, capsys, text, cells):
    monkeypatch.setenv("SIZEPROBE_PLOTS", text)
    env, module = load(make_env, options={0: 0, 1: 0})
    assert tuple(module.getGridSize([3])) == cells
    assert "size set by SIZEPROBE_PLOTS" in capsys.readouterr().out


@pytest.mark.parametrize(
    "text",
    [
        "",
        "256",
        "256x",
        "x204",
        "a x b",
        "250x204",
        "256x203",
        "8x204",
        "516x204",
        "256x204x1",
        "-256x204",
        # int() would accept these; the driver's ASCII <w>x<h> rule does not
        "+256x204",
        "2_56x204",
        "256 x204",
        "٢٥٦x204",  # ARABIC-INDIC DIGITS
        "２５６x204",  # FULLWIDTH DIGITS
    ],
)
def test_a_bad_environment_size_is_ignored_and_the_options_decide(make_env, monkeypatch, capsys, text):
    monkeypatch.setenv("SIZEPROBE_PLOTS", text)
    env, module = load(make_env, options={0: WIDTHS.index(32), 1: 50 - 16})
    assert tuple(module.getGridSize([3])) == (32, 50)
    out = capsys.readouterr().out
    assert ("ignored" in out) == bool(text)


def test_an_unreadable_option_gives_the_default_grid(make_env, monkeypatch):
    env, module = load(make_env)

    def boom(self, i):
        raise RuntimeError("not yet")

    monkeypatch.setattr(env.cpe.CyMap, "getCustomMapOption", boom)
    assert tuple(module.getGridSize([3])) == (24, 34)


def test_default_width_is_24_cells_found_by_value(make_env):
    _, module = load(make_env)
    assert WIDTHS[module.getCustomMapOptionDefault([0])] == 24


def test_largest_size_generates_quickly(make_env):
    import time

    env, module = load(make_env, width=512, height=204)
    began = time.time()
    plots = module.generatePlotTypes()
    assert len(plots) == 512 * 204
    assert time.time() - began < 5


def test_wrap_is_x_only(make_env):
    _, module = load(make_env)
    assert module.getWrapX() is True and module.getWrapY() is False


@pytest.mark.parametrize("w,h", [(64, 64), (96, 136), (96, 208), (192, 256), (512, 204)])
def test_plot_and_terrain_arrays_are_valid_and_have_a_start_area(make_env, w, h):
    env, module = load(make_env, width=w, height=h)
    plots = module.generatePlotTypes()
    assert len(plots) == w * h
    assert set(plots) <= {fakes.PLOT_LAND, fakes.PLOT_OCEAN}
    first, last = module.land_rows(h)
    assert first >= 2 and last <= h - 3 and last - first + 1 >= 12
    land = [i for i, p in enumerate(plots) if p == fakes.PLOT_LAND]
    assert len(land) == w * (last - first + 1) and len(land) >= 64 * 12
    rows = {i // w for i in land}
    assert rows == set(range(first, last + 1))
    assert all(plots[x] == fakes.PLOT_OCEAN for x in range(w))
    assert all(plots[(h - 1) * w + x] == fakes.PLOT_OCEAN for x in range(w))
    for i, plot in enumerate(env.world.plots):
        plot.plot_type = plots[i]
    terrains = module.generateTerrainTypes()
    assert len(terrains) == w * h
    sea, grass = env.world.terrain_id("TERRAIN_OCEAN"), env.world.terrain_id("TERRAIN_GRASSLAND")
    for plot_kind, terrain in zip(plots, terrains, strict=True):
        assert terrain == (sea if plot_kind == fakes.PLOT_OCEAN else grass)


def test_hooks_log_and_the_default_ones_ask_for_the_engine_default(make_env, capsys):
    env, module = load(make_env)
    for name in ("beforeGeneration", "addRivers", "addLakes", "addFeatures", "addBonuses", "afterGeneration"):
        getattr(module, name)()
    assert env.world.allow_default_calls == 4
    out = capsys.readouterr().out
    for name in ("beforeGeneration", "addRivers", "addLakes", "addFeatures", "addBonuses", "afterGeneration"):
        assert "[SizeProbe] [+" in out and name in out


def test_the_probe_stays_in_the_py24_and_py3_subset():
    """The game embeds Python 2.4: no f-strings, with, conditional expressions or set literals; it must also parse as Py3."""
    import ast
    import re

    text = PROBE.read_text(encoding="utf-8")
    tree = ast.parse(text)
    banned = (ast.JoinedStr, ast.With, ast.IfExp, ast.Set, ast.SetComp, ast.DictComp, ast.AnnAssign, ast.AsyncFunctionDef)
    assert not [n for n in ast.walk(tree) if isinstance(n, banned)]
    assert not re.search(r"^\s*(match|nonlocal)\b", text, re.M)

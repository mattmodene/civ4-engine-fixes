"""The latitude-rows probe (harness/probe/LatitudeRowsProbe.py): the fixed row pair is valid for its 96 x 136 plot grid,
the functions answer with no argument and with an argument list alike, and the plain map has the expected shape."""

from __future__ import annotations

import importlib.util
import pathlib
import sys
import types

import probe_fakes as fakes
import pytest
import row_census

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent.parent.parent  # the civ4-engine-fixes checkout
PROBE = ROOT / "harness" / "probe" / "LatitudeRowsProbe.py"

PLOT_WIDTH = 96  # 24 cells x 4
PLOT_HEIGHT = 136  # 34 cells x 4


@pytest.fixture
def probe(monkeypatch):
    world = fakes.FakeWorld(PLOT_WIDTH, PLOT_HEIGHT, None)
    cpe = fakes.build_module(world)
    monkeypatch.setitem(sys.modules, "CvPythonExtensions", cpe)
    spec = importlib.util.spec_from_file_location("latitude_rows_probe_under_test", PROBE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_expected_rows_are_the_documented_pair(probe):
    assert probe.BOTTOM_ROW == 0
    assert probe.TOP_ROW == 63


def test_the_pair_is_valid_for_the_plot_grid(probe):
    # FIX-002: used only when 0 <= bottom < top < grid height, with the grid height in plot rows.
    assert 0 <= probe.BOTTOM_ROW < probe.TOP_ROW < probe.CELLS_HIGH * probe.PLOTS_PER_CELL == PLOT_HEIGHT


def test_the_grid_is_the_documented_size(probe, capsys):
    assert tuple(probe.getGridSize([])) == (24, 34)
    assert probe.CELLS_WIDE * probe.PLOTS_PER_CELL == PLOT_WIDTH
    assert "getGridSize: 24 x 34 cells" in capsys.readouterr().out


@pytest.mark.parametrize("args", [(), ([],), ((),)])
def test_the_row_functions_answer_without_an_argument_and_with_one(probe, args):
    assert probe.getLatitudeBottomRow(*args) == 0
    assert probe.getLatitudeTopRow(*args) == 63
    assert type(probe.getLatitudeBottomRow(*args)) is int
    assert type(probe.getLatitudeTopRow(*args)) is int


def test_the_pair_answers_the_same_on_a_second_call(probe):
    first = (probe.getLatitudeBottomRow(), probe.getLatitudeTopRow())
    second = (probe.getLatitudeBottomRow(), probe.getLatitudeTopRow())
    assert first == second == (0, 63)


def test_the_plain_map_has_land_in_the_band_and_ocean_outside(probe, capsys):
    plots = probe.generatePlotTypes()
    assert len(plots) == PLOT_WIDTH * PLOT_HEIGHT
    ocean, land = probe.cpe.PlotTypes.PLOT_OCEAN, probe.cpe.PlotTypes.PLOT_LAND
    for y in range(PLOT_HEIGHT):
        row = plots[y * PLOT_WIDTH:(y + 1) * PLOT_WIDTH]
        expected = land if 2 <= y <= 133 else ocean
        assert row == [expected] * PLOT_WIDTH, y
    assert "land rows 2 to 133" in capsys.readouterr().out


class _LatPlot:
    def __init__(self, lat):
        self.lat = lat

    def getLatitude(self):
        return self.lat


def _with_latitudes(probe, monkeypatch, lat_of_row):
    class Map:
        def getGridHeight(self):
            return PLOT_HEIGHT

        def plot(self, x, y):
            assert x == 0
            return _LatPlot(lat_of_row(y))

    monkeypatch.setattr(probe.cpe, "CyMap", Map)


@pytest.mark.parametrize("answer,expected", [(True, "1"), (False, "0"), (None, "0"), (1, "0")])
def test_before_init_prints_what_the_bridge_answers(probe, monkeypatch, capsys, answer, expected):
    bridge = types.ModuleType("civ4ml")
    asked = []
    bridge.has = lambda cap: asked.append(cap) or answer
    monkeypatch.setitem(sys.modules, "civ4ml", bridge)
    probe.beforeInit([])
    assert capsys.readouterr().out == "[LatitudeRowsProbe] beforeInit has=%s\n" % expected
    assert asked == ["latitude-rows/1"]  # the full capability id, never a bare name


def test_before_init_says_absent_without_the_bridge_and_when_it_raises(probe, monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, "civ4ml", None)  # an import of it raises ImportError
    probe.beforeInit()
    assert capsys.readouterr().out == "[LatitudeRowsProbe] beforeInit has=absent\n"
    bridge = types.ModuleType("civ4ml")

    def boom(cap):
        raise RuntimeError("no")

    bridge.has = boom
    monkeypatch.setitem(sys.modules, "civ4ml", bridge)
    probe.beforeInit()
    assert capsys.readouterr().out == "[LatitudeRowsProbe] beforeInit has=absent\n"


def test_before_init_touches_no_map_and_no_non_ascii(probe):
    src = PROBE.read_text(encoding="utf-8")
    assert src.isascii()
    body = src.split("def beforeInit")[1].split("def afterGeneration")[0]
    assert "CyMap" not in body and "gm." not in body


def test_after_generation_prints_one_row_line_per_plot_row_that_the_census_parses(probe, monkeypatch, capsys):
    _with_latitudes(probe, monkeypatch, lambda y: min(90, y))
    probe.afterGeneration([])
    out = capsys.readouterr().out
    lines = [ln for ln in out.splitlines() if " row " in ln]
    assert lines[0] == "[LatitudeRowsProbe] row 0 lat 0" and lines[135] == "[LatitudeRowsProbe] row 135 lat 90"
    assert len(lines) == PLOT_HEIGHT and all(ln.startswith("[LatitudeRowsProbe] ") for ln in out.splitlines())
    doc = row_census.census_from_probe_log("[LatitudeRowsProbe] beforeInit has=1\n" + out, "bts")
    assert doc["grid"]["h"] == PLOT_HEIGHT and doc["before_init_has"] == "1"
    assert [r["lat"] for r in doc["rows"]] == [min(90, y) for y in range(PLOT_HEIGHT)]


def test_no_custom_options_and_wrap_in_x_only(probe):
    assert probe.getNumCustomMapOptions() == 0
    assert probe.getWrapX() is True
    assert probe.getWrapY() is False

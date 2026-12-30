"""harness/map_tools.py and its halves (map_dump, map_render, map_diff, map_png): the dump request run against a synthetic
engine (no game, no AgentRepl), the schema round trip, rows-per-request halving, byte-identical renders, the wrap seams,
the diff counts and the driver wiring. Everything runs on synthetic data."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import pathlib
import subprocess
import sys

import map_diff
import map_dump as md
import map_png as png
import map_render as mr
import map_tools
import pytest
import row_census as rc
import spike
from game_api import strict
from support import ROOT, py24_file

TERRAINS = ["TERRAIN_GRASS", "TERRAIN_PLAINS", "TERRAIN_COAST", "TERRAIN_OCEAN", "TERRAIN_SNOW"]
FEATURES = ["FEATURE_FOREST", "FEATURE_ICE"]
BONUSES = ["BONUS_WHEAT", "BONUS_FISH"]
IMPROVEMENTS = ["IMPROVEMENT_FARM", "IMPROVEMENT_MINE"]
ROUTES = ["ROUTE_ROAD"]
PEAK, HILLS, LAND, OCEAN = 0, 1, 2, 3


# ------------------------------------------------------------------------------------------------ a synthetic engine

class Info:
    def __init__(self, name):
        self.name = name

    def getType(self):
        return self.name


@strict("CyPlot")
class Plot:
    def __init__(self, x, y, lat, cell):
        self.x, self.y, self.lat = x, y, lat
        self.c = dict(cell)

    def getLatitude(self):
        return self.lat

    def getPlotType(self):
        return self.c["plot"]

    def getTerrainType(self):
        return self.c["terrain"]

    def getFeatureType(self):
        return self.c["feature"]

    def getBonusType(self, team):
        return self.c["bonus"]

    def isNOfRiver(self):
        return bool(self.c["river"] & 1)

    def isWOfRiver(self):
        return bool(self.c["river"] & 2)

    def getImprovementType(self):
        return self.c["improvement"]

    def getRouteType(self):
        return self.c["route"]

    def getOwner(self):
        return self.c["owner"]

    def isStartingPlot(self):
        return bool(self.c["start"])


def default_cell(x, y, h):
    ptype = OCEAN if y % 3 == 0 else (LAND if x % 2 else HILLS)
    terrain = 3 if ptype == OCEAN else (x + y) % 2
    return {"plot": ptype, "terrain": terrain, "feature": 0 if (x + y) % 5 == 0 and ptype != OCEAN else -1,
            "bonus": 1 if (x * y) % 7 == 3 else -1, "river": (x + y) % 4 if ptype != OCEAN else 0,
            "improvement": 0 if ptype == LAND and x % 3 == 0 else -1, "route": 0 if ptype == LAND and y % 2 else -1,
            "owner": 1 if ptype == LAND and x < 3 else -1, "start": 1 if (x, y) == (1, 1) else 0}


class World:
    def __init__(self, w, h, wrap=(True, False), script="Fake"):
        self.w, self.h, self.wrap, self.script = w, h, wrap, script
        self.lats = [round(90 * (y + 0.5) / h) for y in range(h)]
        self.plots = {(x, y): Plot(x, y, self.lats[y], default_cell(x, y, h)) for y in range(h) for x in range(w)}

    def set(self, x, y, **kw):
        self.plots[(x, y)].c.update(kw)
        return self


@strict("CyMap")
class FakeMap:
    def __init__(self, world):
        self.world = world

    def getGridWidth(self):
        return self.world.w

    def getGridHeight(self):
        return self.world.h

    def plot(self, x, y):
        return self.world.plots[(x, y)]

    def getMapScriptName(self):
        return self.world.script

    def isWrapX(self):
        return self.world.wrap[0]

    def isWrapY(self):
        return self.world.wrap[1]


@strict("CyGlobalContext")
class FakeGc:
    tables = {"Terrain": TERRAINS, "Feature": FEATURES, "Bonus": BONUSES, "Improvement": IMPROVEMENTS, "Route": ROUTES}

    def __init__(self, world):
        self.map = FakeMap(world)
        for kind, names in self.tables.items():
            setattr(self, f"getNum{kind}Infos", lambda names=names: len(names))
            setattr(self, f"get{kind}Info", lambda i, names=names: Info(names[i]))

    def getMap(self):
        return self.map

    def getNumBuildingInfos(self):
        return 100

    def getInfoTypeForString(self, name):
        return 7


class PlotTypes:
    PLOT_PEAK, PLOT_HILLS, PLOT_LAND, PLOT_OCEAN = PEAK, HILLS, LAND, OCEAN


def run_in_fake_game(code, world):
    out = io.StringIO()
    ns = {"gc": FakeGc(world), "PlotTypes": PlotTypes}
    with contextlib.redirect_stdout(out):
        exec(compile(code, "<request>", "exec"), ns)
    return out.getvalue()


class FakeRepl:
    """Runs a request's code in Python 3 against the synthetic engine. ``max_rows`` makes a request over that many rows
    fail as the game's execution budget would; ``cut`` truncates the reply of a request of more than one row."""

    def __init__(self, world, max_rows=None, down=False, cut=False):
        self.world, self.max_rows, self.down, self.cut = world, max_rows, down, cut
        self.requests = []

    @staticmethod
    def identify_code():
        return ("m = gc.getMap()\nprint('mapscript=%s' % m.getMapScriptName())\n"
                "print('mod_era=%d' % gc.getInfoTypeForString('X'))\nprint('buildings=%d' % gc.getNumBuildingInfos())\n"
                "print('grid_w=%d' % m.getGridWidth())\nprint('grid_h=%d' % m.getGridHeight())\n")

    def request(self, code, *, timeout=None, budget=None):
        self.requests.append(code)
        if self.down:
            return 3, "", "game not polling"
        if "for y in range(" in code:
            lo, hi = code.split("for y in range(")[1].split("):")[0].split(", ")
            if self.max_rows is not None and int(hi) - int(lo) > self.max_rows:
                return 3, "", "error: execution budget exceeded in the game"
            out = run_in_fake_game(code, self.world)
            if self.cut and int(hi) - int(lo) > 1:
                out = out[:-9]
            return 0, out, ""
        return 0, run_in_fake_game(code, self.world), ""


class Ticker:
    """A clock that advances by a fixed step on every reading, so the timings are exact."""

    def __init__(self, step=0.5):
        self.t, self.step = 0.0, step

    def __call__(self):
        self.t += self.step
        return self.t


def dump_of(world, **kw):
    doc, _t = md.take_dump(FakeRepl(world), label=kw.pop("label", "t"), seed=kw.pop("seed", None), timeout=30.0, budget=8.0,
                           rows_per_request=kw.pop("rows_per_request", 5), clock=Ticker())
    return doc


def written(tmp_path, name, doc):
    p = tmp_path / name
    p.write_text(md.dump_text(doc), encoding="ascii")
    return p


def pixels(data):
    w, h, rows = png.decode_png(data)
    return w, h, rows


def px(rows, x, y):
    return tuple(rows[y][3 * x:3 * x + 3])


# ------------------------------------------------------------------------------------------------ the request

def test_the_request_is_read_only_and_asks_nothing_that_writes():
    for code in (md.build_request(0, 4), md.build_tables_request()):
        assert "#@" not in code and "write" not in code.lower() and "import" not in code
        for call in __import__("re").findall(r"\.(\w+)\(", code):
            assert call.startswith(("get", "is")) or call in ("append", "join", "plot"), call


def test_the_request_is_python_24_clean_and_passes_agentrepls_read_only_check(tmp_path):
    def sibling(env, dirname, rel):
        root = os.environ.get(env)
        path = (pathlib.Path(root) if root else ROOT.parent / dirname) / rel
        return path if path.is_file() else None

    checker = py24_file()
    agent = sibling("CIV4DBG_REPO", "civ4-debug-tools", "ingame/AgentRepl.py")
    if agent is None:
        pytest.skip("needs the sibling civ4-debug-tools checkout (CIV4DBG_REPO)")
    spec = importlib.util.spec_from_file_location("agentrepl_under_test", agent)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    for name, code in (("rows", md.build_request(0, 8)), ("tables", md.build_tables_request())):
        ok, why = mod.check_readonly(code)
        assert ok, why
        f = tmp_path / f"request-{name}.py"
        f.write_text(code, encoding="utf-8")
        done = subprocess.run([sys.executable, "-I", "-B", str(checker), str(f)], capture_output=True, text=True)
        assert done.returncode == 0, done.stdout + done.stderr


def test_the_synthetic_engine_answers_with_exactly_the_plots_it_holds():
    world = World(8, 6)
    doc = dump_of(world)
    for y in range(6):
        for x in range(8):
            c = world.plots[(x, y)].c
            assert doc["rows"][y][x] == [c[f] for f in md.FIELDS]
    assert doc["row_lat"] == world.lats
    assert doc["tables"]["terrain"] == TERRAINS and doc["tables"]["plot"] == list(md.PLOT_TABLE)


# ------------------------------------------------------------------------------------------------ schema and files

def test_the_dump_has_the_schema_header_and_is_a_round_trip(tmp_path):
    world = World(8, 6, wrap=(True, False), script="C2C_Giant")
    doc = dump_of(world, label="oracle", seed=77)
    assert (doc["schema"], doc["version"]) == ("civ4-map-dump", 1) == (md.SCHEMA, md.SCHEMA_VERSION)
    assert doc["grid"] == {"w": 8, "h": 6} and doc["wrap"] == {"x": True, "y": False}
    assert doc["mapscript"] == "C2C_Giant" and doc["mod_era"] == 7 and doc["label"] == "oracle"
    assert doc["seed"] == {"value": 77, "source": "declared"}
    assert dump_of(world)["seed"] == {"value": None, "source": "unreadable"}
    assert doc["fields"] == ["plot", "terrain", "feature", "bonus", "river", "improvement", "route", "owner", "start"]
    path = written(tmp_path, "d.json", doc)
    assert md.load_dump(path) == doc  # file -> document is the identity
    assert json.loads(path.read_text()) == doc and path.read_bytes().isascii()
    assert "taken_at" not in doc and not any("time" in k for k in doc)  # nothing of the wall clock in the dump


def test_the_dump_text_has_sorted_keys_and_one_line_per_row():
    doc = dump_of(World(6, 4))
    text = md.dump_text(doc)
    assert list(json.loads(text)) == sorted(doc)  # json keeps the file's order
    assert text.count("\n") == len(doc["rows"]) + len(doc) + 1  # one line per row, one per other key, and the last newline
    assert md.dump_text(doc) == md.dump_text(json.loads(text))  # re-serialising what was read gives the same text


@pytest.mark.parametrize("mutate", [
    lambda d: d.update(schema="civ4-row-census"), lambda d: d.update(version=2), lambda d: d.update(fields=["plot"]),
    lambda d: d["rows"].pop(), lambda d: d["rows"][0].pop(), lambda d: d["rows"][0][0].pop(),
    lambda d: d["tables"].pop("terrain"), lambda d: d.pop("grid")])
def test_a_file_that_is_not_a_dump_of_this_schema_is_refused_as_unreadable(tmp_path, mutate):
    doc = json.loads(md.dump_text(dump_of(World(4, 3))))
    mutate(doc)
    p = tmp_path / "bad.json"
    p.write_text(json.dumps(doc))
    with pytest.raises(rc.CensusError) as err:
        md.load_dump(p)
    assert err.value.code == 2
    with pytest.raises(rc.CensusError):
        md.load_dump(tmp_path / "missing.json")


def test_the_same_map_dumped_twice_gives_the_same_bytes():
    assert md.dump_text(dump_of(World(9, 7), rows_per_request=2)) == md.dump_text(dump_of(World(9, 7), rows_per_request=7))


# ------------------------------------------------------------------------------------------------ budget halving, timings

def test_a_budget_overrun_halves_the_rows_per_request_and_the_dump_is_still_whole():
    world = World(6, 12)
    repl = FakeRepl(world, max_rows=2)
    doc, t = md.take_dump(repl, label="", seed=None, timeout=30.0, budget=8.0, rows_per_request=8, clock=Ticker())
    assert doc["rows"] == dump_of(world)["rows"] and len(doc["rows"]) == 12
    assert t["initial_rows_per_request"] == 8 and t["final_rows_per_request"] == 2 and t["halvings"] == 2
    asked = [(r["lo"], r["hi"]) for r in t["requests"]]
    assert asked[:3] == [(0, 8), (0, 4), (0, 2)]  # 8 refused, 4 refused, 2 fits
    assert [r["kept"] for r in t["requests"][:3]] == [False, False, True]
    assert t["requests_total"] == len(t["requests"]) == 2 + 6 and t["requests_kept"] == 6


def test_a_cut_off_reply_is_asked_again_with_fewer_rows():
    world = World(6, 6)
    doc, t = md.take_dump(FakeRepl(world, cut=True), label="", seed=None, timeout=30.0, budget=8.0, rows_per_request=4,
                          clock=Ticker())
    assert doc["rows"] == dump_of(world)["rows"] and t["halvings"] == 2 and t["final_rows_per_request"] == 1


def test_the_timings_are_the_figures_of_spike_s9():
    t = md.take_dump(FakeRepl(World(5, 8)), label="x", seed=None, timeout=30.0, budget=8.0, rows_per_request=4,
                     clock=Ticker(0.5))[1]
    assert t["schema"] == "civ4-map-dump-timings" and t["grid"] == {"w": 5, "h": 8} and t["plots"] == 40
    assert t["requests_total"] == 2 and t["halvings"] == 0 and t["max_request_seconds"] == 0.5
    assert t["seconds_per_row"] == 0.125 and t["rows_seconds"] == 1.0 and t["reply_bytes_total"] > 0
    assert t["total_seconds"] > t["rows_seconds"] and t["in_game_budget_seconds"] == 8.0
    report = md.timings_report(t)
    for word in ("total", "per row", "halvings 0", "5 x 8"):
        assert word in report


def test_a_game_that_does_not_answer_is_refused_with_the_repl_code():
    with pytest.raises(rc.CensusError) as err:
        md.take_dump(FakeRepl(World(4, 3), down=True), label="", seed=None, timeout=30.0, budget=8.0, rows_per_request=2)
    assert err.value.code == rc.EXIT_REPL and "not answering" in str(err.value)


def test_a_row_the_game_will_not_return_even_alone_is_an_error():
    with pytest.raises(rc.CensusError) as err:
        md.take_dump(FakeRepl(World(4, 3), max_rows=0), label="", seed=None, timeout=30.0, budget=8.0, rows_per_request=4)
    assert err.value.code == rc.EXIT_REPL


# ------------------------------------------------------------------------------------------------ the PNG writer

def test_the_png_is_a_valid_picture_with_no_timestamp_or_text_chunk():
    data = png.Canvas(5, 3, (1, 2, 3)).to_png()
    assert png.chunk_names(data) == ["IHDR", "IDAT", "IEND"]
    assert png.decode_png(data) == (5, 3, [bytes((1, 2, 3)) * 5] * 3)
    assert data == png.Canvas(5, 3, (1, 2, 3)).to_png()
    with pytest.raises(ValueError):
        png.encode_png(2, 2, [bytearray(6)])


# ------------------------------------------------------------------------------------------------ rendering

def test_rendering_twice_gives_the_same_bytes_for_every_layer_set():
    doc = dump_of(World(10, 9, wrap=(True, True)))
    for layers in (mr.DEFAULT_LAYERS, mr.ALL_LAYERS, ("terrain",), ()):
        for k in (1, 3, 4):
            a = mr.render_png(doc, k=k, layers=layers)
            assert a == mr.render_png(json.loads(md.dump_text(doc)), k=k, layers=layers)  # also from the file's content
    assert mr.render_png(doc, k=4, margin=2) == mr.render_png(doc, k=4, margin=2)
    assert mr.render_png(doc, k=4, layers=mr.ALL_LAYERS) != mr.render_png(doc, k=4, layers=("terrain",))


def test_two_dumps_of_one_map_render_to_identical_bytes():
    a = mr.render_png(dump_of(World(9, 9), rows_per_request=2), k=4, layers=mr.ALL_LAYERS)
    b = mr.render_png(dump_of(World(9, 9), rows_per_request=9), k=4, layers=mr.ALL_LAYERS)
    assert a == b


def test_the_picture_is_north_up_and_k_pixels_per_plot_without_a_legend():
    world = World(6, 4, wrap=(False, False)).set(2, 0, start=1).set(3, 3, start=1)  # (2, 0): south row; (3, 3): north row
    w, h, rows = pixels(mr.render_png(dump_of(world), k=5, layers=("start",), legend=False))
    assert (w, h) == (30, 20)
    assert px(rows, 2 * 5 + 1, 19 - 2) == mr.START_COLOR      # row 0 is the bottom of the picture
    assert px(rows, 3 * 5 + 1, 1) == mr.START_COLOR           # the northern row is the top
    assert px(rows, 2 * 5 + 2, 19 - 2) == (0, 0, 0)           # the black centre of a start plot


def test_the_legend_lists_what_is_present_and_widens_a_narrow_picture():
    doc = dump_of(World(6, 6))
    w, h, rows = pixels(mr.render_png(doc, k=2))
    assert w >= mr.LEGEND_COL and h > 6 * 2
    entries = [t for _c, t in mr.legend_entries(doc, mr.DEFAULT_LAYERS)]
    assert any(t.startswith("GRASS") for t in entries) and any(t.startswith("START") for t in entries)
    assert not any("BONUS" in t for t in entries)  # a layer that is off has no legend line
    assert any("BONUS" in t for t in (t for _c, t in mr.legend_entries(doc, mr.ALL_LAYERS)))
    w2, h2, _ = pixels(mr.render_png(doc, k=2, legend=False))
    assert (w2, h2) == (12, 12)


def test_a_river_edge_is_drawn_on_the_south_and_east_edge_of_the_plot():
    world = World(4, 4, wrap=(False, False))
    for p in world.plots.values():
        p.c["river"] = 0
    world.set(1, 1, river=1).set(2, 1, river=2)
    w, h, rows = pixels(mr.render_png(dump_of(world), k=8, layers=("river",), legend=False))
    top = (4 - 1 - 1) * 8
    assert px(rows, 1 * 8 + 3, top + 7) == mr.RIVER_COLOR and px(rows, 1 * 8 + 3, top + 2) != mr.RIVER_COLOR   # south edge
    assert px(rows, 2 * 8 + 7, top + 3) == mr.RIVER_COLOR and px(rows, 2 * 8 + 2, top + 3) != mr.RIVER_COLOR   # east edge


def test_the_seams_of_a_wrapping_map_are_drawn_and_a_flat_edge_has_none():
    layers = ("wrap",)
    wrapped = pixels(mr.render_png(dump_of(World(6, 5, wrap=(True, False))), k=4, layers=layers, legend=False))[2]
    assert all(px(wrapped, 0, y) == mr.SEAM_X and px(wrapped, 6 * 4 - 1, y) == mr.SEAM_X for y in range(5 * 4))
    assert px(wrapped, 3, 0) != mr.SEAM_Y and px(wrapped, 3, 5 * 4 - 1) != mr.SEAM_Y
    both = pixels(mr.render_png(dump_of(World(6, 5, wrap=(True, True))), k=4, layers=layers, legend=False))[2]
    assert all(px(both, x, 0) == mr.SEAM_Y or x in (0, 23) for x in range(24)) and px(both, 5, 19) == mr.SEAM_Y
    flat = pixels(mr.render_png(dump_of(World(6, 5, wrap=(False, False))), k=4, layers=layers, legend=False))[2]
    assert all(px(flat, x, y) != mr.SEAM_X and px(flat, x, y) != mr.SEAM_Y for x in range(24) for y in range(20))
    assert flat != wrapped


def test_a_seam_margin_repeats_the_far_side_faded_beyond_the_seam():
    world = World(6, 4, wrap=(True, False))
    doc = dump_of(world)
    k, m = 4, 2
    w, h, rows = pixels(mr.render_png(doc, k=k, layers=("terrain",), legend=False, margin=m))
    assert (w, h) == ((6 + 2 * m) * k, 4 * k)      # only the wrapping axis grows
    plain = pixels(mr.render_png(doc, k=k, layers=("terrain",), legend=False))[2]
    for y in range(4 * k):
        assert px(rows, (m + 2) * k + 1, y) == px(plain, 2 * k + 1, y)               # the map itself is unchanged
        left = px(rows, 1, y)                                                           # margin plot 0 = map column 4
        src = px(plain, 4 * k + 1, y)
        assert left == tuple((src[i] * (256 - mr.FADE) + 255 * mr.FADE) >> 8 for i in range(3))
    seam = pixels(mr.render_png(doc, k=k, layers=("terrain", "wrap"), legend=False, margin=m))[2]
    assert px(seam, m * k, 3) == mr.SEAM_X and px(seam, (m + 6) * k - 1, 3) == mr.SEAM_X  # the seams sit at the map's edges
    assert mr.render_png(dump_of(World(6, 4, wrap=(False, False))), k=k, margin=m, legend=False) == \
        mr.render_png(dump_of(World(6, 4, wrap=(False, False))), k=k, margin=0, legend=False)  # no wrap, no margin


def test_the_latitude_band_lines_sit_where_the_derived_zone_changes():
    world = World(8, 18, wrap=(False, False))   # latitudes 2.5 .. 87.5 in steps of 5
    doc = dump_of(world)
    zones = [rc.derive_zone(v) for v in doc["row_lat"]]
    changes = [y for y in range(17) if zones[y] != zones[y + 1]]
    assert len(changes) == 2
    k = 4
    rows = pixels(mr.render_png(doc, k=k, layers=("lat",), legend=False))[2]
    for y in changes:
        line = (18 - 1 - y) * k
        colors = {px(rows, x, line) for x in range(8 * k)}
        assert colors & {mr.POLAR_LINE, mr.TROPIC_LINE}
    assert px(rows, 0, (18 - 1 - changes[-1]) * k) == mr.POLAR_LINE and px(rows, 0, (18 - 1 - changes[0]) * k) == mr.TROPIC_LINE
    nolat = pixels(mr.render_png(doc, k=k, layers=(), legend=False))[2]
    assert not any(px(nolat, x, y) in (mr.POLAR_LINE, mr.TROPIC_LINE) for x in range(8 * k) for y in range(18 * k))


def test_bad_render_options_are_usage_errors():
    doc = dump_of(World(4, 4))
    for bad in ({"k": 0}, {"k": 33}, {"margin": -1}):
        with pytest.raises(rc.CensusError) as err:
            mr.render_png(doc, **bad)
        assert err.value.code == 2
    with pytest.raises(rc.CensusError):
        mr.parse_layers("terrain,lava")
    assert mr.parse_layers("river,terrain") == ("terrain", "river") and mr.parse_layers("all") == mr.ALL_LAYERS


def test_a_name_the_palette_does_not_know_gets_a_stable_colour():
    a = mr.name_color("TERRAIN_FUNGAL_STEPPE", mr.TERRAIN_RULES)
    assert a == mr.name_color("TERRAIN_FUNGAL_STEPPE", mr.TERRAIN_RULES) and all(64 <= v < 224 for v in a)
    assert mr.name_color("TERRAIN_DEEP_OCEAN", mr.TERRAIN_RULES) == mr.name_color("X_DEEP", mr.TERRAIN_RULES)


# ------------------------------------------------------------------------------------------------ diffing

def test_the_diff_counts_each_field_and_the_plots_that_differ_in_several():
    a = dump_of(World(8, 6))
    wb = World(8, 6)
    wb.set(1, 1, terrain=1, owner=2).set(4, 2, terrain=1 - wb.plots[(4, 2)].c["terrain"]).set(5, 5, bonus=0, start=1)
    wb.set(0, 3, feature=1)
    b = dump_of(wb)
    r = map_diff.compare(a, b, md.FIELDS)
    assert r["by_field"]["owner"] == 1 and r["by_field"]["start"] == 1 and r["by_field"]["bonus"] == 1
    assert r["by_field"]["feature"] == 1 and r["by_field"]["terrain"] == 2 and r["by_field"]["plot"] == 0
    changed = sum(1 for y in range(6) for x in range(8) if a["rows"][y][x] != b["rows"][y][x])
    assert r["plots_differing"] == changed
    several = sum(1 for y in range(6) for x in range(8)
                  if sum(a["rows"][y][x][i] != b["rows"][y][x][i] for i in range(len(md.FIELDS))) > 1)
    assert r["plots_differing_in_several_fields"] == several >= 2
    assert r["first_plot_by_field"]["owner"] == [1, 1] and r["plots"] == 48
    only = map_diff.compare(a, b, ("owner", "start"))
    assert only["fields"] == ["owner", "start"] and only["plots_differing"] == 2
    text = map_diff.counts_text(r)
    assert "RESULT: DIVERGED" in text and "owner: 1 plot(s), first at x=1 y=1" in text
    assert "RESULT: EQUAL" in map_diff.counts_text(map_diff.compare(a, a, md.FIELDS))


def test_tables_are_compared_by_name_not_by_index():
    a = dump_of(World(5, 4))
    b = json.loads(md.dump_text(a))
    n = len(TERRAINS)
    b["tables"]["terrain"] = list(reversed(TERRAINS))   # the same names at other indexes
    for row in b["rows"]:
        for cell in row:
            cell[1] = n - 1 - cell[1]
    assert map_diff.compare(a, b, md.FIELDS)["plots_differing"] == 0


def test_a_diff_of_two_grids_of_different_size_is_refused_and_header_differences_count():
    with pytest.raises(rc.CensusError) as err:
        map_diff.compare(dump_of(World(5, 4)), dump_of(World(6, 4)), md.FIELDS)
    assert err.value.code == 2
    r = map_diff.compare(dump_of(World(5, 4, wrap=(True, False))), dump_of(World(5, 4, wrap=(False, False), script="Other")), md.FIELDS)
    assert r["plots_differing"] == 0 and any(h.startswith("wrap x") for h in r["header_diffs"]) and any("mapscript" in h for h in r["header_diffs"])
    assert "RESULT: DIVERGED" in map_diff.counts_text(r)


def test_the_diff_picture_marks_changed_plots_by_field_and_is_byte_stable():
    a = dump_of(World(6, 6, wrap=(False, False)))
    wb = World(6, 6, wrap=(False, False)).set(2, 1, owner=3).set(4, 4, owner=5, start=1)
    b = dump_of(wb)
    r = map_diff.compare(a, b, md.FIELDS)
    data = map_diff.render_diff_png(a, r, k=4)
    assert data == map_diff.render_diff_png(a, r, k=4) and png.chunk_names(data) == ["IHDR", "IDAT", "IEND"]
    rows = pixels(data)[2]
    assert px(rows, 2 * 4 + 1, (6 - 1 - 1) * 4 + 1) == map_diff.FIELD_COLORS["owner"]
    assert px(rows, 4 * 4 + 1, (6 - 1 - 4) * 4 + 1) == map_diff.MULTI_COLOR
    assert px(rows, 0, 0) in (map_diff.SAME_LAND, map_diff.SAME_WATER)


# ------------------------------------------------------------------------------------------------ the commands

def test_main_dump_writes_the_json_and_the_timing_sidecar_and_never_overwrites(tmp_path, capsys):
    world = World(6, 5, script="C2C_X")
    out = tmp_path / "w" / "g.json"
    argv = ["dump", "--out", str(out), "--name", "x", "--seed", "5", "--rows-per-request", "2"]
    assert map_tools.main(argv, repl_factory=lambda args: FakeRepl(world)) == 0
    doc = md.load_dump(out)
    assert doc["label"] == "x" and doc["mapscript"] == "C2C_X" and doc["seed"]["value"] == 5
    side = json.loads((tmp_path / "w" / "g.timings.json").read_text())
    assert side["schema"] == "civ4-map-dump-timings" and side["plots"] == 30
    said = capsys.readouterr().out
    assert "mapdump: wrote" in said and "per row" in said and "halvings" in said
    assert map_tools.main(argv, repl_factory=lambda args: FakeRepl(world)) == rc.EXIT_USAGE
    assert "exists" in capsys.readouterr().err
    assert map_tools.main(["dump", "--out", str(tmp_path / "h.json")], repl_factory=lambda args: FakeRepl(world, down=True)) == rc.EXIT_REPL
    assert not (tmp_path / "h.json").exists()   # a failed dump leaves nothing behind


def test_main_dump_refuses_bad_budgets_and_a_relative_out_goes_under_the_output_root(tmp_path, capsys):
    f = lambda args: FakeRepl(World(3, 3))
    assert map_tools.main(["dump", "--out", str(tmp_path / "a.json"), "--budget", "11"], repl_factory=f) == rc.EXIT_USAGE
    assert map_tools.main(["dump", "--out", "../x.json", "--work-dir", str(tmp_path)], repl_factory=f) == rc.EXIT_USAGE
    assert map_tools.main(["dump", "--out", "rel.json", "--work-dir", str(tmp_path)], repl_factory=f) == 0
    assert (tmp_path / "map-dump" / "rel.json").is_file() and (tmp_path / "map-dump" / "rel.timings.json").is_file()


def test_main_render_and_diff_end_to_end(tmp_path, capsys):
    wa, wb = World(7, 6), World(7, 6).set(3, 3, owner=2)
    a, b = written(tmp_path, "a.json", dump_of(wa)), written(tmp_path, "b.json", dump_of(wb))
    out1, out2 = tmp_path / "one.png", tmp_path / "two.png"
    assert map_tools.main(["render", str(a), "--out", str(out1), "--k", "3", "--layers", "all", "--margin", "1"]) == 0
    assert map_tools.main(["render", str(a), "--out", str(out2), "--k", "3", "--layers", "all", "--margin", "1"]) == 0
    assert out1.read_bytes() == out2.read_bytes() and png.chunk_names(out1.read_bytes()) == ["IHDR", "IDAT", "IEND"]
    assert map_tools.main(["render", str(a), "--out", str(out1)]) == rc.EXIT_USAGE   # never overwritten
    assert map_tools.main(["render", str(a), "--out", str(tmp_path / "x.png"), "--layers", "lava"]) == rc.EXIT_USAGE
    assert map_tools.main(["render", str(tmp_path / "none.json"), "--out", str(tmp_path / "y.png")]) == 2
    capsys.readouterr()
    assert map_tools.main(["diff", str(a), str(a), "--out", str(tmp_path / "e.png")]) == 0
    assert map_tools.main(["diff", str(a), str(b), "--out", str(tmp_path / "d.png"), "--counts", str(tmp_path / "d.json")]) == 1
    said = capsys.readouterr().out
    assert "owner: 1 plot(s)" in said and "RESULT: DIVERGED" in said
    counts = json.loads((tmp_path / "d.json").read_text())
    assert counts["by_field"]["owner"] == 1 and counts["plots_differing"] == 1 and "_diff_rows" not in counts
    assert png.decode_png((tmp_path / "d.png").read_bytes())[0] >= 7 * 4
    assert map_tools.main(["diff", str(a), str(b), "--fields", "lava"]) == rc.EXIT_USAGE
    assert map_tools.main(["diff", str(a), str(tmp_path / "none.json")]) == 2
    other = written(tmp_path, "c.json", dump_of(World(8, 6)))
    assert map_tools.main(["diff", str(a), str(other)]) == 2


# ------------------------------------------------------------------------------------------------ the driver wiring

@pytest.mark.parametrize("command, sub", [("mapdump", "dump"), ("maprender", "render"), ("mapdiff", "diff")])
def test_the_driver_hands_over_the_command_line_and_passes_the_exit_code_through(monkeypatch, command, sub):
    seen = []
    monkeypatch.setattr(map_tools, "main", lambda argv: seen.append(argv) or 9)
    assert spike.main([command, "--out", "x", "A"]) == 9
    assert seen == [[sub, "--out", "x", "A"]]


def test_the_commands_are_listed_in_the_drivers_help_and_reach_their_entry_points_through_the_dispatcher(tmp_path, capsys):
    with pytest.raises(SystemExit):
        spike.main(["--help"])
    out = capsys.readouterr().out
    for word in ("mapdump", "maprender", "mapdiff", "row-census"):
        assert word in out
    dispatcher = str(ROOT / "harness" / "civ4-test")
    done = subprocess.run([dispatcher, "spike", "mapdiff", str(tmp_path / "a.json"), str(tmp_path / "b.json")],
                          capture_output=True, text=True)
    assert done.returncode == 2 and "unknown spike command" not in done.stderr and "unreadable" in done.stderr
    done = subprocess.run([dispatcher, "spike", "mapdump", "--help"], capture_output=True, text=True)
    assert done.returncode == 0 and "--rows-per-request" in done.stdout
    done = subprocess.run([dispatcher, "spike", "maprender", "--help"], capture_output=True, text=True)
    assert done.returncode == 0 and "--margin" in done.stdout
    done = subprocess.run([dispatcher, "help"], capture_output=True, text=True)
    assert all(w in done.stdout for w in ("mapdump", "maprender", "mapdiff"))


def test_the_dump_goes_through_the_row_census_helpers_not_a_copy():
    assert md.rc is rc and map_tools.rc is rc and "def parse_header" not in pathlib.Path(md.__file__).read_text()


def test_a_dump_of_a_game_that_is_not_the_runs_own_is_a_clean_exit_4(tmp_path, capsys):
    import own_game

    class Gated:
        def __getattr__(self, _name):
            raise own_game.NotOwnGame("pid 7: a game is running that no launch of this run recorded as its own", tmp_path)

    assert map_tools.main(["dump", "--out", str(tmp_path / "g.json")], repl_factory=lambda args: Gated()) == own_game.EXIT_NOT_OWN
    err = capsys.readouterr().err
    assert "map_tools dump: pid 7" in err and "NEXT" in err and "Traceback" not in err and not (tmp_path / "g.json").exists()

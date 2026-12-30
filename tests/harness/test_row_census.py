"""harness/row_census.py: the in-game request (run here against a synthetic engine, linted for Python 2.4 and for
AgentRepl's read-only mode), the census JSON building, `compare` (equal, diverged, unreadable, tolerance) and the probe-log
census. Everything runs on synthetic data: no game, no AgentRepl, no recorded game file."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import pathlib
import subprocess
import sys

import pytest
from game_api import strict
import repl_client
import row_census as rc
from support import ROOT, original_env, py24_file

TERRAINS = ["TERRAIN_GRASS", "TERRAIN_COAST", "TERRAIN_OCEAN", "TERRAIN_POLAR_WATER"]
FEATURES = ["FEATURE_ICE", "FEATURE_FOREST"]
BONUSES = ["BONUS_WHEAT", "BONUS_FISH"]
PEAK, HILLS, LAND, OCEAN = 0, 1, 2, 3


# ------------------------------------------------------------------------------------------------ a synthetic engine

class Info:
    def __init__(self, name):
        self.name = name

    def getType(self):
        return self.name


@strict("CyPlot")
class Plot:
    def __init__(self, x, y, lat, terrain, feature, bonus, ptype):
        self.x, self.y, self.lat, self.terrain, self.feature, self.bonus, self.ptype = x, y, lat, terrain, feature, bonus, ptype

    def getLatitude(self):
        return self.lat

    def getTerrainType(self):
        return self.terrain

    def getFeatureType(self):
        return self.feature

    def getBonusType(self, team):
        return self.bonus

    def getPlotType(self):
        return self.ptype

    def isWater(self):
        return self.ptype == OCEAN


class World:
    """W x H plots; the latitude of row y is lats[y]; plot type, terrain and feature are simple functions of (x, y)."""

    def __init__(self, w, h, lats, wrap=(True, False), script="Fake", terrain_shift=0):
        self.w, self.h, self.lats, self.wrap, self.script = w, h, lats, wrap, script
        self.plots = {}
        for y in range(h):
            for x in range(w):
                ptype = OCEAN if y % 3 == 0 else (LAND if x % 2 else HILLS)
                terrain = (2 if ptype == OCEAN else (x + y + terrain_shift) % 2)
                feature = 0 if (lats[y] > 66 and ptype == OCEAN) else (1 if (x + y) % 5 == 0 and ptype != OCEAN else -1)
                bonus = 1 if (x * y) % 7 == 3 else -1
                self.plots[(x, y)] = Plot(x, y, lats[y], terrain, feature, bonus, ptype)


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
    def __init__(self, world):
        self.map = FakeMap(world)

    def getMap(self):
        return self.map

    def getNumTerrainInfos(self):
        return len(TERRAINS)

    def getTerrainInfo(self, i):
        return Info(TERRAINS[i])

    def getNumFeatureInfos(self):
        return len(FEATURES)

    def getFeatureInfo(self, i):
        return Info(FEATURES[i])

    def getNumBonusInfos(self):
        return len(BONUSES)

    def getBonusInfo(self, i):
        return Info(BONUSES[i])

    def getNumBuildingInfos(self):
        return 100

    def getInfoTypeForString(self, name):
        return 7


class PlotTypes:
    PLOT_PEAK, PLOT_HILLS, PLOT_LAND, PLOT_OCEAN = PEAK, HILLS, LAND, OCEAN


class FakeRepl:
    """Answers a request by running its code in Python 3 against the synthetic engine, as the game's namespace would."""

    def __init__(self, world, max_rows=None, down=False):
        self.world, self.max_rows, self.down = world, max_rows, down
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
        if self.max_rows is not None and "for y in range(" in code:
            lo, hi = code.split("for y in range(")[1].split("):")[0].split(", ")
            if int(hi) - int(lo) > self.max_rows:
                return 3, "", "error: execution budget exceeded in the game"
        return 0, run_in_fake_game(code, self.world), ""


def run_in_fake_game(code: str, world: World) -> str:
    out = io.StringIO()
    ns = {"gc": FakeGc(world), "PlotTypes": PlotTypes}
    with contextlib.redirect_stdout(out):
        exec(compile(code, "<request>", "exec"), ns)
    return out.getvalue()


def make_world(h=12, w=8, **kw):
    lats = [round(90 * (y + 0.5) / h) for y in range(h)]
    return World(w, h, lats, **kw)


def census_of(world, **kw):
    repl = FakeRepl(world)
    return rc.take_census(repl, label=kw.pop("label", "t"), seed=kw.pop("seed", None), bonuses=kw.pop("bonuses", False),
                          timeout=30.0, budget=8.0, rows_per_request=kw.pop("rows_per_request", 5), clock=lambda: 0.0)


def write(path, doc):
    path.write_text(json.dumps(doc), encoding="utf-8")
    return str(path)


# ------------------------------------------------------------------------------------------------ the request

def test_the_request_prints_the_rows_the_synthetic_engine_holds():
    world = make_world(h=6)
    rows = rc.parse_rows(run_in_fake_game(rc.build_request(2, 5), world))
    assert sorted(rows) == [2, 3, 4]
    r = rows[3]
    assert r["lat"] == r["lat_mid"] == world.lats[3] == r["lat_min"] == r["lat_max"]
    assert r["terrain"] == {"TERRAIN_OCEAN": 8}  # row 3: all ocean
    assert r["plot"] == {"peak": 0, "hills": 0, "land": 0, "ocean": 8} and r["water"] == 8
    assert sum(rows[4]["terrain"].values()) == 8 and sum(rows[4]["plot"].values()) == 8


def test_the_request_counts_features_and_bonuses_by_name():
    world = make_world(h=6)
    rows = rc.parse_rows(run_in_fake_game(rc.build_request(0, 6, True), world), True)
    total_f = sum(sum(r["feature"].values()) for r in rows.values())
    expect_f = sum(1 for p in world.plots.values() if p.feature >= 0)
    assert total_f == expect_f > 0
    expect_b = sum(1 for p in world.plots.values() if p.bonus >= 0)
    assert sum(sum(r["bonus"].values()) for r in rows.values()) == expect_b > 0
    assert set(k for r in rows.values() for k in r["bonus"]) <= set(BONUSES)


def test_the_request_without_bonuses_has_no_bonus_field_and_its_lines_parse_either_way():
    world = make_world(h=4)
    assert "getBonusType" not in rc.build_request(0, 4) and "getBonusType" in rc.build_request(0, 4, True)
    with pytest.raises(rc.CensusError):  # asked for bonuses, the line carries none
        rc.parse_rows(run_in_fake_game(rc.build_request(0, 4), world), True)


def test_the_request_is_python_24_clean_and_read_only(tmp_path):
    """check_py24 (civ4-debug-tools' checker) and AgentRepl's own read-only check, over both request shapes."""
    checker = py24_file()
    agent = _sibling("CIV4DBG_REPO", "civ4-debug-tools", "ingame/AgentRepl.py")
    if agent is None:
        pytest.skip("needs the sibling civ4-debug-tools checkout (CIV4DBG_REPO)")
    spec = importlib.util.spec_from_file_location("agentrepl_under_test", agent)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    for bonuses in (False, True):
        for code in (rc.build_request(0, 8, bonuses), FakeRepl.identify_code() + rc.HEADER_EXTRA):
            ok, why = mod.check_readonly(code)
            assert ok, why
        f = tmp_path / f"request-{bonuses}.py"
        f.write_text(rc.build_request(0, 8, bonuses), encoding="utf-8")
        done = subprocess.run([sys.executable, "-I", "-B", str(checker), str(f)], capture_output=True, text=True)
        assert done.returncode == 0, done.stdout + done.stderr


def _sibling(env, dirname, rel):
    root = original_env(env)
    base = pathlib.Path(root) if root else ROOT.parent / dirname
    path = base / rel
    return path if path.is_file() else None


def test_the_header_request_the_driver_sends_is_the_identify_request_plus_the_wrap_flags():
    from repl_client import Repl

    assert rc.HEADER_EXTRA.count("print(") == 2
    assert "grid_w" in Repl.identify_code() and "isWrapX" in rc.HEADER_EXTRA


# ------------------------------------------------------------------------------------------------ census building

def test_the_census_json_has_the_schema_the_grid_the_wraps_and_a_row_each():
    world = make_world(h=12, w=8, script="C2C_SpaceStrip")
    doc = census_of(world, label="oracle", seed=20261203)
    assert (doc["schema"], doc["version"]) == ("civ4-row-census", 1) == (rc.SCHEMA, rc.SCHEMA_VERSION)
    assert doc["grid"] == {"w": 8, "h": 12} and doc["wrap"] == {"x": True, "y": False}
    assert doc["mapscript"] == "C2C_SpaceStrip" and doc["label"] == "oracle"
    assert doc["seed"] == {"value": 20261203, "source": "declared"}
    assert [r["y"] for r in doc["rows"]] == list(range(12))
    assert doc["zone"]["polar_above"] == 66.5 and "not readable" in doc["zone"]["source"]
    json.dumps(doc)  # serialisable


def test_the_seed_is_unreadable_unless_declared():
    assert census_of(make_world(h=3))["seed"] == {"value": None, "source": "unreadable"}


@pytest.mark.parametrize("lat,zone", [(0, "tropical"), (23, "tropical"), (24, "temperate"), (66, "temperate"),
                                      (67, "polar"), (90, "polar")])
def test_the_zone_is_derived_from_the_latitude(lat, zone):
    assert rc.derive_zone(lat) == zone
    assert rc.derive_zone(23.5) == "temperate" and rc.derive_zone(66.5) == "temperate"  # the boundaries are inclusive


def test_each_row_records_its_derived_zone():
    doc = census_of(make_world(h=12))
    for r in doc["rows"]:
        assert r["zone_derived"] == rc.derive_zone(r["lat"])
    assert {r["zone_derived"] for r in doc["rows"]} == {"tropical", "temperate", "polar"}


def test_a_budget_overrun_halves_the_rows_per_request_until_it_fits():
    world = make_world(h=10)
    repl = FakeRepl(world, max_rows=2)
    doc = rc.take_census(repl, label="", seed=None, bonuses=False, timeout=30.0, budget=8.0, rows_per_request=8)
    assert [r["y"] for r in doc["rows"]] == list(range(10))
    assert len(repl.requests) > 1 + 2  # header, an overrun or two, then the retries


def test_a_game_that_does_not_answer_is_refused_with_the_repl_code():
    with pytest.raises(rc.CensusError) as err:
        rc.take_census(FakeRepl(make_world(), down=True), label="", seed=None, bonuses=False, timeout=30.0, budget=8.0,
                       rows_per_request=4)
    assert err.value.code == rc.EXIT_REPL and "not answering" in str(err.value)


def test_a_row_the_game_will_not_return_even_alone_is_an_error():
    with pytest.raises(rc.CensusError) as err:
        rc.take_census(FakeRepl(make_world(), max_rows=0), label="", seed=None, bonuses=False, timeout=30.0, budget=8.0,
                       rows_per_request=4)
    assert err.value.code == rc.EXIT_REPL


# ------------------------------------------------------------------------------------------------ files

def test_main_census_writes_the_json_and_never_overwrites(tmp_path, capsys):
    world = make_world(h=6)
    out = tmp_path / "oracle.json"
    argv = ["census", "--out", str(out), "--name", "x", "--seed", "5", "--rows-per-request", "3"]
    assert rc.main(argv, repl_factory=lambda args: FakeRepl(world)) == 0
    doc = rc.load_census(out)
    assert doc["label"] == "x" and len(doc["rows"]) == 6 and doc["seed"]["value"] == 5
    assert rc.main(argv, repl_factory=lambda args: FakeRepl(world)) == rc.EXIT_USAGE  # exists: never replaced
    assert "exists" in capsys.readouterr().err


def test_a_failure_mid_write_leaves_no_file_at_the_target_name(tmp_path, monkeypatch):
    out = tmp_path / "census.json"
    doc = {"schema": "row-census", "rows": [{"y": 0}]}

    def half_write_then_fail(obj, fh, **kw):
        fh.write('{"schema": "row-cen')  # a partial file, as a full disk or a killed process would leave it
        fh.flush()
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(rc.json, "dump", half_write_then_fail)
    with pytest.raises(rc.CensusError) as err:
        rc.write_census(doc, out)
    assert err.value.code == rc.EXIT_IO
    assert not out.exists()
    assert list(tmp_path.iterdir()) == []  # the temporary sibling is removed too: nothing blocks the name later

    monkeypatch.undo()
    rc.write_census(doc, out)  # the name is free: a later, clean write succeeds
    assert json.loads(out.read_text(encoding="utf-8")) == doc


def test_a_failed_write_never_touches_an_existing_census(tmp_path, monkeypatch):
    out = tmp_path / "census.json"
    out.write_text('{"kept": true}\n', encoding="utf-8")

    def fail(obj, fh, **kw):
        raise OSError(5, "Input/output error")

    monkeypatch.setattr(rc.json, "dump", fail)
    with pytest.raises(rc.CensusError):
        rc.write_census({"a": 1}, out)
    assert out.read_text(encoding="utf-8") == '{"kept": true}\n'
    assert sorted(p.name for p in tmp_path.iterdir()) == ["census.json"]


def test_main_census_with_no_game_exits_12_and_writes_nothing(tmp_path):
    out = tmp_path / "none.json"
    assert rc.main(["census", "--out", str(out)], repl_factory=lambda a: FakeRepl(make_world(), down=True)) == rc.EXIT_REPL
    assert not out.exists()


def test_a_relative_out_goes_under_the_output_root(tmp_path, monkeypatch):
    monkeypatch.setenv("CIV4_TEST_WORK", str(tmp_path / "work"))
    assert rc.main(["census", "--out", "a.json"], repl_factory=lambda a: FakeRepl(make_world(h=4))) == 0
    assert (tmp_path / "work" / "row-census" / "a.json").is_file()


def test_a_relative_out_cannot_climb_out_of_the_output_root(tmp_path, monkeypatch):
    monkeypatch.setenv("CIV4_TEST_WORK", str(tmp_path / "work"))
    assert rc.main(["census", "--out", "../../escaped.json"], repl_factory=lambda a: FakeRepl(make_world(h=4))) == rc.EXIT_USAGE
    assert not (tmp_path / "escaped.json").exists() and not (tmp_path / "work" / "escaped.json").exists()


def test_output_inside_a_git_work_tree_is_refused(tmp_path):
    (tmp_path / "repo" / ".git").mkdir(parents=True)
    assert rc.main(["census", "--out", str(tmp_path / "repo" / "c.json")],
                   repl_factory=lambda a: FakeRepl(make_world())) == rc.EXIT_USAGE


@pytest.mark.parametrize("args", [["--budget", "20"], ["--budget", "8", "--repl-timeout", "8"], ["--rows-per-request", "0"]])
def test_census_options_out_of_range_are_usage_errors(tmp_path, args):
    assert rc.main(["census", "--out", str(tmp_path / "o.json"), *args], repl_factory=lambda a: FakeRepl(make_world())) == 2


# ------------------------------------------------------------------------------------------------ compare

@pytest.fixture
def pair(tmp_path):
    world = make_world(h=12)
    a = census_of(world, label="a", bonuses=True)
    b = json.loads(json.dumps(a))
    b["label"] = "b"
    return tmp_path, a, b


def cmp(tmp_path, a, b, *extra):
    pa, pb = write(tmp_path / "a.json", a), write(tmp_path / "b.json", b)
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = rc.main(["compare", pa, pb, *extra])
    return code, out.getvalue()


def test_equal_censuses_exit_0(pair):
    tmp_path, a, b = pair
    code, text = cmp(tmp_path, a, b)
    assert code == 0 and "RESULT: EQUAL" in text and "tolerance: none (exact)" in text


def test_a_changed_latitude_diverges_with_a_per_row_diff(pair):
    tmp_path, a, b = pair
    b["rows"][4]["lat"] += 1
    b["rows"][4]["zone_derived"] = "polar"
    b["rows"][9]["lat_mid"] += 2
    code, text = cmp(tmp_path, a, b)
    assert code == 1 and "RESULT: DIVERGED" in text
    assert "DIVERGED latitude: 2 row(s), first y=4" in text
    assert f"row 4 latitude: lat {a['rows'][4]['lat']} != {a['rows'][4]['lat'] + 1}" in text
    assert "row 9 latitude: lat_mid" in text


def test_a_changed_zone_terrain_feature_and_plot_are_each_their_own_class(pair):
    tmp_path, a, b = pair
    b["rows"][1]["zone_derived"] = "temperate" if a["rows"][1]["zone_derived"] != "temperate" else "polar"
    b["rows"][2]["terrain"]["TERRAIN_GRASS"] = b["rows"][2]["terrain"].get("TERRAIN_GRASS", 0) + 1
    b["rows"][5]["feature"]["FEATURE_FOREST"] = b["rows"][5]["feature"].get("FEATURE_FOREST", 0) + 1
    b["rows"][6]["plot"]["hills"] += 1
    code, text = cmp(tmp_path, a, b)
    assert code == 1
    for cls, y in (("zone", 1), ("terrain", 2), ("feature", 5), ("plot", 6)):
        assert f"DIVERGED {cls}: 1 row(s), first y={y}" in text, text


def test_a_grid_mismatch_is_reported_first(pair):
    tmp_path, a, b = pair
    b["grid"]["h"] = 99
    code, text = cmp(tmp_path, a, b)
    assert code == 1 and text.index("DIVERGED header: grid h: 12 != 99") < text.index("RESULT")


def test_a_row_in_only_one_file_diverges(pair):
    tmp_path, a, b = pair
    del b["rows"][-1]
    code, text = cmp(tmp_path, a, b)
    assert code == 1 and "DIVERGED rows: 1 row(s), first y=11" in text


@pytest.mark.parametrize("y", [0, 11])
def test_a_divergence_in_the_first_or_the_last_row_alone_is_seen(pair, y):
    tmp_path, a, b = pair
    b["rows"][y]["terrain"]["TERRAIN_GRASS"] = b["rows"][y]["terrain"].get("TERRAIN_GRASS", 0) + 1
    code, text = cmp(tmp_path, a, b)
    assert code == 1 and f"DIVERGED terrain: 1 row(s), first y={y}" in text


def test_a_class_a_file_does_not_carry_is_named_as_not_compared(pair):
    tmp_path, a, b = pair
    for r in b["rows"]:
        del r["bonus"]
    code, text = cmp(tmp_path, a, b)
    assert code == 0 and "not compared (a file does not carry it): bonus" in text
    assert "not compared" not in cmp(tmp_path, a, json.loads(json.dumps(a)))[1]


def test_latitude_only_ignores_everything_else_but_still_sees_latitude(pair):
    tmp_path, a, b = pair
    b["rows"][3]["terrain"]["TERRAIN_GRASS"] = 99
    b["rows"][3]["zone_derived"] = "x"
    assert cmp(tmp_path, a, b)[0] == 1
    assert cmp(tmp_path, a, b, "--latitude-only")[0] == 0
    b["rows"][0]["lat"] += 1
    assert cmp(tmp_path, a, b, "--latitude-only")[0] == 1


def test_a_declared_class_tolerance_lets_the_bonus_difference_through_and_names_itself(pair):
    tmp_path, a, b = pair
    b["rows"][2]["bonus"]["BONUS_WHEAT"] = 50
    assert cmp(tmp_path, a, b)[0] == 1
    code, text = cmp(tmp_path, a, b, "--ignore", "bonus")
    assert code == 0 and "tolerance: ignore classes bonus" in text
    b["rows"][2]["terrain"]["TERRAIN_GRASS"] = 77
    assert cmp(tmp_path, a, b, "--ignore", "bonus")[0] == 1  # the tolerance does not cover terrain


def test_a_name_tolerance_and_a_count_tolerance(pair):
    tmp_path, a, b = pair
    b["rows"][2]["feature"]["FEATURE_FOREST"] = b["rows"][2]["feature"].get("FEATURE_FOREST", 0) + 3
    assert cmp(tmp_path, a, b)[0] == 1
    assert cmp(tmp_path, a, b, "--ignore-name", "FEATURE_FOREST")[0] == 0
    assert cmp(tmp_path, a, b, "--count-tolerance", "3")[0] == 0
    assert cmp(tmp_path, a, b, "--count-tolerance", "2")[0] == 1


def test_rows_range_limits_the_comparison(pair):
    tmp_path, a, b = pair
    b["rows"][10]["lat"] += 1
    assert cmp(tmp_path, a, b, "--rows", "0..5")[0] == 0
    assert cmp(tmp_path, a, b, "--rows", "8..11")[0] == 1


def test_bonus_counts_are_skipped_when_a_file_did_not_record_them(tmp_path):
    world = make_world(h=6)
    with_b, without = census_of(world, bonuses=True), census_of(world)
    code, _text = cmp(tmp_path, with_b, without)
    assert code == 0


def test_the_diff_listing_is_capped_but_the_summary_counts_all(pair):
    tmp_path, a, b = pair
    for r in b["rows"]:
        r["lat"] += 1
    code, text = cmp(tmp_path, a, b, "--max-diff-rows", "2")
    assert code == 1 and "DIVERGED latitude: 12 row(s)" in text and "10 more divergent" in text


def test_unreadable_files_and_schema_mismatches_exit_2(pair, capsys):
    tmp_path, a, _b = pair
    good = write(tmp_path / "good.json", a)
    missing = str(tmp_path / "missing.json")
    (tmp_path / "junk.json").write_text("{not json", encoding="utf-8")
    other = write(tmp_path / "other.json", {"schema": "something-else", "version": 1, "rows": [], "grid": {}})
    newer = write(tmp_path / "newer.json", {**a, "version": 2})
    malformed = write(tmp_path / "mal.json", {**a, "rows": [1, 2]})
    for bad in (missing, str(tmp_path / "junk.json"), other, newer, malformed):
        assert rc.main(["compare", good, bad]) == 2, bad
        assert rc.main(["compare", bad, good]) == 2, bad
    assert "unreadable" in capsys.readouterr().err


def test_bad_compare_options_are_usage_errors(pair):
    tmp_path, a, b = pair
    for extra in (["--ignore", "nonsense"], ["--rows", "5-9"], ["--rows", "9..5"], ["--count-tolerance", "-1"]):
        assert cmp(tmp_path, a, b, *extra)[0] == 2, extra


# ------------------------------------------------------------------------------------------------ the probe log

PROBE_LOG = ("junk\n[LatitudeRowsProbe] beforeInit has=1\n[LatitudeRowsProbe] getGridSize: 24 x 34 cells\n"
             + "".join(f"[LatitudeRowsProbe] row {y} lat {min(90, y * 2)}\n" for y in range(6))
             + "[LatitudeRowsProbe] afterGeneration: 6 rows\n")


def test_the_probe_log_gives_a_latitude_only_census(tmp_path):
    doc = rc.census_from_probe_log(PROBE_LOG, "bts")
    assert doc["grid"]["h"] == 6 and doc["before_init_has"] == "1"
    assert [r["lat"] for r in doc["rows"]] == [0, 2, 4, 6, 8, 10]
    assert doc["rows"][0]["zone_derived"] == "tropical"
    log = tmp_path / "PythonDbg.log"
    log.write_text(PROBE_LOG, encoding="utf-8")
    assert rc.main(["probe-log", str(log), "--out", str(tmp_path / "bts.json")]) == 0
    assert rc.load_census(tmp_path / "bts.json")["label"] == ""


def test_a_probe_census_compares_with_a_full_one_on_latitude_only(tmp_path):
    world = make_world(h=6)
    full = census_of(world)
    probe = rc.census_from_probe_log("".join(f"[LatitudeRowsProbe] row {y} lat {world.lats[y]}\n" for y in range(6)), "p")
    assert cmp(tmp_path, full, probe)[0] == 0  # terrain and the rest are absent in the probe's rows: not compared
    probe["rows"][2]["lat"] += 1
    assert cmp(tmp_path, full, probe, "--latitude-only")[0] == 1


def test_the_probe_log_with_a_gap_or_no_rows_is_an_error(tmp_path):
    for text in ("nothing here\n", "[LatitudeRowsProbe] row 0 lat 1\n[LatitudeRowsProbe] row 2 lat 3\n"):
        with pytest.raises(rc.CensusError):
            rc.census_from_probe_log(text, "x")
    log = tmp_path / "bad.log"
    log.write_text("nothing\n", encoding="utf-8")
    assert rc.main(["probe-log", str(log), "--out", str(tmp_path / "o.json")]) == rc.EXIT_IO
    assert rc.main(["probe-log", str(tmp_path / "absent.log"), "--out", str(tmp_path / "o2.json")]) == rc.EXIT_IO


def test_the_second_generation_in_a_log_replaces_the_first():
    text = "".join(f"[LatitudeRowsProbe] row {y} lat {y}\n" for y in range(4)) \
        + "".join(f"[LatitudeRowsProbe] row {y} lat {y + 10}\n" for y in range(3))
    assert [r["lat"] for r in rc.census_from_probe_log(text, "x")["rows"]] == [10, 11, 12]


def test_the_driver_client_is_the_one_the_census_builds():
    """make_repl is the driver's: the census reuses repl_client.Repl and its exchange folder rules, not a client of its own."""
    import argparse

    args = argparse.Namespace(debug_tools="/dbg", mod_root="/mod", repl_timeout=12.0)
    repl = rc.make_repl(args)
    assert isinstance(repl, repl_client.Repl) and repl.exchange == pathlib.Path("/mod/UserSettings/AgentRepl")

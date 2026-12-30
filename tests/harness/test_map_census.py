"""map_census.py (``civ4-test map-census run`` and ``seed-check``) over the fake manager, the fake process table and a fake console, with a
stand-in game that runs the placed wrapper as the game does (``game_python``): the census file is written only when the map script's own import
finds the module the wrapper brought, and from the variables that module sees.
The civ4-map-scripts checkout is a stand-in too: a census module, and a host harness that records its options and answers with chosen codes.

Covered: the census collected into the run folder and nothing left in the game's; what the wrapper carries; the refusals before a launch
(no checkout, a script that takes no census, a seed out of range); no census, a game that ended, a seed the game did not take; a census left
behind by a failed run, whole or half-written; a census or a map script the game could not load, named with the game's own lines; a census that broke off; a Saves folder or an ini not put back, which wins over any census
result; an interrupt; both layers of the seed check, their options from the census, each failure and what does not run after it; what layer 2
cannot follow or run, refused before the first launch; a census with no start positions; the dry runs.
Nothing here starts a game or writes in a game folder.
"""

from __future__ import annotations

import json
import os
import pathlib
import signal

import pytest
from fake_manager import answer
from test_launch_hold import in_place, launches, run  # noqa: F401  (the fixtures `qs` is built on)
from test_new_game import OBSERVED, QS_INI, FakeRepl, args, qs, result, use  # noqa: F401
from test_profile_run import world  # noqa: F401

import common
import launch as L
import map_census as mc
import new_game as ng
import saves_guard as SG

SCRIPT = "C2C_FlexibleSpace"
HOST = '''import json, os, pathlib, sys
here = pathlib.Path(__file__).parent
with open(here / "calls.jsonl", "a") as fh:
    fh.write(json.dumps(sys.argv[1:]) + "\\n")
codes = json.loads((here / "codes.json").read_text())
what = "verify" if "--verify-rng" in sys.argv else "compare" if "--compare" in sys.argv else "trial" if os.devnull in sys.argv else "generate"
if what == "trial" and codes[what] == 2:
    sys.exit(print("a log line\\nerror: C2C_Tectonics does not parse under Python 3", file=sys.stderr) or 2)
if what == "trial" and codes[what] == 1:
    raise NameError("name 'xrange' is not defined\\na second line")
if what == "generate" and codes[what] == 0:
    pathlib.Path(sys.argv[sys.argv.index("--out") + 1]).write_text(json.dumps({"starts": [{}, {}], "made": "host"}))
sys.exit(codes[what])
'''


FLEXIBLE = '''import CvPythonExtensions  # the engine's, absent here
from collections import namedtuple
PREFERRED_DEFAULT = "PerfectWorld2f"
def sorted_profiles(maps):
    print("a log line of the script")
    return [namedtuple("P", "name")(n) for n in ("Fractal", "PerfectWorld2f", "Tectonics")]
'''


CENSUS_TEXT = f"""import os
SCHEMA = 'the real module text'
def seen():
    return dict([(name, os.environ.get(name)) for name in {(mc.OUT_ENV, mc.SEED_ENV, mc.PROBE_ENV)!r}])
"""


def info(*types: str) -> str:
    return '<Info xmlns="x-schema:schema.xml">' + "".join(f"<One><Type>{t}</Type><Help/></One>" for t in types) + "</Info>"


class CensusRepl(FakeRepl):
    """The stand-in game. ``change`` patches the census it writes; ``mode``: ``ok``, ``none`` (no file), ``dies`` (it ends without one) or
    ``partial`` (it ends while it writes: only the ``.tmp`` is there)."""

    def __init__(self, w, proc, change=None, mode="ok", observed=None):
        super().__init__(w, proc, [(0, "game")], observed or OBSERVED)
        self.change, self.mode, self.envs = change or {}, mode, []

    def request(self, code, write=False, timeout=None, **kw):
        if code == ng.readback_code():
            env = self.script.beforeInit()
            self.envs.append(env)
            if self.mode in ("ok", "partial"):
                self.write(env, ".tmp" if self.mode == "partial" else "")
            answered = super().request(code, write, timeout, **kw)
            if self.mode in ("dies", "partial"):
                self.proc.absent()
            return answered
        return super().request(code, write, timeout, **kw)

    def write(self, env, suffix="") -> None:
        name = env["C2C_CENSUS_OUT"].split("\\")[-1] + suffix
        logs = self.w.docs / "Logs"
        logs.mkdir(exist_ok=True)
        seed, probe = env["C2C_CENSUS_RNG_SEED"], env["C2C_CENSUS_RNG_PROBE"]
        doc = {"schema": mc.SCHEMA, "stage": "normalizeAddExtras", "grid": {"width": 64, "height_total": 48},
               "generator": {"name": "Tectonics"}, "options": {"world_size": 3, "space_bodies": 2, "custom": {"10": 4, "2": 1}},
               "starts": None, "regions": {"earth": {"land_water": {"land_fraction": 0.3}}, "space": None}, "warnings": [], "fallbacks": [], "rng_probe": None}
        if probe:
            doc.update(seed=None, seed_source="rng probe run", rng_probe={"seed": int(seed), "draws": []})
        elif seed:
            doc.update(seed=int(seed), seed_source="ingame forced init at beforeInit")
        else:
            doc.update(seed=77, seed_source="getMapRand().getSeed() at beforeInit")
        (logs / name).write_text(json.dumps({**doc, **self.change}))


@pytest.fixture
def census(qs, monkeypatch):  # noqa: F811
    maps = qs.tmp / "mod" / "PrivateMaps"
    pack = qs.tmp / "packs" / mc.PACKAGE / "strip"
    pack.mkdir(parents=True)
    (pack.parent / "__init__.py").write_text("")
    (pack / "__init__.py").write_text("")
    (maps / f"{SCRIPT}.py").write_text(f"""import sys
def beforeInit():
    sys.path.insert(0, {str(qs.tmp / "packs")!r})
    return __import__({mc.CENSUS_MODULE!r}, {{}}, {{}}, ["census"]).seen()
""")
    for name in (mc.OUT_ENV, mc.SEED_ENV, mc.PROBE_ENV):
        monkeypatch.setenv(name, "inherited")                      # and put back: the stand-in game runs in this process
    repo = qs.tmp / "map-scripts"
    (repo / mc.CENSUS_FILE).parent.mkdir(parents=True)
    (repo / mc.CENSUS_FILE).write_text(CENSUS_TEXT)
    (repo / mc.HOST_HARNESS).mkdir(parents=True)
    (repo / mc.HOST_HARNESS / "__main__.py").write_text(HOST)
    qs.host = repo / mc.HOST_HARNESS
    (repo / "mapscripts" / mc.PACKAGE / "strip" / "flexible.py").write_text(FLEXIBLE)
    (repo / "mapscripts" / mc.PACKAGE / "strip" / "profiles.py").write_text("def load_all():\n    pass\n")
    xml = qs.tmp / "mod" / "Assets" / "XML" / "GameInfo"
    xml.mkdir(parents=True)
    (xml / "CIV4SeaLevelInfo.xml").write_text(info("SEALEVEL_LOW", "SEALEVEL_MEDIUM", "SEALEVEL_HIGH"))       # QS_INI's own at index 1
    (xml / "CIV4ClimateInfo.xml").write_text(info("CLIMATE_TROPICAL", "CLIMATE_TEMPERATE", "CLIMATE_ARID"))
    codes(qs)
    qs.fake.add(in_place(qs), in_place(qs), answer("launch-started"))      # the seed check's second launch
    qs.words = ["--map-script", SCRIPT, "--map-scripts-repo", str(repo), "--census-timeout", "0.2"]
    return qs


def codes(w, **patch) -> None:
    (w.host / "codes.json").write_text(json.dumps({"verify": 0, "trial": 0, "generate": 0, "compare": 0, **patch}))


def calls(w, trials=False) -> list[list[str]]:
    """What the host harness was asked, without (or only) the trials before the first launch."""
    path = w.host / "calls.jsonl"
    every = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
    return [c for c in every if (os.devnull in c) == trials]


def go(w, *more: str) -> int:
    return mc.main([more[0], *args(w), *w.words, *more[1:]])


def censuses(w) -> list[pathlib.Path]:
    return sorted(w.run_dir.glob("census-*.json"))


def untouched(w) -> None:
    """Nothing of the run is left with the game: no census, no wrapper, the ini as it was."""
    assert not list((w.docs / "Logs").glob("CefCensus*")) if (w.docs / "Logs").exists() else True
    assert not (w.tmp / "mod" / "PrivateMaps" / "CefNewGame.py").exists()
    assert w.ini.read_bytes() == QS_INI.encode()


# ---- one census

def test_one_map_is_generated_its_census_collected_and_the_game_ended_by_the_module(census, monkeypatch, capsys):
    repl = use(census, monkeypatch, CensusRepl(census, census.proc))
    assert go(census, "run", "--world-size", "WORLDSIZE_SMALL") == 0
    (path,) = censuses(census)
    r = result(census)
    assert json.loads(path.read_text())["seed"] == 77 and r["census"]["path"] == str(path) and r["census"]["seed"] == 77
    assert (r["outcome"], r["ended_by"], r["map"]["kind"], r["step"]) == ("started", "module", "wrapper", "map-census")
    (env,) = repl.envs
    assert env["C2C_CENSUS_OUT"].startswith("C:\\users\\") and "\\Logs\\CefCensus-" in env["C2C_CENSUS_OUT"]
    assert env["C2C_CENSUS_RNG_SEED"] is None and env["C2C_CENSUS_RNG_PROBE"] is None      # an inherited one is unset, never obeyed
    wrapper = (census.run_dir / "mapscript" / "CefNewGame.py").read_text()
    assert "the real module text" in wrapper and f"CENSUS_MODULE = '{mc.CENSUS_MODULE}'" in wrapper
    assert "Tectonics, 64x48 plots" in capsys.readouterr().out and len(launches(census)) == 1
    untouched(census)


def test_a_forced_seed_reaches_the_game_and_one_it_did_not_take_is_exit_1(census, monkeypatch, capsys):
    repl = use(census, monkeypatch, CensusRepl(census, census.proc))
    assert go(census, "run", "--seed", "12345") == 0
    assert repl.envs[0]["C2C_CENSUS_RNG_SEED"] == "12345" and result(census)["census"]["seed"] == 12345


@pytest.mark.parametrize("change", [{"seed": 5}, {"seed_source": "getMapRand().getSeed() at beforeInit"}, {"grid": {"width": None}},
                                    {"regions": {"earth": None, "space": None}}])
def test_a_census_that_is_not_the_one_asked_for_is_exit_1_and_kept(census, monkeypatch, capsys, change):
    use(census, monkeypatch, CensusRepl(census, census.proc, {**change, "warnings": ["forced seed skipped: no init"]}))
    assert go(census, "run", "--seed", "12345") == ng.EXIT_FAILED
    assert "forced seed skipped: no init" in capsys.readouterr().err
    assert result(census)["outcome"] == "census-refused" and result(census)["ended_by"] == "module" and len(censuses(census)) == 1
    untouched(census)


def test_a_census_that_broke_off_is_a_failure_though_its_grid_is_there(census, monkeypatch, capsys):
    use(census, monkeypatch, CensusRepl(census, census.proc, {"warnings": ["census failed part way: KeyError: 'x'"]}))
    assert go(census, "run") == ng.EXIT_FAILED
    assert "broke off" in capsys.readouterr().err and result(census)["outcome"] == "census-refused" and len(censuses(census)) == 1


@pytest.mark.parametrize("mode, change, said", [("none", {}, "PythonDbg.log"), ("dies", {}, "PythonDbg.log"), ("ok", {"seed": 5}, "did not take the forced seed")])
@pytest.mark.parametrize("what", ["ini", "saves"])
def test_a_folder_or_an_ini_not_put_back_wins_over_any_census_result(census, monkeypatch, capsys, mode, change, said, what):
    use(census, monkeypatch, CensusRepl(census, census.proc, change, mode))
    if what == "ini":
        real = L.atomic_write

        def fail(path, data, mode_from=None):
            if data == QS_INI.encode():
                raise OSError(28, "No space left on device")
            real(path, data, mode_from)

        monkeypatch.setattr(L, "atomic_write", fail)
    else:
        left = SG.SavesGuard.__exit__

        def broken(self, *exc):
            left(self, *exc)
            self.failed = True

        monkeypatch.setattr(SG.SavesGuard, "__exit__", broken)
    assert go(census, "run", "--seed", "12345") == common.EXIT_IO
    r = result(census)
    assert said in capsys.readouterr().err and r["outcome"] == ("census-refused" if change else "census-missing")
    assert r["ini_restored"] is (what == "saves")


def test_an_interrupt_while_the_census_is_awaited_puts_everything_back(census, monkeypatch, capsys):
    use(census, monkeypatch, CensusRepl(census, census.proc, mode="none"))
    real, waited = L.wait_until, []

    def wait_until(check, timeout, proc, what, **kw):
        if what.startswith("the census"):
            waited.append((census.tmp / "mod" / "PrivateMaps" / "CefNewGame.py").exists())
            signal.getsignal(signal.SIGTERM)(signal.SIGTERM, None)       # the run's own handler, as a stop from outside reaches it
        return real(check, timeout, proc, what, **kw)

    monkeypatch.setattr(L, "wait_until", wait_until)
    assert go(census, "run") == ng.EXIT_INTERRUPTED
    r = result(census)
    assert waited == [True] and (r["outcome"], r["ended_by"], r["ini_restored"], r["saves_restored"]) == ("interrupted", "module", True, True)
    untouched(census)


def test_a_game_that_dies_while_it_writes_leaves_no_half_written_file_behind(census, monkeypatch, capsys):
    logs = census.docs / "Logs"
    logs.mkdir(exist_ok=True)
    (logs / "CefCensus-another-run.json.tmp").write_text("not this run's")
    use(census, monkeypatch, CensusRepl(census, census.proc, mode="partial"))
    assert go(census, "run") == L.EXIT_EXITED
    (part,) = census.run_dir.glob("partial-census-*.json")
    assert json.loads(part.read_text())["seed"] == 77 and str(part) in capsys.readouterr().out and censuses(census) == []
    assert [p.name for p in logs.glob("CefCensus*")] == ["CefCensus-another-run.json.tmp"]


def test_a_size_the_game_did_not_take_is_new_games_own_exit_code(census, monkeypatch):
    use(census, monkeypatch, CensusRepl(census, census.proc))
    assert go(census, "run", "--size", "128x48") == ng.EXIT_FAILED and result(census)["outcome"] == "size-not-honoured"


@pytest.mark.parametrize("mode, code", [("none", L.EXIT_TIMEOUT), ("dies", L.EXIT_EXITED)])
def test_no_census_is_a_failure_with_the_game_ended_and_everything_put_back(census, monkeypatch, capsys, mode, code):
    use(census, monkeypatch, CensusRepl(census, census.proc, mode=mode))
    assert go(census, "run") == code
    assert "PythonDbg.log" in capsys.readouterr().err and result(census)["outcome"] == "census-missing" and censuses(census) == []
    untouched(census)


def test_a_file_that_is_no_census_is_not_taken_for_one_and_still_leaves_the_games_folder(census, monkeypatch):
    use(census, monkeypatch, CensusRepl(census, census.proc, {"schema": "something-else"}))
    assert go(census, "run") == L.EXIT_TIMEOUT
    assert len(censuses(census)) == 1          # moved out by the clean-up, for a person to read
    untouched(census)


def test_a_census_stays_where_it_is_while_a_game_may_still_write_it(census, monkeypatch, capsys):
    c = mc.Census(mc.build_parser().parse_args(["run", *args(census), *census.words]), census.tmp, "map-census", None)
    c.host, c.run_dir = census.tmp / "left.json", census.run_dir
    c.host.write_text("{}")
    monkeypatch.setattr(common, "game_running", lambda: True)
    c.leftovers()
    assert c.host.exists() and str(c.host) in capsys.readouterr().err


def test_a_census_the_game_could_not_load_is_named_at_once(census, monkeypatch, capsys):
    module = pathlib.Path(census.words[census.words.index("--map-scripts-repo") + 1]) / mc.CENSUS_FILE
    module.write_text("import nothing_of_that_name\n")
    use(census, monkeypatch, CensusRepl(census, census.proc))
    assert go(census, "run") == ng.EXIT_FAILED
    assert "`[CefNewGame] ERROR: the census could not be installed: ImportError: No module named nothing_of_that_name`" in capsys.readouterr().err
    assert result(census)["outcome"] == "map-script-failed" and censuses(census) == []
    untouched(census)


def test_a_map_script_the_game_could_not_load_is_named_and_not_a_missing_census(census, monkeypatch, capsys):
    script = census.tmp / "mod" / "PrivateMaps" / f"{SCRIPT}.py"
    script.write_text(script.read_text() + "raise ValueError('no such thing')\n")
    use(census, monkeypatch, CensusRepl(census, census.proc))
    assert go(census, "seed-check", "--seed", "1", "--rng") == ng.EXIT_FAILED
    err = capsys.readouterr().err
    assert "Failed to load python module CefNewGame." in err and "could not be loaded: ValueError: no such thing" in err and "timed out" not in err
    untouched(census)


# ---- refused before a launch

def test_what_cannot_give_a_census_is_refused_before_anything_is_launched_or_placed(census, monkeypatch, capsys):
    use(census, monkeypatch, CensusRepl(census, census.proc))
    assert go(census, "run", "--map-script", "C2C_Target") == ng.EXIT_REFUSED                  # not built on the package
    assert "takes no census" in capsys.readouterr().err
    assert go(census, "run", "--map-script", "C2C_Absent") == ng.EXIT_REFUSED
    assert go(census, "run", "--seed", "-1") == ng.EXIT_USAGE and go(census, "run", "--seed", str(2**32)) == ng.EXIT_USAGE
    assert go(census, "run", "--map-scripts-repo", str(census.tmp / "nowhere")) == common.EXIT_IO
    monkeypatch.setenv("CIV4_MAP_SCRIPTS_REPO", "")
    monkeypatch.setenv("CIV4_HARNESS_INI", str(census.tmp / "absent.ini"))
    assert mc.main(["run", *args(census), "--map-script", SCRIPT]) == ng.EXIT_USAGE
    assert "CIV4_MAP_SCRIPTS_REPO" in capsys.readouterr().err
    assert launches(census) == []
    untouched(census)


def test_the_dry_run_names_the_wrapper_and_the_census_and_changes_nothing(census, monkeypatch, capsys):
    use(census, monkeypatch, CensusRepl(census, census.proc))
    assert go(census, "run", "--seed", "3", "--dry-run") == 0
    out = capsys.readouterr().out
    assert "DRY RUN" in out and "with the census" in out and "take its census" in out and "preflight: ok" in out
    assert launches(census) == [] and censuses(census) == [] and not (census.run_dir / "mapscript").exists()
    untouched(census)


# ---- the seed check

def test_the_seed_check_runs_both_layers_with_the_options_the_census_reports(census, monkeypatch, capsys):
    repl = use(census, monkeypatch, CensusRepl(census, census.proc))
    assert go(census, "seed-check", "--seed", "12345", "--generators-dir", str(census.tmp), "--exact") == 0
    assert [(e["C2C_CENSUS_RNG_SEED"], e["C2C_CENSUS_RNG_PROBE"]) for e in repl.envs] == [("12345", "1"), ("12345", None)]
    probe, game = [p for p in censuses(census) if json.loads(p.read_text())["rng_probe"]] + [
        p for p in censuses(census) if not json.loads(p.read_text())["rng_probe"]]
    verify, generate, compare = calls(census)
    (made,) = census.run_dir.glob("host-census-*.json")
    assert verify == ["--verify-rng", str(probe)] and compare == ["--compare", str(game), str(made), "--exact"]
    assert generate == ["--seed", "12345", "--stable", "--out", str(made), "--generators-dir", str(census.tmp), "--profile", "Tectonics",
                        "--world-size", "3", "--space-bodies", "2", "--players", "7", "--option", "2=1", "--option", "10=4"]
    out = capsys.readouterr().out
    assert "layer rng PASS" in out and "layer map PASS" in out and len(launches(census)) == 2
    untouched(census)


@pytest.mark.parametrize("compared, code", [(0, 0), (1, 1)])
def test_a_census_from_before_the_start_positions_is_compared_without_them_and_says_so(census, monkeypatch, capsys, compared, code):
    codes(census, compare=compared)
    use(census, monkeypatch, CensusRepl(census, census.proc, {"stage": "afterGeneration"}))
    assert go(census, "seed-check", "--seed", "1", "--map") == code
    _generate, (word, game, made) = calls(census)
    assert word == "--compare" and "starts" not in json.loads(pathlib.Path(game).read_text())
    assert json.loads(pathlib.Path(made).read_text()) == {"made": "host"}
    (original,), (host_original,) = censuses(census), census.run_dir.glob("host-census-*.json")
    assert json.loads(original.read_text())["starts"] is None and len(json.loads(host_original.read_text())["starts"]) == 2
    assert mc.NO_STARTS in capsys.readouterr().out and result(census)["census"]["not_compared"] == mc.NO_STARTS


@pytest.mark.parametrize("warnings, why", [
    (["another", "cannot read starting plots: AttributeError: no such name"], "cannot read starting plots: AttributeError: no such name"),
    ([], "it gives no reason"),
])
def test_a_later_census_without_start_positions_is_compared_as_it_is_with_its_own_reason(census, monkeypatch, capsys, warnings, why):
    codes(census, compare=1)
    use(census, monkeypatch, CensusRepl(census, census.proc, {"warnings": warnings}))
    assert go(census, "seed-check", "--seed", "1", "--map") == 1
    (made,) = census.run_dir.glob("host-census-*.json")
    assert calls(census)[1] == ["--compare", str(censuses(census)[0]), str(made)]
    said = f"the game's census, taken at normalizeAddExtras, has no start positions: {why}"
    out, found = capsys.readouterr().out, result(census)["census"]
    assert said in out and mc.NO_STARTS not in out and found["starts_missing"] == said and "not_compared" not in found


def test_a_census_with_its_start_positions_is_compared_as_it_is(census, monkeypatch, capsys):
    use(census, monkeypatch, CensusRepl(census, census.proc, {"starts": [{}, {}]}))
    assert go(census, "seed-check", "--seed", "1", "--map") == 0
    assert calls(census)[1][1] == str(censuses(census)[0]) and not {"not_compared", "starts_missing"} & set(result(census)["census"])
    assert "start positions" not in capsys.readouterr().out


@pytest.mark.parametrize("more, ini, said", [
    (["--sea-level", "SEALEVEL_HIGH"], None, "SeaLevel = SEALEVEL_HIGH: the host harness always generates with SEALEVEL_MEDIUM; give `--sea-level SEALEVEL_MEDIUM`"),
    (["--ini-set", "GAME.Climate=CLIMATE_ARID"], None, "Climate = CLIMATE_ARID"),
    ([], ("CLIMATE_TEMPERATE", "CLIMATE_ARID"), "give `--climate CLIMATE_TEMPERATE`")])
def test_a_sea_level_or_climate_the_host_cannot_follow_is_refused_before_the_first_launch(census, monkeypatch, capsys, more, ini, said):
    if ini:
        census.ini.write_bytes(QS_INI.replace(*ini).encode())
    use(census, monkeypatch, CensusRepl(census, census.proc))
    assert go(census, "seed-check", "--seed", "1", *more) == ng.EXIT_USAGE
    assert said in capsys.readouterr().err and launches(census) == [] and calls(census) == []


def test_layer_1_alone_takes_any_climate_and_an_option_mends_the_inis(census, monkeypatch):
    census.ini.write_bytes(QS_INI.replace("CLIMATE_TEMPERATE", "CLIMATE_ARID").encode())
    use(census, monkeypatch, CensusRepl(census, census.proc))
    assert go(census, "seed-check", "--seed", "1", "--rng") == 0 and calls(census, trials=True) == []
    assert go(census, "seed-check", "--seed", "1", "--map", "--climate", "CLIMATE_TEMPERATE") == 0


@pytest.mark.parametrize("more, name", [([], "PerfectWorld2f"), (["--map-option", "0=2"], "Tectonics"), (["--map-option", "0=9"], "PerfectWorld2f")])
def test_a_generator_the_host_cannot_run_is_refused_before_the_first_launch(census, monkeypatch, capsys, more, name):
    codes(census, trial=2)
    use(census, monkeypatch, CensusRepl(census, census.proc))
    assert go(census, "seed-check", "--seed", "1", "--generators-dir", str(census.tmp), *more) == common.EXIT_IO
    err = capsys.readouterr().err
    assert f"cannot run the generator {name} from {census.tmp}" in err and "does not parse under Python 3" in err and "--generators-dir" in err
    (trial,) = calls(census, trials=True)
    assert trial[:4] == ["--profile", name, "--world-size", "0"] and launches(census) == [] and calls(census) == []


def test_a_generator_that_raises_when_it_is_imported_is_refused_before_the_first_launch(census, monkeypatch, capsys):
    codes(census, trial=1)
    use(census, monkeypatch, CensusRepl(census, census.proc))
    assert go(census, "seed-check", "--seed", "1") == common.EXIT_IO
    err = capsys.readouterr().err
    assert "(exit 1): NameError: name 'xrange' is not defined. Name a folder" in err and "Traceback" not in err and launches(census) == []


def test_generators_that_cannot_be_told_are_refused_before_the_first_launch(census, monkeypatch, capsys):
    (census.tmp / "map-scripts" / "mapscripts" / mc.PACKAGE / "strip" / "flexible.py").write_text("raise ImportError('moved')\n")
    use(census, monkeypatch, CensusRepl(census, census.proc))
    assert go(census, "seed-check", "--seed", "1") == common.EXIT_IO
    assert "could not be told: ImportError: moved" in capsys.readouterr().err and launches(census) == []


def test_the_host_options_leave_out_what_the_census_does_not_hold():
    doc = {"generator": {"name": mc.FAKE_INNER}, "options": {"world_size": None}, "starts": [{}, {}, {}]}
    words = mc.generate_words(doc, 1, "o.json", pathlib.Path("g"), None)
    assert words == ["--seed", "1", "--stable", "--out", "o.json", "--generators-dir", "g", "--players", "3"]


@pytest.mark.parametrize("host_code, code", [(1, 1), (2, common.EXIT_IO)])
def test_a_first_layer_that_fails_ends_the_check_with_no_second_launch(census, monkeypatch, capsys, host_code, code):
    codes(census, verify=host_code)
    use(census, monkeypatch, CensusRepl(census, census.proc))
    assert go(census, "seed-check", "--seed", "1") == code
    out = capsys.readouterr().out
    assert f"layer rng FAILED (exit {code})" in out and "not run: map" in out and len(launches(census)) == 1


def test_a_launch_that_fails_ends_the_check_before_the_host_harness(census, monkeypatch, capsys):
    use(census, monkeypatch, CensusRepl(census, census.proc, mode="none"))
    assert go(census, "seed-check", "--seed", "1") == L.EXIT_TIMEOUT
    assert calls(census) == [] and len(launches(census)) == 1 and "layer rng FAILED (exit 6)" in capsys.readouterr().out


@pytest.mark.parametrize("patch, code, made", [({"compare": 1}, 1, 2), ({"compare": 2}, common.EXIT_IO, 2), ({"generate": 2}, common.EXIT_IO, 1)])
def test_the_map_layer_alone_and_its_failures(census, monkeypatch, patch, code, made):
    codes(census, **patch)
    use(census, monkeypatch, CensusRepl(census, census.proc))
    assert go(census, "seed-check", "--seed", "1", "--map") == code
    assert len(calls(census)) == made and len(launches(census)) == 1


def test_a_probe_the_game_did_not_make_is_exit_1_and_not_verified(census, monkeypatch):
    use(census, monkeypatch, CensusRepl(census, census.proc, {"rng_probe": None, "warnings": ["rng probe skipped: no init"]}))
    assert go(census, "seed-check", "--seed", "1", "--rng") == ng.EXIT_FAILED and calls(census) == []


def test_the_map_layer_refuses_what_it_could_not_compare_before_the_first_launch(census, monkeypatch, capsys):
    use(census, monkeypatch, CensusRepl(census, census.proc))
    assert go(census, "seed-check", "--seed", "1", "--size", "64x48") == ng.EXIT_USAGE
    assert go(census, "seed-check", "--seed", "1", "--generators-dir", str(census.tmp / "nowhere")) == common.EXIT_IO
    assert launches(census) == []


def test_the_seed_checks_dry_run_prints_both_launches_and_every_host_command_and_runs_nothing(census, monkeypatch, capsys):
    use(census, monkeypatch, CensusRepl(census, census.proc))
    assert go(census, "seed-check", "--seed", "9", "--dry-run") == 0
    out = capsys.readouterr().out
    assert out.count("DRY RUN") == 2 and "--verify-rng" in out and "--compare" in out and "<options.world_size>" in out and "PASS" not in out
    assert calls(census) == [] and launches(census) == []
    untouched(census)

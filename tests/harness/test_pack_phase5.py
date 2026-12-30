"""The pack phase 5 guided script over fakes: no game, no manager, no real folder. The trimmed, automation-first plan (owner, 2026-12-16):
the plan's profiles, the stages built by the map-script tool (a fake tool), a whole run of every phase against a scripted fake game and a fake
manager status (quickstart new games, loads at launch and through the console, the loader's row pulls, the start-up catalogue, a minimap
capture with no ack, one operator block), the quickstart-not-honoured STOP, the P4b relaunch, a failing check, a copy with no Caveman2Cosmos,
the dry run, `--plan-only` for the GOG copy (no launch), a resume, and the rules that nothing installs and nothing signals the game."""

from __future__ import annotations

import json
import pathlib
import re
import subprocess
import sys

import config
import console_load as CL
import hung_quit as hq
import pack_phase5 as p5
import pack_stages
import pytest
from guided import game as gmod
from guided import quickstart, report
from guided.prompts import AckChannel
from test_pack_spikes import STATUS, Layouts, World, exit_on

REAL_BUILD_PAIR = pack_stages.build_pair      # the autouse fixture replaces it for the runs; the unit test of the builder uses this one
GAME = gmod.Obs(8, 6, 0, 0, 3, 0, "C2C_RapidRotatorEarth")
GEN = "[cmlpack:rapid_rotator] pack rapid_rotator version {v}, target {t}, layout version 1, grid {w} x {h}, preset, {{}}\n"
CAP = "[cmlpack:rapid_rotator] capability latitude-rows/1: present\n"
# The load-only refusal as the stub template really writes it (civ4-map-scripts tools/pack_stub_template.txt `_load_only`, PACK-001 item 9).
P4_REFUSAL = "[cmlpack:rapid_rotator] REFUSED: pack disabled (load-only)\n"
# The refusal lines as the pack really writes them (civ4-map-scripts: targets/requirements.py `latitude_problem` and `minimap_problem`, logged by
# targets/common.py `refuse` as `REFUSED: <message>` under the pack's `[cmlpack:<id>]` prefix), cut after their first sentence.
P6_REFUSAL = ("[cmlpack:rapid_rotator] REFUSED: the latitude module is not running (the loader does not report latitude-rows/1, and this game's DLL has no "
              "getLatitudeBottomRow and getLatitudeTopRow on CyMap). Without it the engine would give Earth the wrong latitudes\n")
P7_REFUSAL = ("[cmlpack:rapid_rotator] REFUSED: the minimap module is not running (no map-rows value) and this map has 220 rows, more than the stock limit "
              "of 204. The game would crash while it sets up the map graphics; choose the Shallow Space height\n")
# P7 as the NEW pack writes it (civ4-map-scripts targets/c2c.py, owner decision 2026-12-16: a getGridSize refusal is carried to
# beforeGeneration), taken from the real body on the repository's fake engine with the stock Duel grid kept (48 x 32): getGridSize logs the
# band and refuses; the engine keeps its stock grid; the row hooks lay it out; beforeGeneration refuses again BEFORE its generation line
# (so none is written); the degraded hooks give the plain map; the later hooks are quiet.
P7_NEW_PACK = ("[cmlpack:rapid_rotator] Earth band 56 x 28 (Duel), Standard space (192 rows)\n" + P7_REFUSAL
               + "[cmlpack:rapid_rotator] the grid 48 x 32 is not a world size and space height combination; laid out by the same rule\n" + P7_REFUSAL
               + "[cmlpack:rapid_rotator] the plot types could not be made (Rapid-rotator Earth cannot make this map: the minimap module is not "
                 "running); the engine gets a plain map instead\n"
               + "[cmlpack:rapid_rotator] PLAIN MAP: every plot is land (the generation was refused, see REFUSED above)\n"
               + "[cmlpack:rapid_rotator] PLAIN MAP: water plots get TERRAIN_OCEAN, land plots TERRAIN_PLAINS\n"
               + "[cmlpack:rapid_rotator] addRivers: the generation was refused (see REFUSED above); the engine's own pass runs\n"
               + "[cmlpack:rapid_rotator] afterGeneration: the generation was refused (see REFUSED above); nothing done\n")
# P7 as the OLD pack wrote it (run 20261216-080818): the refusal at getGridSize, then a whole generation on the engine's stock grid.
P7_OLD_PACK = ("[cmlpack:rapid_rotator] Earth band 56 x 28 (Duel), Standard space (192 rows)\n" + P7_REFUSAL
               + "[cmlpack:rapid_rotator] pack rapid_rotator version 0.1.1, target mod:Caveman2Cosmos, layout version 1, grid 48 x 32, preset, {}\n"
               + "[cmlpack:rapid_rotator] seed words: 1 2 3 4\n[cmlpack:rapid_rotator] summary: grid 48 x 32, Earth rows 2..29\n")
READY = "phase=map-event event=ready origin=new-map\n"
# the adapter's row pulls as the loader really logs them (DEBUG, `log_outcome` in civ4-mod-loader core/pybridge.cpp: the result is a status
# word, never the row; seen in work/runs of 2026-12-09)
ROWS = ("seq=0000000048 2026-12-09T19:26:42.470Z tid=348 DEBUG core module: level=debug module=c2c-latitude mapscript-call fn=getLatitudeBottomRow result=ok\n"
        "seq=0000000049 2026-12-09T19:26:42.470Z tid=348 DEBUG core module: level=debug module=c2c-latitude mapscript-call fn=getLatitudeTopRow result=ok\n")
# what the loader really logs when the save's script is gone (run 20261216-030154, P5: INFO the first time, DEBUG after; no WARN: a missing
# script has no functions, which means the whole grid, logged at DEBUG; FIX-002 l.13, lib/latitude/core.cpp)
NOT_FOUND = ("seq=0000000079 2026-12-16T08:16:23.000Z tid=340 INFO core module: module=c2c-latitude mapscript-call fn=getLatitudeBottomRow "
             "result=not-found reason=no-such-script\n")
# the Dawn of Man screen coming up (stock CvScreensInterface prints `<id> SCREEN TURNED ON`; DAWN_OF_MAN = 2 in CvScreenEnums): the
# player clicked Play Game at the end of the load (run 20261216-080818, P1)
DAWN = "2 SCREEN TURNED ON\n"
# the minimap module's own lines for P1's wide map, as it really writes them (modules/minimap/core/takeover.cpp `attempt` and `drawn_ok`;
# run 20261216-090152, P1-vanilla/logs, seq 71 and 72, before the loader's map-ready line): it took over the create and drew the whole grid
MINIMAP_TAKES_OVER = ("seq=0000000071 2026-12-16T14:03:34.469Z tid=340 INFO core mod: level=info module=minimap create takes over grid={w}x{h} "
                      "scale=8 engine-scale=10 texture=2048x1024 route=direct n=1\n")
MINIMAP_FILL = ("seq=0000000072 2026-12-16T14:03:34.562Z tid=340 INFO core mod: level=info module=minimap fill drawn path=rendered "
                "image={iw}x{ih} rect=0,0-{iw},{ih}\n")
MINIMAP_DREW = MINIMAP_TAKES_OVER.format(w=256, h=128) + MINIMAP_FILL.format(iw=2048, ih=1024)


def regen_log(version: str, seed: str = "19823 25511 18832 24639", took: str = "0.02", earth: int = 471) -> str:
    """The pack's own lines for one regeneration, as the C2C target writes them (run 20261216-030154: P2 l.1495-1655, P3 l.1232-1398):
    the header with its version, the seed words drawn from the map stream, a timing line, and the closing summary."""
    return (GEN.format(v=version, t="mod:Caveman2Cosmos", w=56, h=220) + f"load_module cmlpack_rapid_rotator._pack\n"
            f"[cmlpack:rapid_rotator] seed words: {seed}\n[cmlpack:rapid_rotator] core generation took {took} s\n"
            f"[cmlpack:rapid_rotator] summary: grid 56 x 220, Earth rows 22..49, Earth land {earth} plots\n")


def catalogue(*stems: str) -> str:
    """The game's start-up catalogue lines (PACK-001 F12) for the given map scripts, among some stock ones."""
    return "".join(f"EntryPoint module:{s}\n" for s in ("continents", "pangaea", *(x.lower() for x in stems)))


class PhaseWorld(World):
    """The pack-spikes fake plus a manager status that follows the profile last applied, the stubs the manager places, a console load and its
    epoch, and the loader's lines of a load (the adapter's row pulls, or its WARN when no pack is installed)."""

    def __init__(self, lay, run_dir):
        super().__init__(lay, run_dir)
        self.stubs = (lay.sdocs / "PublicMaps" / "RapidRotatorEarth.py", lay.c2c / "PrivateMaps" / "C2C_RapidRotatorEarth.py")
        self.module_quits = True                  # the automation module ends each C2C game itself
        self.quit_calls: list[str] = []
        self.regen_digests: list[int] = []        # what each regenerateMap leaves as the map digest
        self.saved_digest = self.map_digest
        self.launch_argvs: list[list[str]] = []
        self.game_epoch = 1
        self.load_word = CL.CALLED
        self.console_loads: list[tuple] = []
        self.plan_doc: dict | None = None         # what the fake `civ4-test profile plan` writes
        self.plan_rc = 0
        self.plan_out = "dry run of test-plan-x\n"   # what the fake `civ4-test profile plan` prints
        self.regen_logs: list[str] = []           # the pack's lines each regenerateMap writes to PythonDbg.log

    def popen(self, argv):
        self.launch_argvs.append(argv)
        out = super().popen(argv)
        if "--load-save" in argv and self.running:   # the game loads it by itself at launch
            self.loaded()
        return out

    def loaded(self) -> None:
        self.map_digest = self.saved_digest
        self.console = gmod.Look(gmod.Sight.MAP, GAME)
        self.game_epoch += 1
        self.loader += ROWS if "--pack" in (self.profile or []) else NOT_FOUND

    def console_load(self, save, win, run_dir, work):
        self.console_loads.append((save, win, run_dir, work))
        att = CL.Attempt(self.load_word, "the fake", sent=True, baseline=self.game_epoch)
        if self.load_word == CL.CALLED:
            self.loaded()
        return att

    def epoch(self):
        return self.game_epoch

    def request(self, code, write=False, timeout=30.0, no_budget=False):
        if "saveGame" in code:
            self.saved_digest = self.map_digest
        if "isNetworkMultiPlayer" in code:
            return 0, "network=0\nhotseat=0\npbem=0\n", ""
        if "canRegenerateMap" in code:
            if self.regen_digests:
                self.map_digest = self.regen_digests.pop(0)
            if self.regen_logs:
                self.pydbg += self.regen_logs.pop(0)
            return 0, "result=None\n", ""
        return super().request(code, write=write, timeout=timeout, no_budget=no_budget)

    def quit_module(self, run_dir, say, step):
        self.quit_calls.append(step)
        if self.module_quits:
            self.exit_game()
            return hq.QuitOutcome("module")
        return hq.QuitOutcome("operator", "the module refused the quit (the fake game's module)")

    def run(self, argv):
        if argv[1:3] == ["profile", "plan"]:
            self.profile_calls.append(argv[2:])
            out = pathlib.Path(argv[argv.index("--out") + 1])
            if self.plan_rc == 0 and self.plan_doc is not None:
                (out / "plan-only.json").write_text(json.dumps(self.plan_doc))
            return self.plan_rc, self.plan_out
        if argv[1:3] == ["profile", "status"] and "--json" in argv:
            return 0, json.dumps({"applied": {}, "packs": self.packs()})
        out = super().run(argv)
        if argv[1:3] == ["profile", "apply"] and out[0] == 0:
            for stub in self.stubs:
                if "--pack" in argv:
                    stub.write_text("# stub\n")
                else:
                    stub.unlink(missing_ok=True)
        return out

    def packs(self) -> list[dict]:
        args = self.profile or []
        if "--pack" not in args:
            return []
        spec = args[args.index("--pack") + 1]
        stage = args[args.index("--pack") - 1]
        latitude = "c2c-latitude" in args
        c2c = {"id": "earth_c2c", "name": "C2C_RapidRotatorEarth", "target": "mod:Caveman2Cosmos", "availability": "available" if latitude else "unavailable",
               "reasons": [] if latitude else ["unavailable: needs latitude >= 0.1.0 (no reason is given); latitude is not installed for mod:Caveman2Cosmos"
                                               + (" (bts-latitude applies only to base)" if "bts-latitude" in args else "")],
               "requirements": [{"module": "latitude", "level": "required", "met": latitude}, {"module": "minimap", "level": "conditional", "met": "minimap" in args}]}
        bts = {"id": "earth_bts", "name": "RapidRotatorEarth", "target": "bts", "availability": "available", "reasons": [], "requirements": []}
        return [{"id": "rapid_rotator", "version": "0.1.1" if "/N1/" in stage else "0.1.0", "state": "load-only" if spec.endswith(":load-only") else "enabled",
                 "presence": "installed", "scripts": [bts, c2c]}]


@pytest.fixture
def lay(tmp_path):
    return Layouts(tmp_path)


@pytest.fixture
def world(lay, tmp_path):
    w = PhaseWorld(lay, tmp_path / "run")
    w.hook_text = "w=8\nh=6\nnopt=2\nopts=0,1\nopt=1\nlat0=-60\nlat3=0\nlat5=60\n"
    return w


REAL_SAVE_COPY_DIR = config.save_copy_dir   # the module's own function, before the autouse fixture below replaces it


@pytest.fixture(autouse=True)
def fake_stages(monkeypatch, tmp_path):
    """The map-script tool is a program of another repository: the stage builder is replaced by one that names the folders and versions. The
    save-copy folder is a fresh one under the test's folder (the machine's own local.ini is never read)."""
    monkeypatch.setattr(config, "save_copy_dir", lambda explicit=None: tmp_path / "savecopies")

    def build(repo, pack_id, work, run=None):
        return work / "N" / pack_id, "0.1.0", work / "N1" / pack_id, "0.1.1"
    monkeypatch.setattr(pack_stages, "build_pair", build)


@pytest.fixture(autouse=True)
def maps_repo(tmp_path):
    """The map-script checkout the runs name (`tmp/maps`): the folder the preflight resolves (its tools/stage_pack.py and the pack's definition)."""
    (tmp_path / "maps" / "tools").mkdir(parents=True)
    (tmp_path / "maps" / "packs").mkdir()
    (tmp_path / "maps" / "tools" / "stage_pack.py").write_text("# the tool\n")
    (tmp_path / "maps" / "packs" / "rapid_rotator.json").write_text("{}\n")
    return tmp_path / "maps"


def args_of(tmp, *extra):
    return ["--spikes-dir", str(tmp / "spikes"), "--ack-dir", str(tmp / "run"), "--poll", "0.5", "--settle", "0", "--ready-wait", "0",
            "--menu-timeout", "20", "--quickstart-timeout", "60", "--run-dir", str(tmp / "run"), *extra]


def run_main(world, lay, tmp, *extra, resume=False):
    return p5.main(args_of(tmp, *extra) + (["--resume"] if resume else []), env=world, layout=lay.layout, repo=tmp / "maps")


def results(tmp) -> dict:
    return {a["id"]: a for a in json.loads((tmp / "run" / "results.json").read_text())["answers"]}


def lines(*text: str):
    def act(w):
        w.pydbg += "".join(text)
    return act


def script_everything(world, tmp):
    """The game's side of every phase: what each quickstart makes or refuses, the start-up catalogue of each launch, and P1's Exit Game."""
    world.regen_digests = [5001, 5001]       # the regeneration of P2 (pack N) and of P3 (pack N+1) leave the same map
    world.regen_logs = [regen_log("0.1.0"), regen_log("0.1.1", took="0.03")]   # the same seed words and the same pack output
    c2c_in, vanilla_in = catalogue("C2C_RapidRotatorEarth"), catalogue("RapidRotatorEarth")
    world.boot_lines.update({"P2-c2c": c2c_in, "P3-update": c2c_in, "P4-load-only": c2c_in, "P4b-load-only": c2c_in, "P5-remove": catalogue(),
                             "P6-dep-out": c2c_in, "P7-minimap-out": c2c_in, "P1-vanilla": vanilla_in})

    def p2_gen(w):
        w.pydbg += GEN.format(v="0.1.0", t="mod:Caveman2Cosmos", w=56, h=220) + CAP
        w.console = gmod.Look(gmod.Sight.MAP, GAME)
    world.on("STEP P2.new", p2_gen)

    def p4_refused(w):                       # refused: the game comes up on a plain map (a game context the console can load in)
        w.pydbg += P4_REFUSAL
        w.map_digest = 777
        w.console = gmod.Look(gmod.Sight.MAP, GAME)
    world.on("STEP P4.new", p4_refused)
    # The C2C target writes its generation line first and only then checks the capabilities (civ4-map-scripts targets/c2c.py
    # `before_generation`: the line, `requirements.log_decisions`, then `latitude_problem` and `minimap_problem` refuse): a refused
    # generation carries that header line before its REFUSED line.
    world.on("STEP P6.new", lines(GEN.format(v="0.1.1", t="mod:Caveman2Cosmos", w=56, h=220), P6_REFUSAL))
    def p7_refused(w):                       # the new pack: refused at getGridSize and again at beforeGeneration; the plain map comes up
        w.pydbg += P7_NEW_PACK
        w.console = gmod.Look(gmod.Sight.MAP, GAME)
    world.on("STEP P7.new", p7_refused)

    def p1_gen(w):
        w.pydbg += GEN.format(v="0.1.0", t="bts", w=256, h=128)
        w.loader += MINIMAP_DREW + READY
    world.on("STEP P1.new", p1_gen)

    def play_game(w):                        # the operator clicks Play Game on the loading screen: the game is entered
        w.pydbg += DAWN
        w.screen = "the game, its minimap"
    world.on("(step P1.minimap)", play_game)
    exit_on(world, "(step P1-vanilla.exit)")


def operator_blocks(said: list[str]) -> list[str]:
    """The step id of each `>>> OPERATOR (step X)` header printed, in order."""
    return re.findall(r">>> OPERATOR \(step ([^)]+)\)", "\n".join(said))


def nothing_started(world, tmp):
    return not world.profile_calls and not world.popen_calls and not (tmp / "run").exists()


def dry(tmp, lay, repo, *extra):
    return p5.main(["--dry-run", "--ack-dir", str(tmp / "run"), "--spikes-dir", str(tmp / "spikes"), *extra], layout=lay.layout, repo=repo)


# ------------------------------------------------------------------------------------------------ the plan

def _modules(profile):
    return [profile[i + 1] for i, a in enumerate(profile) if a == "--module"]


def test_each_phase_profile_carries_the_latitude_module_of_the_game_it_launches_and_never_the_other(tmp_path):
    """Run 20261216-030154 stopped at P2: the manager refuses (`module-not-for-this-mod`) a C2C launch whose profile lists bts-latitude."""
    plan = p5.Plan("steam", "rapid_rotator", tmp_path / "N" / "rapid_rotator", tmp_path / "N1" / "rapid_rotator")
    mods = {ph.code: _modules(plan.profile(ph)) for ph in p5.PHASES}
    for ph in p5.PHASES:
        if ph.mod:
            assert "bts-latitude" not in mods[ph.code], ph.code
        else:
            assert "c2c-latitude" not in mods[ph.code] and "bts-latitude" in mods[ph.code], ph.code
        assert "automation@automation" in mods[ph.code], ph.code
    assert mods["P6"] == ["minimap", "automation@automation"]                      # the dependency (c2c-latitude) is the deliberate removal
    assert mods["P7"] == ["c2c-latitude", "automation@automation"]                 # the minimap is the deliberate removal
    for code in ("P2", "P3", "P4", "P5"):
        assert mods[code] == ["minimap", "c2c-latitude", "automation@automation"], code
    assert mods["P1"] == ["minimap", "bts-latitude", "automation@automation"]


def test_the_profiles_of_each_phase_list_the_loader_the_modules_and_the_pack_stage_the_manager_places(tmp_path):
    plan = p5.Plan("steam", "rapid_rotator", tmp_path / "N" / "rapid_rotator", tmp_path / "N1" / "rapid_rotator")
    by = {ph.code: plan.profile(ph) for ph in p5.PHASES}
    n, n1, lo, none, dep, mini = by["P2"], by["P3"], by["P4"], by["P5"], by["P6"], by["P7"]
    assert n[:7] == ("--stage", "loader", "--stage", "play", "--stage", "automation", "--loader") and n.count("--module") == 3
    assert "--stage" in n and str(plan.stage_n) in n and n[-2:] == ("--pack", "rapid_rotator")
    assert str(plan.stage_n1) in n1 and str(plan.stage_n) not in n1
    assert lo[-2:] == ("--pack", "rapid_rotator:load-only")
    assert "--pack" not in none and "--stage" in none and not any(str(tmp_path) in a for a in none)   # no pack stage: the manager removes the pack
    assert "c2c-latitude" not in dep and "minimap" in dep and "minimap" not in mini and "c2c-latitude" in mini
    assert all("automation@automation" in prof and ("--stage", "automation") == prof[4:6] for prof in (n, n1, lo, none, dep, mini))
    assert not any(a in ("--install", "--copy", "--adopt") for a in n)   # the harness names stages and packs; civ4ml-manager places them
    assert plan.pack_only() == ("--stage", str(plan.stage_n), "--pack", "rapid_rotator")


def test_the_phases_run_in_the_trimmed_order_and_every_new_game_but_the_loads_is_a_quickstart():
    assert p5.PHASE_IDS == ("P2", "P3", "P4", "P5", "P6", "P7", "P1")
    by = {ph.code: ph for ph in p5.PHASES}
    assert by["P2"].quickstart == ("C2C_RapidRotatorEarth", "WORLDSIZE_DUEL")       # named directly: no wrapper, so the save keeps the script's name
    assert by["P1"].quickstart == ("RapidRotatorEarth", "WORLDSIZE_HUGE")
    assert by["P3"].load and by["P5"].load and by["P3"].quickstart is None and by["P5"].quickstart is None
    assert all(by[c].quickstart for c in ("P4", "P6", "P7"))


def test_stages_are_built_by_the_map_script_tool_run_as_a_program_and_the_next_version_differs_only_in_its_number(tmp_path):
    repo = tmp_path / "maps"
    (repo / "packs").mkdir(parents=True, exist_ok=True)
    (repo / "packs" / "p.json").write_text(json.dumps({"format": 1, "id": "p", "version": "1.2.9", "load_contracts": [1]}))
    calls = []

    def fake_run(argv, **kw):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, "", "")
    out_n, v, out_n1, v1 = REAL_BUILD_PAIR(repo, "p", tmp_path / "w", run=fake_run)
    assert (v, v1) == ("1.2.9", "1.2.10") and out_n == tmp_path / "w" / "N" / "p" and out_n1 == tmp_path / "w" / "N1" / "p"
    assert [c[2].endswith("stage_pack.py") for c in calls] == [True] * 4 and sum("--verify" in c for c in calls) == 2   # build, verify, build, verify
    assert all(c[:2] == [sys.executable, "-I"] for c in calls)
    d1 = json.loads((tmp_path / "w" / "definitions" / "p-1.2.10.json").read_text())
    assert d1["version"] == "1.2.10" and d1["load_contracts"] == [1] and d1["id"] == "p"
    with pytest.raises(pack_stages.StageError, match="not a semantic version"):
        pack_stages.bump_patch("one")
    with pytest.raises(pack_stages.StageError, match="exited 2"):
        REAL_BUILD_PAIR(repo, "p", tmp_path / "w2", run=lambda argv, **kw: subprocess.CompletedProcess(argv, 2, "refused: x", ""))


# ------------------------------------------------------------------------------------------------ the dry run

def test_the_dry_run_shows_one_operator_block_p1s_exit_game_and_takes_no_ack(lay, tmp_path, capsys):
    assert dry(tmp_path, lay, tmp_path / "maps") == 0
    out = capsys.readouterr().out
    assert operator_blocks(out.splitlines()) == ["P1.minimap", "P1-vanilla.exit"]   # P1's two touches: Play Game, then Exit Game
    assert "session ack" not in out and "Load Game" not in out and "Custom Game" not in out
    order = [m.group(1) for m in re.finditer(r"^== phase (P\d)", out, re.M)]
    assert order == ["P0", "P2", "P3", "P4", "P5", "P6", "P7", "P1", "P9"]
    for gone in ("P1.wide256", "P5.menu", "P7.compact", "P8", ".list", "minimap.ack"):
        assert gone not in out, gone
    assert "GAME.Map=C2C_RapidRotatorEarth" in out and "GAME.Map=RapidRotatorEarth" in out and "GAME.WorldSize=WORLDSIZE_HUGE" in out
    assert "--load-save <cmlp5-steam-c2c>" in out and "P4b.load" in out


def test_the_operator_start_shows_a_custom_game_block_per_new_game_and_still_takes_no_ack(lay, tmp_path, capsys):
    assert dry(tmp_path, lay, tmp_path / "maps", "--start", "operator") == 0
    out = capsys.readouterr().out
    assert "GAME.Map=" not in out and "the operator's Custom Game block (--start operator" in out and "session ack" not in out
    assert f"up to {p5.OPERATOR_START_LIMIT / 60:.0f} min" in out                    # the block is bounded, and the dry run says so


def test_the_gog_copy_is_refused_without_plan_only_before_anything_starts(lay, world, tmp_path, capsys):
    assert run_main(world, lay, tmp_path, "--target", "gog") == 2
    assert "--plan-only" in capsys.readouterr().err and nothing_started(world, tmp_path)
    assert dry(tmp_path, lay, tmp_path / "maps", "--target", "gog") == 2


# ------------------------------------------------------------------------------------------------ a whole run

def test_every_phase_runs_on_its_own_profile_and_each_check_is_an_answer_with_a_verdict_and_a_label(lay, world, tmp_path):
    script_everything(world, tmp_path)
    assert run_main(world, lay, tmp_path) == 0, "\n".join(world.said[-30:])
    r = results(tmp_path)
    for qid in ("P2.new.started", "P2.new.result", "P2.new.reads", "P2.save", "P2.regen.map", "P2.catalogue.c2c", "P2.catalogue.vanilla",
                "P3.load.load", "P3.load.reads", "P3.load.row-pulls", "P3.regen.map", "P3.regen.pack", "P2.regen.pack", "P4.new.result", "P4.load.load", "P4.load.row-pulls",
                "P4.catalogue.c2c", "P5.load.load", "P5.catalogue.c2c", "P5.catalogue.vanilla", "P6.new.result", "P7.new.result",
                "P1.new.result", "P1.minimap.drawn", "P1.catalogue.vanilla", "P1.catalogue.c2c", "P1.status.stub-files", "P5.status.stub-files"):
        assert qid in r, qid
        assert re.match(r"(PASS|OBSERVED)\b", r[qid]["answer"]), (qid, r[qid]["answer"])
    assert r["P1.new.started"]["label"] == "log" and r["P2.new.started"]["label"] == "console"
    assert r["P2.catalogue.c2c"]["label"] == "log+inferred" and "20261216-005715" in r["P2.catalogue.c2c"]["evidence"]
    assert "0.1.1" in r["P3.load.row-pulls"]["answer"] and "[inferred]" in r["P3.load.row-pulls"]["answer"]
    assert r["P5.status.manager"]["answer"].startswith("PASS")
    assert "engine calls no map-script hook" in r["P3.load.reads"]["question"]
    assert r["P1.minimap"]["label"] == "screenshot" and "P1-vanilla-minimap" in world.shots
    assert "P4b.load" not in "\n".join(s for s in world.said if s.startswith("STEP"))      # loaded in P4's own launch
    assert world.console_loads and world.console_loads[0][0].name == "cmlp5-steam-c2c.CivBeyondSwordSave"
    record = json.loads((tmp_path / "run" / "spike-saves" / "cmlp5-steam-c2c.json").read_text())
    assert record["map_script"] == "C2C_RapidRotatorEarth"                          # the run save the console load accepts
    assert operator_blocks(world.said) == ["P1.minimap", "P1-vanilla.exit"]
    assert not any("session ack" in s for s in world.said)
    assert world.quit_calls == ["P2-c2c.exit", "P3-update.exit", "P4-load-only.exit", "P5-remove.exit", "P6-dep-out.exit", "P7-minimap-out.exit"]
    applies = [c for c in world.profile_calls if c[0] == "apply"]
    assert len(applies) == 7 and world.profile is None                                # one profile per phase; the run ended with the restore
    state = json.loads((tmp_path / "run" / "state.json").read_text())["data"]
    assert state["saves_made"] == [] and not (lay.sdocs / "Saves" / "single" / "cmlp5-steam-c2c.CivBeyondSwordSave").exists()


def test_each_new_game_is_a_quickstart_on_the_launch_and_each_load_is_at_launch(lay, world, tmp_path):
    script_everything(world, tmp_path)
    assert run_main(world, lay, tmp_path) == 0
    by_map = [next((a for a in argv if a.startswith("GAME.Map=")), None) for argv in world.launch_argvs]
    loads = ["--load-save" in argv for argv in world.launch_argvs]
    assert by_map == ["GAME.Map=C2C_RapidRotatorEarth", None, "GAME.Map=C2C_RapidRotatorEarth", None, "GAME.Map=C2C_RapidRotatorEarth",
                      "GAME.Map=C2C_RapidRotatorEarth", "GAME.Map=RapidRotatorEarth"]
    assert loads == [False, True, False, True, False, False, False]
    assert all("CONFIG.quickstart=1" in argv for argv, m in zip(world.launch_argvs, by_map) if m)
    assert "GAME.WorldSize=WORLDSIZE_HUGE" in world.launch_argvs[-1] and "GAME.WorldSize=WORLDSIZE_DUEL" in world.launch_argvs[0]


def test_a_quickstart_left_at_the_main_menu_is_a_stop_and_never_an_operator_block(lay, world, tmp_path):
    world.on("STEP P2.new", lambda w: setattr(w, "console", gmod.Look(gmod.Sight.MENU)))
    rc = run_main(world, lay, tmp_path, "--only", "P2")
    assert rc == quickstart.EXIT_NOT_HONOURED == 16
    text = "\n".join(world.said)
    assert quickstart.NOT_HONOURED in text and "--start operator" in text and not operator_blocks(world.said)
    assert "the run is left resumable" in text and world.profile is not None          # nothing torn down: the owner decides


def test_a_resume_with_start_operator_after_a_not_honoured_stop_shows_the_custom_game_block(lay, world, tmp_path):
    """The STOP's NEXT line tells the owner to choose `--start operator` and `--resume`: the resume takes the start the owner names, not the
    one the state recorded (a resume that names none keeps the recorded one)."""
    world.on("STEP P2.new", lambda w: setattr(w, "console", gmod.Look(gmod.Sight.MENU)))
    assert run_main(world, lay, tmp_path, "--only", "P2") == 16
    world.hooks.clear()
    world.said.clear()
    world.boot_lines.update({"P2-c2c": catalogue("C2C_RapidRotatorEarth")})
    world.regen_digests = [5001]

    def custom_game(w):   # the operator's Custom Game block is up: the operator starts the game
        w.pydbg += GEN.format(v="0.1.0", t="mod:Caveman2Cosmos", w=56, h=220)
        w.console = gmod.Look(gmod.Sight.MAP, GAME)
    world.on("(step P2.new)", custom_game)
    rc = run_main(world, lay, tmp_path, "--only", "P2", "--start", "operator", resume=True)
    assert "P2.new" in operator_blocks(world.said), "\n".join(world.said[-30:])
    assert rc == 0 and json.loads((tmp_path / "run" / "state.json").read_text())["data"]["start"] == "operator"


def test_the_operator_start_custom_game_block_is_bounded_and_ends_in_a_resumable_stop_with_the_game_left_up(lay, world, tmp_path):
    """Owner decision 2026-12-16 ("add a time limit"): every operator block is bounded, the `--start operator` Custom Game block too. With
    nobody starting the game it STOPs after OPERATOR_START_LIMIT with the game running (never signalled); the resume shows the block again
    on the same launch (no relaunch) and a game started meanwhile is detected at once."""
    script_everything(world, tmp_path)
    world.hooks = [h for h in world.hooks if h[0] != "STEP P2.new"]               # nobody starts the game
    t0 = {}
    world.on("(step P2.new)", lambda w: t0.setdefault("at", w.clock))
    rc = run_main(world, lay, tmp_path, "--only", "P2", "--start", "operator")
    assert rc == report.EXIT_STOP and world.running, "\n".join(world.said[-20:])
    assert "P2.new" in operator_blocks(world.said)
    assert p5.OPERATOR_START_LIMIT - 5 <= world.clock - t0["at"] < p5.OPERATOR_START_LIMIT + 200
    stop = next(s for s in world.said if s.startswith("STOP:"))
    assert f"{p5.OPERATOR_START_LIMIT / 60:.0f} min" in stop and "left running" in stop
    assert "--resume" in next(s for s in world.said if s.startswith("NEXT:"))
    assert any(f"{p5.OPERATOR_START_LIMIT / 60:.0f} min" in s for s in world.said if "Custom Game" in s)   # the block states its limit
    launches = len(world.popen_calls)
    world.hooks.clear()

    def started_meanwhile(w):
        w.pydbg += GEN.format(v="0.1.0", t="mod:Caveman2Cosmos", w=56, h=220) + CAP
        w.console = gmod.Look(gmod.Sight.MAP, GAME)
    started_meanwhile(world)
    assert run_main(world, lay, tmp_path, "--only", "P2", resume=True) == 0, "\n".join(world.said[-20:])
    assert len(world.popen_calls) == launches and results(tmp_path)["P2.new.result"]["answer"].startswith("PASS")


def test_a_quickstart_that_shows_nothing_is_not_honoured_either(lay, world, tmp_path):
    assert run_main(world, lay, tmp_path, "--only", "P2") == 16
    assert "Custom Game" not in "\n".join(world.said)


def test_the_unmodded_game_is_detected_from_the_logs_only_with_the_loaders_ready_line(lay, world, tmp_path):
    script_everything(world, tmp_path)
    world.hooks = [h for h in world.hooks if h[0] != "STEP P1.new"]
    world.on("STEP P1.new", lines(GEN.format(v="0.1.0", t="bts", w=256, h=128)))   # the generation line, but no map-ready line yet
    world.on("STEP P1.new", lambda w: None)
    rc = run_main(world, lay, tmp_path, "--only", "P1")
    assert rc == 16                                                                  # the generation line alone is not a game
    world2 = PhaseWorld(lay, tmp_path / "run2")
    script_everything(world2, tmp_path)
    assert p5.main(args_of(tmp_path, "--only", "P1")[:-2] + ["--run-dir", str(tmp_path / "run2")], env=world2, layout=lay.layout, repo=tmp_path / "maps") == 0
    r = {a["id"]: a for a in json.loads((tmp_path / "run2" / "results.json").read_text())["answers"]}
    assert r["P1.new.result"]["answer"].startswith("PASS") and "256 x 128" in r["P1.new.result"]["answer"]


def test_a_refused_quickstart_with_no_game_context_moves_the_load_to_a_second_launch(lay, world, tmp_path):
    script_everything(world, tmp_path)
    world.hooks = [h for h in world.hooks if h[0] != "STEP P4.new"]
    world.on("STEP P4.new", lines(P4_REFUSAL))                                      # refused, and the game stays out of a game context
    assert run_main(world, lay, tmp_path, "--only", "P2,P4") == 0, "\n".join(world.said[-20:])
    r = results(tmp_path)
    assert r["P4.load.route"]["answer"].startswith("OBSERVED") and r["P4.load.load"]["answer"].startswith("PASS")
    assert "--load-save" in world.launch_argvs[-1] and not world.console_loads
    assert any(s.startswith("STEP P4b-load-only.launch") for s in world.said)


def test_a_console_load_refused_for_the_kind_of_game_is_a_stop(lay, world, tmp_path):
    script_everything(world, tmp_path)
    world.load_word = CL.GATE_KIND
    assert run_main(world, lay, tmp_path, "--only", "P2,P4") == report.EXIT_STOP
    assert any("console load was refused (gate-kind)" in s for s in world.said) and not operator_blocks(world.said)


def test_a_console_load_that_never_loads_is_a_fail(lay, world, tmp_path):
    script_everything(world, tmp_path)
    world.console_load = lambda save, win, run_dir, work: CL.Attempt(CL.CALLED, "", True, world.game_epoch)   # the call returns; no load follows
    assert run_main(world, lay, tmp_path, "--only", "P2,P4") == 0
    assert results(tmp_path)["P4.load.load"]["answer"].startswith("FAIL")


# ------------------------------------------------------------------------------------------------ checks that do not hold

def test_a_load_only_pack_that_generates_is_a_fail_at_p4(lay, world, tmp_path):
    script_everything(world, tmp_path)
    world.hooks = [h for h in world.hooks if h[0] != "STEP P4.new"]

    def gen(w):
        w.pydbg += GEN.format(v="0.1.1", t="mod:Caveman2Cosmos", w=56, h=220)
        w.console = gmod.Look(gmod.Sight.MAP, GAME)
    world.on("STEP P4.new", gen)
    assert run_main(world, lay, tmp_path, "--only", "P2,P4") == 0
    assert results(tmp_path)["P4.new.result"]["answer"].startswith("FAIL")


def test_a_refusal_that_does_not_name_the_missing_capability_is_not_a_pass(lay, world, tmp_path):
    script_everything(world, tmp_path)
    world.hooks = [h for h in world.hooks if h[0] != "STEP P6.new"]
    world.on("STEP P6.new", lines("[cmlpack:rapid_rotator] REFUSED: something else\n"))
    assert run_main(world, lay, tmp_path, "--only", "P6") == 0
    a = results(tmp_path)["P6.new.result"]["answer"]
    assert a.startswith("FAIL") and "none names `latitude`" in a


def test_a_refusal_after_the_generation_header_line_is_a_refusal_and_a_later_generation_is_not(lay, world, tmp_path):
    """The real C2C target logs `pack ... grid W x H` and then refuses (latitude, minimap): that header is no map made. A generation line
    AFTER the refusal is a second generation that went through, so it stays a FAIL."""
    script_everything(world, tmp_path)
    world.hooks = [h for h in world.hooks if h[0] != "STEP P6.new"]
    header = GEN.format(v="0.1.1", t="mod:Caveman2Cosmos", w=56, h=220)
    world.on("STEP P6.new", lines(header, P6_REFUSAL, header))
    assert run_main(world, lay, tmp_path, "--only", "P6,P7") == 0
    r = results(tmp_path)
    assert r["P7.new.result"]["answer"].startswith("PASS"), r["P7.new.result"]["answer"]
    assert r["P6.new.result"]["answer"].startswith("FAIL"), r["P6.new.result"]["answer"]


@pytest.mark.parametrize("log,want", [(P7_NEW_PACK, "PASS"), (P7_OLD_PACK, "FAIL")])
def test_p7_is_judged_on_the_packs_real_line_order_the_new_pack_passes_and_the_old_one_fails(lay, world, tmp_path, log, want):
    """Owner decision 2026-12-16: the new pack carries the getGridSize refusal to beforeGeneration, which refuses before its generation line:
    refused naming the minimap, no map made, a PASS. The old pack made a map on the engine's stock grid after the refusal: a FAIL."""
    script_everything(world, tmp_path)
    world.hooks = [h for h in world.hooks if h[0] != "STEP P7.new"]

    def gen(w):
        w.pydbg += log
        w.console = gmod.Look(gmod.Sight.MAP, GAME)
    world.on("STEP P7.new", gen)
    assert run_main(world, lay, tmp_path, "--only", "P7") == 0
    a = results(tmp_path)["P7.new.result"]["answer"]
    assert a.startswith(want), a
    assert "minimap module is not running" in a
    if want == "PASS":
        assert "; but" not in a and "grid 48 x 32" not in a                         # no map made after the refusal
    else:
        assert "; but 1 generation line(s)" in a and "grid 48 x 32" in a


@pytest.mark.parametrize("rows,want", [(200, "PASS"), (220, "FAIL")])
def test_p7_passes_a_clamped_map_and_fails_one_made_as_asked(lay, world, tmp_path, rows, want):
    script_everything(world, tmp_path)
    world.hooks = [h for h in world.hooks if h[0] != "STEP P7.new"]

    def gen(w):
        w.pydbg += GEN.format(v="0.1.1", t="mod:Caveman2Cosmos", w=56, h=rows)
        w.console = gmod.Look(gmod.Sight.MAP, GAME)
    world.on("STEP P7.new", gen)
    assert run_main(world, lay, tmp_path, "--only", "P7") == 0
    assert results(tmp_path)["P7.new.result"]["answer"].startswith(want)


def test_a_catalogue_that_misses_or_wrongly_holds_an_entry_is_a_fail_and_a_stub_with_getmodpath_is_never_a_pass(lay, world, tmp_path):
    script_everything(world, tmp_path)
    world.boot_lines["P2-c2c"] = catalogue("RapidRotatorEarth")                     # the vanilla entry, not the C2C one
    assert run_main(world, lay, tmp_path, "--only", "P2") == 0
    r = results(tmp_path)
    assert r["P2.catalogue.c2c"]["answer"].startswith("FAIL") and r["P2.catalogue.vanilla"]["answer"].startswith("FAIL")


def test_a_load_launch_whose_save_is_gone_is_a_stop_before_the_game_is_launched(lay, world, tmp_path):
    """A launch that is to load the save of P2 never starts without it: a plain C2C launch would sit at the cold main menu, where the console
    is silent and the module's quit cannot be staged, so only the operator could end it (an unattended run would wait there)."""
    script_everything(world, tmp_path)
    save = lay.sdocs / "Saves" / "single" / "cmlp5-steam-c2c.CivBeyondSwordSave"
    world.on("P2-c2c.exit: PLANNED QUIT", lambda w: save.unlink())
    rc = run_main(world, lay, tmp_path, "--only", "P2,P3")
    assert rc == report.EXIT_STOP, "\n".join(world.said[-20:])
    assert len(world.launch_argvs) == 1 and any("cmlp5-steam-c2c" in s and "P3-update" in s for s in world.said if s.startswith("STOP"))
    assert any("the run is left resumable" in s for s in world.said)


def test_a_load_at_launch_the_console_never_shows_is_undecided_with_no_operator_fallback(lay, world, tmp_path):
    script_everything(world, tmp_path)
    real = world.loaded
    world.loaded = lambda: None
    assert run_main(world, lay, tmp_path, "--only", "P2,P3", "--quickstart-timeout", "60") == 0
    world.loaded = real
    r = results(tmp_path)
    assert r["P3.load.load"]["answer"].startswith("UNDECIDED") and not operator_blocks(world.said)
    assert r["P3.regen.pack"]["answer"].startswith("BLOCKED")


def test_the_load_phases_are_blocked_without_the_save_of_p2(lay, world, tmp_path):
    script_everything(world, tmp_path)
    assert run_main(world, lay, tmp_path, "--only", "P3,P5") == 0
    assert world.popen_calls == [] and any(s.startswith("SKIPPED P3-update.launch") and "no save" in s for s in world.said)


def test_a_copy_with_no_caveman2cosmos_runs_the_vanilla_phase_and_blocks_the_rest(lay, world, tmp_path):
    script_everything(world, tmp_path)
    assert run_main(world, lay, tmp_path, "--skip-c2c") == 0
    r = results(tmp_path)
    assert all(r[f"{c}.phase"]["answer"].startswith("BLOCKED") for c in ("P2", "P3", "P4", "P5", "P6", "P7"))
    assert r["P1.new.result"]["answer"].startswith("PASS")


# ------------------------------------------------------------------------------------------------ --plan-only (the GOG copy, no launch)

def gog_plan(tmp, c2c=True) -> dict:
    game = tmp / "gogexe"
    if c2c:
        (game / "Mods" / "Caveman2Cosmos").mkdir(parents=True, exist_ok=True)
    acts = [{"kind": "create", "root": "game-folder", "target": "civ4ml/packs/rapid_rotator/targets/common.py", "why": "pack"},
            {"kind": "create", "root": "prefix", "target": "drive_c/users/u/Documents/My Games/Beyond the Sword/PublicMaps/RapidRotatorEarth.py", "why": "stub"}]
    if c2c:
        acts.append({"kind": "create", "root": "game-folder", "target": "Mods/Caveman2Cosmos/PrivateMaps/C2C_RapidRotatorEarth.py", "why": "stub"})
    return {"outcome": "dry-run", "plan": {"roots": {"game-folder": str(game), "prefix": str(tmp / "prefix")}, "actions": acts}}


def plan_main(world, tmp, *extra):
    return p5.main(["--target", "gog", "--plan-only", "--spikes-dir", str(tmp / "spikes"), "--run-dir", str(tmp / "run"), *extra], env=world, repo=tmp / "maps")


def test_plan_only_reads_the_managers_plan_checks_the_three_paths_and_launches_nothing(world, tmp_path):
    world.plan_doc = gog_plan(tmp_path)
    assert plan_main(world, tmp_path) == 0
    r = results(tmp_path)
    for qid in ("G1.vanilla-stub", "G1.c2c-stub", "G1.body", "G1.outcome"):
        assert r[qid]["answer"].startswith("PASS"), (qid, r[qid]["answer"])
    assert world.popen_calls == [] and [c[0] for c in world.profile_calls] == ["plan"]
    plan_call = world.profile_calls[0]
    assert plan_call[plan_call.index("--target") + 1] == "gog" and "--yes" not in plan_call and "--pack" in plan_call


def test_plan_only_with_no_caveman2cosmos_observes_the_absent_c2c_stub_and_fails_a_missing_vanilla_stub(world, tmp_path):
    doc = gog_plan(tmp_path, c2c=False)
    doc["plan"]["actions"] = [a for a in doc["plan"]["actions"] if a["root"] != "prefix"]
    world.plan_doc = doc
    assert plan_main(world, tmp_path) == 1
    r = results(tmp_path)
    assert r["G1.c2c-stub"]["answer"].startswith("OBSERVED") and r["G1.vanilla-stub"]["answer"].startswith("FAIL")


def test_plan_only_stops_when_the_manager_gives_no_plan(world, tmp_path):
    world.plan_rc = 3
    assert plan_main(world, tmp_path) == report.EXIT_STOP and world.popen_calls == []
    a = results(tmp_path)["G1.plan"]["answer"]
    assert a.startswith("BLOCKED") and "dry run of test-plan-x" in a       # the manager's own words (a refusal such as stub-name-taken) are kept


# ------------------------------------------------------------------------------------------------ the run's rules

def test_a_launch_anyway_the_owner_named_is_passed_to_every_apply_and_never_otherwise(lay, world, tmp_path):
    script_everything(world, tmp_path)
    assert run_main(world, lay, tmp_path, "--launch-anyway", "--only", "P1", "--skip-c2c") == 0
    assert all("--launch-anyway" in c for c in world.profile_calls if c[0] == "apply")


def test_write_mode_off_stops_before_anything_is_applied(lay, world, tmp_path, monkeypatch):
    import test_pack_spikes as tps
    monkeypatch.setattr(tps, "STATUS", STATUS.replace("ENABLE_WRITE: True", "ENABLE_WRITE: False"))
    assert run_main(world, lay, tmp_path) == report.EXIT_STOP
    assert world.profile_calls == [] and world.popen_calls == []


def test_a_refused_profile_apply_is_a_stop_before_the_launch_and_the_run_stays_resumable(lay, world, tmp_path):
    world.apply_rc = 1
    assert run_main(world, lay, tmp_path, "--only", "P1") == report.EXIT_STOP
    assert world.popen_calls == [] and any("profile apply" in s and "refused" in s for s in world.said)
    assert any("--resume" in s and "--cleanup" in s for s in world.said)


def test_a_stage_that_cannot_be_built_is_a_stop_naming_the_tool(lay, world, tmp_path, monkeypatch):
    def boom(repo, pack_id, work, run=None):
        raise pack_stages.StageError("`stage_pack.py x` exited 2: refused: a compiled file")
    monkeypatch.setattr(pack_stages, "build_pair", boom)
    assert run_main(world, lay, tmp_path, "--only", "P1") == report.EXIT_STOP
    assert world.popen_calls == [] and any("the pack stages could not be built" in s for s in world.said)


def test_the_run_never_overwrites_a_save_that_was_there_before(lay, world, tmp_path):
    mine = lay.sdocs / "Saves" / "single" / "cmlp5-steam-c2c.CivBeyondSwordSave"
    mine.write_bytes(b"the owner's")
    script_everything(world, tmp_path)
    assert run_main(world, lay, tmp_path, "--only", "P2") != 0
    assert mine.read_bytes() == b"the owner's"


def test_a_resume_after_a_stop_keeps_the_versions_and_does_not_build_the_stages_again(lay, world, tmp_path, monkeypatch):
    built = []

    def build(repo, pack_id, work, run=None):
        built.append(1)
        return work / "N" / pack_id, "0.1.0", work / "N1" / pack_id, "0.1.1"
    monkeypatch.setattr(pack_stages, "build_pair", build)
    world.on("STEP P1-vanilla.status", lambda w: w.exit_game())
    assert run_main(world, lay, tmp_path, "--only", "P1") != 0
    assert built == [1] and (tmp_path / "run" / "state.json").is_file() and world.profile is not None
    world.hooks.clear()
    script_everything(world, tmp_path)
    assert run_main(world, lay, tmp_path, "--only", "P1", resume=True) == 0, "\n".join(world.said[-20:])
    assert built == [1] and world.profile is None


def test_nothing_in_the_script_installs_or_signals_or_turns_on_write_mode(lay, world, tmp_path):
    script_everything(world, tmp_path)
    assert run_main(world, lay, tmp_path) == 0
    text = (pathlib.Path(p5.__file__)).read_text()
    for word in ("os.kill", "signal.", "pidfd", "SIGTERM", "SIGKILL", "shutil.copy", "shutil.move", "write_bytes", "write_text", "winedbg", "pkill", "pgrep"):
        assert word not in text, word
    assert not any(c[:1] == ["install"] for c in world.profile_calls)
    assert not any("ENABLE" in a for c in world.profile_calls + world.popen_calls for a in c)
    assert not any("ENABLE" in pathlib.Path(f).name for f in lay.files()) and not any("ENABLE" in f.name for f in (tmp_path / "run").rglob("*"))


def test_the_dropped_steps_have_no_code_left():
    text = pathlib.Path(p5.__file__).read_text()
    for gone in ("LISTING_FORM", "MINIMAP_", "LOAD_FALLBACK", "NEW_GAME_WIDE", "BACK_TO_MENU", "listing_step", "minimap_look_step", "heroic", "P8"):
        assert gone not in text, gone


# ------------------------------------------------------------------------------------------------ the save-copy folder

def test_a_configured_save_copy_folder_is_used_and_nothing_of_it_is_left(lay, world, tmp_path):
    seen = []
    real = world.popen

    def watch(argv):
        if "--load-save" in argv:
            seen.append(argv[argv.index("--save-copy-dir") + 1])
        return real(argv)
    world.popen = watch
    script_everything(world, tmp_path)
    assert run_main(world, lay, tmp_path) == 0, "\n".join(world.said[-20:])
    state = json.loads((tmp_path / "run" / "state.json").read_text())["data"]
    assert seen == [str(tmp_path / "savecopies")] * 2 and state["saves_made"] == [] and state["copy_dirs_made"] == []


def test_no_save_copy_folder_is_refused_when_a_phase_loads_at_launch_and_allowed_otherwise(lay, world, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(config, "save_copy_dir", lambda explicit=None: None)
    assert run_main(world, lay, tmp_path, "--only", "P2,P3") == report.EXIT_STOP
    assert "save_copy_dir" in capsys.readouterr().err and nothing_started(world, tmp_path)
    assert dry(tmp_path, lay, tmp_path / "maps", "--only", "P1,P6") == 0


def test_a_bad_save_copy_folder_is_refused_before_any_profile_is_applied_or_game_launched(lay, world, tmp_path, monkeypatch, capsys):
    (tmp_path / "tree" / ".git").mkdir(parents=True)
    monkeypatch.setattr(config, "save_copy_dir", lambda explicit=None: tmp_path / "tree" / "copies")
    assert run_main(world, lay, tmp_path) == report.EXIT_STOP == 4
    err = capsys.readouterr().err
    assert "save-copy folder refused" in err and "git work tree" in err and "save_copy_dir" in err
    assert nothing_started(world, tmp_path)
    assert dry(tmp_path, lay, tmp_path / "maps") == 4


def test_a_save_copy_folder_inside_the_game_folder_is_refused_up_front(lay, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(config, "save_copy_dir", lambda explicit=None: lay.steam / "Saves copies")
    assert dry(tmp_path, lay, tmp_path / "maps") == 4
    assert "is inside" in capsys.readouterr().err


def test_no_map_scripts_checkout_is_refused_before_anything_starts_in_a_real_run_and_a_dry_run(lay, world, tmp_path, capsys):
    assert p5.main(args_of(tmp_path), env=world, layout=lay.layout, repo=None) == 4
    err = capsys.readouterr().err
    assert "map_scripts_repo" in err and nothing_started(world, tmp_path)
    assert dry(tmp_path, lay, None) == 4
    assert "map_scripts_repo" in capsys.readouterr().err


@pytest.mark.parametrize("missing", ["tools/stage_pack.py", "packs/rapid_rotator.json"])
def test_a_map_scripts_folder_that_cannot_build_the_pack_is_refused_up_front(lay, world, tmp_path, capsys, missing):
    (tmp_path / "maps" / missing).unlink()
    assert p5.main(args_of(tmp_path), env=world, layout=lay.layout, repo=tmp_path / "maps") == 4
    assert missing in capsys.readouterr().err and nothing_started(world, tmp_path)
    assert dry(tmp_path, lay, tmp_path / "nowhere") == 4
    assert "not a folder" in capsys.readouterr().err


def test_the_cleanup_recovery_is_not_blocked_by_a_bad_configuration(lay, tmp_path):
    assert p5.main(["--cleanup", "--spikes-dir", str(tmp_path / "spikes")], layout=lay.layout, repo=None) == 0


def test_a_relative_save_copy_folder_is_made_absolute_once_so_the_recorded_copy_is_the_one_launch_hold_uses(lay, world, tmp_path, monkeypatch):
    # reviewer finding 6: Phase5.launch built the copy path from the raw setting, plan_load from os.path.abspath: a relative one recorded a path the cleanup never found
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CIV4_SAVE_COPY_DIR", "rel/copies")
    monkeypatch.setattr(config, "save_copy_dir", REAL_SAVE_COPY_DIR)
    seen = []
    real = world.popen

    def watch(argv):
        if "--load-save" in argv:
            seen.append(argv[argv.index("--save-copy-dir") + 1])
        return real(argv)
    world.popen = watch
    script_everything(world, tmp_path)
    assert run_main(world, lay, tmp_path, "--only", "P2,P3") == 0, "\n".join(world.said[-20:])
    assert seen and all(pathlib.Path(x).is_absolute() and x == str(tmp_path / "rel" / "copies") for x in seen)
    state = json.loads((tmp_path / "run" / "state.json").read_text())["data"]
    assert state["saves_made"] == [] and state["copy_dirs_made"] == []


# ------------------------------------------------------------------------------------------------ the planned quit (2026-12-16)

class Signals:
    """A notifier that records (kind, step, text) and the fake clock when each signal went out."""

    def __init__(self, world):
        self.world, self.calls = world, []

    def notify(self, kind, step, text=""):
        from guided import notify
        self.calls.append((kind, step, text, self.world.clock))
        return notify.Notice(True, "handed to the fake")


def test_a_planned_module_quit_is_announced_in_the_log_and_by_a_notification_before_it_is_staged(lay, world, tmp_path):
    """Re-run 2: the owner reported a crash that was the run's own planned quit (the window vanished 14 s after the load, unannounced)."""
    import pack_results as pr
    import pack_spikes as psp
    from guided.runner import State
    sig = Signals(world)
    ch = AckChannel(tmp_path / "ack", default_dir=tmp_path / "ack", notifier=sig)
    plan = p5.Plan("steam", "rapid_rotator", tmp_path / "N", tmp_path / "N1")
    pk = p5.Phase5(world, State(None), pr.Results(None), ch, tmp_path / "run", world.say, None, lay.layout, psp.Opts(poll=0.1), plan=plan)
    world.running, world.module_quits = True, True
    seen = {}
    real = world.quit_module

    def quit_module(run_dir, say, step):
        seen["at"], seen["said"] = world.clock, list(world.said)
        return real(run_dir, say, step)
    world.quit_module = quit_module
    spec = psp.LaunchSpec("P2-c2c", "P2", "steam", True, True, (), "steam: C2C", profile=plan.profile(p5.PHASES[0]))
    assert pk.exit_game(spec) == "the game ended through the module's quit"
    notices = [c for c in sig.calls if c[0] == "quit"]
    assert len(notices) == 1 and "not a crash" in notices[0][2] and notices[0][3] == 0.0
    assert any("PLANNED QUIT" in s and "not a crash" in s for s in seen["said"])
    assert seen["at"] >= hq.QUIT_NOTICE_SECONDS


def test_new_game_announces_its_planned_quit_before_the_module_is_asked(monkeypatch, fake_proc, tmp_path):
    import argparse

    import automation_log as AL
    import new_game as ng
    from test_settle_quit import own_run
    fake_proc.running(4242)
    said: list[str] = []
    monkeypatch.setattr(ng.HQ, "quit_game", lambda *a, **k: (said.append("<quit staged>"), hq.QuitOutcome("module"))[1])
    args = argparse.Namespace(repl_timeout=1.0, quit_accept_timeout=1.0, poll=0.1, exit_timeout=7.0, quit_notice=0.0)
    ng.end_game(object(), AL.LogTail(tmp_path), args, "new-game", said.append, own_run(tmp_path))
    first = next(i for i, s in enumerate(said) if "PLANNED QUIT" in s)
    assert first < said.index("<quit staged>") and "not a crash" in said[first]
    assert any("notification (quit, new-game)" in s for s in said)


# ------------------------------------------------------------------------------------------------ run 20261216-030154 defects

@pytest.mark.parametrize("parse", [p5.parse_args, p5.psp.parse_args])
def test_a_relative_run_dir_is_made_absolute_at_parse_time(parse, tmp_path, monkeypatch):
    """`--run-dir games/Civ4/work/...` reached `profile apply --run-dir` unchanged and the manager refused the stage path built from it."""
    monkeypatch.chdir(tmp_path)
    ns = parse(["--resume", "--run-dir", "rel/runs/x", "--spikes-dir", "rel/sp", "--ack-dir", "rel/ack"])
    assert ns.run_dir == tmp_path / "rel/runs/x" and ns.run_dir.is_absolute()
    assert ns.spikes_dir.is_absolute() and ns.ack_dir.is_absolute()


def test_a_relative_run_dir_of_the_latitude_session_is_made_absolute(tmp_path, monkeypatch):
    import latitude_session as ls
    monkeypatch.chdir(tmp_path)
    ns = ls.build_parser().parse_args(["--plan", "p.json", "--sitting", "1", "--run-dir", "rel/run"])
    assert ns.run_dir == tmp_path / "rel/run"


def test_the_real_capture_name_is_one_the_capture_tool_accepts(tmp_path, monkeypatch):
    """P4.new's snapshot is named `<launch>-P4.new`; `spike capture` allows only letters, digits, `-` and `_` and exits 2 on a dot."""
    seen = []
    monkeypatch.setattr(gmod.subprocess, "run", lambda argv, **kw: seen.append(argv) or subprocess.CompletedProcess(argv, 0))
    env = gmod.RealEnv(None, tmp_path, tmp_path / "captures")
    assert env.capture("P4-load-only-P4.new") == 0
    name = seen[0][seen[0].index("--name") + 1]
    assert re.fullmatch(r"[A-Za-z0-9_-]+", name), name


# ------------------------------------------------------------------------------------------------ owner decisions and run 20261216-080818

def test_each_phase_checks_the_availability_of_its_own_games_script_from_its_own_profile(tmp_path):
    """Run 20261216-080818: P1 carries only bts-latitude, so the manager rightly says the C2C script is unavailable; P1 checks the bts
    script only, and every phase's expectation follows `Plan.modules(phase)` (P6, which leaves the latitude module out, wants unavailable)."""
    want = {ph.code: p5.script_expectation(ph) for ph in p5.PHASES}
    assert want["P1"] == ((p5.VANILLA_STEM, ("available",)),)
    assert want["P6"] == ((p5.C2C_STEM, ("unavailable",)),)
    for code in ("P2", "P3", "P4", "P7"):
        assert want[code] == ((p5.C2C_STEM, ("available",)),), code
    assert want["P5"] == ()


def test_every_status_row_of_a_whole_run_passes_against_a_manager_that_judges_each_script_by_its_own_mod(lay, world, tmp_path):
    script_everything(world, tmp_path)
    assert run_main(world, lay, tmp_path) == 0
    r = results(tmp_path)
    rows = {k: v["answer"] for k, v in r.items() if k.endswith(".status.manager")}
    assert len(rows) == 7 and all(a.startswith("PASS") for a in rows.values()), rows
    assert "C2C_RapidRotatorEarth is unavailable, expected" not in rows["P1.status.manager"]


def test_no_warn_row_is_expected_or_recorded_and_the_warn_pattern_is_gone(lay, world, tmp_path):
    """Owner decision 2026-12-16: no WARN is expected when the script is gone (no functions means the whole grid, logged at DEBUG)."""
    script_everything(world, tmp_path)
    assert run_main(world, lay, tmp_path) == 0
    assert not [k for k in results(tmp_path) if k.endswith(".warn")]
    assert "WARN_LINE" not in pathlib.Path(p5.__file__).read_text()


@pytest.mark.parametrize("p3_log, verdict", [
    (regen_log("0.1.1", took="0.05"), "PASS"),                                       # the same seed words, the same pack lines
    (regen_log("0.1.1", seed="1 2 3 4"), "UNDECIDED"),                                # the load did not give the same map stream
    (regen_log("0.1.1", earth=470), "FAIL"),                                         # the same seed words, another pack output (R6)
])
def test_p3_regen_is_judged_from_the_packs_own_log_and_the_digest_is_only_an_observed_note(lay, world, tmp_path, p3_log, verdict):
    """Owner decision 2026-12-16 (investigation-p3-p5 Q1): the engine's start-position step draws the game stream after the script, so the
    map digest after `regenerateMap` cannot judge the pack; the pack's own seed words and generation lines do."""
    script_everything(world, tmp_path)
    world.regen_digests = [5001, 6002]                                               # the digests differ in every case (as in the run)
    world.regen_logs = [regen_log("0.1.0"), p3_log]
    assert run_main(world, lay, tmp_path, "--only", "P2,P3") == 0
    r = results(tmp_path)
    assert r["P3.regen.pack"]["answer"].startswith(verdict), r["P3.regen.pack"]["answer"]
    assert r["P3.regen.pack"]["label"] == "log"
    assert r["P3.regen.map"]["answer"].startswith("OBSERVED") and "start-position" in r["P3.regen.map"]["answer"]
    assert r["P2.regen.pack"]["answer"].startswith("OBSERVED") and "19823 25511 18832 24639" in r["P2.regen.pack"]["answer"]


def test_p3_regen_keeps_only_each_regenerations_lines_from_its_header_to_its_summary(lay, world, tmp_path):
    """The record is the regeneration's own lines, header to summary: a pack line that lands in the same window of the live log but is not
    part of the regeneration (the stub's body-import line of a first hook call, a line after the summary) is not compared."""
    script_everything(world, tmp_path)
    world.regen_digests = [5001, 6002]
    found = "[cmlpack:rapid_rotator] found the body in C:/game/civ4ml/packs/rapid_rotator (candidate: civ4ml/packs)\n"
    later = "[cmlpack:rapid_rotator] the grid 56 x 220 is a world size and space height combination\n"
    world.regen_logs = [regen_log("0.1.0"), found + regen_log("0.1.1", took="0.03") + later]
    assert run_main(world, lay, tmp_path, "--only", "P2,P3") == 0
    a = results(tmp_path)["P3.regen.pack"]["answer"]
    assert a.startswith("PASS"), a


def test_p3_regen_with_no_pack_lines_for_a_regeneration_is_undecided(lay, world, tmp_path):
    script_everything(world, tmp_path)
    world.regen_logs = [regen_log("0.1.0")]                                          # P3's regeneration writes nothing (not flushed)
    assert run_main(world, lay, tmp_path, "--only", "P2,P3") == 0
    assert results(tmp_path)["P3.regen.pack"]["answer"].startswith("UNDECIDED")


def shared_installs(tmp, shared=True, stub=True):
    """A Steam and a GOG game folder whose `Mods/Caveman2Cosmos` is one real folder (a symlink) or two separate ones; `stub`: the other
    install's C2C stub is in the shared PrivateMaps (the name the manager finds taken)."""
    real = tmp / "mods-real" / "C2C"
    (real / "PrivateMaps").mkdir(parents=True)
    if stub:
        (real / "PrivateMaps" / "C2C_RapidRotatorEarth.py").write_text("# the steam install's stub\n")
    steam, gog = tmp / "steam-exe", tmp / "gog-exe"
    (steam / "Mods").mkdir(parents=True)
    (gog / "Mods").mkdir(parents=True)
    (steam / "Mods" / "Caveman2Cosmos").symlink_to(real)
    if shared:
        (gog / "Mods" / "Caveman2Cosmos").symlink_to(real)
    else:
        (gog / "Mods" / "Caveman2Cosmos" / "PrivateMaps").mkdir(parents=True)
    return {"steam": steam, "gog": gog}


@pytest.mark.parametrize("word", ["stub-name-taken", "folder-managed-by-other-install"])
def test_plan_only_on_a_mod_folder_another_install_shares_is_not_applicable(world, tmp_path, word):
    """Owner decision 2026-12-16: a mod folder two installs share is managed through one install only, so the manager's refusal to plan GOG
    is right and G1 is N/A, not BLOCKED. Found by resolving the folders, never from the refusal's wording (either word is taken)."""
    world.plan_rc = 4
    world.plan_out = f"STOP: profile apply (dry run): civ4ml-manager refused ({word}): words that may change\n"
    rc = p5.main(["--target", "gog", "--plan-only", "--spikes-dir", str(tmp_path / "spikes"), "--run-dir", str(tmp_path / "run")],
                 env=world, repo=tmp_path / "maps", installs=shared_installs(tmp_path))
    a = results(tmp_path)["G1.plan"]
    assert rc == 0 and a["answer"].startswith("N/A"), a
    assert "managed by another install" in a["answer"] and str((tmp_path / "mods-real" / "C2C").resolve()) in a["answer"]


def test_plan_only_refused_on_a_folder_no_other_install_shares_stays_blocked(world, tmp_path):
    world.plan_rc = 4
    world.plan_out = "STOP: civ4ml-manager refused (stub-name-taken)\n"
    rc = p5.main(["--target", "gog", "--plan-only", "--spikes-dir", str(tmp_path / "spikes"), "--run-dir", str(tmp_path / "run")],
                 env=world, repo=tmp_path / "maps", installs=shared_installs(tmp_path, shared=False))
    assert rc == report.EXIT_STOP and results(tmp_path)["G1.plan"]["answer"].startswith("BLOCKED")


def test_plan_only_refused_with_a_shared_folder_that_does_not_hold_the_c2c_stub_stays_blocked(world, tmp_path):
    """`stub-name-taken` is the manager's generic word (the vanilla stub in the prefix, any folder): a shared mod folder alone does not make
    the refusal the shared folder's. N/A needs the taken name there, the C2C stub in the shared PrivateMaps (a fact of the folder, not of
    the refusal's wording); otherwise the refusal stays BLOCKED."""
    world.plan_rc = 4
    world.plan_out = "STOP: civ4ml-manager refused (stub-name-taken)\n"
    rc = p5.main(["--target", "gog", "--plan-only", "--spikes-dir", str(tmp_path / "spikes"), "--run-dir", str(tmp_path / "run")],
                 env=world, repo=tmp_path / "maps", installs=shared_installs(tmp_path, stub=False))
    assert rc == report.EXIT_STOP and results(tmp_path)["G1.plan"]["answer"].startswith("BLOCKED")


def test_the_exit_game_wait_after_a_failed_module_quit_is_bounded_and_ends_in_a_resumable_stop_with_the_game_left_up(lay, world, tmp_path):
    """Owner decision 2026-12-16: the Exit Game block after a module quit that failed waits at most EXIT_FALLBACK_LIMIT, then STOPs with the
    game running (never signalled); NEXT tells the operator to exit it, then --resume, which goes on from the exit (no relaunch)."""
    script_everything(world, tmp_path)
    world.module_quits = False                                                       # the module cannot stage the quit
    rc = run_main(world, lay, tmp_path, "--only", "P2")
    text = "\n".join(world.said)
    assert rc == report.EXIT_STOP, text[-2000:]
    assert world.running and "P2-c2c.exit" in operator_blocks(world.said)
    stop = next(s for s in world.said if s.startswith("STOP:"))
    assert f"{p5.EXIT_FALLBACK_LIMIT / 60:.0f} min" in stop and "left running" in stop
    nxt = next(s for s in world.said if s.startswith("NEXT:"))
    assert "exit the game" in nxt.lower() and "--resume" in nxt
    assert p5.EXIT_FALLBACK_LIMIT <= world.clock < p5.EXIT_FALLBACK_LIMIT + 200
    launches = len(world.popen_calls)
    world.exit_game()                                                                # the operator exits, then resumes
    world.hooks.clear()
    assert run_main(world, lay, tmp_path, "--only", "P2", resume=True) == 0, "\n".join(world.said[-20:])
    assert len(world.popen_calls) == launches and results(tmp_path)["P2.catalogue.c2c"]["answer"].startswith("PASS")


def test_p1s_planned_exit_game_waits_longer_than_the_fallback_and_is_bounded_too(lay, world, tmp_path):
    script_everything(world, tmp_path)
    world.hooks = [h for h in world.hooks if h[0] != "(step P1-vanilla.exit)"]       # nobody exits
    t0 = {}
    world.on("(step P1-vanilla.exit)", lambda w: t0.setdefault("at", w.clock))
    rc = run_main(world, lay, tmp_path, "--only", "P1")
    assert rc == report.EXIT_STOP and world.running
    assert p5.P1_TOUCH_LIMIT > p5.EXIT_FALLBACK_LIMIT
    assert p5.P1_TOUCH_LIMIT - 5 <= world.clock - t0["at"] < p5.P1_TOUCH_LIMIT + 200   # t0 is the first poll after the block was printed
    assert any(f"{p5.P1_TOUCH_LIMIT / 60:.0f} min" in s for s in world.said if s.startswith("STOP:"))


def test_the_minimap_capture_waits_for_the_game_to_be_entered_and_differs_from_the_loading_screen(lay, world, tmp_path):
    """Run 20261216-080818: the capture fired at the loader's map-ready line, on the loading screen ("Finishing / Play Game"), byte-identical
    to the new-game capture taken 1 s before. It now waits for the Dawn of Man screen (`2 SCREEN TURNED ON`) after the generation."""
    script_everything(world, tmp_path)
    assert run_main(world, lay, tmp_path, "--only", "P1") == 0, "\n".join(world.said[-20:])
    r = results(tmp_path)["P1.minimap"]
    assert r["answer"].startswith("OBSERVED") and r["label"] == "screenshot", r
    assert "differs from the new-game capture" in r["answer"]
    caps = tmp_path / "run" / "captures"
    assert (caps / "P1-vanilla-minimap.png").read_bytes() != (caps / "P1-vanilla-P1-new.png").read_bytes()
    said = "\n".join(world.said)
    assert said.index(">>> OPERATOR (step P1.minimap)") < said.index("STEP P1-vanilla.exit")


def test_a_minimap_capture_with_no_in_game_signal_is_undecided_and_takes_no_picture(lay, world, tmp_path, monkeypatch):
    monkeypatch.setattr(p5, "P1_TOUCH_LIMIT", 120.0)
    script_everything(world, tmp_path)
    world.hooks = [h for h in world.hooks if h[0] != "(step P1.minimap)"]            # nobody clicks Play Game
    assert run_main(world, lay, tmp_path, "--only", "P1") == 0
    r = results(tmp_path)["P1.minimap"]
    assert r["answer"].startswith("UNDECIDED") and r["label"] == "gap" and "P1-vanilla-minimap" not in world.shots


def test_a_minimap_capture_equal_to_the_new_game_capture_is_undecided(lay, world, tmp_path):
    script_everything(world, tmp_path)
    world.hooks = [h for h in world.hooks if h[0] != "(step P1.minimap)"]
    world.on("(step P1.minimap)", lines(DAWN))                                       # the signal, but the screen has not changed
    assert run_main(world, lay, tmp_path, "--only", "P1") == 0
    r = results(tmp_path)["P1.minimap"]
    assert r["answer"].startswith("UNDECIDED") and "same picture" in r["answer"], r


def test_a_failed_minimap_capture_is_undecided(lay, world, tmp_path):
    script_everything(world, tmp_path)
    world.on("(step P1.minimap)", lambda w: setattr(w, "capture_rc", 9))
    assert run_main(world, lay, tmp_path, "--only", "P1") == 0
    r = results(tmp_path)["P1.minimap"]
    assert r["answer"].startswith("UNDECIDED") and r["label"] == "gap" and "exit 9" in r["answer"]


def test_a_failed_screenshot_is_its_own_gap_row_not_a_line_buried_in_the_evidence(lay, world, tmp_path):
    script_everything(world, tmp_path)
    world.on("STEP P2.new", lambda w: setattr(w, "capture_rc", 9))
    assert run_main(world, lay, tmp_path, "--only", "P2") == 0
    r = results(tmp_path)
    assert r["P2.new.screenshot"]["answer"].startswith("OBSERVED") and r["P2.new.screenshot"]["label"] == "gap"
    assert "exit 9" in r["P2.new.screenshot"]["answer"] and "FAILED" not in r["P2.new.result"]["evidence"]


def test_the_snapshot_names_its_capture_as_the_capture_tool_requires(lay, world, tmp_path):
    """The fake capture keeps the real tool's name rule, so a snapshot named `<launch>-P2.new` (a dot) can no longer pass unseen."""
    assert world.capture("P2-c2c-P2.new") == 2 and world.capture("P2-c2c-P2-new") == 0
    world.shots.clear()
    script_everything(world, tmp_path)
    assert run_main(world, lay, tmp_path, "--only", "P2") == 0
    assert "P2-c2c-P2-new" in world.shots and "P2.new.screenshot" not in results(tmp_path)


def test_quick_slot_takes_a_relative_run_dir_as_absolute(tmp_path, monkeypatch):
    """The relative-path bug of run 20261216-030154, checked here: quick-slot resolves --run-dir itself before it is used (os.path.abspath in main)."""
    import quick_slot as qs
    monkeypatch.chdir(tmp_path)
    seen = {}
    (tmp_path / "profile").mkdir()
    monkeypatch.setattr(qs, "resolve_profile", lambda given: tmp_path / "profile")
    monkeypatch.setattr(qs, "backup", lambda profile, run_dir: seen.setdefault("run_dir", run_dir) and 0)
    assert qs.main(["backup", "--run-dir", "rel/run"], game_running=lambda: False) == 0
    assert seen["run_dir"] == tmp_path / "rel" / "run" and seen["run_dir"].is_absolute()


def test_plan_only_with_dry_run_builds_nothing_and_asks_the_manager_nothing(world, tmp_path, capsys):
    """`--target gog --plan-only --dry-run` used to ignore --dry-run (the stage was built and the manager's plan read): it now only says
    what it would do."""
    world.plan_doc = gog_plan(tmp_path)
    assert plan_main(world, tmp_path, "--dry-run") == 0
    out = capsys.readouterr().out
    assert world.profile_calls == [] and not (tmp_path / "run").exists()
    assert "DRY RUN" in out and "profile plan" in out and "N/A" in out


# ------------------------------------------------------------------------------------------------ P1: the minimap module's own record (owner request 2026-12-16)

def p1_with_loader(world, tmp, loader_lines: str | None):
    """P1 alone, with the minimap module's lines of the launch replaced (None: the loader log cannot be read at all)."""
    script_everything(world, tmp)
    world.hooks = [h for h in world.hooks if h[0] != "STEP P1.new"]

    def gen(w):
        w.pydbg += GEN.format(v="0.1.0", t="bts", w=256, h=128)
        w.loader += (loader_lines or "") + READY
    world.on("STEP P1.new", gen)
    if loader_lines is None:   # the log is there for the detection, and unreadable once the check reads it
        world.log_text = lambda: None if any(s.startswith("STEP P1.minimap-drawn") for s in world.said) else world.loader


def test_p1_judges_from_the_minimap_modules_own_log_that_it_drew_the_whole_256_column_grid(lay, world, tmp_path):
    """Run 20261216-090152: the capture after Play Game showed an unexplored (black) minimap, so the picture cannot say whether the wide grid
    is drawn. The module's own lines can: it took over the create for the generation's grid and its first fill covered grid x scale texels,
    every column and row (FIX-001 items 1 and 5). Judged before the operator's Play Game, so it needs no touch."""
    script_everything(world, tmp_path)
    assert run_main(world, lay, tmp_path, "--only", "P1") == 0, "\n".join(world.said[-20:])
    r = results(tmp_path)["P1.minimap.drawn"]
    assert r["answer"].startswith("PASS") and r["label"] == "log", r
    assert "256 x 128" in r["answer"] and "2048x1024" in r["answer"] and "route=direct" in r["answer"]
    said = "\n".join(world.said)
    assert said.index("STEP P1.minimap-drawn") < said.index(">>> OPERATOR (step P1.minimap)")
    assert operator_blocks(world.said) == ["P1.minimap", "P1-vanilla.exit"]


@pytest.mark.parametrize("loader_lines, want, words", [
    ("", "FAIL", "no `create takes over grid=256x128`"),                                                   # the module never took over
    (MINIMAP_TAKES_OVER.format(w=232, h=224) + MINIMAP_FILL.format(iw=1856, ih=1792), "FAIL", "no `create takes over grid=256x128`"),
    # an earlier map of the same grid was drawn whole, but the launch's last takeover is another grid: the last create decides
    (MINIMAP_DREW + MINIMAP_TAKES_OVER.format(w=232, h=224), "FAIL", "no `create takes over grid=256x128`"),
    # the whole-grid takeover has no fill of its own: the fill after the NEXT takeover is not its fill
    (MINIMAP_TAKES_OVER.format(w=256, h=128) + MINIMAP_TAKES_OVER.format(w=256, h=128) + MINIMAP_FILL.format(iw=2048, ih=1024)
     + MINIMAP_TAKES_OVER.format(w=256, h=128), "FAIL", "no `fill drawn` line"),
    (MINIMAP_TAKES_OVER.format(w=256, h=128), "FAIL", "no `fill drawn` line"),                              # took over, drew nothing
    (MINIMAP_TAKES_OVER.format(w=256, h=128) + MINIMAP_FILL.format(iw=1632, ih=1024), "FAIL", "1632x1024"),  # an image narrower than the grid
    ("seq=0000000071 2026-12-16T14:03:34.469Z tid=340 ERROR core mod: level=error module=minimap create refused: texture-not-made\n",
     "FAIL", "create refused: texture-not-made"),
    (None, "UNDECIDED", "loader log"),
])
def test_p1_minimap_drawn_is_a_fail_without_a_whole_grid_fill_and_undecided_without_a_log(lay, world, tmp_path, loader_lines, want, words):
    p1_with_loader(world, tmp_path, loader_lines)
    assert run_main(world, lay, tmp_path, "--only", "P1") == 0, "\n".join(world.said[-20:])
    r = results(tmp_path)["P1.minimap.drawn"]
    assert r["answer"].startswith(want) and words in r["answer"], r


def test_the_dry_run_names_the_minimap_log_check_before_p1s_play_game(lay, tmp_path, capsys):
    assert dry(tmp_path, lay, tmp_path / "maps", "--only", "P1") == 0
    out = capsys.readouterr().out
    assert "P1.minimap-drawn" in out and out.index("P1.minimap-drawn") < out.index(">>> OPERATOR (step P1.minimap)")
    assert operator_blocks(out.splitlines()) == ["P1.minimap", "P1-vanilla.exit"]


def test_two_plan_only_runs_within_one_second_get_their_own_run_folders(world, tmp_path, monkeypatch):
    real = p5.time.strftime
    monkeypatch.setattr(p5.time, "strftime", lambda fmt, *a: "20261224-120000" if fmt == "%Y%m%d-%H%M%S" else real(fmt, *a))
    world.plan_doc = gog_plan(tmp_path)
    for _ in range(2):
        assert p5.main(["--target", "gog", "--plan-only", "--spikes-dir", str(tmp_path / "spikes")], env=world, repo=tmp_path / "maps") == 0
    made = sorted(p.name for p in (tmp_path / "spikes" / "runs").iterdir())
    assert made == ["20261224-120000", "20261224-120000-2"], made

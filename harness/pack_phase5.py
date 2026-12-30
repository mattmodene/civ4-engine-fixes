"""`civ4-test pack-phase5`: the in-game validation of a map-generator pack (PACK-001 § Verification Obligations), automation first, as one
guided script on the `guided/` library (`Runner`, steps and acts, `--resume`), built on `pack_spikes.Pack` (the launch, the ini guard, the
exit and the log collection are that class's; nothing is written twice).

CEF-007: the harness installs nothing. Every placement is civ4ml-manager's, through the run's test profile (`civ4-test profile apply`,
which the script calls once per phase that needs another profile). The pack is the repository's own `rapid_rotator` (a vanilla script and a
Caveman2Cosmos script in one pack), built with the map-script repository's `tools/stage_pack.py` at version N and at version N+1
(`pack_stages.py`, into the run folder; nothing is copied into a repository or a game folder by hand).

The trimmed plan (owner, 2026-12-16): the Steam copy only, every new game by **quickstart** (`guided.quickstart`: no menu clicked), every load
of the saved game **at launch** (`--load-save`) or **through the console**, the listings read from the game's own start-up catalogue, and the
operator only in P1, the last launch (two touches: Play Game at the end of the load, so the minimap can be captured in the game, and Exit Game,
since the unmodded game has no console the automation module could end it through). The GOG copy is checked with no launch at all:
`--target gog --plan-only` reads the manager's install plan for the pack (N/A when its mod folder is another install's: owner, 2026-12-16).
Every operator block is bounded (owner, 2026-12-16): the Exit Game block after a module quit that failed waits `EXIT_FALLBACK_LIMIT` (10 min),
P1's two planned touches `P1_TOUCH_LIMIT` (30 min) each, and the `--start operator` Custom Game block `OPERATOR_START_LIMIT` (30 min); an Exit
Game or Custom Game wait that runs out is a resumable STOP with the game left running (never signalled), and the resume goes on from that
step (a Play Game wait that runs out leaves the capture UNDECIDED and goes on to the Exit Game).

  Phases, in this order (one game launch each, one profile each; `--only P2,P3` picks):
    P2 c2c          C2C, pack N: quickstart `Map=C2C_RapidRotatorEarth` (named directly, never through a wrapper: the save keeps the
                    script's own name) at the smallest world size; one `[cmlpack:<id>]` generation line and its capability decisions [log];
                    the options and three latitudes [console], the save (made through the console and recorded as a run save), one
                    regeneration (`regenerateMap`: the pack's own record of it kept, its seed words and generation lines); after the exit,
                    the start-up catalogue: the C2C entry in, the vanilla one out
    P3 update       C2C, pack N+1 (the manager updates the pack, every load contract kept): the save of P2 loaded at launch, proven by the
                    console (map fingerprint); its options and latitudes are the save's (the engine calls no map-script hook on a load:
                    re-run 2, C2/C3); the loader's latitude adapter's row pulls answered under N+1 [log] (the one pack code a load runs); the
                    same save regenerated under N+1 is judged from the pack's own log (owner, 2026-12-16): other seed words UNDECIDED, the
                    same seed words and other generation lines FAIL, both the same PASS; the map digest is an OBSERVED note only (the
                    engine's start-position step draws the game's random stream after the script); the dropped-contract case is named, not run
    P4 load-only    C2C, pack N+1 `:load-only`: a quickstart is refused with PACK-001 item 9's text, "pack disabled (load-only)" [log]; then,
                    in the same launch when the game reaches a game context, the save of P2 is loaded through the console (`console_load`,
                    AUT-002 Decision 2) and read; when it never does, a second launch (P4b) loads it at launch
    P5 remove       C2C, no pack: the manager shows no pack and both stubs are gone [manager, folder]; the save of P2 loaded at launch and
                    what differs is recorded, and the row pulls (none expected to answer; no WARN is expected or looked for: owner,
                    2026-12-16); the catalogue: neither entry
    P6 dep-out      C2C, pack N+1, the latitude module left out of the profile: the manager shows the C2C script `unavailable`, and a
                    quickstart is refused naming the latitude module [log]
    P7 minimap-out  C2C, pack N+1, the minimap module left out: a quickstart at the smallest world size makes 220 rows with the script's
                    default Space height (56 x 28 plus 192), over the stock limit of 204: refused or clamped, never made as asked [log]
    P1 vanilla      unmodded, pack N: quickstart `Map=RapidRotatorEarth` at WORLDSIZE_HUGE (256 x 128, the widest preset a quickstart
                    reaches: the 320-column map needs the script's own option, which only a wrapper in the installed mod could pin), detected
                    from the logs (the generation line and the loader's `phase=map-event event=ready`: no console unmodded); the minimap
                    module's own loader-log lines say whether it drew the whole grid (`create takes over grid=WxH`, then a `fill drawn`
                    image of grid x scale texels: PASS [log], no touch; owner request 2026-12-16); the operator clicks
                    Play Game and, once the game is entered (`2 SCREEN TURNED ON`, the Dawn of Man screen), a capture of
                    the minimap with no ack [screenshot]; the operator's Exit Game; the catalogue: the vanilla entry in, the C2C one out
  A module a profile does not list is not installed, and the manager takes no `enabled` key for a listed one, so "a capability switched off"
  is a module LEFT OUT OF THE PROFILE (P6, P7). Each phase's manager status checks only the script of the game it launches, against that
  phase's own modules (`script_expectation`: run 20261216-080818, P1's profile carries bts-latitude only, so the C2C script is rightly
  unavailable there and is not P1's to judge). Every profile lists the agent-automation module (`stage/automation`; a `purpose=test`
  profile, so its plan digest is the consent, CEF-006/CEF-007): each C2C game is ended through the module's `quit`, announced 5 s before (a
  line and a desktop notification: a planned quit, not a crash).
  **Not honoured is a STOP** (`quickstart-not-honoured`, exit 16): a quickstart that leaves the game at the main menu, or shows nothing, is
  never replaced by an operator Custom Game block (CEF-005 item 20). After such a STOP the owner decides; `--start operator` then shows the
  Custom Game block for each new game, with the same detection.
  **The catalogue check** (PACK-001 F12): a map script the game will list writes an `EntryPoint module:<name>` line at start-up. Run
  20261216-005715 calibrated it on the unmodded list (every captured entry had its line, and the reverse); a script whose `getModPath()`
  returns "" is the known exception (in the catalogue, not listed: `cmlspike_stocklog`, re-run 1), so the check also reads the placed stub
  for a `getModPath` definition. The answer is `[log]+[inferred]`, never `[screenshot]` or `[operator]`; a bare import line is not evidence.

  civ4-test pack-phase5 [--only P2,...] [--skip-c2c] [--start quickstart|operator] [--launch-anyway] [--dry-run] [--resume] [--run-dir DIR]
  civ4-test pack-phase5 --target gog --plan-only   the manager's pack install plan for the GOG copy: no profile applied, no game launched
  civ4-test pack-phase5 --cleanup     end a run that stopped: collect the open launch's logs, remove the saves it made, end the profile run
  civ4-test pack-phase5 --status      the game state
  A STOP or an interrupt leaves the run resumable (the saves, the test profile and the run lock stay): `--resume` continues it, `--cleanup`
  ends it. A finished run removes its saves and ends its profile run itself. The run needs a save-copy folder (`save_copy_dir`) for the
  loads at launch; P1's two operator blocks answer themselves (the game's log, `civ4-test status`) and take no ack.

Every check answer starts PASS, FAIL (with what was observed), BLOCKED (with the reason), OBSERVED (a fact with no expected value) or
UNDECIDED, and the last step counts them. Results: `<spikes>/runs/<timestamp>/results.md` and `results.json`. The script never signals the
game. Where things live (`spikes_dir`, the map-script checkout, `save_copy_dir`) is configuration, never code.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import pathlib
import re
import sys
import time
from collections.abc import Callable

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))  # python3 -I does not add the script folder

import pack_results as pr  # noqa: E402
import pack_spikes as psp  # noqa: E402
import pack_stages  # noqa: E402
import pack_stubs as ps  # noqa: E402
import saves  # noqa: E402
import waits  # noqa: E402
from guided import game, quickstart, reads, report  # noqa: E402
from guided import status as gstatus  # noqa: E402
from guided.flow import Fingerprint  # noqa: E402
from guided.game import Sight  # noqa: E402
from guided.lifecycle import DriverSignals  # noqa: E402
from guided.prompts import AGENT_MARK, REPRINT_EVERY  # noqa: E402
from guided.runner import AGENT, OPERATOR, Act, Runner, State, Step, Stop  # noqa: E402

PACK = "rapid_rotator"
VANILLA_STEM = "RapidRotatorEarth"
C2C_STEM = "C2C_RapidRotatorEarth"
VANILLA_TITLE = "Rapid-rotator Earth"                    # the Map list's names (the operator start only)
C2C_TITLE = "Rapid-rotator Earth with space (C2C)"
SIZE_VANILLA = "WORLDSIZE_HUGE"   # 256 x 128 (the vanilla script's presets: the 320-column map is reached only through its own option)
SIZE_C2C = "WORLDSIZE_DUEL"       # the smallest C2C size: 56 x 28 plus the default Standard space height (192 rows): 220 rows, over 204
SIZE_TITLE = {SIZE_VANILLA: "Huge", SIZE_C2C: "Duel"}
STOCK_ROWS = 204                  # the stock engine's row limit without the minimap module (FIX-001)
LATITUDE_VANILLA = "bts-latitude"   # the latitude module of the unmodded game; civ4ml-manager refuses it on a C2C launch (module-not-for-this-mod)
LATITUDE_C2C = "c2c-latitude"       # the latitude module of Caveman2Cosmos; the manager refuses it on an unmodded launch
AUTOMATION = ("--stage", "automation")        # the developer stage (CEF-005): the plan digest of a test profile is the consent
AUTOMATION_MODULE = ("--module", "automation@automation")
VERDICTS = ("PASS", "FAIL", "BLOCKED", "OBSERVED", "UNDECIDED", "N/A")   # N/A: the check does not apply here (G1 on a shared mod folder)
GEN_LINE = re.compile(r"^\[cmlpack:(?P<id>[\w-]+)\] pack (?P=id) version (?P<version>\S+?), target (?P<target>\S+), layout version (?P<contract>\d+), grid (?P<w>\d+) x (?P<h>\d+)",
                      re.M)
MAP_READY = re.compile(r"phase=map-event event=ready origin=new-map")   # the loader's line once a new map is up (no console needed)
CATALOGUE_LINE = re.compile(r"^EntryPoint module:(\S+)\s*$", re.M)      # PACK-001 F12: the game's start-up catalogue of map scripts
GET_MOD_PATH = re.compile(r"^\s*def\s+getModPath\s*\(", re.M)
LOAD_AT_LAUNCH_WAIT = waits.LOAD_AT_LAUNCH     # 60 s (was 300): a save loaded at launch showed in 27 to 30 s (P3.load, P5.load of 20261216-030154; m2-20261218-170655); waits.py
CONSOLE_LOAD_WAIT = waits.PACK_CONSOLE_LOAD    # 60 s (was 180): P4.load of 20261216-030154 took 18 s end to end; waits.py
LOAD_ONLY_TEXT = "pack disabled (load-only)"   # PACK-001 item 9: what a load-only pack says when a new game is refused
REFUSED_LINE = re.compile(r"REFUSED:|PLAIN MAP|pack disabled|cannot generate a map")
CAPABILITY_LINE = re.compile(r"capab|latitude|minimap|map-rows|requirement|WARNING", re.I)
ROW_CALL = re.compile(r"mapscript-call fn=(getLatitudeBottomRow|getLatitudeTopRow) result=([\w-]+)")
# The pack's own record of a generation (PACK-002 item 13, its `[cmlpack:<id>]` prefix; never a loader module's line): the four map-stream
# draws it seeds every stage from (`targets/common.py` `draw_seed_words`), and the C2C target's closing summary line.
SEED_LINE = re.compile(r"\] seed words: ([\d ]+?)\s*$")
SUMMARY_LINE = re.compile(r"\] summary: ")
TIMING = re.compile(r"\btook [\d.]+ s\b")     # a pack line's wall time: differs between two runs of the same generation
REGEN_LOG_WAIT = 30.0                         # seconds the regeneration's pack lines may take to reach the live PythonDbg.log
# The game is entered: the Dawn of Man screen comes up once the player clicks Play Game at the end of the load (stock
# EntryPoints/CvScreensInterface.py prints `<screen id> SCREEN TURNED ON`; DAWN_OF_MAN = 2 in Screens/CvScreenEnums.py). Run 20261216-080818:
# the main interface (99) and the tech chooser (3) came up during the load, before Play Game, and the screen was still the loading screen;
# `2 SCREEN TURNED ON` came only after it. The loader's map-ready line is no such signal: it comes before Play Game.
IN_GAME_LINE = re.compile(r"^2 SCREEN TURNED ON\s*$", re.M)
# The minimap module's own record of the wide map (modules/minimap/core/takeover.cpp: `attempt` writes the create line, `drawn_ok` the fill
# line; FIX-001 item 14). In run 20261216-090152 (P1, unmodded) both came during the load, before the loader's map-ready line, so they are
# in the live loader log once the new game is detected, with no operator touch. The image is the grid times `scale` texels (FIX-001 items 1
# and 5; block sampling, the one other plan, needs a grid side above 2048 and cannot occur below the 510 a map may have).
MAP_IMAGE_TAKEOVER = re.compile(r"module=minimap create takes over grid=(?P<w>\d+)x(?P<h>\d+) scale=(?P<s>\d+) engine-scale=\d+ "
                                r"texture=\d+x\d+ route=(?P<route>\w+)")
MAP_IMAGE_FILL = re.compile(r"module=minimap fill drawn path=(?P<path>\w+) image=(?P<iw>\d+)x(?P<ih>\d+) rect=(?P<x0>\d+),(?P<y0>\d+)-(?P<x1>\d+),(?P<y1>\d+)")
MAP_IMAGE_PROBLEM = re.compile(r"^.*\b(?:WARN|ERROR)\b.*module=minimap (?P<what>.*?)\s*$", re.M)
# Time limits of the operator's blocks (owner decision 2026-12-16). EXIT_FALLBACK_LIMIT: the Exit Game block after a module quit that failed
# (any C2C launch, unattended, before P1): 10 min, then a resumable STOP with the game left running. P1_TOUCH_LIMIT: P1's planned touches
# (Play Game, then Exit Game), which the owner attends: 30 min each, longer because they are expected and announced, not a fallback.
EXIT_FALLBACK_LIMIT = 600.0
P1_TOUCH_LIMIT = 1800.0
# The `--start operator` Custom Game block (only after the owner chose it following a quickstart-not-honoured STOP, so attended like P1's
# touches): the same 30 min, then a resumable STOP with the game left running; the resume shows the block again on the same launch.
OPERATOR_START_LIMIT = P1_TOUCH_LIMIT
PLAY_GAME_TEXT = ("Click Play Game on the loading screen (and leave the Dawn of Man screen up): the script captures the window once the game "
                  "shows. No ack.")
CALIBRATION = ("calibrated on the unmodded Map list in run 20261216-005715 (every captured entry had its start-up line, and the reverse; "
               "PACK-001 F12); the known exception, a script whose getModPath() returns \"\" (listed in the catalogue, not on screen: "
               "cmlspike_stocklog, re-run 1), is ruled out by reading the placed stub")


@dataclasses.dataclass(frozen=True)
class Phase:
    """One phase: its id and launch name, whether it runs under Caveman2Cosmos, its profile word, what it checks, the new game its launch
    starts by quickstart (map script, world size), and whether the launch loads the save of P2."""

    code: str
    name: str
    mod: bool
    word: str
    what: str
    quickstart: tuple[str, str] | None = None
    load: bool = False


PHASES = (
    Phase("P2", "c2c", True, "n", "C2C generation by quickstart; the save, its reads and a regeneration", (C2C_STEM, SIZE_C2C)),
    Phase("P3", "update", True, "n1", "the save of P2 loaded at launch across the update to N+1", load=True),
    Phase("P4", "load-only", True, "load-only", "a load-only pack refuses a new game; the save of P2 still loads", (C2C_STEM, SIZE_C2C)),
    Phase("P5", "remove", True, "none", "the pack removed: the save of P2 loaded at launch", load=True),
    Phase("P6", "dep-out", True, "dep-out", "the latitude module left out: a new game refused", (C2C_STEM, SIZE_C2C)),
    Phase("P7", "minimap-out", True, "minimap-off", "the minimap module left out: a map over 204 rows refused or clamped", (C2C_STEM, SIZE_C2C)),
    Phase("P1", "vanilla", False, "n", "unmodded, pack N: a wide generation by quickstart, detected from the logs", (VANILLA_STEM, SIZE_VANILLA)))
PHASE_IDS = tuple(p.code for p in PHASES)


# ------------------------------------------------------------------------------------------------ the plan

@dataclasses.dataclass
class Plan:
    """What the run applies: the copy, the pack, the two stages and the profile of each phase."""

    target: str
    pack: str
    stage_n: pathlib.Path
    stage_n1: pathlib.Path
    version_n: str = "N"
    version_n1: str = "N+1"

    @staticmethod
    def modules(phase: Phase) -> list[str]:
        """The modules of a phase's profile: the minimap and the latitude module of the game the phase launches (never the other game's:
        the manager refuses it), less the one a phase deliberately leaves out (P6 the latitude module, P7 the minimap)."""
        latitude = LATITUDE_C2C if phase.mod else LATITUDE_VANILLA
        return [m for m in ("minimap", latitude) if not (phase.word == "dep-out" and m == latitude) and not (phase.word == "minimap-off" and m == "minimap")]

    def profile(self, phase: Phase) -> tuple[str, ...]:
        """The `civ4-test profile apply` arguments of a phase (its profile word: n, n1, load-only, none, dep-out, minimap-off). Every
        profile lists the automation module (the game's exit goes through it)."""
        word = phase.word
        mods = self.modules(phase)
        out = ["--stage", "loader", "--stage", "play", *AUTOMATION, "--loader"]
        for m in mods:
            out += ["--module", m]
        out += AUTOMATION_MODULE
        if word != "none":
            out += ["--stage", str(self.stage_n if word == "n" else self.stage_n1), "--pack", self.pack + (":load-only" if word == "load-only" else "")]
        return tuple(out)

    def pack_only(self) -> tuple[str, ...]:
        """The profile of the install plan check (`--plan-only`): the pack at N and nothing else."""
        return ("--stage", str(self.stage_n), "--pack", self.pack)

    def save_name(self) -> str:
        return f"cmlp5-{self.target}-c2c"


@dataclasses.dataclass(frozen=True)
class Expect:
    """What the manager's status should show: the pack's version and state, and the allowed availability of each script by module name
    (an empty `scripts` checks none; `absent` wants the pack not listed at all)."""

    absent: bool = False
    version: str | None = None
    state: str | None = None
    scripts: tuple[tuple[str, tuple[str, ...]], ...] = ()


def script_expectation(phase: Phase) -> tuple[tuple[str, tuple[str, ...]], ...]:
    """What the manager's status should say of the pack's scripts under this phase's profile: only the script of the game the phase launches
    (C2C phases the C2C script, P1 the vanilla one; run 20261216-080818: under P1's profile, which carries bts-latitude only, the manager
    rightly says the C2C script is unavailable, and that is not P1's to judge), `available` when its latitude module is in
    `Plan.modules(phase)` and `unavailable` when the phase leaves it out (P6). A phase with no pack (P5) checks no script."""
    if phase.word == "none":
        return ()
    stem, latitude = (C2C_STEM, LATITUDE_C2C) if phase.mod else (VANILLA_STEM, LATITUDE_VANILLA)
    return ((stem, ("available",) if latitude in Plan.modules(phase) else ("unavailable",)),)


# ------------------------------------------------------------------------------------------------ the context

class Phase5(psp.Pack):
    """`pack_spikes.Pack` for a guided run whose launches name their own profile (the pack stages are the run's, built by `pack_stages`)."""

    def __init__(self, *args, plan: Plan, start: str = "quickstart", quickstart_timeout: float = waits.LAUNCH_TO_GAME, menu_timeout: float = waits.MENU_TO_GAME, **kw):
        super().__init__(*args, **kw)
        self.plan = plan
        self.start = start
        self.quickstart_timeout = quickstart_timeout
        self.menu_timeout = menu_timeout

    @property
    def prog(self) -> str:
        return "civ4-test pack-phase5"

    def exit_limit(self, spec: psp.LaunchSpec, planned: bool) -> float | None:
        """Owner decision 2026-12-16: every Exit Game block of the run is bounded. The fallback after a module quit that failed (unattended,
        before P1's touch): `EXIT_FALLBACK_LIMIT`; P1's planned Exit Game, which the owner attends: `P1_TOUCH_LIMIT`."""
        return P1_TOUCH_LIMIT if planned else EXIT_FALLBACK_LIMIT

    # ---- profiles: each launch carries its own `profile apply` arguments
    def profile_for(self, spec: psp.LaunchSpec) -> tuple[str, list[str]]:
        args = list(spec.profile or ())
        return ("loader" if "--loader" in args else "none"), args

    # ---- a launch that loads the save of P2 at start (`--load-save`: the game's /FXSLOAD through launch_hold)
    def load_args(self, spec: psp.LaunchSpec) -> list[str]:
        """`--load-save FILE --save-copy-dir DIR` when the launch loads the save of P2 and it exists (the preflight requires the save-copy
        folder); a dry run shows the placeholders. Nothing is written here: the copy is made by launch_hold, and `launch` records its path first."""
        if not spec.load_save:
            return []
        if self.env is None:
            return ["--load-save", f"<{spec.load_save}>", "--save-copy-dir", "<save_copy_dir>"]
        import config
        cdir = config.save_copy_dir(None)
        host = self.env.save_target(spec.load_save)[0]
        if cdir is None or not host.is_file():
            return []
        return ["--load-save", str(host), "--save-copy-dir", str(cdir)]

    def hold_label(self, spec: psp.LaunchSpec) -> str:
        extra = ""
        if spec.load_save:
            extra = "  [loads the save of P2 at launch; the console proves it]"
        elif spec.quickstart:
            extra = f"  [quickstart: Map={spec.quickstart[0]}, WorldSize={spec.quickstart[1]}, through the ini guard]"
        return super().hold_label(spec) + extra

    def launch(self, spec: psp.LaunchSpec) -> str:
        if self.env.game_running():   # a resumed launch: the record of how it started stays as it was
            return super().launch(spec)
        args = self.load_args(spec)
        if spec.load_save and not args:   # a plain C2C launch would sit at the cold menu, where the module's quit cannot be staged
            raise Stop(f"{spec.name} is to load the save {spec.load_save} at launch, but the save (or the save-copy folder) is not there: the game "
                       "is not launched (it would wait at the main menu, where only the operator can end it)",
                       f"NEXT: put {spec.load_save} back, or set save_copy_dir; then --resume (or --cleanup to end the run)")
        self.state.put(f"load_at_launch_{spec.name}", bool(args))
        if args:   # the verified copy launch_hold makes is this run's: written to the state before the game, removed with the saves
            copy_path = saves.copy_path(pathlib.Path(args[3]), pathlib.Path(args[1]).name)
            copy = str(copy_path)
            if not copy_path.parent.exists() and str(copy_path.parent) not in self.dirs_made():   # launch_hold makes the spaced subfolder: ours to remove
                self.state.put("copy_dirs_made", [*self.dirs_made(), str(copy_path.parent)])
            if copy not in self.made():
                self.state.put("saves_made", [*self.made(), copy])
        return super().launch(spec)

    def ensure_profile(self, spec: psp.LaunchSpec) -> str:
        key = "|".join(spec.profile or ())
        status = [self.ct, "profile", "status", "--run-dir", str(self.run_dir), "--expect-run"]
        if self.state.get("profile_config") == key and self.env.run(status)[0] == 0:
            return f"profile of {spec.name} in place"
        argv = [self.ct, "profile", "apply", "--run-dir", str(self.run_dir), "--target", spec.target, *(spec.profile or ()),
                *(["--launch-anyway"] if self.opts.launch_anyway else [])]
        rc, out = self.env.run(argv)
        if rc != 0:
            raise Stop(f"`civ4-test profile apply` for {spec.name} refused or failed (exit {rc}):\n{out.rstrip()[-1500:]}",
                       "NEXT: read the refusal above (`civ4-test profile status --run-dir <run folder>`); fix the cause; then --resume")
        self.state.put("profile_config", key)
        return f"profile of {spec.name} applied"

    # ---- what the manager shows
    def manager_packs(self) -> list[dict] | None:
        """The packs of `civ4-test profile status --json` (the manager's read-only status), None when it could not be read as that."""
        rc, out = self.env.run([self.ct, "profile", "status", "--run-dir", str(self.run_dir), "--json"])
        if rc != 0 or "{" not in out:
            return None
        try:
            doc = json.loads(out[out.index("{"):])
        except ValueError:
            return None
        packs = doc.get("packs") if isinstance(doc, dict) else None
        return packs if isinstance(packs, list) else None

    # ---- where the stubs are (looked at, never written)
    def stub_paths(self) -> dict[str, pathlib.Path]:
        lay = self.layout
        return {VANILLA_STEM: lay.steam_docs / "PublicMaps" / f"{VANILLA_STEM}.py", C2C_STEM: lay.c2c / "PrivateMaps" / f"{C2C_STEM}.py"}

    # ---- the saves this run makes (the game writes them; the run removes them)
    def made(self) -> list[str]:
        return list(self.state.get("saves_made") or [])

    def dirs_made(self) -> list[str]:
        return list(self.state.get("copy_dirs_made") or [])

    def remove_made_saves(self) -> tuple[int, list[str]]:
        """Delete the saves this run made, and only those: each path was written to the state before the game made it, and its name must
        still begin with `cmlp5-`. Returns (problems, what was said)."""
        if self.running():
            return 1, ["a Civ4 game is running: the saves this run made are not removed"]
        said, bad = [], 0
        for name in self.made():
            path = pathlib.Path(name)
            if not path.name.startswith("cmlp5-"):
                said.append(f"{path}: not a save this run names; left")
                bad += 1
            elif path.exists():
                try:
                    path.unlink()
                    said.append(f"removed {path}")
                except OSError as exc:
                    said.append(f"{path} could not be removed: {exc}")
                    bad += 1
        for name in self.dirs_made():   # the spaced subfolder this run made: removed only when it is ours by name and empty
            d = pathlib.Path(name)
            if d.name != saves.COPY_SUBDIR:
                said.append(f"{d}: not the folder this run makes; left")
            elif d.is_dir():
                try:
                    d.rmdir()
                    said.append(f"removed {d}")
                except OSError as exc:
                    said.append(f"{d} not removed ({exc.strerror or exc}); it holds other files and is left")
        if not bad:
            self.state.put("saves_made", [])
            self.state.put("copy_dirs_made", [])
        return bad, said

    def cleanup(self) -> int:
        rc = super().cleanup()
        bad, said = self.remove_made_saves()
        for ln in said:
            self.say(AGENT_MARK + ln)
        return 1 if (rc or bad) else 0


# ------------------------------------------------------------------------------------------------ answers

def verdict(ok: bool | None, said: str) -> str:
    """PASS / FAIL when decided, UNDECIDED when the evidence does not say."""
    return f"{'UNDECIDED' if ok is None else 'PASS' if ok else 'FAIL'}: {said}"


def gen_lines(text: str, pack: str = PACK) -> list[re.Match]:
    return [m for m in GEN_LINE.finditer(text or "") if m.group("id") == pack]


def made_after_refusal(text: str, pack: str = PACK) -> list[re.Match]:
    """The generation lines that come after the pack's last REFUSED/PLAIN MAP line in the launch's PythonDbg.log: the generations that went
    through after a refusal. A generation line before it is the refused generation's own header (the C2C target logs it, then refuses)."""
    last = -1
    for m in re.finditer(r"^\[cmlpack:" + re.escape(pack) + r"\] .*$", text or "", re.M):
        if REFUSED_LINE.search(m.group(0)):
            last = m.end()
    return [g for g in gen_lines(text, pack) if g.start() > last]


def pack_log(text: str, pack: str = PACK) -> list[str]:
    return [ln.strip() for ln in (text or "").splitlines() if ln.startswith(f"[cmlpack:{pack}] ")]


def refusals(p: Phase5) -> list[str]:
    """The launch's lines that say the pack refused: its own log lines, and the traceback text in PythonErr.log (a launch's logs are its own:
    each launch starts them afresh)."""
    lines = [ln for ln in pack_log(p.pydbg(), p.plan.pack) if REFUSED_LINE.search(ln)]
    err = (p.env.pyerr_text() or "") if hasattr(p.env, "pyerr_text") else ""
    lines += [ln.strip() for ln in err.splitlines() if REFUSED_LINE.search(ln)]
    return lines


def describe_gens(gens: list[re.Match]) -> str:
    return (f"{len(gens)} generation line(s): " + "; ".join(f"version {g.group('version')}, contract {g.group('contract')}, target {g.group('target')}, "
                                                            f"grid {g.group('w')} x {g.group('h')}" for g in gens)) if gens else "no generation line in the log"


# ------------------------------------------------------------------------------------------------ the steps' functions

def stages_step(p: Phase5, repo: pathlib.Path | None) -> str:
    """P0: build the stage of version N and of N+1 with the map-script repository's own tool, into the run folder."""
    if repo is None:
        raise Stop("no civ4-map-scripts checkout is configured (CIV4_MAP_SCRIPTS_REPO or [paths] map_scripts_repo in harness/local.ini)",
                   "NEXT: set it; the pack stages are built with its tools/stage_pack.py")
    try:
        out_n, v_n, out_n1, v_n1 = pack_stages.build_pair(repo, p.plan.pack, p.run_dir / "stages")
    except pack_stages.StageError as exc:
        raise Stop(f"the pack stages could not be built: {exc}", "NEXT: fix it in the map-script repository; then --resume") from exc
    p.plan.stage_n, p.plan.stage_n1, p.plan.version_n, p.plan.version_n1 = out_n, out_n1, v_n, v_n1
    p.state.put("versions", [v_n, v_n1])
    p.answer("P0.stages", "P0", "the pack stages the run's profiles list (built by tools/stage_pack.py, verified by its --verify, outside every repository)",
             f"OBSERVED: {p.plan.pack} {v_n} and {v_n1}; same scripts and load contracts, only the version differs", "folder", f"{out_n} and {out_n1} under the run folder")
    return f"stages {v_n} and {v_n1} built"


def restore_versions(p: Phase5) -> None:
    v = p.state.get("versions")
    if v:
        p.plan.version_n, p.plan.version_n1 = v


def blocked_step(p: Phase5, qid: str, why: str) -> str:
    p.answer(qid, qid.split(".")[0], "the check of this phase", f"BLOCKED: {why}", "gap")
    return f"{qid}: blocked"


def status_step(p: Phase5, spec: psp.LaunchSpec, qid: str, expect: Expect, stubs: bool = True) -> str:
    """What civ4ml-manager says is installed once the phase's profile is applied: the pack's version and state, each script's availability
    and the unmet requirements, and (looked at, never read) whether each stub file is where the game lists it from."""
    packs = p.manager_packs()
    if packs is None:
        p.answer(f"{qid}.manager", spec.section, "the pack as civ4ml-manager reports it", "UNDECIDED: `civ4-test profile status --json` gave no readable packs", "gap")
        return f"{qid}: no manager status"
    mine = next((x for x in packs if x.get("id") == p.plan.pack), None)
    ev = f"`civ4-test profile status --run-dir <run folder> --json` after the apply of {spec.name}"
    if mine is None:
        ok = expect.absent
        p.answer(f"{qid}.manager", spec.section, "the pack as civ4ml-manager reports it", verdict(ok, "the pack is not installed" + ("" if ok else f" (expected {expect.version} {expect.state})")), "manager", ev)
    else:
        scripts = {s.get("name"): s for s in mine.get("scripts") or []}
        seen = [f"{n} {s.get('availability')}" + (f" ({'; '.join(s.get('reasons') or [])})" if s.get("reasons") else "") for n, s in scripts.items()]
        problems = [] if not expect.absent else ["the pack is still installed"]
        if expect.version and mine.get("version") != expect.version:
            problems.append(f"version {mine.get('version')}, expected {expect.version}")
        if expect.state and mine.get("state") != expect.state:
            problems.append(f"state {mine.get('state')}, expected {expect.state}")
        for name, allowed in expect.scripts:
            got = (scripts.get(name) or {}).get("availability")
            if got not in allowed:
                problems.append(f"{name} is {got}, expected {' or '.join(allowed)}")
        p.answer(f"{qid}.manager", spec.section, "the pack as civ4ml-manager reports it (version, state, each script's availability)",
                 verdict(not problems, f"{mine.get('id')} {mine.get('version')} {mine.get('state')}: {'; '.join(seen) or 'no scripts'}" + (f". {'; '.join(problems)}" if problems else "")), "manager", ev)
        unmet = [f"{n}: {', '.join(r.get('module', '?') + ' (' + str(r.get('level')) + ')' for r in (s.get('requirements') or []) if r.get('met') is not True)}"
                 for n, s in scripts.items() if any(r.get("met") is not True for r in (s.get("requirements") or []))]
        p.answer(f"{qid}.requirements", spec.section, "the requirements the manager shows as unmet", "OBSERVED: " + ("; ".join(unmet) if unmet else "none unmet"), "manager", ev)
    if stubs and p.layout is not None:
        want = not expect.absent
        found = {stem: path.exists() for stem, path in p.stub_paths().items()}
        wrong = [stem for stem, here in found.items() if here != want]
        p.answer(f"{qid}.stub-files", spec.section, f"the stubs `{VANILLA_STEM}.py` (the user's PublicMaps) and `{C2C_STEM}.py` (the mod's PrivateMaps), "
                 "where the game lists them from", verdict(not wrong, ", ".join(f"{s} {'present' if h else 'absent'}" for s, h in found.items())
                                                           + (f" (expected {'present' if want else 'absent'})" if wrong else "")),
                 "folder", "; ".join(f"{path} (looked at, not read)" for path in p.stub_paths().values()))
    return f"{qid}: manager {'absent' if mine is None else mine.get('version')}"


def new_game_evidence(p: Phase5, spec: psp.LaunchSpec) -> Callable[[], str | None]:
    """What says the new game of this launch started, or was decided: a refusal line of the pack (either kind of game); with a console, a
    game context (`context: game` and a map); with none (unmodded), the pack's generation line together with the loader's map-ready line."""
    def seen() -> str | None:
        why = refusals(p)
        if why:
            return f"the pack refused: {why[0]} [log]"
        if spec.console:
            return "the console shows a game (context: game, a map loaded) [console]" if p.env.look().state is Sight.MAP else None
        if gen_lines(p.pydbg(), p.plan.pack) and MAP_READY.search(p.env.log_text() or ""):
            return "the pack logged its generation line and the loader logged `phase=map-event event=ready` [log]"
        return None
    return seen


def start_new_game(p: Phase5, spec: psp.LaunchSpec) -> tuple[str, float] | None:
    """Wait for the launch's new game: the quickstart's (`guided.quickstart.await_start`: not honoured is a STOP, never a fallback), or with
    `--start operator` the operator's Custom Game block with the same detection. Returns (evidence, seconds), None when the game ended first."""
    seen = new_game_evidence(p, spec)
    stem, size = next(ph.quickstart for ph in PHASES if ph.code == spec.section and ph.quickstart)
    if p.start == "operator":
        title = C2C_TITLE if spec.mod else VANILLA_TITLE
        text = (f"{'Steam, C2C' if spec.mod else 'Steam, no mod'}: Main Menu > Single Player > Custom Game > Map: `{title}` > World Size: "
                f"{SIZE_TITLE[size]}; every other setting as it is shown > Start. The script waits up to {OPERATOR_START_LIMIT / 60:.0f} min, "
                "then stops and leaves the game running (start it or exit it, then --resume)")
        t0 = p.env.now()

        def seen_in_time() -> str | None:   # owner decision 2026-12-16: every operator block is bounded; nothing signals the game
            got = seen()
            if got is None and p.env.now() - t0 >= OPERATOR_START_LIMIT:
                raise Stop(f"the new game of {spec.name} was not started within {OPERATOR_START_LIMIT / 60:.0f} min of the Custom Game block; the "
                           "game is left running and was not signalled",
                           "NEXT: start the game as the block says (or exit it), then --resume (the block is shown again; a game started "
                           "meanwhile is detected at once; an exited game is launched again)", report.EXIT_STOP)
            return got
        how, got = p.ask(text, seen_in_time, p.det("the script reads the game's logs and console for the new game", ack="none"), ack=False,
                         stop_on_gone=False)
        return None if how == "gone" else (got, p.env.now() - t0)
    return quickstart.await_start(seen, lambda: spec.console and p.env.look().state is Sight.MENU, p.running, now=p.env.now, sleep=p.env.sleep,
                                  poll=p.opts.poll, timeout=p.quickstart_timeout, menu_timeout=p.menu_timeout, say=lambda m: p.say(AGENT_MARK + m),
                                  interrupted=p.interrupted, what=f"the quickstart of {spec.name} (Map={stem}, WorldSize={size})")


def new_game_step(p: Phase5, spec: psp.LaunchSpec, qid: str, expect: str, target_word: str, refusal_hint: str = "", version: str | None = None,
                  max_rows: int | None = None) -> str:
    """The launch's new game, then the judgement from its logs. `expect`: `generate` (one `[cmlpack:<id>]` generation line and no refusal),
    `refuse` (a refusal line naming `refusal_hint`) or `refuse-or-clamp` (a refusal naming `refusal_hint`, or a map of at most `max_rows`
    rows; a map over it is made as asked: a FAIL). A launch whose game the console shows after a refusal keeps that fact (`game_<launch>`):
    P4 loads its save there."""
    got = start_new_game(p, spec)
    if got is None:
        p.answer(f"{qid}.result", spec.section, "the new game from the pack's script", "FAIL: the game ended before the pack logged a generation or a refusal",
                 "process", "`civ4-test status`: the game process is gone")
        return f"{qid}: game gone"
    started, secs = got
    how_label = "console" if "[console]" in started else "log"
    p.answer(f"{qid}.started", spec.section, f"the new game of {spec.name} ({'quickstart' if p.start == 'quickstart' else 'the operator'}), {target_word}",
             f"OBSERVED: {started} after {secs:.0f} s", how_label,
             f"{spec.name}: " + ("the console's status and map probe" if how_label == "console" else "PythonDbg.log and the loader log, live"))
    p.after_delay(p.opts.settle)
    if spec.console and refusals(p) and p.env.look().state is not Sight.MAP:   # a refused map may still come up plain: give it the menu timeout
        t_end = p.env.now() + p.menu_timeout
        while p.env.now() < t_end and p.running() is not False and p.env.look().state is not Sight.MAP:
            p.env.sleep(p.opts.poll)
    p.state.put(f"game_{spec.name}", bool(spec.console and p.env.look().state is Sight.MAP))
    return judge(p, spec, qid, expect, target_word, refusal_hint, version, max_rows)


def judge(p: Phase5, spec: psp.LaunchSpec, qid: str, expect: str, target_word: str, refusal_hint: str, version: str | None, max_rows: int | None) -> str:
    ev = p.snapshot(qid)
    text = p.pydbg()
    gens = gen_lines(text, p.plan.pack)
    refused = refusals(p)
    pack_new = pack_log(text, p.plan.pack)
    where = f"{spec.name} PythonDbg.log and PythonErr.log of this launch (live, read while the game runs); {ev}"
    said = describe_gens(gens)
    if expect == "generate":
        ok: bool | None = (len(gens) == 1 and not refused) if (gens or refused) else None
        if refused:
            said += "; REFUSED: " + " | ".join(refused[:2])
        if gens and version and gens[0].group("version") != version:
            said += f"; the pack's version is {gens[0].group('version')}, expected {version}"
            ok = False
        p.answer(f"{qid}.result", spec.section, f"the new game from the pack's script ({target_word}): one generation, one `[cmlpack:{p.plan.pack}]` line",
                 verdict(ok, said), "log", where)
        if gens:
            caps = [ln for ln in pack_new if CAPABILITY_LINE.search(ln)]
            p.answer(f"{qid}.decisions", spec.section, "the capability decisions the pack logged for that generation", "OBSERVED: " + (" | ".join(caps[:8]) or "none logged"), "log", where)
    else:
        named = [ln for ln in refused if not refusal_hint or refusal_hint.lower() in ln.lower()]
        # The C2C target writes its generation line first and refuses after it (civ4-map-scripts targets/c2c.py `before_generation`: the
        # line, the capability decisions, then the latitude and minimap problems), so a line before the pack's last refusal is that refused
        # generation's header, not a map made; only a generation line after it is a generation that went through.
        if refused:
            headers = len(gens)
            gens = made_after_refusal(text, p.plan.pack)
            said = describe_gens(gens) if gens else (f"{headers} generation header line(s), each before the refusal (the refused generation's own)"
                                                     if headers else said)
        rows = [int(g.group("h")) for g in gens]
        if expect == "refuse-or-clamp" and not named and rows:
            limit = max_rows or STOCK_ROWS
            ok = max(rows) <= limit
            said += (f"; clamped to {max(rows)} rows (at most {limit})" if ok else f"; made as asked: {max(rows)} rows, more than {limit} without the minimap module")
        elif named:
            ok = not gens
            said = " | ".join(named[:3]) + (f"; but {said}" if gens else "")
        else:
            ok = False if (refused or gens) else None
            said = (" | ".join(refused[:3]) + f" (none names `{refusal_hint}`)" if refused else "no refusal line") + (f"; {said}" if gens else "")
        question = (f"the new game from the pack's script ({target_word}) is refused" + (f" naming `{refusal_hint}`" if refusal_hint else "")
                    + (f", or clamped to at most {max_rows} rows" if expect == "refuse-or-clamp" else ""))
        p.answer(f"{qid}.result", spec.section, question, verdict(ok, said), "log", where)
    return f"{qid}: {len(gens)} generation(s), {len(refused)} refusal line(s)"


def in_game(p: Phase5) -> re.Match | None:
    """The line that says the player entered the game after this launch's (last) generation: `IN_GAME_LINE`, the Dawn of Man screen."""
    text = p.pydbg() or ""
    gens = gen_lines(text, p.plan.pack)
    return IN_GAME_LINE.search(text, gens[-1].end()) if gens else None


def play_game_text() -> str:
    return f"{PLAY_GAME_TEXT} The script waits up to {P1_TOUCH_LIMIT / 60:.0f} min; without it the capture is left UNDECIDED."


def minimap_capture_step(p: Phase5, spec: psp.LaunchSpec, qid: str) -> str:
    """A capture of the game window once the game is ENTERED, kept as evidence of the minimap of the wide game. The unmodded game stops at
    the end of the load on "Finishing / Play Game" (run 20261216-080818: the old capture fired at the loader's map-ready line and kept that
    screen, byte-identical to the new-game capture of 1 s before). So: the operator clicks Play Game (P1's first touch, bounded by
    `P1_TOUCH_LIMIT`; no ack), the script waits for `IN_GAME_LINE` after the generation, lets the screen settle, captures, and compares the
    picture with the new-game capture. It never PASSes: OBSERVED [screenshot] when the capture was taken after the signal and differs from the
    loading-screen capture; UNDECIDED [gap] with no signal, a failed capture, or the same picture. What it verifies is only that the frame is
    a later screen than the loading screen; whether the minimap shows, and renders correctly, is read from the image after the run (FIX-001)."""
    name = p.shot_name(qid.split(".")[-1])
    question = "a capture of the wide game's window once the game is entered, its minimap included (read after the run; not judged here)"

    def undecided(why: str) -> str:
        p.answer(qid, spec.section, question, f"UNDECIDED: {why}", "gap")
        return f"{qid}: undecided"
    if p.running() is False:
        return undecided("the game had ended before it was entered")
    seen = in_game(p)
    if seen is None:
        p.live.show(qid, play_game_text(), qid)
        t0 = last = p.env.now()
        while seen is None and p.env.now() - t0 < P1_TOUCH_LIMIT and p.running() is not False:
            if p.interrupted():
                p.live.confirm()
                raise Stop("interrupted while waiting for Play Game (the game was not touched)", "NEXT: --resume", 130)
            p.env.sleep(p.opts.poll)
            if p.env.now() - last >= REPRINT_EVERY:
                last = p.env.now()
                p.live.reprint()
            seen = in_game(p)
        p.live.confirm()
    if seen is None:
        return undecided("the game was not entered (no `2 SCREEN TURNED ON` line after the generation) "
                         + ("before it ended" if p.running() is False else f"within {P1_TOUCH_LIMIT / 60:.0f} min: Play Game was not clicked") + "; no capture taken")
    p.after_delay(p.opts.settle)
    rc = p.env.capture(name)
    if rc != 0:
        return undecided(f"no capture (`spike capture --name {name}` exit {rc}: a blank frame, no window, or the display locked)")
    earlier_name = p.shot_name(f"{spec.section}.new")
    now_file, earlier = p.shot_file(name), p.shot_file(earlier_name)
    if now_file is None or earlier is None or not now_file.is_file() or not earlier.is_file():
        return undecided(f"captured as {name}.png after the game was entered, but there is no new-game capture ({earlier_name}.png) to tell it from "
                         "the loading screen")
    if now_file.read_bytes() == earlier.read_bytes():
        return undecided(f"captured as {name}.png after the game was entered, but it is the same picture as the new-game capture {earlier_name}.png "
                         "(the screen had not changed)")
    p.answer(qid, spec.section, question,
             f"OBSERVED: captured as {name}.png after the game was entered (the Dawn of Man screen came up after the generation [log]); it differs "
             f"from the new-game capture {earlier_name}.png (the loading screen). Whether it shows the minimap is read from the image",
             "screenshot", f"captures/{name}.png; captures/{earlier_name}.png; {spec.name} PythonDbg.log (live): `2 SCREEN TURNED ON` after the generation line")
    return f"{qid}: captured after the game was entered"


def minimap_drawn_step(p: Phase5, spec: psp.LaunchSpec, qid: str) -> str:
    """Whether the minimap module drew the WHOLE grid of the new game, from its own lines in the live loader log (owner request 2026-12-16:
    run 20261216-090152's capture showed an unexplored, black minimap at turn 0, so the picture cannot say it). PASS [log] when the module
    took over the create for the generation's grid (`create takes over grid=WxH`) and the first fill after it drew an image of W x scale by
    H x scale texels over the whole rectangle (every column and every row; FIX-001 items 1 and 5); FAIL when it did not take over that grid,
    drew nothing, or drew less; UNDECIDED with no generation line or no loader log. What it does not show is what the player sees: the fog
    is the engine's own layer over the image (FIX-001 item 7), and the module cannot be asked to reveal the map unmodded (no console:
    CEF-005 item 22). Needs no touch: the lines come during the load, before the map-ready line the new game is detected by."""
    question = ("the minimap module drew the whole grid of the wide map: it took over the create for the generation's grid and filled "
                "grid x scale texels, every column and row (its own loader log lines)")
    gens = gen_lines(p.pydbg(), p.plan.pack)
    if not gens:
        p.answer(qid, spec.section, question, "UNDECIDED: no generation line of the pack, so no grid to hold the module's lines to", "gap")
        return f"{qid}: no grid"
    w, h = int(gens[-1].group("w")), int(gens[-1].group("h"))
    log = p.env.log_text()
    if not log:
        p.answer(qid, spec.section, question, "UNDECIDED: the loader log of the launch could not be read", "gap")
        return f"{qid}: no loader log"
    where = f"{spec.name} loader log (live), the minimap module's lines (modules/minimap/core/takeover.cpp)"
    problems = [m.group("what") for m in MAP_IMAGE_PROBLEM.finditer(log)]
    # The LAST takeover of the launch is the one of the map the player has (a log may hold several; an earlier map of the same grid, drawn
    # whole, must not vouch for a later one), and its fill is the first one after it and before any later takeover.
    every = list(MAP_IMAGE_TAKEOVER.finditer(log))
    took = every[-1:] if every and (int(every[-1].group("w")), int(every[-1].group("h"))) == (w, h) else []
    fill = MAP_IMAGE_FILL.search(log, took[-1].end()) if took else None
    noted = ("; the module's WARN/ERROR lines: " + " | ".join(problems[:3])) if problems else ""
    if not took:
        others = [f"{m.group('w')}x{m.group('h')}" for m in MAP_IMAGE_TAKEOVER.finditer(log)]
        said = (f"no `create takes over grid={w}x{h}` line for the generation's grid {w} x {h}"
                + (f" (it took over {', '.join(others)}, the last one decides)" if others else "") + noted
                + "; the stock path cannot draw more than 204 columns at the engine's scale (FIX-001)")
        ok = False
    elif fill is None:
        said, ok = f"`{took[-1].group(0)}`, but no `fill drawn` line after it: the image was never drawn{noted}", False
    else:
        s = int(took[-1].group("s"))
        iw, ih = int(fill.group("iw")), int(fill.group("ih"))
        rect = tuple(int(fill.group(k)) for k in ("x0", "y0", "x1", "y1"))
        ok = (iw, ih) == (w * s, h * s) and rect == (0, 0, iw, ih)
        said = (f"grid {w} x {h}: `create takes over grid={w}x{h} scale={s} route={took[-1].group('route')}`, then `fill drawn path={fill.group('path')} "
                f"image={iw}x{ih} rect={rect[0]},{rect[1]}-{rect[2]},{rect[3]}`; "
                + (f"the image is the whole grid, {w} columns by {h} rows at {s} texels a plot" if ok
                   else f"expected image={w * s}x{h * s} over its whole rectangle ({w} x {h} plots at {s} texels a plot)") + noted)
    p.answer(qid, spec.section, question, verdict(ok, said), "log", where)
    return f"{qid}: {'whole grid drawn' if ok else 'not drawn whole'}"


def save_step(p: Phase5, spec: psp.LaunchSpec, qid: str) -> str:
    """The game is saved through the console under a name this run owns (written to the state first, so a crash leaves the removal possible),
    and recorded as a save this run made (`saves.write_record` under the run folder, with the run's id): the console load of P4 accepts only
    such a save (`console_load`, `not-run-save`)."""
    import quick_slot
    name = p.plan.save_name()
    host, _win = p.env.save_target(name)
    if p.state.get("fp_save") and host.is_file():
        return f"{name} was already saved"
    if host.exists():
        raise Stop(f"{host} already exists; a save is never overwritten or removed unless this run made it", "NEXT: the operator moves it away, then --resume")
    p.state.put("saves_made", [*p.made(), str(host)])
    host, fp = p.flow.create_save(name)
    try:
        saves.write_record(p.run_dir, name, host, saves.sha256_file(host), map_script=C2C_STEM, run_id=quick_slot.run_id_of(p.run_dir),
                           grid={"grid_w": fp.w, "grid_h": fp.h}, kind="pack-phase5")
    except FileExistsError:
        pass   # a resumed run re-saved over its own file: the record of the first save stays (the console load then compares its sha256)
    p.state.put("fp_save", fp.as_dict())
    p.answer(qid, spec.section, f"the console saved the generated game as {name}", f"OBSERVED: {host.stat().st_size} bytes; map fingerprint {fp.short()}", "console",
             f"{host.name} in the Saves folder, recorded in the run folder's spike-saves; the run removes the save at the end")
    return f"{qid}: saved {host.name}"


def reads_step(p: Phase5, spec: psp.LaunchSpec, qid: str, kind: str) -> str:
    """The options and latitudes the game reports now (console, read only). `gen`: keep them as the generation's. `load`: compare with them
    (PASS when identical: the engine calls no map-script hook on a load, so these are the values the save kept, not a fresh answer of the
    pack); `note`: compare and only record what differs."""
    kv = reads.read_map(p.env) if p.running() is not False else None
    if kv is None:
        p.answer(f"{qid}.reads", spec.section, "the options and latitudes the game reports", "UNDECIDED: the console gave no answer", "gap")
        return f"{qid}: no console"
    ev = f"read-only console request in {spec.name} (CyMap.getCustomMapOption, CyPlot.getLatitude)"
    if kind == "gen":
        p.state.put("gen_reads", kv)
        p.answer(f"{qid}.reads", spec.section, "the options and the latitude at three rows, as the game reports them at generation", f"OBSERVED: {reads.show(kv)}", "console", ev)
        return f"{qid}: {reads.show(kv)}"
    then = p.state.get("gen_reads") or {}
    diff = reads.differences(kv, then) if then else ["no generation read to compare with"]
    if kind == "load":
        p.answer(f"{qid}.reads", spec.section, "the options and latitudes after the load, against the game as generated: the values the save kept "
                 "(the engine calls no map-script hook on a load; the pack version shows in the row pulls)",
                 verdict(not diff and bool(then), "identical" if not diff else "DIFFERENT (generation -> now): " + ", ".join(diff)), "console", ev)
    else:
        p.answer(f"{qid}.reads", spec.section, "what differs in the loaded game once the pack is gone: the same reads against the game as generated",
                 "OBSERVED: " + ("nothing differs (the option values and the three latitudes)" if not diff else "differs (generation -> now): " + ", ".join(diff)), "console", ev)
    return f"{qid}: {'same' if not diff else 'differs'}"


def regen_record(p: Phase5, text: str) -> dict | None:
    """The pack's own record of one regeneration, from the PythonDbg.log text it wrote: its seed words and its generation lines (the
    `[cmlpack:<id>]` lines from the LAST generation header in `text` to the first summary line after it; the version strings of both stages
    and a line's wall time made neutral, the module imports are not pack lines). A pack line outside that span (the stub's body-import line
    of a first hook call, anything after the summary) is not the regeneration's and is not compared. None until the closing summary line
    after the header is there (the log may not be flushed yet), or when no header or no seed words were logged."""
    lines = pack_log(text, p.plan.pack)
    heads = [i for i, ln in enumerate(lines) if GEN_LINE.match(ln)]
    if not heads:
        return None
    end = next((i for i in range(heads[-1], len(lines)) if SUMMARY_LINE.search(lines[i])), None)
    if end is None:
        return None
    lines = lines[heads[-1]:end + 1]
    seeds = [m.group(1).split() for ln in lines if (m := SEED_LINE.search(ln))]
    if not seeds:
        return None
    versions = [v for v in (p.plan.version_n, p.plan.version_n1) if v]

    def neutral(ln: str) -> str:
        for v in versions:
            ln = ln.replace(f"version {v},", "version <version>,")
        return TIMING.sub("took <t> s", ln)
    return {"seed": " ".join(seeds[0]), "lines": [neutral(ln) for ln in lines]}


def regen_pack_lines(p: Phase5, before: int) -> dict | None:
    """Wait (at most `REGEN_LOG_WAIT`) for the regeneration's pack lines in the live PythonDbg.log after offset `before`."""
    t0 = p.env.now()
    while True:
        rec = regen_record(p, (p.pydbg() or "")[before:])
        if rec is not None or p.env.now() - t0 >= REGEN_LOG_WAIT or p.running() is False:
            return rec
        p.env.sleep(p.opts.poll)


def regen_step(p: Phase5, spec: psp.LaunchSpec, qid: str, kind: str) -> str:
    """The same saved game regenerated through the console (`regenerateMap()`, single player at turn 0: `Flow.regenerate`). `gen` (P2, pack N):
    keep the pack's own record of the regeneration (its seed words and generation lines) and the map's fingerprint. `update` (P3, pack N+1,
    the save of P2 loaded): judge from the pack's own log (owner decision 2026-12-16, investigation-p3-p5 Q1). Other seed words: UNDECIDED
    (the load did not give the same map stream, so nothing is said of the pack); the same seed words and other generation lines: FAIL (the
    same seed no longer gives the same map: PACK-001 R6); both the same: PASS. The map digest is only an OBSERVED note: after the script the
    engine's start-position step (`setInitialItems`: `assignStartingPlots`, `normalizeStartingPlots`) draws the game's own random stream, which
    a load does not hold fixed, so the digest can differ around the start plots with the pack's output unchanged. No control run."""
    ev = f"`regenerateMap()` through the console in {spec.name}; the map digest of the game after it (`Flow.fingerprint`)"
    question = "the same saved game regenerated under the updated pack: the same pack output from the same seed (PACK-001 R6)"
    if kind == "update" and not p.state.get("regen_done"):
        p.answer(f"{qid}.pack", spec.section, question, "BLOCKED: P2 made no regeneration to compare with", "gap")
        return f"{qid}: blocked"
    if kind == "update" and not p.state.get(f"loaded_{spec.name}"):
        p.answer(f"{qid}.pack", spec.section, question, "BLOCKED: the save of P2 did not load in this launch", "gap")
        return f"{qid}: blocked"
    before = len(p.pydbg() or "")
    status = p.flow.regenerate()
    if status != "regenerated":
        p.answer(f"{qid}.map", spec.section, "the saved game regenerated through the console", f"UNDECIDED: the game did not offer it ({status}); nothing was forced", "gap")
        return f"{qid}: {status}"
    fp = p.flow.fingerprint()
    rec = regen_pack_lines(p, before)
    pack_ev = f"{spec.name} PythonDbg.log (live): the `[cmlpack:{p.plan.pack}]` lines this regeneration wrote, from its header to its summary"
    if kind == "gen":
        p.state.put("regen_pack", rec)
        p.state.put("regen_done", True)
        if fp is not None:
            p.state.put("fp_regen", fp.as_dict())
        p.answer(f"{qid}.pack", spec.section, "the pack's own record of the regeneration under the pack of this launch (kept to compare after the update)",
                 f"OBSERVED: seed words {rec['seed']}; {len(rec['lines'])} pack line(s)" if rec else
                 f"OBSERVED: no complete pack record of the regeneration within {REGEN_LOG_WAIT:.0f} s (no seed words or no summary line)",
                 "log" if rec else "gap", pack_ev if rec else "")
        p.answer(f"{qid}.map", spec.section, "the saved game regenerated once under the pack of this launch",
                 f"OBSERVED: map fingerprint {fp.short()}" if fp else "OBSERVED: the regenerated map's fingerprint could not be read", "console" if fp else "gap", ev if fp else "")
        return f"{qid}: regenerated" + (f" {fp.short()}" if fp else "")
    then = p.state.get("regen_pack")
    if not then or not rec:
        ok: bool | None = None
        said = ("P2's regeneration left no complete pack record" if not then else
                f"this regeneration left no complete pack record within {REGEN_LOG_WAIT:.0f} s (no seed words or no summary line)")
    elif then["seed"] != rec["seed"]:
        ok, said = None, (f"other seed words: {rec['seed']} now, {then['seed']} under the old version: the load did not give the same map stream, "
                          "so this says nothing of the pack")
    else:
        diff = [(a, b) for a, b in zip(then["lines"], rec["lines"]) if a != b]
        if len(then["lines"]) != len(rec["lines"]):
            diff.append((f"{len(then['lines'])} lines", f"{len(rec['lines'])} lines"))
        ok = not diff
        said = (f"seed words {rec['seed']} in both; the {len(rec['lines'])} generation lines are the same (versions and timings aside)" if ok else
                f"seed words {rec['seed']} in both, but the generation lines differ: {diff[0][0]!r} before, {diff[0][1]!r} now ({len(diff)} difference(s))")
    p.answer(f"{qid}.pack", spec.section, question, verdict(ok, said), "log",
             f"{pack_ev}; P2's from its own launch, kept in the run state")
    before_fp = p.state.get("fp_regen")
    if fp is None:
        note = "the regenerated map's fingerprint could not be read"
    else:
        old = Fingerprint.from_dict(before_fp) if before_fp else None
        same = old is not None and old.digest == fp.digest and (old.w, old.h) == (fp.w, fp.h)
        note = (f"map digest {fp.short()}, " + ("equal to P2's regeneration" if same else f"P2's regeneration was {old.short()}" if old else "no P2 digest")
                + ". Not a check: after the script the engine's start-position step (setInitialItems: assignStartingPlots, normalizeStartingPlots) "
                  "draws the game's random stream, which a load does not hold fixed")
    p.answer(f"{qid}.map", spec.section, "the map digest after the regeneration (a note on the engine's start-position step, not a check of the pack)",
             f"OBSERVED: {note}", "console" if fp else "gap", ev if fp else "")
    return f"{qid}: {'same' if ok else 'differs' if ok is False else 'undecided'}"


def loader_log_step(p: Phase5, spec: psp.LaunchSpec, qid: str, version: str | None) -> str:
    """The loader log's own lines on the latitude hook after a load: the adapter's pulls of the pack's row functions (the one pack code a load
    runs, so the evidence of which pack version answers), recorded as OBSERVED. No WARN is expected and none is looked for (owner decision
    2026-12-16): a save whose script is gone has no row functions, which means the whole grid, logged at DEBUG (FIX-002 l.13), and latitude
    lines play no part in any check (the 2026-12-15 ruling, `guided/flow.py`)."""
    log = p.env.log_text() or ""
    calls = ROW_CALL.findall(log)
    ev = f"{spec.name} loader log (live)"
    which = (f"; the pack installed is {version} as the manager reports it (`.status.manager`), so these answers are that version's [inferred]"
             if version else "; no pack is installed")
    p.answer(f"{qid}.row-pulls", spec.section, "the latitude adapter's pulls of the pack's row functions after the load (loader log): the pack-version evidence",
             "OBSERVED: " + (", ".join(f"{fn} {res}" for fn, res in list(dict.fromkeys(calls))[:6]) + f" ({len(calls)} call(s))" + which
                             if calls else "no mapscript-call line for the row functions"),
             "log" if calls else "gap", ev if calls else "")
    return f"{qid}: {len(calls)} pull(s)"


def saved_game(p: Phase5) -> Callable[[], str | None]:
    """The console shows the save of P2: a game context and the same map fingerprint."""
    fp = Fingerprint.from_dict(p.state.get("fp_save"))

    def detect() -> str | None:
        if p.env.look().obs is None:
            return None
        got = p.flow.fingerprint()
        return f"the console shows the saved game ({got.short()})" if got is not None and got.same_game(fp) else None
    return detect


def after_load(p: Phase5, spec: psp.LaunchSpec, qid: str, kind: str, version: str | None) -> None:
    p.state.put(f"loaded_{spec.name}", True)
    p.after_delay(p.opts.settle)
    reads_step(p, spec, qid, kind)
    loader_log_step(p, spec, qid, version)


def launch_load_step(p: Phase5, spec: psp.LaunchSpec, qid: str, kind: str, version: str | None) -> str:
    """The save of P2, loaded by the game at launch (`--load-save`): the console proves it (the same map fingerprint), then the reads and the
    row pulls. There is no operator fallback: a load the console does not show in time is UNDECIDED, a game that ends is a FAIL."""
    if not p.state.get("fp_save"):
        p.answer(f"{qid}.load", spec.section, "the save of P2 loads", "BLOCKED: P2 made no save (it did not run, or its generation or save failed)", "gap")
        return f"{qid}: blocked"
    if not p.state.get(f"load_at_launch_{spec.name}"):
        p.answer(f"{qid}.load", spec.section, "the save of P2 loads", "BLOCKED: the launch did not load it (the save or the save-copy folder was missing)", "gap")
        return f"{qid}: blocked"
    base, t0 = psp.Base(p), p.env.now()
    detect = saved_game(p)
    p.say(f"{AGENT_MARK}{qid}: the save is loaded at launch; waiting up to {LOAD_AT_LAUNCH_WAIT:.0f} s for the console to show it")
    seen = None
    while p.env.now() - t0 < LOAD_AT_LAUNCH_WAIT and p.running() is not False:
        seen = detect()
        if seen:
            break
        if p.interrupted():
            raise Stop("interrupted while the save loaded at launch (the game was not touched)", "NEXT: --resume", 130)
        p.env.sleep(p.opts.poll)
    if seen:
        p.answer(f"{qid}.load", spec.section, "the save of P2 loads", f"PASS: {seen}, in a game that loaded it at launch (`--load-save`)", "console",
                 f"{spec.name}: the console's map fingerprint equals the save's")
        after_load(p, spec, qid, kind, version)
        return f"{qid}: loaded"
    if p.running() is False:
        p.answer(f"{qid}.load", spec.section, "the save of P2 loads", "FAIL: the game ended after the load at launch", "process", f"pid {base.pid} no longer present (`civ4-test status`)")
        psp.exit_answer(p, spec, qid, "the load at launch", base, t0)
        return f"{qid}: game gone"
    p.answer(f"{qid}.load", spec.section, "the save of P2 loads", f"UNDECIDED: the console did not show the saved game {LOAD_AT_LAUNCH_WAIT:.0f} s after the launch",
             "console", f"{spec.name}: the console's map fingerprint, read every {p.opts.poll:g} s")
    return f"{qid}: not shown"


def console_load_step(p: Phase5, spec: psp.LaunchSpec, qid: str, version: str | None) -> str:
    """P4 in one launch: after the refused quickstart, the save of P2 loaded through the console in the game that came up (`console_load`: the
    one fixed request, AUT-002 Decision 2; a run save in a run-owned single-player game, CEF-005 item 16), accepted only by the load verdict
    (`game_epoch` above the baseline and the save's map fingerprint). With no game context the load moves to the launch P4b (`--load-save`);
    a refusal of the kind of game or of the save is a STOP."""
    import console_load as CL
    if not p.state.get("fp_save"):
        p.answer(f"{qid}.load", spec.section, "the save of P2 loads", "BLOCKED: P2 made no save (it did not run, or its generation or save failed)", "gap")
        return f"{qid}: blocked"
    if not p.state.get(f"game_{spec.name}"):
        p.state.put("p4_relaunch", True)
        p.answer(f"{qid}.route", spec.section, "where the save of P2 is loaded", "OBSERVED: the refused quickstart left no game context, so the console cannot load "
                 "it here: the launch P4b loads it at launch (`--load-save`)", "console", f"{spec.name}: the console's status had no `context: game`")
        return f"{qid}: moved to P4b"
    host, win = p.env.save_target(p.plan.save_name())
    attempt = p.env.console_load(host, win, p.run_dir, p.run_dir)
    if attempt.word in (CL.GATE_KIND, CL.NOT_RUN_SAVE):
        raise Stop(f"the console load was refused ({attempt.word}): {attempt.detail}",
                   "NEXT: no operator load is asked for: the owner decides; --resume only after that, or --cleanup", report.EXIT_STOP)
    if attempt.word not in (CL.CALLED, CL.UNKNOWN_REPLY):
        p.state.put("p4_relaunch", True)
        p.answer(f"{qid}.route", spec.section, "where the save of P2 is loaded", f"OBSERVED: the console route refused it ({attempt.word}: {attempt.detail}): the "
                 "launch P4b loads it at launch", "console", f"{spec.name}: the console's reply")
        return f"{qid}: moved to P4b"
    detect = saved_game(p)
    t0 = p.env.now()
    seen = None
    while p.env.now() - t0 < CONSOLE_LOAD_WAIT and p.running() is not False:
        epoch = p.env.epoch()
        if epoch is not None and attempt.baseline is not None and epoch > attempt.baseline:
            seen = detect()
            if seen:
                break
        p.env.sleep(p.opts.poll)
    if not seen:
        p.answer(f"{qid}.load", spec.section, "the save of P2 loads through the console", f"FAIL: no load of the save in {CONSOLE_LOAD_WAIT:.0f} s after the console's "
                 f"`{attempt.word}` (game_epoch was {attempt.baseline} before the call)", "console", f"{spec.name}: the console's game_epoch and map fingerprint")
        return f"{qid}: not loaded"
    p.answer(f"{qid}.load", spec.section, "the save of P2 loads through the console", f"PASS: {seen}; game_epoch rose above {attempt.baseline} after the call",
             "console", f"{spec.name}: the console's game_epoch and the map fingerprint equal to the save's")
    after_load(p, spec, qid, "load", version)
    return f"{qid}: loaded through the console"


def catalogue_step(p: Phase5, spec: psp.LaunchSpec, qid: str, want: dict[str, bool]) -> str:
    """Which of the two entries the game would list, from its own start-up catalogue in the launch's complete PythonDbg.log (collected after
    the exit): a stem's `EntryPoint module:` line, and the placed stub defining no `getModPath` (the known exception). `[log]+[inferred]`:
    the line is a fact of the log; that it stands for the list entry is the calibration's inference (`CALIBRATION`)."""
    log = p.launch_dir(spec) / "logs" / "PythonDbg.log"
    if not log.is_file():
        p.answer(f"{qid}.catalogue", spec.section, "the entries the game lists, from its start-up catalogue", "UNDECIDED: no PythonDbg.log was collected for this launch", "gap")
        return f"{qid}: no log"
    names = {m.group(1).lower() for m in CATALOGUE_LINE.finditer(log.read_text(errors="replace"))}
    if not names:
        p.answer(f"{qid}.catalogue", spec.section, "the entries the game lists, from its start-up catalogue",
                 "UNDECIDED: the log has no `EntryPoint module:` line at all (logging off, or another start-up path)", "gap")
        return f"{qid}: no catalogue"
    out = []
    for stem, listed in want.items():
        in_log = stem.lower() in names
        stub = p.stub_paths()[stem]
        try:
            own = (GET_MOD_PATH.search(stub.read_text(errors="replace")) is not None) if stub.is_file() else None
        except OSError:
            own = None
        ok = in_log == listed and not (in_log and own)
        said = (f"`EntryPoint module:{stem.lower()}` {'present' if in_log else 'absent'} among {len(names)} start-up lines; the stub at {stub} "
                + ("defines getModPath (it may be hidden from the list)" if own else "defines no getModPath" if own is False else "is not there")
                + f" (expected {'listed' if listed else 'not listed'})")
        p.answer(f"{qid}.{'c2c' if stem == C2C_STEM else 'vanilla'}", spec.section, f"is `{stem}` in the Map list ({spec.title}), from the start-up catalogue",
                 verdict(ok, said), "log+inferred", f"{spec.name}/logs/PythonDbg.log, complete (after the exit); {CALIBRATION}")
        out.append(f"{stem} {'in' if in_log else 'out'}")
    return f"{qid}: " + ", ".join(out)


def drop_contract_step(p: Phase5, qid: str) -> str:
    """The update that drops a load contract needs a pack whose newer version no longer answers an older contract. The repository holds one
    contract (`load_contracts=1`) and no such pack, so there is nothing honest to stage; it is named, not run."""
    p.answer(qid, "P3", "an update that drops a load contract, after the user's consent, and the documented warning case",
             "BLOCKED: no pack version in the map-script repository drops a contract (rapid_rotator has one, contract 1); this needs a second contract in a "
             "released pack, then a stage that keeps only the newer one (PACK-001 item 8)", "gap")
    return f"{qid}: blocked"


def saves_step(p: Phase5) -> str:
    bad, said = p.remove_made_saves()
    for ln in said:
        p.say(AGENT_MARK + ln)
    if bad:
        raise Stop(f"{bad} save(s) this run made could not be removed", "NEXT: look at the lines above; `civ4-test pack-phase5 --cleanup`")
    return f"removed the saves this run made ({len(said)} action(s))"


def summary_step(p: Phase5) -> str:
    counts = {v: 0 for v in VERDICTS}
    for a in p.results.items.values():
        word = a.answer.split(":", 1)[0].strip()
        if word in counts:
            counts[word] += 1
    line = f"build {p.plan.target}: " + ", ".join(f"{n} {v}" for v, n in counts.items())
    p.results.note(line)
    return line


def reconcile_console(p: Phase5) -> str:
    host = p.env.save_target(p.plan.save_name())[0]
    if p.state.get("fp_save") and host.is_file():
        return "done"
    if host.exists():
        raise Stop(f"{host} exists but this run did not finish saving it", "NEXT: the operator decides about it; `civ4-test pack-phase5 --cleanup`")
    return "redo"


def gen_console(p: Phase5, spec: psp.LaunchSpec) -> str:
    """After the generation: wait for the console, keep the options and latitudes, save the game and regenerate it once."""
    obs = p.flow.wait_console("the new game", timeout=waits.LAUNCH_TO_GAME)   # was 300; the new game of P2, P4, P6, P7 took 21 to 31 s (waits.py)
    if obs is None:
        raise Stop("the console shows no game after the generation", "NEXT: --resume (the launch runs again), or --cleanup")
    if p.flow.fingerprint() is None:
        raise Stop("the console shows no map fingerprint", "NEXT: --resume (the launch runs again), or --cleanup")
    reads_step(p, spec, "P2.new", "gen")
    save_step(p, spec, "P2.save")
    regen_step(p, spec, "P2.regen", "gen")
    return "P2: generation reads kept, game saved, map regenerated once"


# ------------------------------------------------------------------------------------------------ the steps

def agent(sec: str, id_: str, title: str, what: str, fn: Callable[[Phase5], str], skip: Callable[[Phase5], str | None] | None = None) -> Step:
    return Step(id_, sec, title, [Act(AGENT, what, fn)], skip=skip)


def no_save(c: Phase5) -> str | None:
    return None if c.state.get("fp_save") else "BLOCKED: P2 made no save, so there is nothing to load (it did not run, or its generation or save failed)"


def build_steps(p: Phase5, phases: list[str], skip_c2c: bool, repo: pathlib.Path | None) -> list[Step]:
    pl = p.plan
    steps: list[Step] = [Step("P0.repl", "P0", "AgentRepl write mode is on (the console saves the game); never switched on by the script",
                              acts=[Act(AGENT, "read `civ4-test status`: ENABLE and ENABLE_WRITE must be True, else STOP", psp.repl_write_step)]),
                         agent("P0", "P0.stages", "build the pack stages N and N+1 with tools/stage_pack.py (outside every repository)",
                               f"python3 -I <map-scripts>/tools/stage_pack.py <definition> --out <run folder>/stages/N|N1/{pl.pack}, then --verify each", lambda c: stages_step(c, repo))]
    ini = (psp.INI_QUIET, psp.INI_LOGGING)
    titles = {"P1": "unmodded, pack N", "P2": "Caveman2Cosmos, pack N", "P3": "Caveman2Cosmos, pack N+1 (updated)", "P4": "Caveman2Cosmos, pack N+1 load-only",
              "P4b": "Caveman2Cosmos, pack N+1 load-only, the save loaded at launch", "P5": "Caveman2Cosmos, pack removed",
              "P6": "Caveman2Cosmos, latitude module left out", "P7": "Caveman2Cosmos, minimap module left out"}

    def spec_of(ph: Phase, name: str | None = None, load: bool | None = None) -> psp.LaunchSpec:
        key = name or ph.code
        loads = ph.load if load is None else load
        quick = ph.quickstart if (p.start == "quickstart" and not loads) else None
        return psp.LaunchSpec(f"{key}-{ph.name}", ph.code, pl.target, ph.mod, True, ini, f"{pl.target}: {titles[key]}", profile=pl.profile(ph),
                              load_save=pl.save_name() if loads else None, quickstart=quick)

    def new(code: str, spec: psp.LaunchSpec, title: str, expect: str, word: str, **kw) -> Step:
        stem, size = next(ph.quickstart for ph in PHASES if ph.code == code)
        how = f"quickstart: Map={stem}, WorldSize={size}" if p.start == "quickstart" else f"the operator's Custom Game block (--start operator; up to {OPERATOR_START_LIMIT / 60:.0f} min)"
        return agent(code, f"{code}.new", title, f"wait for the new game ({how}; not honoured is a STOP), then judge it from the logs",
                     lambda c, s=spec: new_game_step(c, s, f"{code}.new", expect, word, **kw))

    for ph in PHASES:
        code = ph.code
        if code not in phases:
            continue
        if ph.mod and skip_c2c:
            steps.append(agent(code, f"{code}.blocked", f"{code}: {ph.what} (blocked: no Caveman2Cosmos on this copy)", "record the phase as BLOCKED (--skip-c2c)",
                               lambda c, q=f"{code}.phase", w=ph.what: blocked_step(c, q, f"{w}: the copy has no Caveman2Cosmos (--skip-c2c)")))
            continue
        spec = spec_of(ph)
        after: list[Step] = []
        if code == "P2":
            middle = [
                agent(code, f"{spec.name}.status", "P2: what the manager reports for pack N", "read `civ4-test profile status --json` and the stub files",
                      lambda c, s=spec, ph=ph: status_step(c, s, "P2.status", Expect(version=c.plan.version_n, state="enabled", scripts=script_expectation(ph)))),
                new(code, spec, "P2: the new game from the C2C script (smallest world size)", "generate", "Caveman2Cosmos"),
                Step("P2.console", code, "P2: read the generation's options and latitudes, save the game (the run removes the save at the end), regenerate it once", risky=True,
                     acts=[Act(AGENT, "read the options and three latitudes; save through the console as " + pl.save_name() + " (recorded as a run save); regenerate the map once",
                               lambda c, s=spec: gen_console(c, s))], reconcile=reconcile_console)]
            after = [agent(code, "P2.catalogue", "P2: the start-up catalogue (the C2C entry in, the vanilla one out)", "read the launch's complete PythonDbg.log",
                           lambda c, s=spec: catalogue_step(c, s, "P2.catalogue", {C2C_STEM: True, VANILLA_STEM: False}))]
        elif code == "P3":
            middle = [
                agent(code, f"{spec.name}.status", "P3: what the manager reports after the update to N+1", "read `civ4-test profile status --json`",
                      lambda c, s=spec, ph=ph: status_step(c, s, "P3.status", Expect(version=c.plan.version_n1, state="enabled", scripts=script_expectation(ph)))),
                agent(code, "P3.load", "P3: the save made with pack N, loaded at launch", "wait for the console to show the saved game; read it and the row pulls",
                      lambda c, s=spec: launch_load_step(c, s, "P3.load", "load", c.plan.version_n1)),
                agent(code, "P3.regen", "P3: regenerate the loaded game under N+1 and compare it with P2's regeneration under N", "`regenerateMap()` through the console, then the map digest",
                      lambda c, s=spec: regen_step(c, s, "P3.regen", "update")),
                agent(code, "P3.drop", "P3: the update that drops a contract (named, not run)", "record that no stage for it exists", lambda c: drop_contract_step(c, "P3.drop-contract"))]
        elif code == "P4":
            middle = [
                agent(code, f"{spec.name}.status", "P4: what the manager reports for the load-only pack", "read `civ4-test profile status --json` and the stub files",
                      lambda c, s=spec, ph=ph: status_step(c, s, "P4.status", Expect(version=c.plan.version_n1, state="load-only", scripts=script_expectation(ph)))),
                new(code, spec, "P4: a new game from the load-only pack (refused with PACK-001 item 9's text)", "refuse", "load-only", refusal_hint=LOAD_ONLY_TEXT),
                agent(code, "P4.load", "P4: the save of P2 loaded through the console in the same launch", "`console_load` of the run save, then the load verdict, the reads and the row pulls",
                      lambda c, s=spec: console_load_step(c, s, "P4.load", c.plan.version_n1), skip=no_save)]
            after = [agent(code, "P4.catalogue", "P4: the start-up catalogue (the stub is still installed: the C2C entry in)", "read the launch's complete PythonDbg.log",
                           lambda c, s=spec: catalogue_step(c, s, "P4.catalogue", {C2C_STEM: True, VANILLA_STEM: False}))]
            relaunch = spec_of(ph, "P4b", load=True)

            def p4b_skip(c: Phase5) -> str | None:
                return None if c.state.get("p4_relaunch") else "not needed: the save of P2 was loaded in P4's own launch (or there was no save)"
            p4b = psp.launch_steps(p, relaunch, [agent(code, "P4b.load", "P4b: the save of P2 loaded at launch (the refused quickstart left no game context)",
                                                       "wait for the console to show the saved game; read it and the row pulls",
                                                       lambda c, s=relaunch: launch_load_step(c, s, "P4.load", "load", c.plan.version_n1))])
            for st in p4b:
                st.skip = p4b_skip
            after += p4b
        elif code == "P5":
            middle = [
                agent(code, f"{spec.name}.status", "P5: what the manager reports after the pack was removed; both stubs gone", "read `civ4-test profile status --json` and the stub files",
                      lambda c, s=spec: status_step(c, s, "P5.status", Expect(absent=True))),
                agent(code, "P5.load", "P5: the saved game loaded at launch with its script gone", "wait for the console to show the saved game; record what differs and the row pulls",
                      lambda c, s=spec: launch_load_step(c, s, "P5.load", "note", None))]
            after = [agent(code, "P5.catalogue", "P5: the start-up catalogue (neither entry)", "read the launch's complete PythonDbg.log",
                           lambda c, s=spec: catalogue_step(c, s, "P5.catalogue", {C2C_STEM: False, VANILLA_STEM: False}))]
        elif code == "P6":
            middle = [
                agent(code, f"{spec.name}.status", "P6: what the manager reports for the C2C script (the latitude module is not in the profile)", "read `civ4-test profile status --json`",
                      lambda c, s=spec, ph=ph: status_step(c, s, "P6.status", Expect(version=c.plan.version_n1, state="enabled", scripts=script_expectation(ph)), stubs=False)),
                new(code, spec, "P6: a new game from the C2C script, the latitude module left out (refused naming it)", "refuse", "latitude module left out", refusal_hint="latitude")]
        elif code == "P7":
            middle = [
                agent(code, f"{spec.name}.status", "P7: what the manager reports with the minimap module left out of the profile", "read `civ4-test profile status --json`",
                      lambda c, s=spec, ph=ph: status_step(c, s, "P7.status", Expect(version=c.plan.version_n1, state="enabled", scripts=script_expectation(ph)), stubs=False)),
                new(code, spec, "P7: a map of 220 rows with the minimap module left out (refused or clamped)", "refuse-or-clamp",
                    "minimap module left out, 220 rows asked", refusal_hint="minimap", max_rows=STOCK_ROWS)]
        else:
            middle = [
                agent(code, f"{spec.name}.status", "P1: what the manager reports for pack N", "read `civ4-test profile status --json` (the manager's pack view) and the stub files",
                      lambda c, s=spec, ph=ph: status_step(c, s, "P1.status", Expect(version=c.plan.version_n, state="enabled", scripts=script_expectation(ph)))),
                new(code, spec, "P1: the new game from the vanilla script (256 columns), detected from the logs", "generate", "vanilla, 256 columns"),
                agent(code, "P1.minimap-drawn", "P1: the minimap module drew the whole 256-column grid (its own loader log lines; no touch)",
                      "read the live loader log: `create takes over grid=WxH` for the generation's grid, then a `fill drawn` image of grid x scale",
                      lambda c, s=spec: minimap_drawn_step(c, s, "P1.minimap.drawn")),
                Step("P1.minimap", code, "P1: Play Game (the operator), then a capture of the wide game's window once the game is entered (no ack)",
                     acts=[Act(OPERATOR, "OPERATOR: " + play_game_text(), lambda c, s=spec: minimap_capture_step(c, s, "P1.minimap"))])]
            after = [agent(code, "P1.catalogue", "P1: the start-up catalogue (the vanilla entry in, the C2C one out)", "read the launch's complete PythonDbg.log",
                           lambda c, s=spec: catalogue_step(c, s, "P1.catalogue", {VANILLA_STEM: True, C2C_STEM: False}))]
        launch = psp.launch_steps(p, spec, middle)
        if ph.load:
            for st in launch:
                st.skip = no_save
        steps += launch + after
    steps.append(agent("P9", "P9.saves", "remove the saves this run made (the game wrote them; the run's own names only)", "delete each save whose path the state holds, before the profile run ends", saves_step))
    steps.append(agent("P9", "P9.summary", "count the verdicts of this build", "PASS, FAIL, BLOCKED, OBSERVED and UNDECIDED, noted in the results", summary_step))
    return steps


# ------------------------------------------------------------------------------------------------ the install plan of another copy (no launch)

# The manager's refusal words (its word registry, not its message text) for a stub name that is taken where the game scans: the plain one,
# and the one the manager gives once it names the install that owns a shared mod folder. Either is taken; the decision is the folder check.
TAKEN_WORDS = re.compile(r"\b(stub-name-taken|folder-managed-by-other-install)\b")


def shared_mod_folders(target: pathlib.Path | None, others: dict[str, pathlib.Path]) -> list[tuple[str, str, pathlib.Path]]:
    """Each mod folder of the copy `target` that resolves to the same real folder as a mod folder of another copy (a symlink shared by two
    installs): (the folder's name, the other copy, the real path). Compared by resolved path, never by any refusal's wording."""
    def mods(root: pathlib.Path | None) -> dict[pathlib.Path, str]:
        try:
            return {d.resolve(): d.name for d in (root / "Mods").iterdir() if d.is_dir()} if root is not None else {}
        except OSError:
            return {}
    mine = mods(target)
    out = []
    for store, root in others.items():
        for real in mods(root):
            if real in mine:
                out.append((mine[real], store, real))
    return out


PLAN_VANILLA = re.compile(r"(^|/)my games/[^/]+/publicmaps/" + VANILLA_STEM.lower() + r"\.py$")
PLAN_C2C = re.compile(r"^mods/[^/]+/privatemaps/" + C2C_STEM.lower() + r"\.py$")


def plan_only(args: argparse.Namespace, repo: pathlib.Path | None, spikes: pathlib.Path, env, say: Callable[[str], None],
              installs: dict[str, pathlib.Path] | None = None) -> int:
    """`--plan-only`: the manager's install plan for the pack on a copy the run does not launch (the GOG copy: owner, 2026-12-16). The stage N
    is built into a new run folder, then `civ4-test profile plan` (a test profile, its dry-run apply WITHOUT `--yes`, the profile deleted:
    no run, no lock, nothing applied), and the planned paths are checked: the vanilla stub in the prefix's `My Games/.../PublicMaps`, the
    C2C stub in `Mods/<folder>/PrivateMaps` when that mod is installed, the body under `civ4ml/packs/<id>/`. Launches nothing. Exit 0 when
    every check holds, 1 on a FAIL, 4 when no plan could be read.

    A mod folder two installs share (a symlink) is managed through ONE install only (owner decision 2026-12-16), so the manager rightly
    refuses to plan the pack's stub in it for the other copy. When the plan is refused with a taken stub name (`TAKEN_WORDS`, either word)
    and the copy's mod folder resolves to the same real folder as another install's and holds the C2C stub (the taken name), G1 is N/A (the
    folder is managed by that install), exit 0; any other refusal stays BLOCKED. `installs` (store -> exe folder) is for the tests; else `pack_spikes.copy_exe_dirs()`."""
    if args.dry_run:
        say(f"DRY RUN of --plan-only ({args.target}): nothing is built, no profile is made, the manager is asked nothing")
        say(f"   would build stage N of {args.pack} into <run folder>/stages with tools/stage_pack.py")
        say(f"   would run: civ4-test profile plan --out <run folder> --target {args.target} --stage <run folder>/stages/N/{args.pack} --pack {args.pack} "
            "(a test profile, its dry-run apply without --yes, the profile deleted)")
        say("   would check: the vanilla stub in the prefix's My Games/.../PublicMaps, the C2C stub in Mods/<folder>/PrivateMaps, the body under "
            f"civ4ml/packs/{args.pack}/; a refusal for a taken stub name on a mod folder another install shares (by resolved path) is N/A")
        return 0
    import common
    run_dir = args.run_dir or common.new_stamped_folder(spikes / "runs")
    run_dir.mkdir(parents=True, exist_ok=True)
    results = pr.Results(run_dir, run_dir.name)
    results.note(f"plan only: {args.target} ({'the Steam copy' if args.target == 'steam' else 'the GOG copy (Heroic)'}); pack {args.pack}; no profile applied, no game launched")
    try:
        out_n, v_n, _n1, _v1 = pack_stages.build_pair(repo, args.pack, run_dir / "stages")
    except pack_stages.StageError as exc:
        say(f"STOP: the pack stage could not be built: {exc}")
        return report.EXIT_STOP
    plan = Plan(args.target, args.pack, out_n, out_n)
    rc, out = env.run([str(game.DISPATCHER), "profile", "plan", "--out", str(run_dir), "--target", args.target, *plan.pack_only()])
    for ln in out.rstrip().splitlines()[-12:]:
        say(AGENT_MARK + ln)
    doc_path = run_dir / "plan-only.json"
    if rc != 0 or not doc_path.is_file():
        say(f"STOP: `civ4-test profile plan` refused or failed (exit {rc}); nothing was applied")
        why = next((ln.strip(" ·") for ln in reversed(out.splitlines()) if ln.strip()), "no output")
        word = TAKEN_WORDS.search(out) if rc != 0 else None
        dirs = (installs if installs is not None else psp.copy_exe_dirs()) if word else {}
        shared = shared_mod_folders(dirs.get(args.target), {k: v for k, v in dirs.items() if k != args.target}) if word else []
        # `stub-name-taken` is the manager's generic word (the vanilla stub in the prefix, an unshared folder): the refusal is the shared
        # folder's only when the taken name is there, the C2C stub in its PrivateMaps (a fact of the folder, never of the wording)
        shared = [s for s in shared if (s[2] / "PrivateMaps" / f"{C2C_STEM}.py").is_file()]
        if shared:
            name, other, real = shared[0]
            results.add("G1.plan", "G1", "the manager's install plan for the pack",
                        f"N/A: not applicable: the folder is managed by another install. This copy's Mods/{name} resolves to {real}, the same folder as the "
                        f"{other} install's, and a shared mod folder is managed through one install only (owner decision 2026-12-16); the manager "
                        f"refused the plan ({word.group(1)}), which is right. The vanilla stub and the body are not planned either (the plan is refused whole)",
                        "folder", f"the resolved paths of Mods/{name} under {dirs.get(args.target)} and under the {other} install; `civ4-test profile plan` exit {rc}")
            results.save()
            say(f"N/A: Mods/{name} of the {args.target} copy is the {other} install's folder ({real}): managed through that install only")
            say(f"results: {run_dir / 'results.md'}")
            return 0
        results.add("G1.plan", "G1", "the manager's install plan for the pack", f"BLOCKED: `civ4-test profile plan` exit {rc}: {why[-600:]}", "gap")
        results.save()
        return report.EXIT_STOP
    doc = json.loads(doc_path.read_text())
    pl = doc.get("plan") or {}
    actions = [a for a in pl.get("actions") or [] if isinstance(a, dict)]
    roots = pl.get("roots") or {}
    ev = f"plan-only.json in the run folder (civ4ml-manager's dry run of a pack-only test profile at {v_n}; outcome {doc.get('outcome')}; not confirmed)"

    def find(root: str, pattern: re.Pattern) -> list[str]:
        return [str(a.get("target", "")) for a in actions if a.get("root") == root and pattern.search(str(a.get("target", "")).replace("\\", "/").lower())]
    vanilla = find("prefix", PLAN_VANILLA)
    results.add("G1.vanilla-stub", "G1", f"the vanilla stub `{VANILLA_STEM}.py` goes to the prefix's `My Games/.../PublicMaps`",
                verdict(bool(vanilla), ", ".join(vanilla) or "no such action in the plan"), "manager", ev)
    mods = pathlib.Path(str(roots.get("game-folder") or "")) / "Mods"
    c2c_folder = next((d.name for d in mods.iterdir() if d.is_dir() and d.name.lower() == "caveman2cosmos"), None) if roots.get("game-folder") and mods.is_dir() else None
    c2c = find("game-folder", PLAN_C2C)
    if c2c_folder is None:
        results.add("G1.c2c-stub", "G1", f"the C2C stub `{C2C_STEM}.py` (only when Caveman2Cosmos is installed)",
                    f"OBSERVED: no Caveman2Cosmos folder under {mods}; the plan " + ("still places " + ", ".join(c2c) if c2c else "places no C2C stub"), "manager", ev)
    else:
        results.add("G1.c2c-stub", "G1", f"the C2C stub `{C2C_STEM}.py` goes to `Mods/{c2c_folder}/PrivateMaps` (the folder as found)",
                    verdict(bool(c2c) and all(t.replace("\\", "/").split("/")[1] == c2c_folder for t in c2c), ", ".join(c2c) or "no such action in the plan"), "manager", ev)
    body = [str(a.get("target", "")) for a in actions if a.get("root") == "game-folder" and str(a.get("target", "")).lower().startswith(f"civ4ml/packs/{args.pack}/")]
    results.add("G1.body", "G1", f"the pack's body goes under `civ4ml/packs/{args.pack}/` in the game folder",
                verdict(bool(body), f"{len(body)} file(s), e.g. {body[0]}" if body else "no body action in the plan"), "manager", ev)
    results.add("G1.outcome", "G1", "the plan is a dry run that confirmed nothing", verdict(doc.get("outcome") in ("dry-run", "nothing"), f"outcome {doc.get('outcome')}"), "manager", ev)
    results.save()
    say(f"results: {run_dir / 'results.md'}")
    return 1 if any(a.answer.startswith("FAIL") for a in results.items.values()) else 0


# ------------------------------------------------------------------------------------------------ main

def parse_args(argv: list[str]) -> argparse.Namespace:
    ap = argparse.ArgumentParser(prog="civ4-test pack-phase5", description=__doc__.split("\n\n")[0],
                                 epilog="Follow it with `tail -f <run folder>/session.log`. See the module's docstring for the phases.")
    ap.add_argument("--target", choices=("steam", "gog"), default="steam", help="the copy: steam (the runs), or gog with --plan-only (no launch)")
    ap.add_argument("--plan-only", action="store_true", help="read the manager's pack install plan for the copy and check its paths: no profile applied, no game launched")
    ap.add_argument("--only", default=",".join(PHASE_IDS), help="the phases to run, in the fixed order (default: %(default)s)")
    ap.add_argument("--pack", default=PACK, help="the pack id (default %(default)s: it has a vanilla and a C2C script)")
    ap.add_argument("--skip-c2c", action="store_true", help="the copy has no Caveman2Cosmos: run P1 and record the phases that need it as BLOCKED")
    ap.add_argument("--start", choices=("quickstart", "operator"), default=None,
                    help="how each new game starts: quickstart (the default; not honoured is a STOP), or the operator's Custom Game block (only after "
                         "the owner chose it following a quickstart-not-honoured STOP). A --resume keeps the start its run recorded unless this names one")
    ap.add_argument("--quickstart-timeout", type=float, default=waits.LAUNCH_TO_GAME, help="seconds a quickstart may take to show its new game (default %(default)s)")
    ap.add_argument("--menu-timeout", type=float, default=waits.MENU_TO_GAME, help="seconds the console may report context: menu before the quickstart is not honoured (default %(default)s)")
    ap.add_argument("--launch-anyway", action="store_true", help="recorded by the run's first `profile apply`: the manager's launch may pass --launch-anyway on its pre-launch "
                    "warnings (only when the owner's permission names it; CEF-007 item 9)")
    ap.add_argument("--dry-run", action="store_true", help="print every step and every action; build, apply, place and launch nothing")
    ap.add_argument("--resume", action="store_true", help="continue the newest run folder (or --run-dir)")
    ap.add_argument("--run-dir", type=game.abs_path)
    ap.add_argument("--spikes-dir", type=game.abs_path, help="run folders and captures (else CIV4_SPIKES_DIR, else `spikes_dir` in local.ini)")
    ap.add_argument("--map-scripts-repo", help="the civ4-map-scripts checkout (else CIV4_MAP_SCRIPTS_REPO, else `map_scripts_repo` in local.ini)")
    ap.add_argument("--ack-dir", type=game.abs_path, help="where the operator's `civ4-test session ack` lands (default: the one `session ack` uses)")
    ap.add_argument("--settle", type=float, default=10.0)
    ap.add_argument("--ready-wait", type=float, default=30.0)
    ap.add_argument("--poll", type=float, default=3.0)
    ap.add_argument("--cleanup", action="store_true", help="end a run that stopped: collect the open launch's logs, remove the saves it made, end the profile run (refuses while a game runs)")
    ap.add_argument("--status", action="store_true", help="print the game state")
    return ap.parse_args(argv)


def pick_phases(only: str) -> list[str]:
    out = [s.strip().upper() for s in only.split(",") if s.strip()]
    bad = [s for s in out if s not in PHASE_IDS]
    if bad or not out or len(set(out)) != len(out):
        raise Stop(f"--only wants some of {','.join(PHASE_IDS)} once each, got {only!r}", "NEXT: e.g. --only P2,P3", 2)
    return out


def plan_for(args: argparse.Namespace, run_dir: pathlib.Path) -> Plan:
    stages = run_dir / "stages"
    return Plan(args.target, args.pack, stages / "N" / args.pack, stages / "N1" / args.pack)


def map_scripts_repo(args: argparse.Namespace) -> pathlib.Path | None:
    import config
    return config.map_scripts_repo(args.map_scripts_repo)


def preflight(args: argparse.Namespace, phases: list[str], lay: ps.Layout | None, repo: pathlib.Path | None) -> Stop | None:
    """The configuration a run needs, checked before any profile is applied or game launched (real run and dry run alike): the map-script
    checkout resolves (a folder with `tools/stage_pack.py` and the pack's definition); a launching run is on the Steam copy; and, when a phase
    loads the save of P2 at launch (P3, P4's second launch, P5), a save-copy folder that passes `launch_hold.save_copy_dir_problem` (the one
    helper and forbidden list `plan_load` uses; the game folder is the install root here, which holds the target's game folder, so the
    preflight is the stricter of the two on purpose). There is no operator Load Game fallback any more: no save-copy folder is a refusal."""
    import config
    import launch_hold as lh
    if repo is None:
        return Stop("no civ4-map-scripts checkout is configured (CIV4_MAP_SCRIPTS_REPO, --map-scripts-repo or `map_scripts_repo` under [paths] in harness/local.ini)",
                    "NEXT: set it; the pack stages are built with its tools/stage_pack.py")
    if not repo.is_dir():
        return Stop(f"map_scripts_repo {repo} is not a folder", "NEXT: point `map_scripts_repo` (or CIV4_MAP_SCRIPTS_REPO) at the civ4-map-scripts checkout")
    for need in (repo / "tools" / "stage_pack.py", pack_stages.definition_path(repo, args.pack)):
        if not need.is_file():
            return Stop(f"map_scripts_repo {repo} cannot build the pack: {need.relative_to(repo)} is missing",
                        "NEXT: point `map_scripts_repo` at the civ4-map-scripts checkout")
    if args.plan_only:
        return None
    if args.target != "steam":
        return Stop("the GOG copy is checked with --plan-only only: phase 5 launches only the Steam copy (owner decision, 2026-12-16)",
                    "NEXT: `civ4-test pack-phase5 --target gog --plan-only`", 2)
    loads = [] if args.skip_c2c else [c for c in phases if c in ("P3", "P4", "P5")]
    cdir = config.save_copy_dir(None)
    if cdir is None:
        if loads:
            return Stop(f"no save-copy folder is configured, and {', '.join(loads)} load the save of P2 at launch (`--load-save`; there is no Load Game block)",
                        "NEXT: set `save_copy_dir` under [paths] in harness/local.ini (or CIV4_SAVE_COPY_DIR); nothing was applied or launched")
        return None
    problem = lh.save_copy_dir_problem(cdir, None if lay is None else lay.steam_dir)
    if problem:
        return Stop(f"save-copy folder refused: {problem}", "NEXT: fix `save_copy_dir` (or CIV4_SAVE_COPY_DIR); nothing was applied or launched")
    return None


def print_plan(p: Phase5, phases: list[str], skip_c2c: bool, say: Callable[[str], None]) -> None:
    say(f"DRY RUN of the pack phase 5 ({p.plan.target}): nothing is built, applied, placed or launched; the game folders are not touched")
    say("phases in order: " + ", ".join(f"{ph.code} ({ph.what})" for ph in PHASES if ph.code in phases))
    say("each phase is one launch on its own manager profile (`civ4-test profile apply`, once per change of profile); civ4ml-manager places and removes everything; "
        "a finished run ends with `profile restore`, a stopped one stays resumable (`--resume`, or `--cleanup` to end it)")
    say(f"new games: {'by quickstart (the ini guard; not honoured is a STOP, never a fallback)' if p.start == 'quickstart' else 'the operator Custom Game block (--start operator)'}; "
        "loads: at launch (`--load-save`) or through the console; the operator only in P1: Play Game, then Exit Game (the unmodded game has no console); "
        f"each block is bounded ({P1_TOUCH_LIMIT / 60:.0f} min in P1, {EXIT_FALLBACK_LIMIT / 60:.0f} min for an Exit Game after a module quit that failed)")
    for ph in PHASES:
        if ph.code in phases:
            say(f"   {ph.code}-{ph.name}: civ4-test profile apply --target {p.plan.target} " + " ".join(p.plan.profile(ph)))
    if skip_c2c:
        say("--skip-c2c: only P1 runs; the phases that need Caveman2Cosmos are recorded BLOCKED")
    say("the saves the run makes go through the game (the console); it removes them at the end, by the names it wrote to its state first")
    say("results go to <spikes-dir>/runs/<timestamp>/results.md and results.json (PASS, FAIL, BLOCKED, OBSERVED or UNDECIDED, each with its evidence label)")


class RunOnly:
    """The one call `plan_only` makes on a real machine: `civ4-test profile plan` (no game, no console)."""

    @staticmethod
    def run(argv: list[str]) -> tuple[int, str]:
        import subprocess
        done = subprocess.run(argv, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        return done.returncode, done.stdout


def main(argv: list[str] | None = None, env=None, layout: ps.Layout | None = None, sleep: Callable[[float], None] | None = None,
         repo: pathlib.Path | None = None, installs: dict[str, pathlib.Path] | None = None) -> int:
    try:
        args = parse_args(list(sys.argv[1:] if argv is None else argv))
        phases = pick_phases(args.only)
    except Stop as exc:
        print(exc.message, file=sys.stderr)
        return exc.code
    say_out = print
    try:
        spikes = psp.resolve_spikes(args)
    except Exception as exc:  # noqa: BLE001 - config.ConfigError: no spikes folder is set
        print(f"STOP: {exc}", file=sys.stderr)
        return report.EXIT_STOP
    opts = psp.Opts("on", 0.0, args.settle, args.ready_wait, poll=args.poll, launch_anyway=args.launch_anyway)
    if args.status:
        import common
        running = env.game_running if env is not None else common.game_running
        print("game running:", running())
        return 0
    repo = repo if repo is not None else map_scripts_repo(args)
    if args.plan_only:
        refused = preflight(args, phases, None, repo)
        if refused is not None:
            print(f"STOP: {refused.message}\n{refused.next_line}", file=sys.stderr)
            return refused.code
        return plan_only(args, repo, spikes, env if env is not None else RunOnly(), say_out, installs)
    lay_error = ""
    try:
        lay = layout if layout is not None else psp.default_layout(args, ["A"])
    except Exception as exc:  # noqa: BLE001 - a dry run still shows what it can
        lay_error = exc.message if isinstance(exc, Stop) else str(exc)
        if not args.dry_run and not args.cleanup:
            print(f"STOP: {lay_error}", file=sys.stderr)
            return report.EXIT_STOP
        lay = None
    if args.cleanup:
        return cleanup_cli(args, lay, env, opts, spikes, say_out, sleep, repo)
    refused = preflight(args, phases, lay, repo)
    if refused is not None:
        print(f"STOP: {refused.message}\n{refused.next_line}", file=sys.stderr)
        return refused.code
    if args.dry_run:
        pk = Phase5(None, State(None), pr.Results(None), psp.ack_channel(args.ack_dir, psp.default_ack_dir()), spikes / "runs" / "<timestamp>", say_out, None, lay, opts,
                    plan=plan_for(args, spikes / "runs" / "<timestamp>"), start=args.start or "quickstart")
        pk.lay_error = lay_error
        print_plan(pk, phases, args.skip_c2c, say_out)
        return Runner(build_steps(pk, phases, args.skip_c2c, repo), State(None), pk, say_out, dry_run=True).run()
    env = env or psp.real_env(lay, spikes)
    if sleep is not None:
        env.sleep = sleep
    return run_live(args, phases, lay, env, opts, spikes, say_out, repo)


def cleanup_cli(args, lay, env, opts, spikes, say_out, sleep, repo) -> int:
    """`--cleanup`: with the game gone, collect the logs of the launch a run left open, remove the saves it made, end its profile run."""
    import common
    running = env.game_running if env is not None else common.game_running
    if running():
        say_out("STOP: a Civ4 game is running; nothing is removed. Exit it, then run this again")
        return report.EXIT_STOP
    run_dir = args.run_dir or psp.latest_run(spikes)
    if run_dir is None or lay is None:
        say_out("(no earlier run folder with a state, or the game folders could not be resolved: nothing to clean)")
        return 0
    state = State(run_dir / "state.json")
    if state.unreadable:
        say_out(f"STOP: the state file {state.path} cannot be read")
        return report.EXIT_STOP
    env = env or psp.real_env(lay, spikes)
    if sleep is not None:
        env.sleep = sleep
    if hasattr(env, "cap_dir"):
        env.cap_dir = run_dir / "captures"
    pk = Phase5(env, state, pr.Results(run_dir, run_dir.name), psp.ack_channel(args.ack_dir, psp.default_ack_dir()), run_dir, say_out, None, lay, opts, plan=plan_for(args, run_dir))
    build_steps(pk, state.get("phases") or list(PHASE_IDS), bool(state.get("skip_c2c")), repo)
    rc = pk.cleanup()
    return max(rc, psp.report_backups(lay, say_out, run_dir) and 1)


def run_live(args, phases, lay, env, opts, spikes, say_out, repo) -> int:
    run_dir = args.run_dir or (psp.latest_run(spikes) if args.resume else None)
    if args.resume and run_dir is None:
        say_out("STOP: --resume found no earlier run folder with a state.json; name it with --run-dir")
        return report.EXIT_STOP
    if args.resume and not (run_dir / "state.json").is_file():
        say_out(f"STOP: nothing to resume: {run_dir / 'state.json'} does not exist (a new run is started without --resume)")
        return report.EXIT_STOP
    import common
    run_dir = run_dir or common.new_stamped_folder(spikes / "runs")
    run_dir.mkdir(parents=True, exist_ok=True)
    logf = run_dir / "session.log"

    def say(text: str) -> None:
        env.say(text)
        with open(logf, "a", encoding="utf-8") as fh:
            fh.write(f"{time.strftime('%H:%M:%S')} {text}\n")
    state = State(run_dir / "state.json")
    if state.unreadable:
        say(f"STOP: the state file {state.path} exists but cannot be read; a run never starts over from a state it cannot read")
        return report.EXIT_STOP
    if not args.resume and state.d["done"]:
        say("STOP: this run folder has a state; run with --resume to continue it")
        return report.EXIT_STOP
    _rc, st_ = gstatus.read_status(env.run, str(game.DISPATCHER))
    off = gstatus.write_mode_off_text(st_.enable_write) if st_.ok else None
    if not st_.ok:
        off = "`civ4-test status` could not be read as a status (" + st_.text[-300:].strip() + "); a run does not start without knowing AgentRepl's write mode"
    if off:
        say(f"STOP: {off}")
        say("NEXT: the owner runs `civ4-test repl on --write`; then run the same command again (nothing was applied, saved or launched)")
        return report.EXIT_STOP
    if args.resume and state.get("phases") and args.only == ",".join(PHASE_IDS):
        phases = list(state.get("phases"))
    skip_c2c = bool(args.skip_c2c or state.get("skip_c2c"))
    # the start the command line names wins (the owner's `--start operator` after a quickstart-not-honoured STOP, then `--resume`); a resume
    # that names none keeps the one its run recorded; a new run starts by quickstart
    start = args.start or (state.get("start") if args.resume else None) or "quickstart"
    state.put("phases", phases)
    state.put("skip_c2c", skip_c2c)
    state.put("target", args.target)
    state.put("start", start)
    ack = psp.ack_channel(args.ack_dir, psp.default_ack_dir(), live=True)
    if hasattr(env, "cap_dir"):
        env.cap_dir = run_dir / "captures"
    if args.resume:
        ack.offset = ack.path.stat().st_size if ack.path.is_file() else 0
    sig = DriverSignals()
    sig.install()
    results = pr.Results(run_dir, run_dir.name)
    results.note(f"build: {args.target} (the Steam copy); pack {args.pack}; new games by {start}")
    pk = Phase5(env, state, results, ack, run_dir, say, None, lay, opts, interrupted=lambda: sig.count > 0, plan=plan_for(args, run_dir), start=start,
                quickstart_timeout=args.quickstart_timeout, menu_timeout=args.menu_timeout)
    restore_versions(pk)
    steps = build_steps(pk, phases, skip_c2c, repo)
    say(f"pack phase 5 ({args.target}): run folder {run_dir}; phases {', '.join(phases)}; new games by {start}; no block takes an ack "
        "(P1's two operator blocks, Play Game and Exit Game, answer themselves)")
    try:
        rc, crc = psp.run_to_end(pk, Runner(steps, state, pk, say), say)
    finally:
        results.save()
        sig.restore()
        ack.clear()   # no block is open once the script ends
    say(f"results: {run_dir / 'results.md'}")
    if sig.count and rc == 0:
        rc = report.EXIT_INTERRUPTED
    return rc or (report.EXIT_CLEANUP if crc else 0)


if __name__ == "__main__":
    raise SystemExit(main())

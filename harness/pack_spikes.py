"""`civ4-test pack-spikes`: the remaining pack spikes (SP-1 map-list order and clash, SP-2 a save whose map script is missing, SP-3
hidden options and an import-time raise), as one guided run on the `guided/` library.

The script places the throwaway stubs and the save copies itself (ledgered, hash-checked: `pack_stubs.py`; the harness's own files, not
the loader's), runs in one profile run (CEF-007: the run folder is the profile run's; the loader, when a launch wants it, is in the run's
test profile, which civ4ml-manager applies, and `profile restore` ends the run), puts the ini keys it needs in through `launch_hold.py`'s
ini guard (restored when the game ends), launches the game through `launch_hold.py` (civ4ml-manager starts it), and
reads the answers from what the game writes: the `[cmlspike]` lines of PythonDbg.log, the loader log, `civ4-test status`, the
window list and screenshots, and the AgentRepl console only where a game with a console is up (C2C, after a game is loaded).
The operator gets one `>>> OPERATOR (step ID): ...` block at a time and is asked only for what a script cannot do: the menu
clicks and clicking a dialog away. A launch whose profile lists the agent-automation module (the developer stage, a `purpose=test` profile:
the plan digest is the consent, CEF-006/CEF-007) ends the game through the module's `quit` (`hung_quit.quit_game`); the operator's Exit Game
block is the fallback when the module refuses or is absent, and the only way out of the launches that run without the loader (A-unmodded,
B-gog, C-stock-*, D-raise: the module needs the loader, and those launches test the stock game, so the module stays out of them). This
script never signals the game itself: only `hung_quit`'s bounded ladder may, and then the result is a FAIL `hung-quit`. After the exit it
collects the logs. A finished run removes what it placed and ends its profile run; a STOP or an interrupt leaves everything as it is (the
placed files, the saves, the profile run and its lock), so `--resume` continues the same run, and `--cleanup` ends it (`run_to_end`).

  Closed without a run (owner decision, 2026-12-16; see the PACK records): A4a (OQ3 under C2C), B (the GOG copy) and D (OQ4, OQ5). Their
  steps stay in this script as written, and no run of them is planned; phase 5 (`pack_phase5.py`) checks the GOG copy with no launch
  (`--target gog --plan-only`).

  Sections (the review's split of the owner checklist; `--only C,A` picks, the default is every one, C first):
    C  SP-2: load a save whose map script is missing. The game itself makes the save (a new game with the stub's map script,
       saved through the console), a control load proves it loads, then the stub is removed and the same save is loaded
       (`--stock` repeats it unmodded, where the operator saves through the menu). No save is ever edited.
    A  SP-1/SP-3: map list order, clash winner, user folder, hidden options, Load a Mod (Steam, unmodded then C2C)
    B  SP-1: the GOG copy's list and working directory (run alone, `--only B`: a profile run is of one copy)
    D  SP-3: an import-time raise, unmodded, with the Python error popup ON (HidePythonExceptions=0); the 2-minute idle at the main
       menu and the Single Player screen's import snapshots (the import trigger); whether the raising entry is in the list
  The open questions it answers (PACK-001 Open Questions 3 to 7, PACK-002 Open Questions 1 and 2):
    OQ3 list order and the Warlords folder  A: the Map dropdown paged to its end (A1, A4a, B1), unmodded and under C2C, a stub in every folder
    OQ4 a raise at import, unmodded        D: the popup (D0b), the list (D1) and the operator's word on the raising entry (D1b)
    OQ5 what triggers the import pass      D: log snapshots at the start, after the idle at the main menu (D0i, --idle-wait) and at Single Player (D0c)
    OQ6 getDescription (= PACK-002 OQ 2)   C: every call of the stub through a new game, a load and the in-game screens (C*.screens, C*.hook)
    OQ7 a loaded game without its script   C: the `hook` stub (hidden option, load-time latitude hooks) read through the console before and after
        and PACK-002 OQ 1                     the script is removed, and the hidden option's value read back by the hook (C*.hook)
  Ini keys, for the run only: CONFIG.HidePythonExceptions=1 in A, B and C (no popup stalls the start), 0 in D; DEBUG.LoggingEnabled=1
  everywhere (PythonDbg.log is the evidence; the GOG ini ships with it off).

  civ4-test pack-spikes [--only C,A,D | --only B] [--stock] [--idle-wait SECONDS] [--dry-run] [--resume] [--run-dir DIR] [--shim on|off]
  civ4-test pack-spikes --cleanup      recovery: collect the open launch's logs, remove what the ledger still holds, end the profile run
                                       (`profile restore`), and name any ini backup an unfinished run left (refuses while a game runs)
  civ4-test pack-spikes --status       the ledger and the game state
  Answer a block that asks for an ack with `civ4-test session ack` (the block prints the exact command: `--run-dir <ack folder>` only when `--ack-dir`
  is given; the ack folder is `<output root>/session-run`, not the run folder).

Where things live is the harness's own configuration (`local.ini`, see `local.ini.example`; or the option, or the environment):
the spikes folder (`--spikes-dir`, `spikes_dir`). It has no default: unset is a clear STOP.

The run folder is `<spikes>/runs/<timestamp>/`: state.json (resume), results.md and results.json (every answer with its evidence
label, for the review to fold in), session.log, launch_hold.log, the profile run's records (run.json, restore.json, the plans), one
folder per launch (the collected logs, snapshots, screenshots).
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import pathlib
import re
import subprocess
import sys
import time
from collections.abc import Callable

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))  # python3 -I does not add the script folder

import hung_quit as hq  # noqa: E402
import own_game  # noqa: E402
import pack_results as pr  # noqa: E402
import pack_stubs as ps  # noqa: E402
import recovery  # noqa: E402
from guided import game, quickstart, reads, report  # noqa: E402
from guided import status as gstatus  # noqa: E402
from guided.flow import Fingerprint, Flow, file_appeared  # noqa: E402
from guided.lifecycle import DriverSignals  # noqa: E402
from guided.prompts import AGENT_MARK, REPRINT_EVERY, AckChannel, ack_channel, live_operator  # noqa: E402
from guided.runner import (  # noqa: E402
    AGENT, OPERATOR, WATCH, Act, Runner, State, Step, Stop, earlier_helper_ended, earlier_helper_runs, helper_failures, helper_read, helper_unread,
    helpers_ended, launched_again, own_game_now, own_game_settled, start_helper)

DEFAULT_ORDER = ("C", "A", "D")   # SP-2 first: it is the most important; B (the GOG copy) is a run of its own
SECTION_TITLES = {"A": "map list: order, clash, user folder, hidden options, Load a Mod (Steam)",
                  "B": "GOG: list and working directory",
                  "C": "SP-2: load a save whose map script is missing",
                  "D": "SP-3: import-time raise, unmodded, popup ON"}
INI_QUIET = "CONFIG.HidePythonExceptions=1"
INI_POPUP = "CONFIG.HidePythonExceptions=0"
INI_LOGGING = "DEBUG.LoggingEnabled=1"
PLACEHOLDER = re.compile(r"[<>]")
SAVE_C2C = "cmlspike-c2c-loadlog"
SAVE_STOCK = "cmlspike-stock-loadlog"
NEW_GAME_SIZE = "World Size: the smallest in the list; every other setting as it is shown"
HIDDEN_SET = "the option `cmlspike HIDDEN option`: choose `value 0` (it is not the default, `value 1`)"
TAG_OF_SAVE = {SAVE_C2C: "loadlog-c2c", SAVE_STOCK: "loadlog-stock"}
SCREENS_TEXT = ("In the game just started: Esc menu > Game Details (if the menu has it), then Esc menu > Game Options, closing each with its own button; "
                "any other in-game screen that shows the game's setup (the map or its script) is welcome. Then ack")
PAGE_TEXT = ("Page down the Map dropdown from its top, one page at a time, and ack after each page; on the page that shows the END of the list "
             "answer `end` (`@ACK@ end`)")
MAX_PAGES = 12

# the profile of a launch that wants the loader: the loader, and the automation module of the developer stage (`stage/automation`; `make
# stage-automation`), which ends the game and loads and saves through the console
LOADER_PROFILE = ("--stage", "loader", "--stage", "automation", "--loader", "--module", "automation@automation")

EXIT_TEXT = "Exit Game (quit to the desktop); dismiss any dialog first. The script never stops the game."


# ------------------------------------------------------------------------------------------------ what each launch is

@dataclasses.dataclass(frozen=True)
class LaunchSpec:
    name: str       # also the launch's folder in the run folder
    section: str
    target: str     # steam | gog
    mod: bool       # C2C (True) or the unmodded game
    shim: bool      # the loader shim (wanted for C2C; `--shim` decides)
    ini: tuple[str, ...]
    title: str
    profile: tuple[str, ...] | None = None   # the `civ4-test profile apply` arguments of a script whose launches name their own profile (`pack_phase5.py`)
    load_save: str | None = None             # the name of a save this run made that the launch loads at start (`pack_phase5.py`; `Pack.load_args`)
    quickstart: tuple[str, str | None] | None = None   # (map script module name, world size): the launch starts that new game by itself (`guided.quickstart`)

    @property
    def console(self) -> bool:
        """Only a C2C game has the AgentRepl console, and it answers only once a game is loaded."""
        return self.mod


def launches(section: str, stock: bool) -> list[LaunchSpec]:
    q, lg = INI_QUIET, INI_LOGGING
    if section == "A":
        return [LaunchSpec("A-unmodded", "A", "steam", False, False, (q, lg), "Steam, unmodded"),
                LaunchSpec("A-c2c", "A", "steam", True, True, (q, lg), "Steam, C2C")]
    if section == "B":
        return [LaunchSpec("B-gog", "B", "gog", False, False, (q, lg), "GOG, unmodded")]
    if section == "C":
        out = [LaunchSpec("C-c2c-make", "C", "steam", True, True, (q, lg), "C2C, make the save with the stub's map script"),
               LaunchSpec("C-c2c-control", "C", "steam", True, True, (q, lg), "C2C, load the save (the control)"),
               LaunchSpec("C-c2c-missing", "C", "steam", True, True, (q, lg), "C2C, load the save after the map script was removed")]
        if stock:
            out += [LaunchSpec("C-stock-make", "C", "steam", False, False, (q, lg), "unmodded, make the save (saved through the menu)"),
                    LaunchSpec("C-stock-control", "C", "steam", False, False, (q, lg), "unmodded, load the save (the control)"),
                    LaunchSpec("C-stock-missing", "C", "steam", False, False, (q, lg), "unmodded, load the save after the map script was removed")]
        return out
    if section == "D":
        return [LaunchSpec("D-raise", "D", "steam", False, False, (INI_POPUP, lg), "Steam, unmodded, popup ON")]
    raise ValueError(section)


def section_files(lay: ps.Layout, section: str, stock: bool = False) -> tuple[str, list[ps.Item], list[pathlib.Path]]:
    """(set name, the files to place, the folders to create) of a section. Section C places the unmodded stub only with `stock`."""
    if section == "A":
        return "owner-steam-list", ps.stub_items(ps.list_stubs(lay)), []
    if section == "B":
        return "gog-stock", ps.stub_items(ps.gog_stubs(lay)), []
    if section == "C":
        return "steam-load", ps.stub_items(ps.load_stubs(lay, stock)), []
    if section == "D":
        return "owner-raise-bts", ps.stub_items(ps.raise_stubs(lay)), []
    raise ValueError(section)


# ------------------------------------------------------------------------------------------------ the real world

class PackEnv(game.RealEnv):
    """`RealEnv` for the launch's own copy (Steam or GOG: its game folder and documents folder), plus the window list and the pid."""

    def __init__(self, repl, layout: ps.Layout, cap_dir: pathlib.Path):
        super().__init__(repl, layout.steam_exe_dir, cap_dir)
        self.layout = layout
        self._docs = layout.steam_docs

    def use(self, target: str) -> None:
        """Read the logs of this copy from now on."""
        self.game_dir, self._docs = ((self.layout.gog_exe_dir, self.layout.gog_docs) if target == "gog"
                                     else (self.layout.steam_exe_dir, self.layout.steam_docs))

    def docs_logs_dir(self) -> pathlib.Path | None:
        return self._docs / "Logs"

    def ini_text(self) -> str | None:
        try:
            return (self._docs / "CivilizationIV.ini").read_text(errors="replace")
        except OSError:
            return None

    def pid(self) -> int | None:
        return self._pid()

    def console_load(self, save: pathlib.Path, win: str, run_dir: pathlib.Path, work: pathlib.Path):
        """Load a save this run made and recorded (`saves.write_record` under `work`) through the console, in the game that is up:
        `console_load.request_load` (AUT-002 Decision 2: it refuses `not-in-game`, `gate-kind` and `not-run-save` before the one call). The
        profile anchor is the save's own documents folder (`<docs>/Saves/single/<file>`). Returns its `Attempt`; the verdict is the caller's."""
        import console_load as CL
        return CL.request_load(self.repl, save, profile=save.parents[2], run_dir=run_dir, work=work, to_windows=lambda p: win if p == save else None)

    def epoch(self) -> int | None:
        """AgentRepl's `game_epoch` (it rises with each game the engine enters, a load included), or None when the status cannot be read."""
        import await_load as AW
        fields = self.status()
        if not fields:
            return None
        try:
            return AW.read_epoch(fields)
        except AW.OldAgentRepl:
            return None

    def quit_module(self, run_dir: pathlib.Path, say: Callable[[str], None], step: str) -> hq.QuitOutcome:
        """End the run's game through the automation module's `quit` (`hung_quit.quit_game`: the bounded escalation is its alone)."""
        import automation_log as AL
        import profile_run
        try:
            run = profile_run.Run.load(run_dir)
        except profile_run.RunError as exc:
            return hq.QuitOutcome("operator", f"the run's record cannot be read ({exc}); the module's quit is not used")
        logs = self.docs_logs_dir()
        return hq.quit_game(self.repl, AL.LogTail(run.target.game_dir), run, say=say, step=step, err_log=(logs / "PythonErr.log") if logs else None)

    def windows(self) -> list[str]:
        """The named top-level windows (`xwininfo -root -tree`, the lines that carry a title). Read only."""
        try:
            tree = subprocess.run(["xwininfo", "-root", "-tree"], capture_output=True, text=True, timeout=30).stdout
        except (OSError, subprocess.SubprocessError):
            return []
        return [ln.strip() for ln in tree.splitlines() if '"' in ln]


def default_ack_dir() -> pathlib.Path:
    """Where `civ4-test session ack` writes unless told otherwise: the pack run reads its answers there too, so a block's
    `civ4-test session ack` works as printed (one run at a time owns the game)."""
    import latitude_session
    return latitude_session.default_run_dir()


def window_ids(lines: list[str]) -> dict[str, str]:
    """window id -> title of an `xwininfo -tree` line list."""
    out = {}
    for ln in lines:
        m = re.match(r'^(0x[0-9a-fA-F]+)\s+"([^"]*)"', ln)
        if m:
            out[m.group(1)] = m.group(2)
    return out


def default_layout(args: argparse.Namespace, sections: list[str], heroic: object | None = None) -> ps.Layout:
    """The folders the stubs go in and the save sources, from the harness's own configuration (no machine path is in the code)."""
    import common
    import config
    launch = game.default_launch()
    mod = config.mod_root()
    if mod is None:
        raise Stop("the installed mod folder is not configured (CIV4_MOD_ROOT or [paths] mod_root in harness/local.ini)",
                   "NEXT: set it; the C2C stubs go in its PrivateMaps")
    gog_dir, gog_docs = launch.game_dir.parent, launch.docs   # placeholders when no GOG section runs
    if "B" in sections:
        hmod = heroic if heroic is not None else config.load_heroic()
        hl = hmod.resolve(args.heroic_dir, args.heroic_app or hmod.DEFAULT_APP_NAME, args.gog_exe)  # type: ignore[attr-defined]
        try:
            gog_docs = gog_docs_of(hl.prefix)
        except common.HarnessError as exc:
            raise Stop(str(exc), "NEXT: leave one of the two folders, then run again") from exc
        gog_dir = hl.game_dir.parent   # the exe's folder is the root's `Beyond the Sword`
    return ps.Layout(launch.game_dir.parent, launch.docs, gog_dir, gog_docs, pathlib.Path(mod))


def copy_exe_dirs() -> dict[str, pathlib.Path]:
    """The exe folder (`.../Beyond the Sword`, which holds `Mods`) of each copy the harness can resolve from its own configuration: the Steam
    copy (`launch`'s defaults) and the GOG copy (the Heroic reader). A copy that cannot be resolved is left out (`pack_phase5 --plan-only`
    compares their mod folders by resolved path)."""
    import config
    out: dict[str, pathlib.Path] = {}
    try:
        out["steam"] = pathlib.Path(game.default_launch().game_dir)
    except Exception:  # noqa: BLE001 - a copy that cannot be resolved is simply not compared
        pass
    try:
        hmod = config.load_heroic()
        out["gog"] = pathlib.Path(hmod.resolve(None, hmod.DEFAULT_APP_NAME, None).game_dir)  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        pass
    return out


def gog_docs_of(prefix: pathlib.Path) -> pathlib.Path:
    """The documents folder of the GOG prefix, however its parts spell their case (``common.resolve_case``); the GOG spelling when the folder
    is not there yet. Raises ``common.HarnessError`` when two folders differ only in case."""
    import common  # noqa: PLC0415

    return common.resolve_case(prefix, ("pfx", "drive_c", "users", "steamuser", "Documents", "My Games", "Beyond The Sword"))


def resolve_spikes(args: argparse.Namespace) -> pathlib.Path:
    import config
    return config.need(config.spikes_dir(args.spikes_dir), "folder for the spike ledger, runs and captures", "--spikes-dir", config.ENV_SPIKES, "spikes_dir")


# ------------------------------------------------------------------------------------------------ the run

@dataclasses.dataclass
class Opts:
    shim: str = "on"              # on: a launch that wants the loader runs on a test profile holding it; off: never
    shot_delay: float = 20.0      # seconds between "the engine built the list" and the screenshot (the operator opens the dropdown)
    settle: float = 10.0          # seconds of waiting after an ack before a "nothing happened" answer
    ready_wait: float = 30.0      # seconds a no-shim game must run before it is called up
    observe: float = 90.0         # seconds the missing-save step watches for any sign before it takes the evidence
    poll: float = 3.0
    launch_anyway: bool = False   # the first `profile apply` of the run records the manager's --launch-anyway (CEF-007 item 9); the owner's permission names it
    idle: float = 120.0           # seconds the game idles at the main menu before the second import snapshot (PACK-001 Open Question 5)
    hold: tuple[str, ...] = (sys.executable, "-I", str(HERE / "launch_hold.py"))


class Pack:
    """The context every step's acts run on."""

    def __init__(self, env, state: State, results: pr.Results, ack: AckChannel, run_dir: pathlib.Path, say: Callable[[str], None],
                 placement: ps.Placement | None, layout: ps.Layout | None, opts: Opts, dispatcher: str = str(game.DISPATCHER),
                 interrupted: Callable[[], bool] = lambda: False):
        self.env, self.state, self.results, self.ack, self.run_dir, self.say = env, state, results, ack, run_dir, say
        self.placement, self.layout, self.opts, self.ct, self.interrupted = placement, layout, opts, dispatcher, interrupted
        self.live = live_operator(say, ack)   # the channel's command, mark and signal: `session ack` answers from what every block writes
        ack.run_id = run_dir.name
        if isinstance(env, PackEnv):
            env.repl.run_dir = run_dir   # `real_env` is made before the run folder is known: from here on the console asks this run's game only
        self.flow = Flow(env, ack, say, poll=opts.poll, interrupted=interrupted, live=self.live) if hasattr(env, "now") else None
        self.current_step: str | None = None
        self.procs: list = []
        self.steps_of: dict[str, list[str]] = {}   # launch name -> its step ids (a relaunch supersedes the others)
        self.spec: LaunchSpec | None = None
        self.specs: dict[str, LaunchSpec] = {}
        self.lay_error = ""           # why the layout could not be resolved (a dry run says so)
        self.stock = False            # section C's unmodded pair too (set by build_steps)
        self.last_shot_ok = False     # whether the latest snapshot's screenshot was taken
        self.exit_expired = False     # whether the latest Exit Game wait ran out before the game ended (`operator_exit`)
        self.ack_cmd = ack.command()

    # ------------------------------------------------------------------ the game and the machine
    def status(self) -> gstatus.Status:
        rc, st = gstatus.read_status(self.env.run, self.ct)
        if not st.ok:
            raise Stop("`civ4-test status` could not be read as a status:\n" + st.text[-600:], "NEXT: run `civ4-test status`, then --resume")
        return st

    def running(self) -> bool | None:
        try:
            return bool(self.status().game_running)
        except Stop:
            return None

    def gone(self) -> bool:
        return self.running() is False

    def profile_for(self, spec: LaunchSpec) -> tuple[str, list[str]]:
        """(name, SPEC) of the test profile a launch runs on: the loader with the agent-automation module (the developer stage; the plan digest
        is the consent) when the launch wants the loader and `--shim` is on; otherwise nothing (the stock game, which has no loader for the
        module to run in and which the launch tests as it is)."""
        if spec.shim and self.opts.shim == "on":
            return "loader", list(LOADER_PROFILE)
        return "none", []

    def automation_in(self, spec: LaunchSpec) -> bool:
        """The launch's profile lists the automation module: the game's exit, and what else it can, goes through it."""
        return any(a.startswith("automation@") for a in self.profile_for(spec)[1])

    def module_quit(self, spec: LaunchSpec) -> bool:
        """The game of this launch is ended through the automation module's `quit`: the module is in the profile and the game has the console the
        quit is staged through (AgentRepl answers only in Caveman2Cosmos; the unmodded game has none, so its end is the operator's Exit Game)."""
        return self.automation_in(spec) and spec.console and hasattr(self.env, "quit_module")

    def ensure_profile(self, spec: LaunchSpec) -> str:
        """The run's test profile as this launch wants it: applied again only when the recorded one differs or is not in place (an apply
        on the same run folder replaces the test profile; civ4ml-manager changes what differs). The first apply starts the profile run
        in this run folder."""
        key, specs = self.profile_for(spec)
        status = [self.ct, "profile", "status", "--run-dir", str(self.run_dir), "--expect-run"]
        if self.state.get("profile_config") == key and self.env.run(status)[0] == 0:
            return f"profile {key} in place"
        argv = [self.ct, "profile", "apply", "--run-dir", str(self.run_dir), "--target", spec.target, *specs,
                *(["--launch-anyway"] if self.opts.launch_anyway else [])]
        rc, out = self.env.run(argv)
        if rc != 0:
            raise Stop(f"`civ4-test profile apply` for {spec.name} refused or failed (exit {rc}):\n{out.rstrip()[-1500:]}",
                       "NEXT: read the refusal above (`civ4-test profile status --run-dir <run folder>`); fix the cause; then --resume")
        self.state.put("profile_config", key)
        return f"profile {key} applied"

    def end_profile_run(self) -> tuple[bool, str]:
        """`civ4-test profile restore` when this folder holds a profile run: (ok, what was said)."""
        if not (self.run_dir / "run.json").is_file():
            return True, "no profile run was started in this run folder"
        rc, out = self.env.run([self.ct, "profile", "restore", "--run-dir", str(self.run_dir)])
        return rc == 0, ("the profile run ended: " if rc == 0 else f"`civ4-test profile restore` failed (exit {rc}): ") + out.strip()[-600:]

    # ------------------------------------------------------------------ the ini guard's check
    def ini_of(self, target: str) -> pathlib.Path | None:
        if self.layout is None:
            return None
        return (self.layout.gog_docs if target == "gog" else self.layout.steam_docs) / "CivilizationIV.ini"

    def ini_hash(self, target: str) -> str | None:
        ini = self.ini_of(target)
        try:
            return hashlib.sha256(ini.read_bytes()).hexdigest() if ini is not None else None
        except OSError:
            return None

    def leftover_backups(self, target: str) -> list[pathlib.Path]:
        import launch_hold as lh
        ini = self.ini_of(target)
        return lh.backups(ini) if ini is not None else []

    def check_ini(self, target: str, when: str) -> None:
        """The ini this script guards must be the bytes it was at the start: STOP on any difference, with both hashes and the backup."""
        now = self.ini_hash(target)
        key = f"ini_sha_{target}"
        was = self.state.get(key)
        if self.ini_of(target) is None or (now is None and was is None):   # no layout, or a copy that was never started
            return
        if now is None:
            raise Stop(f"the {target} CivilizationIV.ini cannot be read {when}: {self.ini_of(target)} held sha256 {was} and is now missing "
                       "or unreadable, so nothing can be compared", "NEXT: check the game's documents folder; then --resume")
        if was is None:
            self.state.put(key, now)
            return
        if now != was:
            left = self.leftover_backups(target)
            raise Stop(f"the {target} CivilizationIV.ini differs {when}: sha256 was {was}, is {now}; backup: "
                       f"{', '.join(str(b) for b in left) or 'none left beside it'}",
                       f"NEXT: {recovery.launch_steps(self.run_dir)} (they put the backed-up bytes back); then --resume")

    def launch_dir(self, spec: LaunchSpec) -> pathlib.Path:
        return self.run_dir / spec.name

    def hold_args(self, spec: LaunchSpec) -> list[str]:
        a = ["--run-dir", str(self.run_dir)]
        if not spec.mod:
            a.append("--no-mod")
        items = list(spec.ini)
        if spec.quickstart is not None:   # the quickstart keys go through the same ini guard (restored after the launch); a key the spec sets wins
            have = {i.partition("=")[0] for i in items}
            items += [f"{sec}.{key}={val}" for sec, key, val in quickstart.ini_sets(*spec.quickstart) if f"{sec}.{key}" not in have]
        for item in items:
            a += ["--ini-set", item]
        return a + self.load_args(spec)

    def load_args(self, spec: LaunchSpec) -> list[str]:
        """`--load-save FILE --save-copy-dir DIR` of a launch that loads a save of this run at start (`/FXSLOAD`, through launch_hold); none
        here: a script that does it says so by overriding this (`pack_phase5.py`)."""
        return []

    def hold_label(self, spec: LaunchSpec) -> str:
        return ("launch_hold.py " + " ".join(self.hold_args(spec))
                + f"  [test profile: {self.profile_for(spec)[0]}, applied with `civ4-test profile apply --target {spec.target}`]")

    # ------------------------------------------------------------------ the operator
    def block(self, text: str, step: str | None = None, detail: tuple[str, ...] | list[str] = ()) -> None:
        self.live.show(step or self.current_step, text, step or self.current_step, detail)   # the one channel (log, notification, ack state), never a bare print

    def det(self, *lines: str, ack: str = "optional") -> tuple[str, ...]:
        """The settings lines of an operator block, and a last line that says how it is answered (`ACK_MODES`, the same three ways as the
        block's head line, `Flow.instruction`): `required` (nothing in the game shows it: only the ack ends it), `optional` (the script notices it;
        the ack is the answer when it does not) or `none` (the script notices it; no ack is taken)."""
        words = f"(add words only if there is something to report, e.g. {self.ack_cmd} \"popup said: Python exception\")"
        last = {"required": f"an ack is required (the script cannot see this): answer {self.ack_cmd} when it is done   {words}",
                "optional": f"the script notices it by itself; an ack is optional: answer {self.ack_cmd} only if it does not   {words}",
                "none": "the script notices it by itself; no ack is taken"}[ack]
        return (*lines, last)

    def ask(self, text: str, detect: Callable[[], str | None] | None, detail: tuple[str, ...] = (), ack: bool = True,
            not_offered: bool = False, gone: bool = True, stop_on_gone: bool = True) -> tuple[str, str]:
        """One operator block (`detail` from `det`), waited on. `detect` reads the game, or is None where nothing in the game can show the action
        (then only the ack ends it, and the block says the ack is required). An ack is taken when `ack`.
        Returns (how, text): detected | acked | not-offered. The game ending first is a STOP. An ack that arrives later, after a step that
        passed on an `[inferred]` detection, is recorded at the next block (`take_late_confirmation`)."""
        self.take_late_confirmation()
        while True:
            how, got = self.flow.operator_action(text, detect or (lambda: None), allow_not_offered=not_offered, gone=self.gone if gone else None,
                                                 ack_ok=ack, step=self.current_step, detail=detail, key=self.current_step,
                                                 detects=detect is not None)
            if how == "acked" and PLACEHOLDER.search(got or ""):   # a pasted template, not an answer: say so and ask again
                self.say(f"{AGENT_MARK}the ack {got!r} still has a < or > placeholder in it: that is a template, not an answer; it was not taken. "
                         f"Answer again, with your own words or just `{self.ack_cmd}`")
                continue
            break
        if how == "gone" and stop_on_gone:
            raise Stop("the game ended while the script waited for an in-game action", "NEXT: --resume (the launch runs again)")
        return how, got

    def await_late_confirmation(self, rid: str, section: str, question: str) -> None:
        """A step passed on an `[inferred]` detection (row `rid`): an ack the operator sends after it is their confirmation, not an answer to the
        next block. Re-run 2: C5.loads passed on the stub's calls and the owner's "loaded" 15 s later was dropped by the next block."""
        self.state.put("late_confirmation", {"rid": rid, "section": section, "question": question})

    def take_late_confirmation(self, final: bool = True) -> None:
        """Record the ack that arrived since a step passed on an `[inferred]` detection as `<rid>.operator` [operator]; called before the next
        block, before the game's exit and at the collection, so the next block never swallows it. Not `final` (before the exit): with nothing
        there yet, it stays awaited through the exit, which waits on the game."""
        pend = self.state.get("late_confirmation")
        if not pend:
            return
        got = self.ack.poll()
        if got is None and not final:
            return
        self.state.put("late_confirmation", None)
        if got is None:
            return
        self.answer(f"{pend['rid']}.operator", pend["section"], f"{pend['question']}: the operator's confirmation after the inferred detection",
                    f"the operator said: {got}", "operator", got)
        self.say(f"{AGENT_MARK}ack {got!r} recorded as the operator's confirmation of {pend['rid']} (it passed on an inferred detection)")

    # ------------------------------------------------------------------ evidence
    def pydbg(self) -> str:
        return self.env.pydbg_text()

    def lines(self) -> list[pr.Line]:
        return pr.parse(self.pydbg())

    def evidence_paths(self, name: str) -> str:
        return f"{self.spec.name}/{name}" if self.spec else name

    def shot_name(self, name: str) -> str:
        """The capture name of a step's screenshot: `<launch>-<step>` as `spike capture --name` takes it (letters, digits, `-`, `_`)."""
        return game.capture_name(f"{self.spec.name}-{name}" if self.spec else name)

    def shot_file(self, name: str) -> pathlib.Path | None:
        """Where the capture `name` (a `shot_name`) is written, None when the environment names no capture folder."""
        d = getattr(self.env, "cap_dir", None)
        return pathlib.Path(d) / f"{name}.png" if d is not None else None

    def snapshot(self, name: str) -> str:
        """Keep what the game shows now: PythonDbg.log as it is, the window list, and a screenshot. Returns the evidence text
        (the files, relative to the run folder). A screenshot that fails is its own row, `<name>.screenshot`, an OBSERVED gap (a missing
        fact, not a line buried in another row's evidence): the answer of the step itself rests on what it reads, never on the picture."""
        spec = self.spec
        d = self.launch_dir(spec) if spec else self.run_dir
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{name}.PythonDbg.log").write_text(self.pydbg())
        wins = self.env.windows() if hasattr(self.env, "windows") else []
        (d / f"{name}.windows.txt").write_text("\n".join(wins) + "\n")
        shot = self.shot_name(name)
        rc = self.env.capture(shot)
        self.last_shot_ok = rc == 0
        if rc != 0:
            self.answer(f"{name}.screenshot", spec.section if spec else name.split(".")[0], "the screenshot kept as evidence of this step",
                        f"OBSERVED: no screenshot (`spike capture --name {shot}` exit {rc}: a blank frame, no window, or the display locked)", "gap")
            return f"{self.evidence_paths(name)}.PythonDbg.log, .windows.txt (no screenshot: see {name}.screenshot)"
        return f"{self.evidence_paths(name)}.PythonDbg.log, .windows.txt, screenshot captures/{shot}.png"

    def after_delay(self, seconds: float) -> None:
        end = self.env.now() + seconds
        while self.env.now() < end and not self.interrupted():
            self.env.sleep(min(self.opts.poll, max(0.1, end - self.env.now())))

    def new_windows(self, base: dict[str, str]) -> dict[str, str]:
        now = window_ids(self.env.windows())
        return {i: t for i, t in now.items() if i not in base}

    # ------------------------------------------------------------------ section files
    def place_set(self, sec: str) -> str:
        if self.running():
            raise Stop("a Civ4 game is running: nothing is placed", "NEXT: quit it, then --resume")
        set_name, items, dirs = section_files(self.layout, sec, self.stock)
        for save in (self.save_names() if sec == "C" else []):
            if self.env.save_target(save)[0].exists():
                raise Stop(f"a save named {save} already exists in the Saves folder; a save is never overwritten or removed unless this run made it",
                           "NEXT: the operator moves or deletes it (it is not this run's), then --resume")
        try:
            done = self.placement.place(set_name, items, dirs)
        except ps.PlacementStop as exc:
            raise Stop(str(exc), "NEXT: `civ4-test pack-spikes --cleanup` removes what a run placed; then --resume") from exc
        for ln in done:
            self.say(AGENT_MARK + ln)
        return f"placed {len(done)} file(s) of set {set_name} (ledger {self.placement.path.name}, written before each file)"

    def save_names(self) -> list[str]:
        return [SAVE_C2C, *([SAVE_STOCK] if self.stock else [])]

    def reconcile_place(self, sec: str) -> str:
        set_name, items, _dirs = section_files(self.layout, sec, self.stock)
        mine = [e for e in self.placement.live() if e.get("set") == set_name and not e.get("adopted")]
        if not mine:
            return "redo"
        if len(mine) == len(items) and all(e["state"] == "placed" for e in mine):
            return "done"
        raise Stop(f"the ledger shows a half-placed set {set_name} ({len(mine)} of {len(items)} entries)",
                   "NEXT: `civ4-test pack-spikes --cleanup`, then --resume")

    def remove_set(self, sec: str) -> str:
        if self.running():
            raise Stop("a Civ4 game is running: nothing is removed (the operator exits it first)", "NEXT: Exit Game, then --resume")
        set_name = section_files(self.layout, sec, self.stock)[0]
        bad, lines = self.placement.remove(set_name=set_name)
        for ln in lines:
            self.say(AGENT_MARK + ln)
        if bad:
            raise Stop(f"{bad} placed file(s) could not be removed (changed since they were placed)", "NEXT: look at the lines above; `civ4-test pack-spikes --cleanup`")
        return f"removed what set {set_name} placed ({len(lines)} action(s))"

    # ------------------------------------------------------------------ the launch
    def supersede_launch(self, spec: LaunchSpec) -> None:
        others = [i for i in self.steps_of.get(spec.name, []) if not i.endswith(".launch") and self.state.is_done(i)]
        if others:
            self.state.supersede(others, f"{spec.name} was launched again (its game ended early)")
            self.say(f"{AGENT_MARK}the steps of {spec.name} done before the game ended run again: {', '.join(others)}")

    def launch(self, spec: LaunchSpec) -> str:
        self.supersede_launch(spec)
        self.spec = spec
        if self.env.game_running():
            if self.state.get(f"epoch_{spec.name}") is None:
                raise Stop(f"a game is running, but this run did not launch it for {spec.name}: it is left alone",
                           "NEXT: when no game is running, --resume (if it is your own game, play on)")
            own_game_now(self.env, self.run_dir)
            return "the game already runs (a resumed run): not launched again"
        if helper_unread(self.state):   # an earlier invocation's: nothing is applied or launched before it has put things back, and how it ended counts
            self.wait_launcher(self.specs.get(str(self.state.get("open_launch"))))
        why = self.ensure_profile(spec)
        shim = self.profile_for(spec)[0] == "loader"
        self.check_ini(spec.target, "before the launch")
        self.state.put(f"shim_{spec.name}", shim)
        self.launch_dir(spec).mkdir(parents=True, exist_ok=True)
        if hasattr(self.env, "use"):
            self.env.use(spec.target)
        argv = [*self.opts.hold, *self.hold_args(spec)]
        if hasattr(self.env, "mark_launch"):
            self.env.mark_launch()
        self.state.put(f"epoch_{spec.name}", self.env.now())
        self.state.put(f"collected_{spec.name}", False)
        self.state.put("open_launch", spec.name)
        launched_again(self.state, spec.name)
        self.procs.append(start_helper(self.state, self.run_dir, spec.name, lambda: self.env.popen(argv)))
        return f"launch_hold started ({spec.target}, {'C2C' if spec.mod else 'unmodded'}, {why}, ini {', '.join(spec.ini)})"

    def launch_tail(self, _spec: LaunchSpec | None = None) -> str:
        try:
            return "\n".join((self.run_dir / "launch_hold.log").read_text(errors="replace").rstrip().splitlines()[-25:])
        except OSError:
            return "(no launch_hold.log)"

    def wait_ready(self, spec: LaunchSpec) -> str:
        """Until the run's own game (`own_game_now`: recorded and proven; any other is a STOP) runs and (no shim) has run `ready_wait` seconds,
        or (shim) the loader has logged. Never signals."""
        shim = bool(self.state.get(f"shim_{spec.name}"))
        proc = self.procs[-1] if self.procs else None
        t0, up_since, no_game = self.env.now(), None, 0
        while True:
            rc = proc.poll() if proc is not None else None
            if rc is not None:
                helper_read(self.state)
            if rc is not None and rc != 0:
                raise Stop(f"launch_hold exited {rc} before the game was up:\n{self.launch_tail(spec)}",
                           "NEXT: read the STOP line above and fix it; a missing ini key or the run's profile not in place are the usual causes; then --resume")
            if own_game_now(self.env, self.run_dir).word == own_game.OWN:
                no_game = 0
                up_since = up_since if up_since is not None else self.env.now()
                if not shim and self.env.now() - up_since >= self.opts.ready_wait:
                    break
                if shim and self.env.log_text().strip():
                    break
                if shim and self.env.now() - up_since > 300:
                    raise Stop(f"the game runs but the loader has written no log for {spec.name} after 300 s (the shim is not loaded)",
                               "NEXT: `civ4-test profile status --run-dir <run folder>`; Exit Game; or `--shim off`; then --resume")
            elif rc is not None and not self.env.game_running():
                no_game += 1
                if no_game >= 3:
                    raise Stop(f"launch_hold ended (exit {rc}) and no game is running:\n{self.launch_tail(spec)}", "NEXT: read the launch log above; --resume")
            if self.env.now() - t0 > 1800 and up_since is None:
                raise Stop("no game process appeared within 30 minutes of the launch", "NEXT: `civ4-test status`; --resume")
            if self.interrupted():
                raise Stop("interrupted while the game started (the game was not touched)", "NEXT: --resume", 130)
            self.env.sleep(self.opts.poll)
        self.state.put(f"pid_{spec.name}", self.env.pid() if hasattr(self.env, "pid") else None)
        wins = self.env.windows() if hasattr(self.env, "windows") else []
        (self.launch_dir(spec) / "windows-ready.txt").write_text("\n".join(wins) + "\n")
        return f"the game is up ({spec.name}; {len(window_ids(wins))} named window(s))"

    def reconcile_launch(self, spec: LaunchSpec) -> str:
        if (self.env.game_running() and self.state.get(f"epoch_{spec.name}") is not None
                and own_game_settled(self.env, self.run_dir, self.interrupted, self.opts.poll)):
            self.spec = spec
            if hasattr(self.env, "use"):
                self.env.use(spec.target)
            if hasattr(self.env, "launch_epoch"):
                self.env.launch_epoch = float(self.state.get(f"epoch_{spec.name}"))
            return "done"
        return "redo"

    def launch_lost(self, spec: LaunchSpec) -> bool:
        """A launch that is done whose game has ended before its Exit Game step was done: it launches again on a resume. Not when the Exit
        Game wait ran out (`exit_not_done`): the operator was told to exit that game and resume, so the resume goes on from the exit."""
        if self.state.is_done(f"{spec.name}.exit") or self.state.get(f"exit_stopped_{spec.name}"):
            return False
        try:
            return self.running() is False
        except Exception:  # noqa: BLE001 - an unreadable state never relaunches
            return False

    # ------------------------------------------------------------------ the exit, the helper, the logs
    def exit_game(self, spec: LaunchSpec) -> str:
        """End the game and wait on `civ4-test status` (a game is never assumed gone). A launch whose profile lists the automation module ends it
        through the module's `quit` (`hung_quit.quit_game`; a quit that hangs is a FAIL `hung-quit`, the module's own bounded ladder, and no
        relaunch follows); the operator's Exit Game block is the fallback when the module is absent, disabled or refuses, and the only way
        for a launch with no loader."""
        self.take_late_confirmation(final=False)
        if self.running() is False:
            return "the game had already ended"
        step = self.current_step or f"exit-{spec.name}"
        if self.module_quit(spec):
            own_game_now(self.env, self.run_dir)   # before the quit is announced: a game that is not the run's own is not asked to end
            hq.announce_quit(self.say, step, hq.QUIT_NOTICE_SECONDS, self.env.sleep, lambda kind, st, text: self.ack.signal(kind, st, text, self.say))
            out = self.env.quit_module(self.run_dir, self.say, step)
            limit = self.exit_limit(spec, planned=False)
            sq = hq.settle_quit(out, self.say, step, lambda: self.operator_exit(step, limit))
            if sq.failed:
                self.answer(f"{spec.name}.exit.hung-quit", spec.section, "ending the game through the automation module's quit",
                            f"FAIL: {hq.REASON}: {sq.why}", "process", f"{spec.name}: the loader log's `accepted command=quit` line and the ladder's record in the run folder")
            if out.route == "unattributed":    # gone, but nothing says the quit ended it: recorded as a FAIL, never a clean exit
                self.answer(f"{spec.name}.exit.unattributed", spec.section, "ending the game through the automation module's quit",
                            f"FAIL: quit-unattributed: {out.why}", "process", f"{spec.name}: the loader log (no `result=called` line before the game ended)")
            if out.called_to_exit is not None:
                self.answer(f"{spec.name}.exit.called-to-exit", spec.section, "seconds from the module's `result=called` to the game process ending",
                            f"{out.called_to_exit:.1f} s", "process", f"{spec.name}: the loader log and the process table")
            if not sq.exited:
                self.exit_not_done(spec, step, limit)
                raise Stop("the game was still up after the Exit Game block; it was not stopped", "NEXT: Exit Game yourself, then --resume")
            return {"gone": "the game had already ended", "module": "the game ended through the module's quit"}.get(out.route, "the game ended")
        limit = self.exit_limit(spec, planned=True)
        if not self.operator_exit(step, limit):
            self.exit_not_done(spec, step, limit)
            raise Stop("interrupted while waiting for the game to end; the game was not stopped", "NEXT: Exit Game yourself, then --resume")
        return "the game ended"

    def exit_limit(self, spec: LaunchSpec, planned: bool) -> float | None:
        """Seconds the operator's Exit Game block of this launch waits before a resumable STOP, None for no limit (here: the spikes, which
        are always attended). `planned`: the block is the launch's own end (no console), not the fallback after a module quit that failed."""
        return None

    def exit_block_text(self, limit: float | None) -> str:
        if limit is None:
            return EXIT_TEXT
        return f"{EXIT_TEXT} The script waits up to {limit / 60:.0f} min, then stops and leaves the game running (exit it, then --resume)."

    def exit_not_done(self, spec: LaunchSpec, step: str, limit: float | None) -> None:
        """The Exit Game wait ran out (`operator_exit` set `exit_expired`): a resumable STOP that leaves the game running. Nothing signals it.
        The launch is marked so that a resume after the operator exited goes on from the exit (logs collected), never relaunching it."""
        if not self.exit_expired:
            return
        self.state.put(f"exit_stopped_{spec.name}", True)
        raise Stop(f"the game of {spec.name} was not exited within {limit / 60:.0f} min of the Exit Game block ({step}); it is left running and was "
                   "not signalled", "NEXT: exit the game yourself (Exit Game, to the desktop), then --resume (it goes on from this exit; "
                   "or --cleanup with the game exited, to end the run)", report.EXIT_STOP)

    def operator_exit(self, step: str, limit: float | None = None) -> bool:
        """The OPERATOR Exit Game block, waited on `civ4-test status`: True when the game is gone, False when interrupted or when `limit`
        seconds passed first (then `exit_expired` is True). The game is never signalled either way."""
        self.exit_expired = False
        deadline = None if limit is None else self.env.now() + limit
        expired = lambda: deadline is not None and self.env.now() >= deadline  # noqa: E731
        self.live.show(step, self.exit_block_text(limit), step)
        ok = gstatus.wait_game_exit(self.running, self.env.sleep, lambda t: (self.say(AGENT_MARK + t), self.live.reprint()),
                                    lambda: self.interrupted() or expired(), poll=self.opts.poll, note_every=REPRINT_EVERY, now=self.env.now)
        self.live.confirm()
        self.exit_expired = not ok and expired() and not self.interrupted()
        return bool(ok)

    def wait_launcher(self, spec: LaunchSpec | None = None, limit: float = 180.0) -> str:
        """The WATCH act after the exit: the launch helper keeps the ini until no game has run for its settle period, then restores it
        as its last act and removes its backup. Only polled, never signalled. A resumed run has no process to poll: it waits until the
        recorded one has ended and no `.bak-*` is left beside the ini, and reads the exit code it recorded. A helper that ended non-zero, or
        recorded no code, is a FAIL row and a STOP (`helpers_ended`, `earlier_helper_ended`). Then the ini is compared with the
        one this run found: any difference is a STOP."""
        target = spec.target if spec is not None else None
        t0 = self.env.now()

        def waiting() -> str | None:
            if any(p.poll() is None for p in self.procs) or (not self.procs and earlier_helper_runs(self.state)):
                return "the launch_hold helper is still running"
            if target is not None and self.leftover_backups(target):
                return "an ini backup is still beside the ini"
            return None
        while (why := waiting()) is not None:
            if self.env.now() - t0 > limit:
                left = ", ".join(str(b) for b in self.leftover_backups(target)) if target else "none"
                raise Stop(f"{why} {limit:.0f} s after the game ended (the helper restores the ini when it ends); backup: {left}",
                           f"NEXT: read launch_hold.log; only if the helper was killed, {recovery.launch_steps(self.run_dir)}; then --resume")
            if self.interrupted():
                raise Stop("interrupted while the launch helper finished (it is not signalled)", "NEXT: --resume", 130)
            self.env.sleep(self.opts.poll)
        procs, self.procs = self.procs, []
        name = spec.name if spec is not None else str(self.state.get("open_launch") or "the last launch")
        try:
            helpers_ended(procs, self.state, name, self.launch_tail(spec))
            earlier_helper_ended(self.state, self.run_dir, self.launch_tail(spec))
        except Stop as exc:
            self.answer(f"{name}.launch-hold", spec.section if spec is not None else "-", "how the launch helper ended",
                        f"FAIL: {exc.message.splitlines()[0]}", "process", f"{self.run_dir / 'launch_hold.log'}")
            raise
        if target is not None:
            self.check_ini(target, "after the launch helper restored it")
        return "the launch helper finished (ini restored, its hash is the one found at the start)"

    def collect(self, spec: LaunchSpec) -> str:
        """Copy this launch's logs (PythonDbg.log, PythonErr.log, the loader logs) into its folder, before anything is removed."""
        import shutil
        self.take_late_confirmation()
        d = self.launch_dir(spec) / "logs"
        d.mkdir(parents=True, exist_ok=True)
        got: list[str] = []
        since = self.state.get(f"epoch_{spec.name}")
        src = self.env.docs_logs_dir()
        for name in ("PythonDbg.log", "PythonErr.log"):
            f = src / name if src else None
            if f is not None and f.is_file() and (since is None or game.in_launch(f.stat().st_mtime, float(since))):
                shutil.copy2(f, d / name)
                got.append(name)
        if hasattr(self.env, "game_dir"):
            import placement
            for f in game.launch_logs(placement.log_files(pathlib.Path(self.env.game_dir)), float(since) if since is not None else 0.0):
                shutil.copy2(f, d / f.name)
                got.append(f.name)
        self.state.put(f"collected_{spec.name}", True)
        settled = self.settle_absences(spec)
        return f"collected {', '.join(got) or 'no log (none written by this launch)'} into {spec.name}/logs" + (f"; {settled}" if settled else "")

    def defer(self, id_: str, sec: str, question: str, kind: str, arg: str, ev: str, always_settle: bool = False) -> str:
        """An answer that rests on a line's absence. While the game runs PythonDbg.log may not be flushed, so a line's absence proves
        nothing: when the answer is seen in the log it is given at once [log]; when it is not, it is a [gap] now and is settled from
        the complete log after the exit, as [log, after exit]. `always_settle`: a row whose lines keep coming while the game runs (the
        hook calls) is settled again from the complete log even when it was seen now; the in-game [log] answer stands until then."""
        ans, seen = pr.evaluate(kind, arg, self.lines())
        if seen and not always_settle:
            return self.answer(id_, sec, question, ans, "log", ev)
        pending = [d for d in (self.state.get("deferred") or []) if d["id"] != id_]
        pending.append({"launch": self.spec.name if self.spec else "", "id": id_, "section": sec, "question": question, "kind": kind, "arg": arg, "ev": ev})
        self.state.put("deferred", pending)
        if seen:
            return self.answer(id_, sec, question, ans, "log", ev + " (read while the game runs; settled again from the complete log after the exit)")
        return self.answer(id_, sec, question, "not seen in the log yet (read while the game runs; settled from the complete log after the exit)", "gap", ev)

    def settle_absences(self, spec: LaunchSpec) -> str:
        """After the exit: the answers that waited for the complete log, read from the log this launch's collection copied."""
        pending = self.state.get("deferred") or []
        mine = [d for d in pending if d["launch"] == spec.name]
        if not mine:
            return ""
        log = self.launch_dir(spec) / "logs" / "PythonDbg.log"
        if not log.is_file():
            self.results.note(f"{spec.name}: no PythonDbg.log was collected, so {len(mine)} answer(s) that rest on a missing line stay [gap]")
            return f"no complete log: {len(mine)} answer(s) stay [gap]"
        lines = pr.parse(log.read_text(errors="replace"))
        for d in mine:
            ans, _seen = pr.evaluate(d["kind"], d["arg"], lines)
            if not pr.established(d["kind"], lines):
                self.answer(d["id"], d["section"], d["question"],
                            "not established: the complete log has no getDescription line at all (the engine builds the Map list from module names and never asks), "
                            "so a missing line says nothing; read the screenshots", "gap", f"{spec.name}/logs/PythonDbg.log, complete; screenshots: {d['ev']}")
                continue
            self.answer(d["id"], d["section"], d["question"], ans, "log, after exit", f"{spec.name}/logs/PythonDbg.log, complete (read after the game exited); in-game look: {d['ev']}")
        self.state.put("deferred", [d for d in pending if d["launch"] != spec.name])
        return f"settled {len(mine)} answer(s) from the complete log"

    def suspend(self) -> int:
        """The end of a run that did not finish (a STOP or an interrupt): it stays resumable. The placed files, the saves the run made, the run's
        test profile and its run lock all stay, so `--resume` continues on the same profile run; only a finished run, or `--cleanup`, ends it
        (`cleanup`: removes what was placed and runs `profile restore`, which ends the profile run for good). Re-run 2 (2026-12-16): the old end
        of an interrupted run was `cleanup`, and the resume that followed was refused, "the run has ended". With the game already gone, the open
        launch's logs are collected (best effort; a launch whose game ended runs again from its launch on the resume). Never waits on the game
        and never touches it. Returns 0."""
        self.live.confirm()
        name = self.state.get("open_launch")
        spec = self.specs.get(name or "")
        if spec is not None and self.state.get(f"collected_{name}") is False and self.running() is False:
            try:
                self.say(AGENT_MARK + self.collect(spec))
            except Exception as exc:  # noqa: BLE001 - collecting is best effort; the run stays resumable either way
                self.say(f"the logs of {name} could not be collected: {exc}")
        self.say("the run is left resumable: the placed files, the saves it made, its test profile and its run lock stay"
                 + (" (the game still runs: it is not touched)" if self.running() else ""))
        self.say(f"NEXT: `{self.prog} --resume` to continue it, or `{self.prog} --cleanup` (with the game exited) to end it: that removes what the run "
                 "placed and saved and re-applies the profile from before the run (`civ4-test profile restore`)")
        return 0

    @property
    def prog(self) -> str:
        return "civ4-test pack-spikes"

    def cleanup(self) -> int:
        """The end of a finished run, and `--cleanup`: wait for the game to end (never stopping it), collect an open launch's logs, remove what
        the ledger holds, end the profile run (`profile restore`; the run cannot be resumed after it). A run that did not finish ends with
        `suspend` instead. Returns 0, or 1 when something could not be removed, the launch helper ended non-zero or the game still runs."""
        if (self.placement is None or not self.placement.live()) and not (self.run_dir / "run.json").is_file():
            return 0
        if self.running() is not False:
            if self.interrupted():
                self.say("cleanup deferred: the game still runs. After you exit it: civ4-test pack-spikes --cleanup")
                return 1
            self.live.confirm()
            self.say("cleanup waits for the game to end (this script never stops it):")
            self.live.show("cleanup", EXIT_TEXT + " The placed files are removed after it.", "cleanup")   # the one channel: log, notification, ack state
            try:
                gstatus.wait_game_exit(self.running, self.env.sleep, lambda t: (self.say(AGENT_MARK + t), self.live.reprint()), self.interrupted, poll=self.opts.poll,
                                       note_every=REPRINT_EVERY, now=self.env.now)
            finally:
                self.live.confirm()
            if self.running() is not False:
                self.say("cleanup deferred: the game still runs. After you exit it: civ4-test pack-spikes --cleanup")
                return 1
        name = self.state.get("open_launch")
        spec = self.specs.get(name or "")
        helper_bad = 0
        try:
            self.wait_launcher(spec)
        except Stop as exc:
            helper_bad = 1
            self.say(f"cleanup: {exc.message}")
            self.say(exc.next_line or "")
        if spec is not None and self.state.get(f"collected_{name}") is False:
            try:
                if hasattr(self.env, "use"):
                    self.env.use(spec.target)
                self.say(AGENT_MARK + self.collect(spec))
            except Exception as exc:  # noqa: BLE001 - collecting is best effort here; the removal still runs
                self.say(f"cleanup: the logs of {name} could not be collected: {exc}")
        try:
            bad, lines = self.placement.remove() if self.placement is not None else (0, [])
        except ps.PlacementStop as exc:
            self.say(f"cleanup: {exc}")
            return 1
        for ln in lines:
            self.say(AGENT_MARK + ln)
        ok, said = self.end_profile_run()
        self.say(AGENT_MARK + said)
        bad += 0 if ok else 1
        if not bad:   # the files are gone: a section whose place step is done but whose remove step is not places them again on a resume
            again = [f"{sec}.place" for sec in SET_OF if self.state.is_done(f"{sec}.place") and not self.state.is_done(f"{sec}.remove")]
            if again:
                self.state.supersede(again, "the cleanup removed what the step placed")
        self.say(f"cleanup: {'done; the game folders are as they were' if not bad else str(bad) + ' file(s) left (see above)'}")
        return 1 if bad or helper_bad else 0

    # ------------------------------------------------------------------ answers
    def answer(self, id_: str, sec: str, question: str, answer: str, label: str, evidence: str = "") -> str:
        self.results.add(id_, sec, question, answer, label, evidence)
        return f"{id_}: {answer} {pr.show_label(label)}"

    def operator_said(self, how: str, got: str, id_: str, sec: str, question: str) -> None:
        if how == "acked" and got.strip() and got.strip().lower() not in ("ok", "done", "go"):
            self.answer(f"{id_}.operator", sec, question + " (what the operator reported)", got.strip(), "operator")


# ------------------------------------------------------------------------------------------------ the operator steps

class Base:
    """What the logs and the system showed when a block was printed (a change after it is the operator's action)."""

    def __init__(self, p: Pack):
        ls = p.lines()
        self.desc = {t: sum(1 for x in ls if x.tag == t and x.event == "getDescription") for t in {x.tag for x in ls}}
        self.desc_all = sum(self.desc.values())
        self.lines = len(ls)
        self.imports = pr.import_counts(ls)
        self.calls = {t: len(pr.calls(ls, t)) for t in {x.tag for x in ls}}
        self.pid = p.env.pid() if hasattr(p.env, "pid") else None
        self.windows = window_ids(p.env.windows()) if hasattr(p.env, "windows") else {}


LIST_BLOCK = ("ack-driven by design: the script cannot see this screen (the engine never logs a getDescription call; the list shows module names)",
              "when the dropdown is open: `@ACK@`. A screenshot is taken at once; then you scroll to the cmlspike entries and ack again "
              "(second screenshot); a last one follows a few seconds later, you need not hold the list for it")


def list_step(p: Pack, text: str, detail: tuple[str, ...], sec: str, qid: str, scope: tuple[str, ...], check_tags: tuple[str, ...],
              clash_prefix: str) -> str:
    """The Map dropdown, ack-driven. The engine does not log getDescription while it builds the list, so no log line says the screen is
    open: the operator acks, a screenshot is taken AT ONCE, the operator scrolls to the cmlspike entries and acks again (second
    screenshot, the list scrolls), and a last one follows after the delay. The order is read from the pictures later ([screenshot]); what
    the log gives is the order in which the engine imported the stubs (one pass, before the Custom Game screen; [log], not the dropdown order)."""
    how, got = p.ask(text, None, detail, not_offered=False)
    ev1 = p.snapshot(qid)
    ok1 = p.last_shot_ok
    how2, got2 = p.ask("Scroll the Map dropdown so the cmlspike entries are in view (leave it open)", None,
                       p.det("the first screenshot is already taken; this one shows the scrolled list", ack="required"), not_offered=False)
    ev2 = p.snapshot(f"{qid}-scrolled")
    ok2 = p.last_shot_ok
    p.after_delay(p.opts.shot_delay)
    ev3 = p.snapshot(f"{qid}-late")
    pages: list[str] = []
    ends = ""
    for n in range(1, MAX_PAGES + 1):
        how3, got3 = p.ask(PAGE_TEXT, None, p.det(f"page {n}: a screenshot is taken at each ack ({qid}-p{n}); at most {MAX_PAGES} pages", ack="required"), not_offered=False)
        pages.append(p.snapshot(f"{qid}-p{n}"))
        if (got3 or "").strip().lower().startswith("end"):
            ends = f"the operator said the list ended on page {n}"
            break
    ev = f"{ev1}; {ev2}; {ev3}; pages {qid}-p1..p{len(pages)}"
    ls = p.lines()
    order = [t for t in pr.imported(ls) if t.startswith(scope)]
    out = [p.answer(f"{qid}.order", sec, "the Map dropdown order as the game shows it",
                    f"read it from the screenshots {qid}, {qid}-scrolled and {qid}-late" if (ok1 or ok2) else "no screenshot could be taken",
                    "screenshot" if (ok1 or ok2) else "gap", ev),
           p.answer(f"{qid}.import-order", sec, "the order in which the engine imported the stubs (one pass, before the Custom Game screen; not the dropdown order)", pr.short(order, 40),
                    "log" if order else "gap", ev if order else "no import line of this scope in the log")]
    out.append(p.answer(f"{qid}.pages", sec, "the Map dropdown paged from its top to its end (one screenshot per page; the order, the Warlords and Beyond the Sword blocks and the stub positions are read from them)",
                        f"{len(pages)} page(s); " + (ends or f"no `end` ack within {MAX_PAGES} pages: the end of the list was NOT shown"),
                        "screenshot" if p.last_shot_ok else "gap", f"{qid}-p1 .. {qid}-p{len(pages)} under captures/"))
    warl = [t for t in order if "warlords" in t]
    out.append(p.answer(f"{qid}.warlords-imported", sec, "was a script of the Warlords folder imported by the engine (the log; whether it is listed is read from the pages)",
                        pr.short(warl, 6) if warl else "no Warlords-folder stub import line", "log" if warl else "gap",
                        ev if warl else "no import line of a Warlords-folder stub in the log"))
    for tag in check_tags:
        out.append(p.defer(f"{qid}.{tag}", sec, f"was `{tag}` asked for a description (the engine does not appear to ask; settled only if the log has any such line)",
                           "listed", tag, ev))
    out.append(p.defer(f"{qid}.desc-calls", sec, "did the engine call getDescription of any stub while the list was built", "any-description", "", ev))
    winner = pr.clash_winner(ls, clash_prefix)
    out.append(p.answer(f"{qid}.clash-winner", sec, "the clash winner: the first clash tag the engine imported",
                        winner or "none imported before this point", "log" if winner else "gap", ev if winner else "no clash import line in the log yet"))
    p.operator_said(how, got, qid, sec, "the dropdown")
    p.operator_said(how2, got2, f"{qid}-scrolled", sec, "the scrolled dropdown")
    return f"{qid}: imported {len(order)} stub(s) in scope, winner {winner or 'none'}"


def hidden_step(p: Pack, text: str, detail: tuple[str, ...], sec: str, qid: str, tag: str) -> str:
    base = Base(p)

    def detect() -> str | None:
        n = len(pr.calls(p.lines(), tag))
        return f"the engine called into {tag} ({n - base.calls.get(tag, 0)} new calls) [log]" if n > base.calls.get(tag, 0) else None
    how, got = p.ask(text, detect, detail, not_offered=False)
    ev = p.snapshot(qid)
    p.after_delay(p.opts.shot_delay)
    ev = ev + "; " + p.snapshot(f"{qid}-late")
    ls = p.lines()
    cs = pr.calls(ls, tag)
    events = sorted({c.split(None, 1)[0] for c in cs})
    asked = pr.option_indexes(ls, tag)
    out = [p.answer(f"{qid}.calls", sec, f"what the engine called in `{tag}` after it was chosen", ", ".join(events) or "nothing seen yet",
                    "log" if cs else "gap", ev if cs else "no call line in the log yet"),
           p.defer(f"{qid}.option-names-asked", sec, "the option indexes the engine asked a name for (the stub declares 2, one hidden)", "option-names", tag, ev),
           p.defer(f"{qid}.hidden-count-asked", sec, "did the engine ask getNumHiddenCustomMapOptions", "hidden-count", tag, ev)]
    if asked:
        out.append(p.answer(f"{qid}.visible-options", sec, "options shown on the setup screen", f"{len(asked)} name(s) were asked for",
                            "inferred", "the options the engine asks a name for are the ones it lists; the screenshot settles it: read it to confirm"))
    p.operator_said(how, got, qid, sec, "the setup screen")
    return f"{qid}: calls {', '.join(events) or 'none'}; names asked {asked}"


def pid_changed(p: Pack, base: Base) -> str | None:
    now = p.env.pid() if hasattr(p.env, "pid") else None
    if now is not None and base.pid is not None and now != base.pid:
        return f"the game process changed (pid {base.pid} to {now}) [process]"
    return None


def reimported(p: Pack, base: Base) -> str | None:
    again = sorted(t for t, n in pr.import_counts(p.lines()).items() if base.imports.get(t, 0) > 0 and n > base.imports[t])
    if again:
        return f"the engine imported the map scripts again ({pr.short(again, 4)}) [log]"
    if base.lines and len(p.lines()) < base.lines:
        return "PythonDbg.log started anew (fewer lines than at the prompt) [log]"
    return None


def load_mod_step(p: Pack, text: str, detail: tuple[str, ...]) -> str:
    """A5: Advanced > Load a Mod > Caveman2Cosmos. A restart is seen as a new process or a new import wave; no question is needed."""
    base = Base(p)

    def signs() -> str:
        return "; ".join(x for x in (pid_changed(p, base), reimported(p, base)) if x)
    gone_at: list[float] = []

    def detect() -> str | None:
        """A restart is a new process; the game gone with no new one for `--settle` seconds is not a restart but an exit (re-run 2: the
        operator quit the game here, and A5 waited for ever for a process that never came)."""
        seen = signs()
        if seen:
            return seen
        if p.running() is False:
            gone_at[:] = gone_at or [p.env.now()]
            if p.env.now() - gone_at[0] >= p.opts.settle:
                raise Stop(f"A5: the game ended with no new process {p.opts.settle:.0f} s after the old one (pid {base.pid}) was gone: "
                           "Load a Mod restarts the game, an exit does not", "NEXT: --resume (the launch runs again; choose Advanced > Load a Mod, not Exit)")
        else:
            gone_at.clear()
        return None
    how, got = p.ask(text, detect, detail, not_offered=True, gone=False)
    if how == "not-offered":
        p.answer("A5.load-a-mod", "A", "Load a Mod: does the game restart or stay in place?", "the menu path is not offered", "operator", got)
        p.state.put("a5_changed", False)
        return "A5: Load a Mod not offered"
    if how == "acked":
        p.after_delay(p.opts.settle)
    seen = signs()
    pid_now = p.env.pid() if hasattr(p.env, "pid") else None
    if seen:
        ans, lab = f"the game restarted or re-ran its map-script import: {seen}", ("process" if "[process]" in seen else "log")
    else:
        ans = (f"the game stayed in place: the same process (pid {base.pid}) and no second import wave, "
               f"{p.opts.settle:.0f} s after the operator said it was done")
        lab = "inferred"
    p.answer("A5.load-a-mod", "A", "Load a Mod: does the game restart or stay in place?", ans, lab,
             f"pid before {base.pid}, after {pid_now}; " + p.snapshot("A5"))
    p.state.put("a5_changed", bool(seen))
    p.operator_said(how, got if how == "acked" else "", "A5", "A", "Load a Mod")
    return f"A5: {'restarted/reloaded' if seen else 'stayed in place'}"


def after_load_step(p: Pack, text: str, detail: tuple[str, ...]) -> str:
    """A5b: the list check again once the game is under C2C (only when the load changed anything)."""
    if not p.state.get("a5_changed"):
        return "not applicable: Load a Mod changed nothing, so there is no second list to check"
    return list_step(p, text, detail, "A", "A5b", ("order-", "clash-", "hidden-"), ("order-user", "order-c2cpriv"), "clash-")


ENUMERATION = "start-up enumeration"


def events_of(p: Pack, tag: str) -> list[str]:
    return pr.func_names(p.lines(), tag)


def repl_write_step(p: Pack) -> str:
    """The console must be able to save: AgentRepl ENABLE and ENABLE_WRITE. This script never creates either file."""
    st = p.status()
    if st.enable != "True" or st.enable_write != "True":
        raise Stop(f"AgentRepl write mode is off (ENABLE={st.enable or '?'}, ENABLE_WRITE={st.enable_write or '?'}): the console cannot save the game",
                   "NEXT: the owner runs `civ4-test repl on --write` in a terminal (this script never creates the ENABLE files), then --resume")
    return "AgentRepl ENABLE and ENABLE_WRITE are on"


def new_game_step(p: Pack, text: str, detail: tuple[str, ...], spec: LaunchSpec, qid: str, tag: str) -> str:
    """The operator starts a new game with the stub's map script (C2C: the console sees it; unmodded: no console, see `stock_save_step`)."""
    told: list[str] = []

    def detect() -> str | None:
        o = p.env.look().obs
        if o is None:
            return None
        if o.turn != 0 or "cmlspike" not in (o.script or "").lower():
            if not told:
                told.append("x")
                p.live.replace(f"WRONG GAME (a game is up with map script {o.script!r} at turn {o.turn}). Do this: {text}", p.current_step)
            return None
        for _ in range(2):
            p.env.sleep(p.opts.poll)
        fp = p.flow.fingerprint()
        return f"a new game with the stub's map script is up ({fp.short()}, script {o.script}) [console]" if fp else None
    how, got = p.ask(text, detect, detail, ack=True, not_offered=False)
    fp = p.flow.fingerprint()
    if fp is None:
        raise Stop("the console shows no game after the operator said it started one", "NEXT: start the new game (Custom Game, the stub map), then --resume")
    p.state.put("fp_c2c", fp.as_dict())
    p.answer(f"{qid}.started", spec.section, "a new game was started with the stub's map script", got if how == "detected" else f"the operator said so; the console shows {fp.short()}",
             "console", f"console: {fp.short()}, script {fp.script}")
    return f"{qid}: new game up ({fp.short()})"


def save_c2c_step(p: Pack, spec: LaunchSpec, qid: str) -> str:
    """The script saves the game through the console, under a name the ledger holds before the game writes it."""
    fp0 = p.state.get("fp_c2c")
    host, _win = p.env.save_target(SAVE_C2C)
    if p.state.get("fp_saved") and host.is_file():
        return f"{SAVE_C2C} was already saved"
    if host.exists():
        raise Stop(f"{host} already exists; a save is never overwritten", "NEXT: the operator decides about it, then --resume")
    p.placement.adopt_pending("steam-load", host, f"save {SAVE_C2C}")
    host, fp = p.flow.create_save(SAVE_C2C)
    p.placement.adopt_done(host)
    p.state.put("fp_saved", fp.as_dict())
    p.state.put("fp_c2c", fp.as_dict())
    same = fp0 is None or fp.same_game(Fingerprint.from_dict(fp0))
    p.answer(f"{qid}.saved", spec.section, f"the console saved the game as {SAVE_C2C}", f"{host.stat().st_size} bytes; map fingerprint {fp.short()}",
             "console", f"{host.name} in the Saves folder (not copied anywhere); fingerprint taken just before the save" + ("" if same else "; it differs from the one at the start"))
    return f"{qid}: saved {host.name} ({fp.short()})"


def reconcile_save(p: Pack) -> str:
    host = p.env.save_target(SAVE_C2C)[0]
    if p.state.get("fp_saved") and host.is_file():
        return "done"
    if host.exists():
        raise Stop(f"{host} exists but this run did not finish saving it", "NEXT: the operator decides about it; `civ4-test pack-spikes --cleanup`")
    return "redo"


def stock_save_step(p: Pack, text: str, detail: tuple[str, ...], spec: LaunchSpec, qid: str) -> str:
    """Unmodded there is no console: the operator starts the game and saves it under an exact name; the file appearing is the proof."""
    p.state.put("stock_not_offered", None)   # asked again (a resume after `not offered`): the chain is not skipped unless it is said again
    host, _win = p.env.save_target(SAVE_STOCK)
    if host.exists() and not p.state.get("stock_adopted"):
        raise Stop(f"{host} already exists; a save is never overwritten", "NEXT: the operator decides about it, then --resume")
    if not p.state.get("stock_adopted"):
        p.placement.adopt_pending("steam-load", host, f"save {SAVE_STOCK}")
        p.state.put("stock_adopted", True)
    how, got = p.ask(text, file_appeared(host), detail, ack=False, not_offered=True)
    if how == "not-offered":
        # the game has no such path (observed: the stub map is absent from the unmodded Custom Game list): BLOCKED with the operator's own text,
        # never forced; the rest of this chain needs the save, so it is skipped (`stock_skip`) and the run goes on to the next section
        p.state.put("stock_not_offered", got)
        return p.answer(f"{qid}.saved", spec.section, f"the operator saved the unmodded game as {SAVE_STOCK}", f"BLOCKED: {got}", "operator",
                        "the operator reported the map or the menu path is not offered; nothing was forced, and the loads that need this save are skipped")
    p.placement.adopt_done(host)
    p.state.put("stock_saved", True)
    p.answer(f"{qid}.saved", spec.section, f"the operator saved the unmodded game as {SAVE_STOCK}", got, "process",
             f"{host.name} appeared in the Saves folder and stopped growing; the game was started with the stub (the log lines show its import)")
    return f"{qid}: {got}"


def stock_skip(p: Pack, step: str, qid: str | None = None, question: str = "") -> str | None:
    """`Step.skip` of the stock chain after the operator reported the stub map not offered: why this step does not run, or None. `qid`/`question`:
    the answer row the step would have made, recorded BLOCKED (once: a resumed answer replaces itself)."""
    said = p.state.get("stock_not_offered")
    if said is None:
        return None
    why = f"BLOCKED: the stock save was never made (the operator reported: {said})"
    sec = p.spec.section if p.spec else "C"
    p.answer(f"{step}.skipped", sec, f"{step}: the step that needs the stock save", why, "gap")   # every skipped step has its row: the table is complete
    if qid:
        p.answer(qid, sec, question, why, "gap")
    return why


EXIT_HOOK = re.compile(r"exit-hook via=(\w+) shutdown=(\w+) code=(-?\d+)")


def exit_answer(p: Pack, spec: LaunchSpec, qid: str, what: str, base: Base, t0: float) -> str:
    """The game ended while a load step was live: an answer, never a pass. The loader's exit lines say whether it was an orderly
    exit (read after the process is gone, so the log is complete)."""
    log = p.env.log_text() or ""
    hook = EXIT_HOOK.findall(log)
    clean = "clean-exit" in log
    secs = p.env.now() - t0
    if hook and clean:
        via, _sd, code = hook[-1]
        p.answer(f"{qid}.exit", spec.section, f"{what}: did the game exit",
                 f"the game exited after the load attempt (orderly exit, code {code}, after {secs:.0f} s)", "log",
                 f"{spec.name} loader log: `exit-hook via={via} shutdown=delivered code={code}` and `clean-exit`; pid {base.pid} no longer present (`civ4-test status`)")
    else:
        p.answer(f"{qid}.exit", spec.section, f"{what}: did the game exit",
                 f"the game exited after the load attempt (after {secs:.0f} s); the loader log shows no clean-exit line", "process",
                 f"pid {base.pid} no longer present (`civ4-test status`)")
    tail = " | ".join(p.pydbg().strip().splitlines()[-3:])
    p.answer(f"{qid}.exit-log", spec.section, "the last lines of PythonDbg.log once the game was gone", tail or "(the log is empty)", "log, after exit",
             f"{spec.name}: PythonDbg.log as it was after the exit")
    return f"{qid}: the game exited after the load attempt"


def control_load_step(p: Pack, text: str, detail: tuple[str, ...], spec: LaunchSpec, qid: str, tag: str) -> str:
    """The control: the operator loads the save the game made. Only the console can say it loaded (a `Transition` and the same map
    fingerprint). The stub's calls are never a load proof: they include the map list the game enumerates at start-up."""
    known = events_of(p, tag)
    p.state.put(f"hook_mark_{spec.name}", len(pr.hook_lines(p.lines(), tag)))
    if spec.console:
        fp = Fingerprint.from_dict(p.state.get("fp_saved"))
        base, t0 = Base(p), p.env.now()
        how, got = p.flow.await_load(text, fp, gone=p.gone, step=p.current_step, key=p.current_step, first_game=True)
        if how == "gone":   # the game left while the load was awaited: the control did NOT load; an answer, never a pass
            p.answer(f"{qid}.loads", spec.section, f"does the control save `{SAVE_C2C}` load", "no: the game ended before the console showed the saved game", "process",
                     f"pid {base.pid} no longer present (`civ4-test status`) and no console proof of a load")
            return exit_answer(p, spec, qid, "the control load", base, t0)
        p.answer(f"{qid}.loads", spec.section, f"does the control save `{SAVE_C2C}` load", "yes: " + got, "console",
                 f"{got}; same map fingerprint as the save ({fp.short()}) and a load after the prompt (a first game of this launch)")
    else:
        def detect() -> str | None:
            new = sorted(set(events_of(p, tag)) - set(known))
            return f"the stub logged functions that were not in the start-up enumeration: {', '.join(new)} [log]" if new else None
        base, t0 = Base(p), p.env.now()
        how, got = p.ask(text, detect, detail, ack=True, not_offered=False, stop_on_gone=False)
        if how == "gone":
            p.answer(f"{qid}.loads", spec.section, f"does the control save `{SAVE_STOCK}` load (no console unmodded)", "no: the game ended before any sign of a load", "process",
                     f"pid {base.pid} no longer present (`civ4-test status`)")
            return exit_answer(p, spec, qid, "the control load", base, t0)
        if how == "detected":
            p.answer(f"{qid}.loads", spec.section, f"does the control save `{SAVE_STOCK}` load (no console unmodded)", "probably: " + got, "inferred",
                     "no console unmodded: the load is inferred from stub calls that the start-up enumeration does not make")
            p.await_late_confirmation(f"{qid}.loads", spec.section, f"does the control save `{SAVE_STOCK}` load")
        else:
            p.answer(f"{qid}.loads", spec.section, f"does the control save `{SAVE_STOCK}` load (no console unmodded)", f"the operator said: {got}", "operator", got or "ack")
    p.after_delay(p.opts.settle)
    ev = p.snapshot(qid)
    p.defer(f"{qid}.functions-new", spec.section, f"functions the engine called in `{tag}` that the start-up enumeration did not (what a load calls)", "functions-new",
            f"{tag}|{','.join(known)}", ev)
    return f"{qid}: {'console proof' if spec.console else how}"


def missing_load_step(p: Pack, text: str, detail: tuple[str, ...], spec: LaunchSpec, qid: str, save: str) -> str:
    """After the stub is gone: loaded (the console proves it, C2C only), a dialog (the operator reads it out, a screenshot is kept), or the game
    exits. Unmodded there is no console and nothing else shows a load, so only the operator's ack (or the exit) ends the step."""
    base, t0 = Base(p), p.env.now()
    p.state.put(f"hook_mark_{spec.name}", len(pr.hook_lines(p.lines(), TAG_OF_SAVE[save])))
    fp = Fingerprint.from_dict(p.state.get("fp_saved")) if spec.console and p.state.get("fp_saved") else None

    def detect() -> str | None:
        if p.env.look().obs is None:
            return None
        got = p.flow.fingerprint()
        if got is not None and got.same_game(fp):
            return f"the game loaded: the console shows the saved game ({got.short()}) and the game was launched fresh for this load [console]"
        return None
    how, got = p.ask(text, detect if fp is not None else None, detail, ack=True, not_offered=False, stop_on_gone=False)
    if how != "gone":
        p.after_delay(p.opts.settle)
    ev = p.snapshot(qid)
    question = f"what happens when `{save}` is loaded and its map script is missing"
    if how == "detected":
        p.answer(f"{qid}.result", spec.section, question, "it loaded: " + got, "console", ev)
    elif how == "gone":
        p.answer(f"{qid}.result", spec.section, question, "the game exited after the load attempt (the process is gone)", "process",
                 f"pid {base.pid} no longer present (`civ4-test status`); no screenshot possible")
        exit_answer(p, spec, qid, question, base, t0)
    else:
        p.answer(f"{qid}.result", spec.section, question, f"the operator reported: {got}", "operator", got or "ack")
        p.answer(f"{qid}.dialog", spec.section, "what the screen showed after the load attempt (a dialog, if any)", "read it from the screenshot; the text is the operator's above",
                 "screenshot" if p.last_shot_ok else "gap", ev)
    module_evidence(p, spec, qid, TAG_OF_SAVE[save])
    return f"{qid}: {how}"


def module_evidence(p: Pack, spec: LaunchSpec, qid: str, tag: str) -> None:
    """The engine's own lines about loading the save's map script (the stub `tag`, now removed): evidence of what the missing script did.
    Only a line that names that script's module counts (`pr.module_lines`)."""
    module = next(d for t, _m, d in ps.load_stubs(p.layout, True) if t == tag).stem
    text = p.pydbg() or ""
    err = (p.env.pyerr_text() if hasattr(p.env, "pyerr_text") else "") or ""
    hits = pr.module_lines(text + "\n" + err, module)
    p.answer(f"{qid}.module-lines", spec.section, f"the engine's own module-load lines for the save's map script (`{module}`: load_module / failed to load / can't find)",
             " | ".join(hits[:8]) if hits else "no such line", "log" if hits else "gap",
             f"{spec.name} PythonDbg.log / PythonErr.log" if hits else f"no line naming `{module}` in the log (the start-up `import failed` and other scripts' load_module lines are not about it)")


def unplace_step(p: Pack, tag: str) -> str:
    """Remove the map script's stub through the ledger (hash-checked, with the `.pyc` the game compiled), so the save's map script is missing."""
    if p.running():
        raise Stop("a Civ4 game is running: the stub is not removed", "NEXT: Exit Game, then --resume")
    dest = next(d for t, _m, d in ps.load_stubs(p.layout, True) if t == tag)
    bad, lines = p.placement.remove(match=re.escape(str(dest)) + "$")
    for ln in lines:
        p.say(AGENT_MARK + ln)
    if bad or dest.exists() or dest.with_suffix(".pyc").exists():
        raise Stop(f"the stub {dest.name} (or its .pyc) is still there ({bad} problem(s))", "NEXT: look at the lines above; `civ4-test pack-spikes --cleanup`")
    return f"removed the stub {dest.name} (and any .pyc); the save's map script is now missing"


def reconcile_unplace(p: Pack, tag: str) -> str:
    dest = next(d for t, _m, d in ps.load_stubs(p.layout, True) if t == tag)
    live = [e for e in p.placement.live() if e["path"] == str(dest)]
    return "redo" if live or dest.exists() else "done"


def gog_cwd_step(p: Pack) -> str:
    """B2: no operator action; read after B1 from the same log."""
    ls = p.lines()
    cwd = pr.cwd_of(ls, "gog-order-")
    clash = pr.clash_winner(ls, "gog-clash-")
    ev = p.snapshot("B2")
    a = p.answer("B2.cwd", "B", "the GOG working directory inside the game (cwd= of the gog-order imports)", cwd or "no gog-order import line",
                 "log" if cwd else "gap", ev)
    b = p.answer("B2.clash-winner", "B", "the first imported gog-clash-* tag", clash or "none imported", "log" if clash else "gap", ev)
    return a + "; " + b


TRACEBACK = re.compile(r"cmlspike deliberate import failure|Failed to load python module cmlspike\w*|Can't find module cmlspike\w*")


def raise_start_step(p: Pack) -> str:
    """D0: with the popup ON, an import-time raise may stop the start behind a modal window: the windows, the log (PythonErr's traceback is
    the evidence of the raise) and a screenshot say."""
    ev = p.snapshot("D0-start")
    err = (p.env.pyerr_text() if hasattr(p.env, "pyerr_text") else "") or ""
    hits = list(dict.fromkeys(m.group(0) for m in TRACEBACK.finditer(err)))
    raised = [x for x in p.lines() if x.tag == "raise-bts" and x.event == "raising"]
    wins = window_ids(p.env.windows())
    p.state.put("d0_windows", wins)
    a = p.answer("D0.raise-traceback", "D", "PythonErr.log shows the raising stub's traceback (the raise happened at import)",
                 "yes: " + " | ".join(hits) if hits else "no such line yet", "log" if hits else "gap",
                 "PythonErr.log of this launch (collected at the exit)" if hits else "no traceback line in PythonErr.log yet")
    c = p.answer("D0.raise-import-logged", "D", "did the raising stub log its own line (`raising at import now`)",
                 "yes" if raised else "no line yet", "log" if raised else "gap", ev if raised else "no such line in PythonDbg.log yet")
    b = p.answer("D0.windows-at-start", "D", "the named windows once the game is up (a Python error popup would be one of them)",
                 pr.short(sorted(wins.values()), 10), "process", ev + "; read the screenshot D0-start for the popup")
    return "; ".join(x[:70] for x in (a, c, b))


def popup_step(p: Pack, text: str, detail: tuple[str, ...]) -> str:
    """D0b: did a Python error popup appear at the start (HidePythonExceptions=0)? Ack-driven: only the operator saw the screen."""
    how, got = p.ask(text, None, detail, not_offered=False)
    low = (got or "").strip().lower()
    verdict = "yes" if low.startswith("yes") else "no" if low.startswith("no") else None
    ev = p.snapshot("D0b")
    if verdict is None:
        p.answer("D0.popup", "D", "did a Python error popup appear at the start", f"not answered yes or no: {got!r}", "operator", got or "ack")
        return "D0b: not answered yes or no"
    p.answer("D0.popup", "D", "did a Python error popup appear at the start", f"{verdict}" + (f" ({got.strip()})" if len(low) > len(verdict) else ""),
             "operator", f"the operator's ack; D0-start and D0b screenshots: {ev}")
    return f"D0b: popup {verdict}"


def single_player_step(p: Pack, text: str, detail: tuple[str, ...]) -> str:
    """D0c (optional): the Single Player screen, before Custom Game: which stubs the engine has imported by then (settles the import trigger)."""
    how, got = p.ask(text, None, detail, not_offered=True)
    if how == "not-offered":
        p.answer("D0c.imports-at-single-player", "D", "which stubs the engine had imported at the Single Player screen", "skipped by the operator", "operator", got or "not offered")
        return "D0c: skipped"
    ev = p.snapshot("D0c")
    done = pr.imported(p.lines())
    p.answer("D0c.imports-at-single-player", "D", "which stubs the engine had imported at the Single Player screen (before Custom Game)",
             pr.short(done, 20) if done else "no import line yet", "log" if done else "gap", ev if done else "no import line in the log at this screen")
    p.operator_said(how, got, "D0c", "D", "the Single Player screen")
    return f"D0c: {len(done)} stub(s) imported by the Single Player screen"


def raise_list_step(p: Pack, text: str, detail: tuple[str, ...]) -> str:
    """D1: the Custom Game screen after the raising import. Ack-driven (nothing in the log says the screen is open)."""
    start = dict(p.state.get("d0_windows") or {})
    how, got = p.ask(text, None, detail, not_offered=False)
    ev1 = p.snapshot("D1-list")
    p.after_delay(p.opts.shot_delay)
    ev = ev1 + "; " + p.snapshot("D1-late")
    later = {i: t for i, t in window_ids(p.env.windows()).items() if i not in start}
    a = p.answer("D1.list-opens", "D", "does the Custom Game screen open after the raising import", "read it from the screenshots D1-list and D1-late",
                 "screenshot" if p.last_shot_ok else "gap", ev)
    b = p.defer("D1.after-raise-present", "D", "was `after-raise-bts` asked for a description (listed)", "listed", "after-raise-bts", ev)
    c = p.defer("D1.raise-absent", "D", "is the raising entry `raise-bts` absent from the list (never asked for a description)", "raise-absent", "raise-bts", ev)
    d = p.answer("D1.new-windows-at-list", "D", "named windows that appeared between the start and the Custom Game screen (a popup on that screen)",
                 pr.short(sorted(later.values()), 8), "process", ev + "; read the screenshots")
    p.operator_said(how, got, "D1", "D", "the Custom Game screen")
    return "; ".join(x[:60] for x in (a, b, c, d))



# ------------------------------------------------------------------------------------------------ the load-time hook and getDescription

def hook_console(p: Pack) -> dict[str, int | str] | None:
    """The hidden option's stored value and the latitude at three rows, read through the console (read only: get* names); None when no
    game with a console answers (the unmodded game has none)."""
    if p.running() is False:
        return None
    kv = reads.read_map(p.env)
    return kv if kv is not None and "opt" in kv else None


show_kv = reads.show


def description_answers(p: Pack, spec: LaunchSpec, qid: str, ev: str) -> None:
    """PACK-001 Open Question 6 / PACK-002 Open Question 2: did the engine call getDescription of the stub, and did civ4ml import there.
    The stub logs every call, so the whole launch (new game, load, the in-game screens) is in the log read here; an absence is settled
    only from the complete log after the exit (`defer`)."""
    p.defer(f"{qid}.getDescription", spec.section, "did the engine call getDescription of the stub (anywhere in this launch: start-up, the new game, the load, the in-game screens)",
            "any-description", "", ev)
    first = pr.first_description(p.lines())
    if first is not None:
        p.answer(f"{qid}.getDescription-civ4ml", spec.section, "civ4ml as seen inside the first getDescription call", pr.civ4ml_of(first) or "no civ4ml= text in the line",
                 "log", f"{spec.name} PythonDbg.log, the first getDescription line of {first.tag}")


def hook_step(p: Pack, spec: LaunchSpec, qid: str, tag: str, kind: str) -> str:
    """The load-time hook check of one launch (`kind`: make | control | missing). PACK-001 Open Question 7: the latitudes (and the hidden
    option) before and after the script is gone. PACK-002 Open Question 1: the non-default hidden option's value, read back after a load by
    the hook (the `hook` lines of the stub) and by the console. Read only. Without a console (the unmodded game) the stub's own hook lines
    are the whole evidence."""
    sec = spec.section
    ev = p.snapshot(f"{qid}-hook")
    kv = hook_console(p) if p.running() is not False else None
    made = p.state.get("hook_make")
    if kv is not None:
        if kind == "make":
            p.state.put("hook_make", kv)
        else:
            p.state.put(f"hook_{kind}", kv)
        note = "" if kind != "make" or kv.get("opt") != 1 else "; the option is the DEFAULT (1): the operator left it, so the non-default test is void"
        p.answer(f"{qid}.hook-console", sec, "the hidden option's stored value and the latitude at three rows, read through the console", show_kv(kv) + note, "console",
                 f"read-only console request in {spec.name} (CyMap.getCustomMapOption, CyPlot.getLatitude)")
        if kind != "make" and made:
            p.answer(f"{qid}.same-as-generation", sec, "the option value and the latitudes after the load, against the game that made the save",
                     "identical" if not reads.differences(kv, made) else f"DIFFERENT: now {show_kv(kv)}; at generation {show_kv(made)}", "console",
                     f"console reads of {spec.name} and of the launch that made the save")
        ctl = p.state.get("hook_control")
        if kind == "missing" and ctl:
            diff = reads.differences(kv, ctl)
            p.answer(f"{qid}.differs-from-control", sec, "what differs in the loaded game once its script is gone: the same reads against the control load (script present)",
                     "nothing differs (option and the three latitudes)" if not diff else "differs (control -> now): " + ", ".join(diff), "console",
                     f"console reads of {spec.name} and of the control launch")
    else:
        p.answer(f"{qid}.hook-console", sec, "the hidden option's stored value and the latitudes through the console",
                 "no console answer (the game is gone, unmodded, or not in a game): not read", "gap")
    mark = int(p.state.get(f"hook_mark_{spec.name}", 0) or 0)
    # the hook lines read while the game runs may lag the game: both rows are settled again from the complete log after the exit, seen now or not
    # (re-run 2: C1.hook-calls kept the in-game reading; the hooks the engine calls after it are in the complete log only)
    p.defer(f"{qid}.hook-calls", sec, "what the load-time hooks of the stub read and answered since the prompt (the option value is what the hook READ from the game)",
            "hook-calls", f"{tag}|{mark}", ev, always_settle=True)
    if kind != "make":
        opt0 = (p.state.get("hook_make") or {}).get("opt")
        p.defer(f"{qid}.hook-read-back", sec, "did a load-time hook read the non-default hidden option's value back from the loaded save",
                "hook-read-back", f"{tag}|{mark}|{opt0}", ev, always_settle=True)
    new = pr.hook_lines(p.lines(), tag)[mark:]
    description_answers(p, spec, qid, ev)
    return f"{qid}: console {show_kv(kv) if kv else 'none'}; hook calls {len(new)}"


def hook_agent_step(p: Pack, spec: LaunchSpec, qid: str, tag: str, kind: str) -> Step:
    return Step(f"{spec.name}.hook", spec.section, f"{qid}: read the load-time hook, the hidden option and the latitudes ({kind}); and every getDescription call so far",
                [Act(AGENT, "read the console (read only) and the stub's hook and getDescription lines", lambda c, s=spec, q=qid, g=tag, k=kind: hook_step(c, s, q, g, k))])


def screens_step(p: Pack, text: str, detail: tuple[str, ...]) -> str:
    """The in-game screens: only the operator can open them; what they make the engine call is read from the stub's log afterwards."""
    how, got = p.ask(text, None, detail, not_offered=True)
    ev = p.snapshot("screens")
    p.answer(str(p.current_step), p.spec.section if p.spec else "C", "the in-game screens the operator opened (the stub's calls are read after)",
             "not offered" if how == "not-offered" else (got or "done"), "operator", ev)
    return f"screens: {how}"


def idle_step(p: Pack, text: str, detail: tuple[str, ...]) -> str:
    """PACK-001 Open Question 5: the import pass at the main menu. The log at the start of the idle and after it (nothing is clicked), and
    the lag of the log against the clock (the age of its newest line)."""
    ls0, t0 = p.lines(), p.env.now()
    imp0, n0 = pr.imported(ls0), len(ls0)
    ev0 = p.snapshot("D0i-start")

    def over() -> str | None:
        return f"the idle period ({p.opts.idle:.0f} s) is over [clock]" if p.env.now() - t0 >= p.opts.idle else None
    p.ask(text, over, detail, ack=False, not_offered=False)
    ls1 = p.lines()
    imp1 = pr.imported(ls1)
    ev1 = p.snapshot("D0i-end")
    p.answer("D0i.imports-at-start", "D", "which stubs the engine had imported at the main menu, at the start of the idle", pr.short(imp0, 20) if imp0 else "no import line yet",
             "log" if imp0 else "gap", ev0 if imp0 else "no import line in the log at that moment")
    p.answer("D0i.imports-after-idle", "D", f"which stubs the engine had imported after {p.opts.idle:.0f} s idle at the main menu", pr.short(imp1, 20) if imp1 else "no import line yet",
             "log" if imp1 else "gap", ev1 if imp1 else "no import line in the log after the idle (read while the game runs)")
    late = [t for t in imp1 if t not in imp0]
    p.answer("D0i.import-during-idle", "D", "did an import pass happen DURING the idle (a delayed trigger)",
             f"yes: {pr.short(late, 8)}" if late else "no new import line (read while the game runs; the log may lag: see the lag answer)",
             "log" if late else "gap", ev1 if late else "")
    newest = max((x.t for x in ls1 if x.t is not None), default=None)
    p.answer("D0i.log-lag", "D", "log flush lag: the age of the newest PythonDbg.log line against the clock at the end of the idle",
             f"{p.env.now() - newest:.1f} s old ({len(ls1) - n0} new line(s) during the idle)" if newest is not None else "no timestamped line", "log" if newest is not None else "gap",
             ev1 if newest is not None else "")
    return f"D0i: {len(imp0)} -> {len(imp1)} stub(s) imported over {p.opts.idle:.0f} s"


def raise_entry_step(p: Pack, text: str, detail: tuple[str, ...]) -> str:
    """PACK-001 Open Question 4: is the raising entry in the Custom Game list. Only the operator can read the list."""
    how, got = p.ask(text, None, detail, not_offered=False)
    ev = p.snapshot("D1b")
    low = (got or "").lower()
    raise_v = "absent" if "raise: absent" in low else "listed" if "raise: listed" in low else None
    after_v = "absent" if "after: absent" in low else "listed" if "after: listed" in low else None
    p.answer("D1b.raise-entry", "D", "is the entry of the script that raised at import (module cmlspike_a_raise_bts) in the Custom Game list",
             raise_v or f"not answered in the form `raise: listed|absent`: {got!r}", "operator", f"the operator's ack; screenshot {ev}")
    p.answer("D1b.after-entry", "D", "is the entry of the script that sorts after it (module cmlspike_b_after_bts) in the Custom Game list",
             after_v or f"not answered in the form `after: listed|absent`: {got!r}", "operator", f"the operator's ack; screenshot {ev}")
    return f"D1b: raise {raise_v}, after {after_v}"


# ------------------------------------------------------------------------------------------------ the steps

def exit_act(p: Pack, spec: LaunchSpec) -> Act:
    """The end of a launch: the module's `quit` where the profile lists the automation module (the operator's Exit Game block is its fallback),
    the OPERATOR block alone where it does not (no loader)."""
    if p.automation_in(spec) and spec.console:
        return Act(AGENT, f"end the game through the automation module's `quit` (`hung_quit.quit_game`), announced {hq.QUIT_NOTICE_SECONDS:.0f} s before "
                          "(session log and desktop notification: a planned quit, not a crash); the OPERATOR Exit Game block only if the module "
                          "refuses or is absent", lambda c, s=spec: c.exit_game(s))
    return Act(OPERATOR, "OPERATOR: " + p.exit_block_text(p.exit_limit(spec, planned=True)), lambda c, s=spec: c.exit_game(s))


def launch_steps(p: Pack, spec: LaunchSpec, middle: list[Step]) -> list[Step]:
    """One launch: the launch step, the operator's steps, then Exit Game, the helper's wait and the log collection."""
    p.steps_of[spec.name] = [f"{spec.name}.launch", *(s.id for s in middle), f"{spec.name}.exit"]
    p.specs[spec.name] = spec
    launch = Step(f"{spec.name}.launch", spec.section, f"launch the game: {spec.title}", risky=True,
                  acts=[Act(AGENT, p.hold_label(spec), lambda c, s=spec: c.launch(s)),
                        Act(WATCH, "wait until the game is up (the process runs; the loader has logged when the shim is on)",
                            lambda c, s=spec: c.wait_ready(s))],
                  reconcile=lambda c, s=spec: c.reconcile_launch(s), stale=lambda c, s=spec: c.launch_lost(s))
    exit_ = Step(f"{spec.name}.exit", spec.section, f"exit and collect: {spec.title}",
                 acts=[exit_act(p, spec),
                       Act(WATCH, "wait for the launch helper to finish (it holds the ini until no game has run for its settle period, restores it, and the hash is checked)",
                           lambda c, s=spec: c.wait_launcher(s)),
                       Act(AGENT, "collect the launch's logs (PythonDbg.log, PythonErr.log, the loader logs) into its folder", lambda c, s=spec: c.collect(s))])
    return [launch, *middle, exit_]


def op_step(p: Pack, sec: str, id_: str, title: str, text: str, lines: tuple[str, ...], fn: Callable[..., str], ack: str = "optional") -> Step:
    """A step with one operator block: the same text and detail go to the dry run and to the live block. `ack`: how it is answered
    (`Pack.det`: required, optional or none), the same as the `Pack.ask` of `fn` says in the block's head line."""
    detail = p.det(*lines, ack=ack)
    return Step(id_, sec, title, [Act(OPERATOR, "OPERATOR: " + text, lambda c: fn(c, text, detail), detail)])


SET_OF = {"A": "owner-steam-list", "B": "gog-stock", "C": "steam-load", "D": "owner-raise-bts"}


def build_steps(p: Pack, sections: list[str], stock: bool) -> list[Step]:
    p.stock = stock
    steps: list[Step] = []
    for sec in sections:
        if sec == "C":
            steps.append(Step("C.repl", "C", "AgentRepl write mode is on (the console saves the game); never switched on by the script",
                              acts=[Act(AGENT, "read `civ4-test status`: ENABLE and ENABLE_WRITE must be True, else STOP", repl_write_step)]))
        steps.append(Step(f"{sec}.place", sec, f"place the files of {SET_OF[sec]} (ledgered, hash-checked)", risky=True,
                          acts=[Act(AGENT, "refuse if a game runs; write the ledger, then each file (exclusive create, sha256 verified)",
                                    lambda c, s=sec: c.place_set(s))],
                          reconcile=lambda c, s=sec: c.reconcile_place(s)))
        specs = launches(sec, stock)
        shot = LIST_BLOCK[0]
        if sec == "A":
            u, c2 = specs
            steps += launch_steps(p, u, [
                op_step(p, sec, "A1", "A1/A3: the Map dropdown, unmodded", "Steam, no mod: Main Menu > Single Player > Custom Game, then open the Map dropdown and leave it open",
                        LIST_BLOCK, lambda c, t, d: list_step(c, t, d, "A", "A1", ("order-", "clash-"), ("order-user",), "clash-"), ack="required"),
                op_step(p, sec, "A2", "A2: the hidden options of hidden-bts", "Choose the map `cmlspike hidden-bts` and stay on the setup screen",
                        (f"the script counts the options from the log; a screenshot is taken {p.opts.shot_delay:.0f} s later",),
                        lambda c, t, d: hidden_step(c, t, d, "A", "A2", "hidden-bts")),
                op_step(p, sec, "A5", "A5: Advanced > Load a Mod > Caveman2Cosmos", "Main Menu > Advanced > Load a Mod > Caveman2Cosmos, and let it finish",
                        ("the script watches the game process and the log: a restart shows by itself, you are not asked whether it restarted",
                         "`@ACK@ not offered` if the game has no such menu",
                         "a restart is a new process, which is not proven to be this run's game: the session STOPs at the exit step (exit 4) and leaves that game to you. "
                         f"Exit it, then, {recovery.launch_steps(p.run_dir)}, then `{p.prog} --cleanup`; "
                         "the answers so far stay in results.md"), load_mod_step),
                op_step(p, sec, "A5b", "A5b: the list again under C2C (only if A5 changed the game)",
                        "Under C2C after Load a Mod: Single Player > Custom Game, open the Map dropdown (nothing to do if the game stayed in place: the script skips this)",
                        LIST_BLOCK, after_load_step, ack="required"),
            ])
            steps += launch_steps(p, c2, [
                op_step(p, sec, "A4a", "A4: the Map dropdown under C2C", "Steam, C2C: Main Menu > Single Player > Custom Game, then open the Map dropdown and leave it open",
                        (*LIST_BLOCK, "the console does not answer at the cold menu"),
                        lambda c, t, d: list_step(c, t, d, "A", "A4", ("order-", "clash-", "hidden-"), ("order-user", "order-c2cpriv"), "clash-"), ack="required"),
                op_step(p, sec, "A4b", "A4: the hidden options of hidden-c2cpriv", "Choose the map `cmlspike hidden-c2cpriv` and stay on the setup screen",
                        (f"the script counts the options from the log; a screenshot is taken {p.opts.shot_delay:.0f} s later",),
                        lambda c, t, d: hidden_step(c, t, d, "A", "A4b", "hidden-c2cpriv")),
            ])
        elif sec == "B":
            steps += launch_steps(p, specs[0], [
                op_step(p, sec, "B1", "B1: the Map dropdown, GOG", "GOG, no mod: Main Menu > Single Player > Custom Game, then open the Map dropdown and leave it open",
                        LIST_BLOCK, lambda c, t, d: list_step(c, t, d, "B", "B1", ("gog-order-", "gog-clash-", "gog-hidden-"), ("gog-order-user",), "gog-clash-"), ack="required"),
                Step("B2", sec, "B2: the working directory and the clash winner (read from the log)",
                     [Act(AGENT, "read `cwd=` of the gog-order imports and the first imported gog-clash-* tag", gog_cwd_step)]),
            ])
        elif sec == "C":
            def chain(mk: LaunchSpec, ct: LaunchSpec, ms: LaunchSpec, first: str, tag: str, save: str, console: bool) -> None:
                n0, n1, n2 = (f"C{int(first[1:]) + i}" for i in range(3))
                if console:
                    middle = [op_step(p, sec, f"{mk.name}.new", f"{n0}: start a new game with the stub's map script",
                                      f"Steam, C2C: Main Menu > Single Player > Custom Game > Map: `cmlspike {tag}` > {NEW_GAME_SIZE} > {HIDDEN_SET} > Start",
                                      ("the map is the stub's: the game makes it with its own default generator", "the script saves it for you once the console sees the game",
                                       "the hidden option's value is what the load-time hook is read back against (PACK-002 Open Question 1)"),
                                      lambda c, t, d, mk=mk, q=n0, g=tag: new_game_step(c, t, d, mk, q, g)),
                              Step(f"{mk.name}.save", sec, f"{n0}: the script saves the game through the console as {save}", risky=True,
                                   acts=[Act(AGENT, f"save the game through the console as {save} (ledger first; refuses an existing file)", lambda c, mk=mk, q=n0: save_c2c_step(c, mk, q))],
                                   reconcile=lambda c: reconcile_save(c)),
                              op_step(p, sec, f"{mk.name}.screens", f"{n0}: the in-game screens", SCREENS_TEXT,
                                      ("the stub logs every call the engine makes: getDescription, if it is ever called, shows in the log read next",), screens_step, ack="required"),
                              hook_agent_step(p, mk, n0, tag, "make")]
                else:
                    middle = [op_step(p, sec, f"{mk.name}.new", f"{n0}: start a new game with the stub's map script and save it",
                                      f"Steam, no mod: Main Menu > Single Player > Custom Game > Map: `cmlspike {tag}` > {NEW_GAME_SIZE} > {HIDDEN_SET} > Start; "
                                      f"then Game Menu > Save Game, name it exactly `{save}`",
                                      ("detected when the file appears in the Saves folder; there is no console unmodded",), lambda c, t, d, mk=mk, q=n0: stock_save_step(c, t, d, mk, q), ack="none"),
                              op_step(p, sec, f"{mk.name}.screens", f"{n0}: the in-game screens", SCREENS_TEXT,
                                      ("the stub logs every call the engine makes: getDescription, if it is ever called, shows in the log read next",), screens_step, ack="required"),
                              hook_agent_step(p, mk, n0, tag, "make")]
                if not console:   # a resume asks the stock map again after `not offered`: the step is stale while the flag stands
                    middle[0].stale = lambda c: c.state.get("stock_not_offered") is not None
                if not console:   # the unmodded chain: when the stub map is not offered the save is never made and the steps that need it are skipped
                    for st in middle[1:]:
                        st.skip = lambda c, sid=st.id: stock_skip(c, sid)
                steps.extend(launch_steps(p, mk, middle))
                n_ctl = len(steps)
                steps.extend(launch_steps(p, ct, [op_step(p, sec, f"{ct.name}.load", f"{n1}: load {save} (the control)", f"Main Menu > Load Game > {save}",
                                                          ("the script proves the load through the console" if console else "no console unmodded: the load is judged from the log and your word",
                                                           "leave any dialog for now"), lambda c, t, d, ct=ct, q=n1, g=tag: control_load_step(c, t, d, ct, q, g), ack="none" if console else "optional"),
                                                  hook_agent_step(p, ct, n1, tag, "control")]))
                steps.append(Step(f"{ms.name}.unplace", sec, f"remove the stub `{tag}` through the ledger (hash-checked, no .pyc left)", risky=True,
                                  acts=[Act(AGENT, "refuse if a game runs; remove the stub the ledger holds, and the .pyc the game compiled", lambda c, g=tag: unplace_step(c, g))],
                                  reconcile=lambda c, g=tag: reconcile_unplace(c, g)))
                steps.extend(launch_steps(p, ms, [op_step(p, sec, f"{ms.name}.load", f"{n2}: load {save} (its map script is gone)", f"Main Menu > Load Game > {save}",
                                                          ("if a dialog or popup appears leave it; if you can read it, give its text (optional, a screenshot is taken anyway): `@ACK@ \"the dialog text\"`",
                                                           ("if the game loads, the console proves it; if it exits, the script sees the process end" if console else
                                                            "no console unmodded: nothing shows a load, so tell the script what happened (an exit it sees by itself)")),
                                                          lambda c, t, d, ms=ms, q=n2, v=save: missing_load_step(c, t, d, ms, q, v), ack="optional" if console else "required"),
                                                  hook_agent_step(p, ms, n2, tag, "missing")]))
                if not console:
                    rows = {f"{ct.name}.load": (f"{n1}.loads", f"does the control save `{save}` load (no console unmodded)"),
                            f"{ms.name}.load": (f"{n2}.result", f"what happens when `{save}` is loaded and its map script is missing")}
                    for st in steps[n_ctl:]:
                        if not st.id.endswith(".unplace"):
                            row = rows.get(st.id, (None, ""))
                            st.skip = lambda c, sid=st.id, row=row: stock_skip(c, sid, *row)
            chain(specs[0], specs[1], specs[2], "C1", "loadlog-c2c", SAVE_C2C, True)
            if stock:
                chain(specs[3], specs[4], specs[5], "C4", "loadlog-stock", SAVE_STOCK, False)
        else:
            steps += launch_steps(p, specs[0], [
                Step("D0", sec, "D0: the start with the popup ON (windows, log, screenshot)",
                     [Act(AGENT, "read the windows and the log, and take a screenshot, now that the game is up", raise_start_step)]),
                op_step(p, sec, "D0b", "D0b: did a Python error popup appear at the start?",
                        "Did a Python error popup appear while the game started (before you clicked anything)? Answer `@ACK@ yes` or `@ACK@ no` "
                        "(if yes, add its text when you can read it, then click it away)",
                        ("the script cannot see a popup it did not log; your answer is recorded as [operator], with a screenshot",), popup_step, ack="required"),
                op_step(p, sec, "D0i", "D0i: idle at the main menu (the import trigger, the log's lag)",
                        f"Leave the game at the main menu and touch nothing for {p.opts.idle:.0f} s (no click, no key; dismiss a popup first if one is still up)",
                        (f"the script takes a log snapshot now and another {p.opts.idle:.0f} s later; it moves on by itself",), idle_step, ack="none"),
                op_step(p, sec, "D0c", "D0c (optional): the Single Player screen, before Custom Game",
                        "Optional: Main Menu > Single Player, and stay on that screen (not Custom Game yet); then ack. Skip it with `@ACK@ not offered`",
                        ("a log snapshot and a screenshot are taken; they show whether the engine imported the stubs by this screen",), single_player_step, ack="required"),
                op_step(p, sec, "D1", "D1: Custom Game, with the popup ON", "If a Python error popup is showing, click its button; then Main Menu > Single Player > Custom Game, and leave the screen open",
                        ("the script cannot click: the popup is yours to dismiss", "do not choose a map", *LIST_BLOCK), raise_list_step, ack="required"),
                op_step(p, sec, "D1b", "D1b: is the raising entry in the list?",
                        "On the Custom Game list (scroll the whole Map dropdown): look for the entries named after the stubs `cmlspike_a_raise_bts` (the script that raised at import) "
                        "and `cmlspike_b_after_bts` (sorts right after it). Answer `@ACK@ \"raise: listed after: listed\"` or `absent` for either",
                        ("the form is `raise: listed|absent after: listed|absent`", "the list shows module names, not descriptions (F19)"), raise_entry_step, ack="required"),
            ])
        steps.append(Step(f"{sec}.remove", sec, f"remove what section {sec} placed (ledger, hash-checked, .pyc)",
                          acts=[Act(AGENT, "refuse if a game runs; delete only files whose sha256 still matches the ledger, and a .pyc the game compiled beside them",
                                    lambda c, s=sec: c.remove_set(s))]))
    return steps


# ------------------------------------------------------------------------------------------------ main

def parse_args(argv: list[str]) -> argparse.Namespace:
    ap = argparse.ArgumentParser(prog="civ4-test pack-spikes", description=__doc__.split("\n\n")[0],
                                 epilog="Follow it with `tail -f <run folder>/session.log`. See the module's docstring for the sections.")
    ap.add_argument("--only", default=",".join(DEFAULT_ORDER), help="the sections to run, in this order (default: %(default)s; C first)")
    ap.add_argument("--stock", action="store_true", help="section C: also the unmodded pair (cmlspike-stock-loadlog / -missing)")
    ap.add_argument("--dry-run", action="store_true", help="print every block and every file action; touch nothing")
    ap.add_argument("--resume", action="store_true", help="continue the newest run folder (or --run-dir)")
    ap.add_argument("--run-dir", type=game.abs_path)
    ap.add_argument("--spikes-dir", type=game.abs_path, help="placement ledger, run folders and captures (else CIV4_SPIKES_DIR, else `spikes_dir` in local.ini)")
    ap.add_argument("--ledger", type=game.abs_path, help="the placement ledger (default: <spikes-dir>/ledger.json)")
    ap.add_argument("--ack-dir", type=game.abs_path, help="where the operator's `civ4-test session ack` lands (default: the one `session ack` uses)")
    ap.add_argument("--shim", choices=("on", "off"), default="on", help="the loader for the launches that want it (C2C): on puts it in the run's test profile")
    ap.add_argument("--shot-delay", type=float, default=20.0)
    ap.add_argument("--settle", type=float, default=10.0)
    ap.add_argument("--ready-wait", type=float, default=30.0)
    ap.add_argument("--poll", type=float, default=3.0)
    ap.add_argument("--launch-anyway", action="store_true", help="recorded by the run's first `profile apply`: the manager's launch may pass --launch-anyway on its pre-launch warnings "
                    "(only when the owner's permission names it; CEF-007 item 9)")
    ap.add_argument("--idle-wait", type=float, default=120.0, help="section D: seconds the game idles at the main menu between the two import snapshots (default %(default)s)")
    ap.add_argument("--heroic-dir")
    ap.add_argument("--heroic-app")
    ap.add_argument("--gog-exe")
    ap.add_argument("--cleanup", action="store_true", help="recovery: collect the open launch's logs, remove what the ledger still holds, name any ini backup left (refuses while a game runs)")
    ap.add_argument("--status", action="store_true", help="print the ledger and the game state")
    return ap.parse_args(argv)


def pick_sections(only: str) -> list[str]:
    out = [s.strip().upper() for s in only.split(",") if s.strip()]
    bad = [s for s in out if s not in SECTION_TITLES]
    if bad or not out or len(set(out)) != len(out):
        raise Stop(f"--only wants some of A,B,C,D once each, got {only!r}", "NEXT: e.g. --only C or --only C,A", 2)
    if "B" in out and len(out) > 1:
        raise Stop("section B runs on the GOG copy and the others on Steam; a profile run is of one copy", "NEXT: run `--only B` on its own", 2)
    return out


def latest_run(spikes: pathlib.Path) -> pathlib.Path | None:
    runs = sorted(p for p in (spikes / "runs").glob("*") if (p / "state.json").is_file())
    return runs[-1] if runs else None


def print_plan(p: Pack, sections: list[str], stock: bool, say: Callable[[str], None]) -> None:
    say("DRY RUN of the pack spikes: no file is placed or removed, no ini is edited, no game is launched; the game folders are only looked at (exists, sizes)")
    say("sections in order: " + ", ".join(f"{s} ({SECTION_TITLES[s]})" for s in sections))
    say("ini keys per launch (through launch_hold's guard, restored when the game ends): HidePythonExceptions=1 except section D (0); "
        "LoggingEnabled=1 everywhere")
    say("the game is never signalled: a launch with the loader ends through the automation module's quit; a launch without it (the unmodded game, GOG, "
        "section D) ends with an Exit Game block that the operator answers by exiting")
    for sec in sections:
        say(f"== file actions, section {sec}")
        if p.layout is None:
            say(f"   (the folders could not be resolved here, so no file action can be listed: {p.lay_error or 'unknown'})")
            continue
        set_name, items, dirs = section_files(p.layout, sec, stock)
        say(f"   set {set_name}; the ledger {p.placement.path} is written before each file")
        for ln in p.placement.plan(items, dirs):
            say("   " + ln)
        try:
            p.placement.check(items, dirs)
        except ps.PlacementStop as exc:
            say(f"   WOULD REFUSE: {exc}")
        say("   at the end of the section: remove them (only files whose sha256 still matches the ledger, plus a .pyc the game compiled)")
    say("results go to <spikes-dir>/runs/<timestamp>/results.md and results.json; the logs of each launch are collected before anything is removed")


def main(argv: list[str] | None = None, env=None, layout: ps.Layout | None = None, sleep: Callable[[float], None] | None = None,
         heroic: object | None = None) -> int:
    try:
        args = parse_args(list(sys.argv[1:] if argv is None else argv))
        sections = pick_sections(args.only)
    except Stop as exc:
        print(exc.message, file=sys.stderr)
        return exc.code
    say_out = print
    try:
        spikes = resolve_spikes(args)
    except Exception as exc:  # noqa: BLE001 - config.ConfigError: no spikes folder is set
        print(f"STOP: {exc}", file=sys.stderr)
        return report.EXIT_STOP
    ledger = pathlib.Path(args.ledger) if args.ledger else spikes / "ledger.json"
    opts = Opts(args.shim, args.shot_delay, args.settle, args.ready_wait, poll=args.poll, idle=args.idle_wait, launch_anyway=args.launch_anyway)
    if args.status:
        import common
        running = env.game_running if env is not None else common.game_running
        for ln in ps.Placement(ledger, running, say_out).status_lines():
            print(ln)
        print("game running:", running())
        return 0
    lay_error = ""
    try:
        lay = layout if layout is not None else default_layout(args, sections, heroic)
    except Exception as exc:  # noqa: BLE001 - a dry run still shows what it can
        lay_error = exc.message if isinstance(exc, Stop) else str(exc)
        if not args.dry_run and not args.cleanup:
            print(f"STOP: {lay_error}", file=sys.stderr)
            return report.EXIT_STOP
        lay = None
    if args.cleanup:
        return cleanup_cli(args, lay, env, opts, ledger, spikes, say_out, sleep)
    if args.dry_run:
        pk = Pack(None, State(None), pr.Results(None), ack_channel(args.ack_dir, default_ack_dir()), spikes / "runs" / "<timestamp>", say_out,
                  ps.Placement(ledger, lambda: False, say_out), lay, opts)
        pk.lay_error = lay_error
        print_plan(pk, sections, args.stock, say_out)
        return Runner(build_steps(pk, sections, args.stock), State(None), pk, say_out, dry_run=True).run()
    env = env or real_env(lay, spikes)
    if sleep is not None:
        env.sleep = sleep
    return run_live(args, sections, lay, env, opts, ledger, spikes, say_out)


def cleanup_cli(args, lay, env, opts, ledger, spikes, say_out, sleep) -> int:
    """`--cleanup`: with the game gone, collect the logs of the launch a run left open (the next launch would overwrite PythonDbg.log),
    remove what the ledger still holds, and name every ini backup an unfinished run left, with the command that puts it back."""
    import common
    running = env.game_running if env is not None else common.game_running
    if running():
        say_out("STOP: a Civ4 game is running; nothing is removed. Exit it, then run this again")
        return report.EXIT_STOP
    pl = ps.Placement(ledger, running, say_out)
    problems = 0
    run_dir = args.run_dir or latest_run(spikes)
    if run_dir is not None and lay is not None:
        state = State(run_dir / "state.json")
        if not state.unreadable:
            env = env or real_env(lay, spikes)
            if sleep is not None:
                env.sleep = sleep
            if hasattr(env, "cap_dir"):
                env.cap_dir = run_dir / "captures"
            pk = Pack(env, state, pr.Results(run_dir, run_dir.name), ack_channel(args.ack_dir, default_ack_dir()), run_dir, say_out, pl, lay, opts)
            build_steps(pk, state.get("sections") or list(DEFAULT_ORDER), bool(state.get("stock")))
            name = state.get("open_launch")
            spec = pk.specs.get(name or "")
            if spec is not None and state.get(f"collected_{name}") is False:
                try:
                    if hasattr(env, "use"):
                        env.use(spec.target)
                    say_out(pk.collect(spec))
                except Exception as exc:  # noqa: BLE001 - best effort; the removal still runs
                    say_out(f"the logs of {name} could not be collected: {exc}")
                    problems += 1
            pk.results.save()
            for target in ("steam", "gog"):
                was, now = state.get(f"ini_sha_{target}"), pk.ini_hash(target)
                if was is not None and was != now:
                    say_out(f"the {target} CivilizationIV.ini differs from the one this run found: sha256 was {was}, is {now}")
                    problems += 1
    elif run_dir is None:
        say_out("(no earlier run folder with a state: no logs to collect)")
    try:
        bad, lines = pl.remove()
    except ps.PlacementStop as exc:
        say_out(f"STOP: {exc}")
        return report.EXIT_STOP
    for ln in lines:
        say_out(ln)
    if run_dir is not None and (run_dir / "run.json").is_file():
        argv = [str(game.DISPATCHER), "profile", "restore", "--run-dir", str(run_dir)]
        if env is not None and hasattr(env, "run"):
            rc, out = env.run(argv)
        else:
            import subprocess

            import signal_hold
            done = signal_hold.run_child(argv, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=False)
            rc, out = done.returncode, done.stdout
        say_out(("the profile run ended: " if rc == 0 else f"`civ4-test profile restore` failed (exit {rc}): ") + out.strip()[-600:])
        problems += 0 if rc == 0 else 1
    problems += report_backups(lay, say_out, run_dir)
    return 1 if (bad or problems) else 0


def report_backups(lay, say_out, run_dir: pathlib.Path | None = None) -> int:
    """Every ini backup of the harness beside the Steam and the GOG ini, with the recovery of `run_dir`. Returns how many were found."""
    if lay is None:
        say_out("(the game folders could not be resolved: any ini backup beside CivilizationIV.ini was not looked for)")
        return 0
    import launch_hold as lh
    found = 0
    for target, docs in (("steam", lay.steam_docs), ("gog", lay.gog_docs)):
        if target == "gog" and lay.gog_docs == lay.steam_docs:
            continue
        ini = docs / "CivilizationIV.ini"
        try:
            mine = recovery.run_ini_backups(run_dir, ini) if run_dir is not None else []
        except recovery.IniRecordError:
            mine = []
        for b in lh.backups(ini):
            found += 1
            what = recovery.steps(run_dir) if b in mine else recovery.by_hand(ini, [b])
            say_out(f"AN INI BACKUP IS LEFT ({target}): {b}  -> {what}")
    return found


def real_env(lay: ps.Layout | None, spikes: pathlib.Path):
    import argparse as ap_

    import repl_client
    ns = ap_.Namespace(mod_root=None, debug_tools=None, repl_timeout=30.0)
    return PackEnv(repl_client.make_repl(ns), lay, spikes / "captures")


def run_to_end(pk: Pack, runner: Runner, say: Callable[[str], None]) -> tuple[int, int]:
    """Run the steps, then end the script: (the run's exit code, 1 when the end could not do its work). A run whose steps all finished ends its
    profile run (`Pack.cleanup`: the placed files and saves removed, `profile restore`); a STOP or an interrupt (Ctrl-C, or the signal the
    driver counts) leaves it resumable (`Pack.suspend`: nothing removed, the profile run and its lock kept), and `--cleanup` ends it later."""
    finished = False
    try:
        rc = runner.run()
        finished = True
    except Stop as exc:
        say(f"STOP: {exc.message}")
        say(exc.next_line or f"NEXT: read the message above; `{pk.prog} --resume`")
        rc = exc.code
    except KeyboardInterrupt:
        say("interrupted; the game was not touched")
        rc = report.EXIT_INTERRUPTED
    failed = helper_failures(pk.state)
    if failed:   # a launch whose helper failed and which did not run again since: the steps may all have passed, the session has not
        say(f"FAIL: launch_hold did not end as it must for {failed}; see launch_hold.log in the run folder")
        rc = rc or 1
    try:
        return rc, (pk.cleanup() if finished else pk.suspend())
    except Exception as exc:  # noqa: BLE001 - the results and the signal handlers are still put right by the caller
        say(f"the end of the run failed: {exc}; NEXT: `{pk.prog} --resume`, or `{pk.prog} --cleanup` to end the run")
        return rc, 1


def run_live(args, sections, lay, env, opts, ledger, spikes, say_out) -> int:
    run_dir = args.run_dir or (latest_run(spikes) if args.resume else None)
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
    _rc, st_ = gstatus.read_status(env.run, str(game.DISPATCHER))      # a run whose AgentRepl write mode is off stops here: before the
    off = gstatus.write_mode_off_text(st_.enable_write) if st_.ok else None   # anything is placed or launched
    if not st_.ok:
        off = "`civ4-test status` could not be read as a status (" + st_.text[-300:].strip() + "); a run does not start without knowing AgentRepl's write mode"
    if off:
        say(f"STOP: {off}")
        say("NEXT: the owner runs `civ4-test repl on --write`; then run the same command again (nothing was recorded, placed or launched)")
        return report.EXIT_STOP
    if args.resume and state.get("sections") and args.only == ",".join(DEFAULT_ORDER):
        sections = list(state.get("sections"))
    state.put("sections", sections)
    stock = bool(args.stock or state.get("stock"))
    state.put("stock", stock)
    ack = ack_channel(args.ack_dir, default_ack_dir(), live=True)
    if hasattr(env, "cap_dir"):
        env.cap_dir = run_dir / "captures"
    if args.resume:
        ack.offset = ack.path.stat().st_size if ack.path.is_file() else 0
    sig = DriverSignals()
    sig.install()
    results = pr.Results(run_dir, run_dir.name)
    pk = Pack(env, state, results, ack, run_dir, say, ps.Placement(ledger, env.game_running, say), lay, opts, interrupted=lambda: sig.count > 0)
    steps = build_steps(pk, sections, stock)
    rc = 0
    say(f"pack spikes: run folder {run_dir}; sections {', '.join(sections)}; answer a block with `{pk.ack_cmd}`")
    try:
        rc, crc = run_to_end(pk, Runner(steps, state, pk, say), say)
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

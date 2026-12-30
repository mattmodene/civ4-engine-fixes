"""The ``civ4-test spike`` command line: the run tools of the hand-played and agent sessions, each in its own module.

Each command lives in its own module and this file is the dispatcher, the read-only ``status``, ``attach`` and ``uninstall``:

- ``make-save``, ``probe-load``: the saves a launch loads, made and checked inside a profile run (``save_runs.py``; make-save's default
  unattended start is ``new_game.py``);
- ``api-survey`` (read only, ``api_survey.py``) and ``device-reset`` (``device_reset.py``): handed to their own modules;
- ``place-markers``: FIX-001's overlay-alignment markers in a loaded game (``markers.py``); ``capture``: the game window to a PNG
  (``capture.py``);
- ``swap-dll``, ``swap-dll-back``: the ledgered mod-DLL swap under the owner's standing approval (``dll_swap.py``);
- ``repl status|on|off|install``: the AgentRepl console and its installer (``repl_client.py``);
- ``attach``: the go-ahead of a developer-launched game (CEF-005 item 19, ``attach.py``);
- ``uninstall --ledger FILE``: removes what a run's own placement ledger lists (the size probe's map script), through
  ``placement.uninstall``; refused while a mod-DLL swap is outstanding;
- ``status``: read only: the profile runs' lock, an attach record, the swap, the game and AgentRepl;
- ``row-census``, ``row-compare``, ``row-probe-log``, ``mapdump``, ``maprender``, ``mapdiff``, ``mapshot``, ``await-load``,
  ``quick-slot``, ``pak-maps``, ``pak-log``: the rest of the command line handed to their own modules.

What a run installs into the game folder is the manager's (CEF-007, ``civ4-test profile``): nothing here installs a loader, a module or a
stage. Never attaches a debugger and never signals the game, a winedbg or a wineserver. Standard library only.

Exit codes:
  0   the command did what it was asked (or --dry-run printed its plan)
  1   the command failed (a check did not hold, or the evidence was missing)
  2   usage error
  3   the game is already running (or the operator had not exited it when the wait ended: then nothing is removed)
  4   refused: a ledger exists, a file is in the way, a hash mismatch, a save exists, the run's profile is not in place
  5   a file could not be read or written
  7   the launch command could not be started
  9   capture: no method gave a non-blank picture of the game window (an inconclusive capture, never a pass)
  12  AgentRepl is not ready (not installed, off, or not in write mode when turns or a save are needed)
  13  uninstall left files behind (changed since they were placed); the ledger is kept
  130 interrupted (SIGTERM, SIGHUP or Ctrl-C); the cleanup ran
"""

from __future__ import annotations

import argparse
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))  # python3 -I does not add the script folder
import attach  # noqa: E402
import capture  # noqa: E402
import config  # noqa: E402
import dll_swap  # noqa: E402
import launch as L  # noqa: E402
import markers  # noqa: E402
import mods  # noqa: E402
import new_game  # noqa: E402
import placement  # noqa: E402
import probe_size  # noqa: E402
import profile_run  # noqa: E402
import repl_client  # noqa: E402
import run_lock  # noqa: E402
import save_runs  # noqa: E402
from common import EXIT_IO, EXIT_OK, EXIT_RUNNING, HarnessError, game_running, game_state, running_text  # noqa: E402
from config import ConfigError  # noqa: E402
from launch import RunError  # noqa: E402
from saves import SAVE_EXT  # noqa: E402

# The Heroic reader (``--target gog``) is optional: it follows GPL-3.0 code of Heroic, so it is not part of this
# repository. ``CIV4_HEROIC_MODULE`` or ``[paths] heroic_module`` names a file that provides it; without one the GOG
# paths stop with a clear message and everything else works.
H = config.load_heroic()

EXIT_FAILED, EXIT_USAGE, EXIT_REFUSED = 1, 2, 4
HERE = pathlib.Path(__file__).resolve().parent
DISPATCHER = HERE / "civ4-test"


def target_of(args: argparse.Namespace) -> str:
    """The game copy a command is aimed at: ``--target`` (steam when absent)."""
    return getattr(args, "target", None) or "steam"


def gog_launch(args: argparse.Namespace) -> H.HeroicLaunch:
    """The GOG copy as Heroic launches it (``heroic.resolve``: reads Heroic's config, writes nothing). The exe is
    ``--gog-exe``, or ``--exe`` when that is not the Steam default, or Heroic's own install."""
    exe = getattr(args, "gog_exe", None)
    if not exe and getattr(args, "exe", None) and args.exe != str(L.DEFAULT_EXE):
        exe = args.exe
    return H.resolve(getattr(args, "heroic_dir", None), getattr(args, "heroic_app", H.DEFAULT_APP_NAME), exe)


# ------------------------------------------------------------------------------------------------ uninstall

def cmd_uninstall(args: argparse.Namespace) -> int:
    """Remove what a run's own placement ledger still lists (``--ledger FILE``: the size probe's probe map script and the like, CEF-007
    item 11), by ``placement.uninstall``'s rules. It reads no ledger of an earlier harness's install and knows nothing of the manager's."""
    work = pathlib.Path(args.work_dir)
    swap = dll_swap.read_swap_ledger(work / dll_swap.SWAP_LEDGER_NAME)
    if swap is not None:  # the mod's DLL pair is not the owner's until it is swapped back: nothing else is undone first
        print(f"spike: STOP: a mod-DLL swap is outstanding (state {swap.get('state')}, backup {swap['backup_dir']}); run "
              "`civ4-test spike swap-dll-back` first, then uninstall", file=sys.stderr)
        return EXIT_REFUSED
    ledger_path = pathlib.Path(args.ledger)
    ledger = placement.read_ledger(ledger_path)
    if ledger is None:
        print(f"spike: no placement ledger ({ledger_path}); nothing to uninstall")
        return EXIT_OK
    game_dir = pathlib.Path(ledger["game_dir"])
    if args.dry_run:
        print(f"spike: would remove from {game_dir} (a placed file only while its sha256 matches; an unfinished copy always):")
        for e in ledger["files"]:
            print(f"    {e['path']} ({e.get('state', 'installed')})")
        print("    then the empty folders: " + ", ".join(ledger.get("dirs", [])))
        return EXIT_OK
    if game_running():
        print(f"spike: {running_text('the game is running (close it first)')}; not uninstalling", file=sys.stderr)
        return EXIT_RUNNING
    return placement.uninstall(ledger_path, print)


# ------------------------------------------------------------------------------------------------ status

def cmd_status(args: argparse.Namespace) -> int:
    """Read only. What the game folder holds is the manager's to report (``civ4-test profile status``); this says what the harness keeps."""
    print(run_lock.describe(profile_run.run_root()))
    files = attach.record_files(args.work_dir)
    for path in files[-1:]:
        attached = attach.read_record_file(path)
        if attached is not None:
            ev = attached["evidence"]
            state = attach.game_liveness(attached)
            print(f"attach record:   started-by=user, go-ahead=user-launch for the game of pid {ev['game']['pid']} (start time {ev['game']['pid_start']}) "
                  f"in {attached['game_dir']}, recorded {attached['recorded']}; " + ("that game is running" if state == "alive" else "that game has ended: no go-ahead now"
                  if state == "ended" else "whether that game still runs cannot be told") + f" [{path}; {len(files)} record(s)]")
    swap = dll_swap.read_swap_ledger(pathlib.Path(args.work_dir) / dll_swap.SWAP_LEDGER_NAME)
    if swap is None:
        print("mod-DLL swap:    none outstanding")
    else:
        print(f"mod-DLL swap:    OUTSTANDING (state {swap.get('state')}) in {swap['target_dir']}; backup {swap['backup_dir']}; "
              "restore with `civ4-test spike swap-dll-back`")
        for e in swap["files"]:
            now = dll_swap.sha_or_none(pathlib.Path(swap["target_dir"]) / e["name"])
            where = ("the original" if now == e["current_sha256"] else "the swapped-in file" if now == e["source_sha256"] else "CHANGED")
            print(f"    {e['name']}: {where}")
    gstate = game_state()
    print(f"game running:    {gstate.state != 'absent'}" + (f" (state: {gstate.state}, pids {list(gstate.pids)})" if gstate.pids else ""))
    if gstate.state == "lingering":
        print(f"    {gstate.message}")
    try:
        print(repl_client.repl_status_text(args).rstrip())
    except ConfigError as exc:  # status stays useful when the console is not configured
        print(f"AgentRepl console: not checked ({exc})")
    for line in repl_client.agentrepl_report(args):   # needs no checkout for missing and too-old
        print(line)
    return EXIT_OK


# ------------------------------------------------------------------------------------------------ attach

def attach_game_dir(args: argparse.Namespace) -> pathlib.Path:
    """The game folder `attach` reads: Heroic's own install for the GOG copy, else the folder of `--exe`, checked to be Civ4BeyondSword.exe
    inside app 8800's install folder (R1-10: never act beside some other file). Nothing is launched, so Proton, the runtime and the
    compat data are not needed and not resolved."""
    if target_of(args) == "gog":
        return gog_launch(args).game_dir
    return L.check_game_exe(pathlib.Path(args.exe), pathlib.Path(args.steam_root)).parent


def cmd_attach(args: argparse.Namespace) -> int:
    """`civ4-test attach` (CEF-005 item 19): decide whether a developer-launched game is its own go-ahead, from four observed facts
    (`attach.collect_evidence`), and record them in the run folder with `started-by=user`. Read only on the game and its folder; it
    starts, stops, signals, debugs and installs nothing. Missing evidence is a refusal that names it: there is no go-ahead, and the
    agent stops. An attach record that exists is never replaced or removed: one record per game
    (the first at `<work>/attach-record.json`, each later game once the earlier ones' games have ended in `<work>/attach/<date>-pid<pid>-<start>/`)."""
    game_dir = attach_game_dir(args)
    try:
        attach.refuse_during_a_harness_run(profile_run.run_root())
    except run_lock.RunLockError as exc:
        raise HarnessError(str(exc), EXIT_REFUSED) from None
    try:
        history = attach.check_history(args.work_dir)
    except attach.AttachRefused as exc:
        raise HarnessError(f"{exc}. Nothing was recorded", EXIT_REFUSED) from None
    try:
        evidence = attach.collect_evidence(game_dir)
    except attach.AttachError as exc:
        raise HarnessError("NO GO-AHEAD: " + "; ".join(exc.problems) + ". A game the developer did not launch with the automation module enabled "
                         "is the owner's session: stop. Nothing was recorded", EXIT_REFUSED) from None
    if args.dry_run:
        print(f"spike: attach (DRY RUN): the evidence holds for the game of pid {evidence['game']['pid']} in {game_dir}; nothing is recorded")
        return EXIT_OK
    folder = attach.target_folder(args.work_dir, history, evidence)
    path = attach.record(game_dir, folder, evidence)
    print(f"spike: attached to the developer-launched game of pid {evidence['game']['pid']} in {game_dir}: started-by=user, "
          f"go-ahead=user-launch, recorded in {path}" + (f" ({len(history)} earlier record(s) kept as history)" if history else "")
          + ". The game is not touched; its go-ahead ends when it exits")
    return EXIT_OK


# ------------------------------------------------------------------------------------------------ CLI

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="civ4-test spike", description="The run tools of the agent test driver.")
    sub = p.add_subparsers(dest="command", required=True)
    m = sub.add_parser("make-save",
                       help="in a profile run: a new game started unattended (`civ4-test new-game`) and saved through the console "
                            "(--start operator: the operator starts it by hand, the earlier flow)")
    m.add_argument("--start", choices=("quickstart", "operator"), default="quickstart",
                   help="quickstart (default): the ini's [CONFIG] quickstart key starts the game and the automation module's quit ends it; "
                        "operator: the operator starts a new game and exits it (the explicit fallback)")
    m.add_argument("--large", action="store_true", help=f"the large save: {save_runs.LARGE_SAVE}, FlexibleSpace on Giant")
    m.add_argument("--name", help=f"save name (default {save_runs.MAIN_SAVE}, or {save_runs.LARGE_SAVE} with --large); never overwritten")
    m.add_argument("--probe-size", metavar="WxH",
                   help="a map of exactly this many plots (for example 256x204; each side a multiple of 4) with the size probe map script "
                        "(--map-script SizeProbe --size WxH): a copy with that size set is placed into the mod's PrivateMaps through the "
                        "ledger and removed after, and the save is made only if the new map has exactly that size. Needs --name")
    m.add_argument("--probe-source", default=str(probe_size.DEFAULT_PROBE_SOURCE),
                   help="the size probe script to place (default: harness/probe/SizeProbe.py)")
    m.add_argument("--save-timeout", type=float, default=300.0, help="seconds for the save file (default 300)")
    new_game.add_new_game_options(m)
    _common(m)
    pl = sub.add_parser("probe-load", help="in a profile run: load the save, confirm the mod read only, the operator quits")
    pl.add_argument("--save", help=f"the save (default: Saves/single/{save_runs.MAIN_SAVE}{SAVE_EXT}, when it matches its make-save record)")
    pl.add_argument("--expect-size", metavar="WxH", help="the map size in plots the loaded save must have (exit 1 when it differs)")
    pl.add_argument("--load-at-launch", action="store_true",
                    help="load the save at launch (the manager's --load-save, with a verified copy in --save-copy-dir) instead of by hand")
    pl.add_argument("--dry-run", action="store_true", help="print the plan; launch and change nothing")
    save_runs.add_run_options(pl, load_timeout=1800.0)
    _common(pl)
    pm = sub.add_parser("place-markers",
                        help="on the loaded probe-size game (nothing is launched): reveal five marker plots, save a "
                             "baseline, create the marker units, save the marker save, write the marker list "
                             "(FIX-001); needs AgentRepl write mode, which only the owner switches on")
    pm.add_argument("--map", required=True, metavar="WxH", help="the loaded map's size in plots; refused if it differs")
    pm.add_argument("--name", required=True, help="base name: saves are <name>-baseline and <name>-markers (never overwritten)")
    pm.add_argument("--unit", default=markers.MARKER_UNIT, help=f"the marker unit type (default {markers.MARKER_UNIT})")
    pm.add_argument("--scale", type=int, help="texels per plot of the size plan, written into the marker list "
                                              "(default: the module's size policy, FIX-001 item 5, for --map)")
    pm.add_argument("--block", type=int, help="plots per texel of the size plan (default: the module's size policy for --map, the same "
                                              "table as --scale; each option overrides only its own value)")
    pm.add_argument("--markers-out", help="the marker list file (default <work>/spike-saves/<name>-markers.txt); never overwritten")
    pm.add_argument("--save-timeout", type=float, default=300.0, help="seconds per save file (default 300)")
    pm.add_argument("--poll", type=float, default=5.0, help="seconds between polls (default 5)")
    pm.add_argument("--repl-timeout", type=float, default=30.0, help="seconds per AgentRepl request (default 30)")
    pm.add_argument("--dry-run", action="store_true", help="print the plan; contact the game and change nothing")
    pm.add_argument("--engine-fixes", default=str(markers.DEFAULT_ENGINE_FIXES),
                    help="the civ4-engine-fixes checkout whose size-policy vectors give the size plan (default: this checkout)")
    _common(pm)
    L.add_launch_arguments(pm)
    cp = sub.add_parser("capture", help="grab the game window to a PNG for the overlay test (read only towards the "
                                        "game); blank or failed is exit 9, never a pass")
    cp.add_argument("--out-dir", required=True, help="where the PNG goes: outside every repository, or under the output root")
    cp.add_argument("--name", required=True, help="picture name (<name>.png; never overwritten)")
    cp.add_argument("--method", choices=("auto", *capture.CAPTURE_METHODS), default="auto",
                    help="auto: import, then xwd, then ffmpeg x11grab, the first that gives a non-blank picture")
    cp.add_argument("--window-id", help="the window's X id (default: found by --window-title with xwininfo)")
    cp.add_argument("--window-title", default=capture.DEFAULT_WINDOW_TITLE,
                    help=f"a part of the window's name (default {capture.DEFAULT_WINDOW_TITLE!r}, the title measured in game "
                         "2026-12-01); the window's geometry is checked as well")
    cp.add_argument("--expect-size", metavar="WxH",
                    help="the window size the run fixed (for example 2048x1152): any other size is not the game's "
                         f"window (without it, a window under {capture.CAPTURE_MIN_SIZE[0]}x{capture.CAPTURE_MIN_SIZE[1]} or one "
                         "that is not on screen is refused)")
    cp.add_argument("--calibrate", action="store_true",
                    help="try every method, keep one PNG per working method and write <name>-calibration.json (which "
                         "worked, the window geometry, the session type)")
    cp.add_argument("--capture-timeout", type=float, default=30.0, help="seconds per tool call (default 30)")
    sw = sub.add_parser("swap-dll", help="latitude session only, standing owner approval 2026-12-03: swap the installed mod's CvGameCoreDLL "
                                         ".dll and .pdb for another pair, hash-gated, after a verified backup; ledgered; "
                                         "`swap-dll-back` restores, `uninstall` refuses until then")
    for kind in ("dll", "pdb"):
        sw.add_argument(f"--source-{kind}", required=True, help=f"the {kind} to put in")
        sw.add_argument(f"--expect-source-{kind}", required=True, metavar="SHA256", help=f"sha256 the {kind} to put in must have")
        sw.add_argument(f"--expect-current-{kind}", required=True, metavar="SHA256",
                        help=f"sha256 the installed {kind} must have now (anything else: refused, nothing written)")
    sw.add_argument("--dry-run", action="store_true", help="check every hash and print the plan; write nothing")
    _common(sw)
    L.add_launch_arguments(sw)
    at = sub.add_parser("attach", help="CEF-005 item 19: record the go-ahead of a game a developer launched with the automation module "
                                       "enabled (the game's pid, the loader's session header, the module's init line, enabled=true in "
                                       "civ4ml.ini), read only; without all four there is no go-ahead. Never starts, stops, signals or debugs "
                                       "the game and installs nothing")
    at.add_argument("--dry-run", action="store_true", help="check the evidence and print the result; record nothing")
    _target_options(at, "attach")
    _common(at)
    at.add_argument("--exe", default=str(L.DEFAULT_EXE), help="path to Civ4BeyondSword.exe (the game folder is its folder; no Proton is resolved)")
    at.add_argument("--steam-root", dest="steam_root", default=str(L.DEFAULT_STEAM_ROOT), help="Steam client root (to check the exe is app 8800's)")
    sb = sub.add_parser("swap-dll-back", help="restore the mod's DLL and PDB from the swap-dll backup and verify them")
    sb.add_argument("--dry-run", action="store_true", help="check the hashes and print the plan; write nothing")
    _common(sb)
    L.add_launch_arguments(sb)
    for name, text in (("row-census", "per-row latitude and climate census of the loaded game, read only (harness/"
                                      "row_census.py `census`; its options follow the command)"),
                       ("row-compare", "compare two row censuses (harness/row_census.py `compare`; exit 0 equal, 1 "
                                       "diverged, 2 unreadable)"),
                       ("row-probe-log", "a latitude-only row census from a PythonDbg.log of LatitudeRowsProbe "
                                         "(harness/row_census.py `probe-log`)")):
        sub.add_parser(name, help=text, add_help=False)  # listed here; main() hands the whole command line over before parsing
    sub.add_parser("await-load", help="the load verdict: wait for game_epoch to rise and a fresh map dump to equal --expect (read only; "
                                      "harness/await_load.py; exit 0 loaded, 21 wrong-game, 22 not-loaded, 23 unverified, 12 old AgentRepl)",
                   add_help=False)
    sub.add_parser("api-survey", help="read only: dir() of the loaded game's exported interface classes to a JSON file (harness/api_survey.py)",
                   add_help=False)
    sub.add_parser("device-reset", help="FIX-001 row 24: setResolution or setAntiAliasing there and back, captures before and after, the minimap "
                                        "region compared, reset-verdict.json (harness/device_reset.py)", add_help=False)
    sub.add_parser("pak-maps", help="the pak archives the run's own game holds mapped, read only; --watch samples from its start "
                                    "(harness/pak_trace.py)", add_help=False)
    sub.add_parser("pak-log", help="offline: a compatibility-layer log against a pak-maps snapshot (harness/pak_trace.py)", add_help=False)
    sub.add_parser("quick-slot", help="backup | restore | place of the profile's Saves/single/quick/ with a hash ledger (harness/quick_slot.py)",
                   add_help=False)
    for name, text in (("mapdump", "whole-map dump of the loaded game to JSON, read only (harness/map_tools.py `dump`; "
                                   "its options follow the command)"),
                       ("maprender", "draw a map dump as a PNG (harness/map_tools.py `render`)"),
                       ("mapdiff", "two map dumps to a difference picture and per-field counts (harness/map_tools.py "
                                   "`diff`; exit 0 equal, 1 differs, 2 unreadable)")):
        sub.add_parser(name, help=text, add_help=False)  # as above: main() hands the command line to map_tools
    sub.add_parser("mapshot", help="the rendered whole-map capture: selfcheck | capture | restore | stitch | seams (harness/map_shot.py; "
                                   "write mode and a run or attach record for the live phases; its options follow the phase)", add_help=False)
    u = sub.add_parser("uninstall", help="remove what a run's own placement ledger (the size probe's map script) still lists; refused while a "
                                         "mod-DLL swap is outstanding")
    u.add_argument("--ledger", metavar="FILE", required=True, help="the placement ledger to undo (for example the one `make-save --probe-size` names)")
    u.add_argument("--dry-run", action="store_true")
    _common(u)
    s = sub.add_parser("status", help="read only: the profile runs' lock, an attach record, the swap, the game and AgentRepl")
    _common(s)
    rp = sub.add_parser("repl", help="the AgentRepl console of civ4-debug-tools (status, on [--write], off) and its installer (install)")
    rp.add_argument("repl_command", choices=("status", "on", "off", "install"))
    rp.add_argument("--write", action="store_true", help="on: also enable write mode (the owner only)")
    rp.add_argument("--dry-run", action="store_true", help="install: the installer's own plan; nothing is written")
    _common(rp)
    return p


def _target_options(p: argparse.ArgumentParser, verb: str) -> None:
    """``--target steam|gog`` for attach: the copy whose folder it reads."""
    p.add_argument("--target", choices=("steam", "gog"), default=None,
                   help=f"which copy to {verb}: steam (the default) or gog (the owner's GOG copy under Heroic, found from Heroic's own config)")
    p.add_argument("--heroic-dir", help="--target gog: Heroic's config folder (default $XDG_CONFIG_HOME/heroic or "
                                        "~/.config/heroic, then the Flatpak folder); read only")
    p.add_argument("--heroic-app", default=H.DEFAULT_APP_NAME,
                   help=f"--target gog: the game's Heroic app name, the GOG product id (default {H.DEFAULT_APP_NAME})")
    p.add_argument("--gog-exe", help="--target gog: the GOG Civ4BeyondSword.exe (default: the one in Heroic's "
                                     "install; --exe naming a non-default path is taken the same way)")


def _common(p: argparse.ArgumentParser) -> None:
    p.add_argument("--work-dir", default=str(config.work_dir()),
                   help=f"where the records and the runs go (default: {config.ENV_WORK}, [paths] work, else a state "
                        "folder outside every repository)")
    p.add_argument("--debug-tools", default=None,
                   help=f"the civ4-debug-tools checkout (default: {config.ENV_DEBUG_TOOLS} or [paths] debug_tools)")
    p.add_argument("--mod-root", help=f"the installed mod (default: {config.ENV_MOD_ROOT}, [paths] mod_root, else "
                                      "<game folder>/Mods/<mod name>)")


ROW_COMMANDS = {"row-census": "census", "row-compare": "compare", "row-probe-log": "probe-log"}  # spike command -> row_census.py subcommand


def run_row_census(command: str, rest: list[str]) -> int:
    """`row-census`, `row-compare` and `row-probe-log`: hand the rest of the command line to harness/row_census.py's entry point
    (`main(argv) -> int`, its own parser and exit codes, passed through unchanged)."""
    import row_census  # noqa: PLC0415 - imported when used: it reaches back into this module for the AgentRepl client

    return row_census.main([ROW_COMMANDS[command], *rest])


MAP_COMMANDS = {"mapdump": "dump", "maprender": "render", "mapdiff": "diff"}  # spike command -> map_tools.py subcommand


def run_map_tools(command: str, rest: list[str]) -> int:
    """`mapdump`, `maprender` and `mapdiff`: hand the rest of the command line to harness/map_tools.py's entry point
    (`main(argv) -> int`, its own parser and exit codes, passed through unchanged)."""
    import map_tools  # noqa: PLC0415 - imported when used: its dump reaches back into this module for the AgentRepl client

    return map_tools.main([MAP_COMMANDS[command], *rest])


def run_map_shot(rest: list[str]) -> int:
    """`mapshot <phase>`: hand the rest of the command line to harness/map_shot.py's entry point (`main(argv) -> int`, its own parser and
    exit codes, passed through unchanged)."""
    import map_shot  # noqa: PLC0415 - imported when used: its live phases reach back into this module for the AgentRepl client and the window grab

    return map_shot.main(rest)


def run_await_load(rest: list[str]) -> int:
    """`await-load`: the load verdict (read only), harness/await_load.py's `main(argv) -> int`, its exit codes passed through."""
    import await_load  # noqa: PLC0415 - imported when used: it reaches back into this module for the AgentRepl client

    return await_load.main(rest)


def run_quick_slot(rest: list[str]) -> int:
    """`quick-slot backup|restore|place`: the ledgered backup, restore and placement of a run save in the profile's quick-save folder, harness/quick_slot.py."""
    import quick_slot  # noqa: PLC0415 - imported when used: it reaches back into this module for the game check

    return quick_slot.main(rest)


def run_api_survey(rest: list[str]) -> int:
    """`api-survey`: the read-only dir() survey of the loaded game's interface classes, harness/api_survey.py."""
    import api_survey  # noqa: PLC0415

    return api_survey.main(rest)


def run_pak_trace(given: list[str]) -> int:
    """`pak-maps` (the pak archives the run's game holds mapped, read only) and `pak-log` (the offline log filter), harness/pak_trace.py;
    ``given`` starts with the verb."""
    import pak_trace  # noqa: PLC0415

    return pak_trace.main(given)


def run_device_reset(rest: list[str]) -> int:
    """`device-reset`: the resolution or anti-aliasing change there and back with captures, harness/device_reset.py."""
    import device_reset  # noqa: PLC0415

    return device_reset.main(rest)


def main(argv: list[str] | None = None) -> int:
    given = list(sys.argv[1:] if argv is None else argv)
    if given and given[0] == "api-survey":
        return run_api_survey(given[1:])
    if given and given[0] == "device-reset":
        return run_device_reset(given[1:])
    if given and given[0] in ROW_COMMANDS:
        return run_row_census(given[0], given[1:])
    if given and given[0] in MAP_COMMANDS:
        return run_map_tools(given[0], given[1:])
    if given and given[0] == "mapshot":
        return run_map_shot(given[1:])
    if given and given[0] == "await-load":
        return run_await_load(given[1:])
    if given and given[0] == "quick-slot":
        return run_quick_slot(given[1:])
    if given and given[0] in ("pak-maps", "pak-log"):
        return run_pak_trace(given)
    try:
        args = build_parser().parse_args(argv)
        return {"make-save": save_runs.cmd_make_save, "probe-load": save_runs.cmd_probe_load, "uninstall": cmd_uninstall,
                "status": cmd_status, "place-markers": markers.cmd_place_markers, "capture": capture.cmd_capture,
                "repl": repl_client.cmd_repl, "swap-dll": dll_swap.cmd_swap_dll, "swap-dll-back": dll_swap.cmd_swap_dll_back,
                "attach": cmd_attach}[args.command](args)
    except (RunError, HarnessError, ConfigError) as exc:
        print(f"spike: {exc}", file=sys.stderr)
        return exc.code
    except OSError as exc:
        print(f"spike: a file operation failed: {exc}", file=sys.stderr)
        return EXIT_IO


if __name__ == "__main__":
    raise SystemExit(main())

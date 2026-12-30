"""``civ4-test new-game``: start a single-player game with any map script and the settings it needs, with no operator in the game UI.

Owner decision 2026-12-14 (the latitude session, G1 reframed): one launch of the run's game with the game's own start-up key ``[CONFIG] quickstart = 1``
set by the ini guard, together with the ``[GAME]`` settings the game reads for it. Inside a profile run (``--run-dir D``), around one
``civ4ml-manager launch`` (``launch_hold.start_game``):

1. **The map script** (``mapscript_wrapper.plan``): a script named directly, the size probe with ``--size`` set, or a run-scoped wrapper that
   delegates to the named script of the installed mod and pins ``getGridSize`` (``--size``) and ``getCustomMapOptionDefault``
   (``--map-option``). A copy to place goes into the mod's ``PrivateMaps`` through the run's placement ledger (``mapscript-ledger.json``)
   and is removed after the launch.
2. **The ini** (``CivilizationIV.ini``, backed up and restored byte for byte, ``launch.IniGuard``): ``[CONFIG] quickstart = 1``,
   ``HidePythonExceptions = 1`` (no modal Python error stalls an unattended start), the autosave interval 0 (the game still touches saves: ``saves_guard``), ``[GAME] gametype =
   singlePlayer`` and ``Map``, and each of ``WorldSize``, ``SeaLevel``, ``Climate``, ``GameSpeed``, ``Era``, ``QuickHandicap`` and
   ``[CONFIG] maprandseed`` that was given, plus any ``--ini-set S.K=V``. Every key must already be in the ini (the game's own spelling).
   The section and key names are the ones the game writes `[config, the owner's ini, read only, 2026-12-14]`.
3. **Detection** through the console: a NEW AgentRepl session (a token other than the one before the launch) reporting ``context: game``.
   ``context: menu`` for ``--menu-timeout`` seconds (default 30), or no session from the new game within ``--load-timeout``, is a STOP
   reported as ``quickstart-not-honoured`` (exit 16). No fallback is taken: the orchestrator re-evaluates with the owner.
3b. **The start screen**: the automation module's ``dismiss-popups`` command closes the Dawn of Man screen the new game raises (best effort,
   recorded as ``popups`` in the result; ``--keep-popups`` leaves it up), so a later picture or save is not behind a popup.
4. **What the game honours**, read back read-only through the console: the map script, the grid, the world size, sea level, climate,
   speed, start era, handicap, the civ and human player counts, the game kind and the custom map options. The result JSON
   (``<run>/new-game-<stamp>.json``, never overwritten) sets each beside the value the ini carried, so the first live run learns
   quickstart's limits. With ``--size`` the grid must be exactly that size (exit 1 otherwise; ``make-save`` refuses to save).
   A map script the game could not load does not stop the game, which starts a map of its own instead: the lines of this session's
   ``PythonErr.log`` and ``PythonDbg.log`` that say so (``mapscript_wrapper.GameLogs``) make the run a failure, ``map-script-failed`` (exit 1),
   with those lines quoted, before anything is done in that game and once more after it has ended.
5. **The end** through the automation module's ``quit``, announced ``--quit-notice`` seconds before (default 5: a line, and a desktop
   notification whose result is logged; ``hung_quit.announce_quit``) so a vanishing window is not taken for a crash (``automation_log``: one ``#@ write`` request ``automationStage("quit")``, the
   module's ``accepted`` and ``result=called`` lines in the loader log, then the game gone). A quit that is not staged, is refused, or
   whose module is absent or disabled (no ``accepted`` line and no ``module=automation`` line in the log) falls back to the operator's Exit
   Game block, and only then. A quit that WAS requested and does not complete is the bounded hung-quit escalation of ``hung_quit.py``
   (CEF-005 item 15: 120 s after the module's ``accepted command=quit`` line, 300 s when none came; snapshot, SIGTERM to the game's recorded
   pid, 30 s, SIGKILL): the run's result is then a FAIL with the reason ``hung-quit`` and exit 1.

``make-save`` (``save_runs.py``) is this command plus a console save in step 4 (``CyGame().saveGame``, never over an existing file, the
sha256 recorded). Nothing in this file signals, kills or attaches to the game: only ``hung_quit.py`` may signal, and only the game this run launched. Exit codes: 0 started and quit, 1 a requested setting the run needs
(the size) not honoured, a map script that failed to load or the game ended early, 2 usage, 3 game running, 4 refused, 5 a file error, 12 the console not ready (write mode
off), 16 quickstart-not-honoured, 130 interrupted. Standard library only.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import sys
import time
from collections.abc import Callable

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))  # python3 -I does not add the script folder
import automation_log as AL  # noqa: E402
import common  # noqa: E402
import config  # noqa: E402
import hung_quit as HQ  # noqa: E402
import launch as L  # noqa: E402
import launch_hold as LH  # noqa: E402
import mapscript_wrapper as mw  # noqa: E402
import mods  # noqa: E402
import own_game  # noqa: E402
import placement  # noqa: E402
import probe_size as ps  # noqa: E402
import save_runs as sr  # noqa: E402
import saves_guard as SG  # noqa: E402
import waits  # noqa: E402
from guided import quickstart as QS  # noqa: E402
from common import EXIT_IO, EXIT_OK, EXIT_RUNNING, HarnessError  # noqa: E402
from config import ConfigError  # noqa: E402
from repl_client import EXIT_REPL, mod_root, parse_repl_status, repl_problems  # noqa: E402

# The console's status text and client come through save_runs, so make-save has one seam for both of its starts.
from saves import SAVE_EXT, saves_folder, sha256_file, write_record, record_path  # noqa: E402

EXIT_FAILED, EXIT_USAGE, EXIT_REFUSED = 1, 2, 4
EXIT_NOT_HONOURED = QS.EXIT_NOT_HONOURED
EXIT_INTERRUPTED = 130
NOT_HONOURED = QS.NOT_HONOURED
MAP_FAILED = "map-script-failed"
MAPSCRIPT_LEDGER = "mapscript-ledger.json"
RESULT_SCHEMA = "civ4-new-game-result"

# (option dest, ini section, ini key, read-back key): the settings a new game takes from the ini, as the game spells them [config]
GAME_SETTINGS = (
    ("world_size", "GAME", "WorldSize", "worldsize"),
    ("sea_level", "GAME", "SeaLevel", "sealevel"),
    ("climate", "GAME", "Climate", "climate"),
    ("game_speed", "GAME", "GameSpeed", "gamespeed"),
    ("era", "GAME", "Era", "era"),
    ("handicap", "GAME", "QuickHandicap", "handicap"),
)
TYPE_NAME = re.compile(r"[A-Z][A-Z0-9_]*")

# The read-back: every expression is a get*/count*/is* read, allowed by AgentRepl's read-only check; each in its own try, so one name a
# build lacks costs only its own line (`key=?`).
READBACK = (
    ("mapscript", "gc.getMap().getMapScriptName()"),
    ("grid_w", "gc.getMap().getGridWidth()"),
    ("grid_h", "gc.getMap().getGridHeight()"),
    ("worldsize", "gc.getWorldInfo(gc.getMap().getWorldSize()).getType()"),
    ("sealevel", "gc.getSeaLevelInfo(gc.getMap().getSeaLevel()).getType()"),
    ("climate", "gc.getClimateInfo(gc.getMap().getClimate()).getType()"),
    ("gamespeed", "gc.getGameSpeedInfo(gc.getGame().getGameSpeedType()).getType()"),
    ("era", "gc.getEraInfo(gc.getGame().getStartEra()).getType()"),
    ("handicap", "gc.getHandicapInfo(gc.getGame().getHandicapType()).getType()"),
    ("players", "gc.getGame().countCivPlayersEverAlive()"),
    ("humans", "len([i for i in range(gc.getMAX_PLAYERS()) if gc.getPlayer(i).isAlive() and gc.getPlayer(i).isHuman()])"),
    ("turn", "gc.getGame().getGameTurn()"),
    ("network", "int(gc.getGame().isNetworkMultiPlayer())"),
    ("hotseat", "int(gc.getGame().isHotSeat())"),
    ("pbem", "int(gc.getGame().isPbem())"),
    ("options", "','.join(['%d' % gc.getMap().getCustomMapOption(i) for i in range(gc.getMap().getNumCustomMapOptions())])"),
)


def readback_code() -> str:
    """The one read-only request that asks the new game what it is (Python 2.4)."""
    out = []
    for key, expr in READBACK:
        out.append(f"try:\n    print('{key}=%s' % ({expr}))\nexcept:\n    print('{key}=?')\n")
    return "".join(out)


def parse_readback(text: str) -> dict[str, str]:
    return {k: v.strip() for k, v in re.findall(r"^(\w+)=(.*)$", text or "", re.M)}


class NewGameStop(HarnessError):
    """A stop of the new-game flow with its result word (``quickstart-not-honoured``, ``game-exited``, ...)."""

    def __init__(self, message: str, code: int, word: str) -> None:
        super().__init__(message, code)
        self.word = word


def parse_size(text: str | None) -> tuple[int, int] | None:
    if not text:
        return None
    try:
        return ps.parse_probe_size(text)
    except HarnessError as exc:
        raise HarnessError(str(exc).replace("--probe-size", "--size"), exc.code) from None


def ini_value(text: str, section: str, key: str) -> str | None:
    """The value of ``key`` in ``[section]`` (case-insensitive names), or None."""
    current = None
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("[") and s.endswith("]"):
            current = s[1:-1].strip().upper()
            continue
        if current == section.upper():
            m = re.match(r"^([A-Za-z0-9_ ]+?)\s*=\s*(.*?)\s*$", s)
            if m and m.group(1).lower() == key.lower():
                return m.group(2)
    return None


def ini_sets(args: argparse.Namespace, plan: mw.MapPlan) -> list[tuple[str, str, str]]:
    """Every (section, key, value) the launch sets, in order; raises HarnessError on a malformed value."""
    sets = QS.ini_sets(plan.ini_map)   # the quickstart keys (guided.quickstart, shared with pack_phase5); WorldSize and the rest below
    for dest, section, key, _rb in GAME_SETTINGS:
        value = getattr(args, dest, None)
        if value is not None:
            if not TYPE_NAME.fullmatch(value):
                raise HarnessError(f"--{dest.replace('_', '-')} wants the game's type name (for example WORLDSIZE_SMALL): {value!r}", EXIT_USAGE)
            sets.append((section, key, value))
    seed = getattr(args, "map_seed", None)
    if seed is not None:
        if seed < 0:
            raise HarnessError("--map-seed is a whole number from 0 up", EXIT_USAGE)
        sets.append(("CONFIG", "maprandseed", str(seed)))
    try:
        sets += LH.parse_ini_sets(getattr(args, "ini_set", None) or [])
    except ValueError as exc:
        raise HarnessError(str(exc), EXIT_USAGE) from None
    return sets


def ini_for_launch(original: str, sets: list[tuple[str, str, str]]) -> tuple[str, dict[str, str]]:
    """The ini text of the launch: the autosave interval 0 (added when missing) and each set key replaced (it must exist: launch.RunError)."""
    section, values = L.AUTOSAVE_OFF
    text, changed = L.edit_ini(original, section, values, add_missing=True)
    changed = {f"{section}.{k}": v for k, v in changed.items()}
    for sec, key, value in sets:
        text, got = L.edit_ini(text, sec, {key: value})
        changed.update({f"{sec}.{k}": v for k, v in got.items()})
    return text, changed


def size_problem(size: tuple[int, int] | None, observed: dict[str, str]) -> str | None:
    """Why the new game is not the requested size (None: it is, or no size was asked). The one size check, used before any save."""
    if size is None:
        return None
    got = (observed.get("grid_w"), observed.get("grid_h"))
    if got == (str(size[0]), str(size[1])):
        return None
    return f"the new game is {got[0]}x{got[1]} plots, not the requested {size[0]}x{size[1]}"


def honoured(ini_text: str, plan: mw.MapPlan, observed: dict[str, str], seed: int | None) -> dict[str, dict]:
    """Each setting the launch carried beside what the game reports: ``honoured`` True, False, or None (not observable)."""

    def cmp(requested: object, seen: object) -> bool | None:
        if requested is None or seen in (None, "", "?"):
            return None
        return str(requested).lower() == str(seen).lower()

    out: dict[str, dict] = {}
    seen_script = observed.get("mapscript")
    out["script"] = {"ini": plan.ini_map, "target": plan.target, "kind": plan.kind, "observed": seen_script,
                     "honoured": cmp(plan.ini_map, seen_script)}
    grid = (observed.get("grid_w"), observed.get("grid_h"))
    out["grid"] = {"requested": f"{plan.size[0]}x{plan.size[1]}" if plan.size else None,
                   "observed": f"{grid[0]}x{grid[1]}" if None not in grid else None,
                   "honoured": None if plan.size is None or None in grid else size_problem(plan.size, observed) is None}
    for _dest, section, key, rb in GAME_SETTINGS:
        req = ini_value(ini_text, section, key)
        out[rb] = {"ini": req, "observed": observed.get(rb), "honoured": cmp(req, observed.get(rb))}
    seen_opts = observed.get("options")
    opts = [int(v) for v in seen_opts.split(",")] if seen_opts and re.fullmatch(r"[0-9]+(,[0-9]+)*", seen_opts) else None
    out["map_options"] = {"requested": {str(i): v for i, v in sorted(plan.options.items())}, "observed": opts,
                          "honoured": None if not plan.options or opts is None else
                          all(i < len(opts) and opts[i] == v for i, v in plan.options.items())}
    out["players"] = {"observed": observed.get("players"), "humans": observed.get("humans"), "honoured": None,
                      "note": "the ini has no player-count key: the count the game chose is recorded"}
    kind = [observed.get(k) for k in ("network", "hotseat", "pbem")]
    out["single_player"] = {"ini": ini_value(ini_text, "GAME", "gametype"), "observed": None if "?" in kind or None in kind else kind == ["0", "0", "0"]}
    out["single_player"]["honoured"] = out["single_player"]["observed"]
    out["map_seed"] = {"ini": ini_value(ini_text, "CONFIG", "maprandseed"), "requested": seed, "honoured": None,
                       "note": "not observable through the console (the map RNG getters advance it and are refused)"}
    return out


def await_new_game(repl, token_before: str | None, load_timeout: float, menu_timeout: float, poll: float,
                   say: Callable[[str], None], clock: Callable[[], float] = time.monotonic,
                   sleep: Callable[[float], None] = time.sleep) -> tuple[float, dict[str, str]]:
    """Wait for the new game: a new session reporting ``context: game``. Returns (seconds it took, the status fields). Raises NewGameStop:
    ``quickstart-not-honoured`` for a menu that lasts ``menu_timeout`` or no new session in ``load_timeout``, ``game-exited`` when the
    game process ends first. Read only (``--status`` sends no request)."""
    start = clock()
    menu_since: float | None = None
    last = "no status"
    while True:
        now = clock()
        rc, fields = repl.status_fields()
        session = fields.get("session")
        fresh = rc == 0 and session is not None and session != token_before
        ctx = fields.get("context") if fresh else None
        if ctx == "game":
            return now - start, fields
        if ctx == "menu":
            if menu_since is None:
                menu_since = now
                say(f"new-game: the new session reports context: menu ({now - start:.0f} s after the launch); waiting up to {menu_timeout:.0f} s "
                    "for the game to start by itself")
            if now - menu_since >= menu_timeout:
                raise NewGameStop(f"{NOT_HONOURED}: the game stayed at the main menu for {now - menu_since:.0f} s (context: menu); quickstart "
                                  "did not start a game. No fallback is taken: the orchestrator re-evaluates with the owner", EXIT_NOT_HONOURED,
                                  NOT_HONOURED)
        else:
            menu_since = None
        last = f"context {ctx}" if fresh else (f"status exit {rc}, session {'unchanged' if session == token_before else session}")
        if not common.game_running():
            raise NewGameStop(f"the game process ended before a game started (last seen: {last})", EXIT_FAILED, "game-exited")
        if now - start >= load_timeout:
            raise NewGameStop(f"{NOT_HONOURED}: no game from the new launch in {load_timeout:.0f} s (last seen: {last}). No fallback is taken",
                              EXIT_NOT_HONOURED, NOT_HONOURED)
        sleep(poll)


def end_game(repl, tail: AL.LogTail, args: argparse.Namespace, step: str, say: Callable[[str], None], run=None,
             err_log: pathlib.Path | None = None) -> HQ.QuitOutcome:
    """End the run's game: the module's ``quit`` first (``hung_quit.quit_game``, which alone may escalate a quit that was requested and did
    not complete), the operator's Exit Game block as the fallback when the module refuses, is absent or disabled, or the ladder could not or
    did not end the game. Returns the outcome (``route``: ``gone``, ``module``, ``hung-quit`` or ``operator``; ``ladder`` set when the quit
    hung, which is a FAIL). Raises launch.RunError (exit 3) when the game is still running after the operator's wait; the error carries the
    outcome as ``quit_outcome`` so the caller records a hung quit's FAIL even then. Raises ``own_game.NotOwnGame``, with nothing announced or
    asked, when the game that is up is not proven to be the run's; one that comes up only before the Exit Game block carries the outcome too."""
    if not common.game_running():
        return HQ.QuitOutcome("gone")
    HQ.require_own(run)   # before anything is announced
    from guided import notify   # the planned quit is announced first: a line, a desktop notification and its result, then the notice's wait
    signal = notify.DesktopNotifier()
    HQ.announce_quit(say, step, getattr(args, "quit_notice", HQ.QUIT_NOTICE_SECONDS),
                     notify=lambda kind, st, text: say(f"{st}: " + notify.describe(kind, st, signal.notify(kind, st, text))))
    out = HQ.quit_game(repl, tail, run, repl_timeout=args.repl_timeout, accept_timeout=args.quit_accept_timeout, poll=args.poll, say=say,
                       step=step, err_log=err_log)
    # the shared decision (hung_quit.settle_quit); sr.await_operator_exit raises RunError when the game is still up after the wait
    try:
        HQ.settle_quit(out, say, step, lambda: (sr.await_operator_exit(args.exit_timeout, step, run.run_dir), True)[1])
    except (L.RunError, own_game.NotOwnGame) as exc:
        exc.quit_outcome = out   # type: ignore[union-attr]  # the caller still records a hung quit's FAIL while this error surfaces
        raise
    return out


def note_hung_quit(result: dict, ended: HQ.QuitOutcome | None) -> None:
    """A quit that hung (the ladder ran) is always a FAIL with the reason hung-quit (CEF-005 item 15), whatever came after it."""
    if ended is not None and ended.ladder is not None:
        result.update({"outcome": HQ.REASON, "verdict": HQ.VERDICT, "reason": HQ.REASON, "hung_quit": ended.ladder.to_dict()})


def dismiss_start_popups(repl, tail: AL.LogTail, args: argparse.Namespace, step: str, say: Callable[[str], None]) -> dict:
    """The new game's start screens (the Dawn of Man) closed through the automation module's ``dismiss-popups`` (AgentRepl.
    automationDismissPopups, published Python API only), so no popup stands in the way of what the run does next (a picture, a save).
    Asked again while it reports ``left`` above 0, at most ``--dismiss-repeats`` times ``--dismiss-gap`` seconds apart
    (``automation_log.repeat_dismiss``: the Dawn of Man screen needed three asks in run 5). Best effort and never fatal: a command that cannot
    be staged, is refused or does not answer is recorded in the result and the run goes on (the flows that need a clear screen check it
    themselves, ``compare_captures.popup_problem``). The result is the last ask's record, plus ``asks`` (how many) when more than one."""
    asks: list[dict] = []

    def ask() -> dict:
        rec: dict = {"command": "dismiss-popups"}
        try:
            if tail.mark() is None and tail.adopt() is None:
                rec["error"] = f"no loader session log in {tail.game_dir / 'civ4ml'}"
                say(f"{step}: dismiss-popups not staged ({rec['error']})")
                return rec
            AL.stage(repl, "dismiss-popups", timeout=args.repl_timeout)
            out = AL.wait_answer(tail, "dismiss-popups", args.command_timeout, poll=args.poll, alive=common.game_running)
        except AL.AutomationError as exc:
            rec["error"] = str(exc)
            say(f"{step}: dismiss-popups not staged ({exc})")
            return rec
        rec.update({"done": out.done, "word": out.word, "closed": out.number("closed"), "cleared": out.number("cleared"),
                    "left": out.number("left")})
        say(f"{step}: dismiss-popups " + (f"result={out.word}" + "".join(f" {k}={v}" for k, v in out.fields.items()) if out.done
                                          else f"not answered in {args.command_timeout:.0f} s"))
        return rec

    asks = AL.repeat_dismiss(ask, args.dismiss_repeats, args.dismiss_gap, time.sleep)
    rec = dict(asks[-1])
    if len(asks) > 1:
        rec["asks"] = len(asks)
    if rec.get("done") and (rec.get("left") or 0) > 0:
        say(f"{step}: {rec['left']} popup(s) or screen(s) were left up after {len(asks)} ask(s) (a choice is never answered); the run goes on")
    return rec


def remove_placed(ledger: pathlib.Path, game_stopped: bool, step: str) -> None:
    if not placement.ledger_is_ours(ledger):
        return
    if not game_stopped:
        print(f"{step}: the game may still be running; the placed map script stays and its ledger is kept: run "
              f"`civ4-test spike uninstall --ledger {ledger}` once it is closed", file=sys.stderr)
        return
    rc = placement.uninstall(ledger, lambda m: print(f"{step}: " + m))
    if rc != EXIT_OK:
        print(f"{step}: the map script cleanup left files behind (exit {rc}); `civ4-test spike uninstall --ledger {ledger}` finishes it",
              file=sys.stderr)


def write_result(run_dir: pathlib.Path, result: dict) -> pathlib.Path:
    """``<run>/new-game-<stamp>.json`` by exclusive create (a second one in the same second gets ``-2``, ``-3``...)."""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    for n in range(1, 100):
        path = run_dir / (f"new-game-{stamp}.json" if n == 1 else f"new-game-{stamp}-{n}.json")
        try:
            with open(path, "x", encoding="utf-8") as fh:
                fh.write(json.dumps(result, indent=2, sort_keys=True) + "\n")
            return path
        except FileExistsError:
            continue
    raise HarnessError(f"no free result name in {run_dir}", EXIT_IO)


# An action run in the new game before it is ended (make-save's console save): (repl, observed) -> a dict merged into the result.
AfterGame = Callable[[object, dict[str, str]], dict]


def run(args: argparse.Namespace, step: str = "new-game", after_game: AfterGame | None = None,
        preflight: Callable[[object, LH.Ready], list[tuple[int, str]]] | None = None,
        census: Callable[[object, LH.Ready], mw.Census] | None = None) -> int:
    """The whole flow (module docstring). ``after_game`` runs in the new game once it is detected and of the requested size; it raises
    HarnessError to stop (the game is still ended and the ini restored). ``preflight(run, ready)`` adds refusals before anything is
    changed. ``census(run, ready)`` is what the wrapper map script brings the script (``map_census``)."""
    size = parse_size(getattr(args, "size", None))
    options = mw.parse_options(getattr(args, "map_option", None))
    if common.game_running():
        print(f"{step}: the game is running; not starting", file=sys.stderr)
        return EXIT_RUNNING
    run_, client, ready = sr._start(args, step)
    try:
        mod = mod_root(args)
    except ConfigError as exc:
        raise HarnessError(str(exc), EXIT_USAGE) from None
    maps_dir = mod / mw.MAP_FOLDERS[0]
    probe_source = pathlib.Path(getattr(args, "probe_source", None) or ps.DEFAULT_PROBE_SOURCE)
    plan = mw.plan(args.map_script, size, options, mod, run_.run_dir / "mapscript", probe_source=probe_source, write=not args.dry_run,
                   census=census(run_, ready) if census is not None else None)
    sets = ini_sets(args, plan)
    # write mode first: a run that needs it stops at its start with the owner's instruction (CEF-005 item 13)
    probs = [(EXIT_REPL, p) for p in repl_problems(parse_repl_status(sr.repl_status_text(args)), need_write=True)]
    launch_text, changed = "", {}
    try:   # every key checked against the ini before anything is changed
        launch_text, changed = ini_for_launch(ready.ini.read_bytes().decode("latin-1"), sets)
    except L.RunError as exc:
        probs.append((exc.code, f"{exc} (the game writes these keys itself; a key it has not written cannot be set for the launch)"))
    if preflight is not None:
        probs += preflight(run_, ready)
    if args.dry_run:
        print(f"{step}: DRY RUN -- nothing is placed, launched or changed.")
        print(f"map: {plan.describe()}")
        print("ini for the launch (backed up, restored after): " + ", ".join(f"{k}={v}" for k, v in changed.items()))
        print(f"launch: civ4ml-manager launch --profile {run_.profile} --store {run_.target.store} --game-dir {run_.target.game_dir}")
        print(f"then: wait up to {args.load_timeout:.0f}s for a new AgentRepl session with context: game (context: menu for {args.menu_timeout:.0f}s "
              f"is {NOT_HONOURED}), read back what the game honours, " + ("take its census, " if census else "save it, " if after_game else "")
              + "end it with the automation module's quit (the operator's Exit Game block only as the fallback), restore the ini")
        print("preflight: " + ("ok" if not probs else "a real run would STOP: " + "; ".join(p for _c, p in probs)))
        return EXIT_OK
    if probs:
        for _c, p in probs:
            print(f"{step}: {p}", file=sys.stderr)
        return probs[0][0]
    files = mw.files(plan, maps_dir)
    repl = sr.make_repl(args)
    tail = AL.LogTail(run_.target.game_dir)
    ledger = run_.run_dir / MAPSCRIPT_LEDGER
    say = print
    result: dict = {"schema": RESULT_SCHEMA, "version": 1, "step": step, "run": run_.run_id, "start": "quickstart",
                    "map": {"kind": plan.kind, "ini_map": plan.ini_map, "target": plan.target,
                            "size": f"{plan.size[0]}x{plan.size[1]}" if plan.size else None,
                            "options": {str(i): v for i, v in sorted(plan.options.items())},
                            "wrapper_sha256": sha256_file(plan.place) if plan.place else None},
                    "ini_set": changed, "outcome": None}
    rc = EXIT_FAILED
    launched = False
    game_stopped, decided = True, False      # decided: the exit code stands, whatever the clean-up does
    saves_guard: SG.SavesGuard | None = None
    guard: L.IniGuard | None = None
    original_bytes = ready.ini.read_bytes()
    logs = mw.GameLogs(ready.ini.parent / "Logs")

    def map_failed() -> NewGameStop | None:
        lines = logs.failure(plan.ini_map)
        return None if lines is None else NewGameStop(f"{MAP_FAILED}: the game's Python logs of this session say: {lines}", EXIT_FAILED, MAP_FAILED)

    old_handlers = sr.install_signal_handlers()
    try:
        saves_guard = SG.SavesGuard(ready.ini.parent / "Saves", run_.run_dir, lambda m: say(f"{step}: " + m))
        with saves_guard, L.IniGuard(ready.ini, run_dir=run_.run_dir, tag=LH.BACKUP_TAG, log=lambda m: say(f"{step}: " + m), keep_backup=saves_guard.unseen,
                                     foreign=saves_guard.foreign) as guard, sr.deferred_cleanup(say):
            guard.write(launch_text.encode("latin-1"))
            say(f"{step}: ini set for one launch: " + ", ".join(f"{k}={v}" for k, v in changed.items()))
            _rc, token_before = repl.status()
            if files:
                if common.game_running():   # the check right before placing, not only the one at the start
                    raise HarnessError("the game is running (the owner may be playing); nothing was placed", EXIT_RUNNING)
                placement.install(files, maps_dir, ledger, step, say, pyc_siblings={d for _s, _p, d in files})
            game_stopped = False
            launched = True
            started = time.monotonic()
            try:
                sr._launch(run_, client, ready, args, None, guard)
            except BaseException:   # a launch that failed or was interrupted: nothing of ours to end (a game that is up kept the ini as it is)
                game_stopped = not common.game_running()
                raise
            try:
                took, fields = await_new_game(repl, token_before, args.load_timeout, args.menu_timeout, args.poll, say)
                result["seconds_to_game"] = round(took, 1)
                result["session"] = fields.get("session")
                say(f"{step}: a new game is up (context: game, {took:.0f} s after the launch)")
                failed = map_failed()
                if failed is not None:
                    raise failed
                if not args.keep_popups:
                    result["popups"] = dismiss_start_popups(repl, tail, args, step, say)
                rrc, out, err = repl.request(readback_code(), timeout=args.repl_timeout)
                observed = parse_readback(out) if rrc == 0 else {}
                if rrc != 0:
                    say(f"{step}: the read-back did not answer (console exit {rrc}: {(err or out).strip()[:200]}); nothing is recorded as honoured")
                result["observed"] = observed
                result["honoured"] = honoured(launch_text, plan, observed, getattr(args, "map_seed", None))
                wrong = size_problem(size, observed)
                if wrong:
                    result["outcome"] = "size-not-honoured"
                    if after_game is not None:   # map-census keeps new-game's exit code; make-save refuses the save
                        raise HarnessError(wrong + "; nothing was done in it", EXIT_FAILED if census is not None else EXIT_REFUSED)
                    say(f"{step}: {wrong}")
                    rc = EXIT_FAILED
                else:
                    if after_game is not None:
                        result.update(after_game(repl, observed))
                    result["outcome"] = "started"
                    rc = EXIT_OK
            except NewGameStop as exc:
                stop = map_failed() or exc     # the cause, when the logs have it by now
                result["outcome"] = stop.word
                result["stop"] = str(stop)
                result["seconds_waited"] = round(time.monotonic() - started, 1)
                raise stop from (None if stop is exc else exc)
            except (HarnessError, L.RunError) as exc:
                result["outcome"] = result.get("outcome") or "refused"
                result["stop"] = str(exc)
                raise
            finally:
                sr.cleanup_signal_handlers(say)
                try:
                    ended = end_game(repl, tail, args, step, say, run_, ready.ini.parent / "Logs" / "PythonErr.log")
                    result["ended_by"] = ended.route
                    note_hung_quit(result, ended)
                    if ended.called_to_exit is not None:
                        result["quit_called_to_exit"] = round(ended.called_to_exit, 1)
                    if ended.route == "unattributed":    # the game is gone, but nothing says the quit ended it (a crash or a stop from outside?): never a clean run
                        result.update({"outcome": "quit-unattributed", "verdict": HQ.VERDICT, "reason": "quit-unattributed", "why": ended.why})
                        rc = EXIT_FAILED
                    if ended.ladder is not None:
                        rc = EXIT_FAILED
                    game_stopped = True
                    failed = map_failed() if rc == EXIT_OK else None     # the game may write its logs late
                    if failed is not None:
                        print(f"{step}: {failed}", file=sys.stderr)
                        result.update({"outcome": failed.word, "stop": str(failed)})
                        rc = EXIT_FAILED
                        if "save" in result:     # make-save's: the save stays, but nothing may take it for the map that was asked for
                            pathlib.Path(result["save"]["record"]).unlink()
                            print(f"{step}: {result['save']['path']} is left in place, of another map; its record is removed", file=sys.stderr)
                            result["save"]["record"] = None
                except own_game.NotOwnGame as exc:
                    result.update({"ended_by": "left-running", "outcome": "not-own-game", "stop": str(exc)})
                    note_hung_quit(result, getattr(exc, "quit_outcome", None))
                    guard.leave()
                    raise
                except L.RunError as exc:
                    result["ended_by"] = "still-running"
                    note_hung_quit(result, getattr(exc, "quit_outcome", None))   # the game is still up AND the quit hung: both are recorded
                    guard.leave()
                    raise
        return EXIT_IO if saves_guard.failed or guard.failed else rc
    except Exception as exc:
        if not sr.hides_failed_restore(step, exc, saves_guard, guard, "ended_by" in result):
            raise
        decided = True
        return EXIT_IO
    except (sr.Interrupted, KeyboardInterrupt) as exc:
        what = f"signal {exc.args[0]}" if isinstance(exc, sr.Interrupted) and exc.args else "Ctrl-C"
        left, code = sr.after_interrupt(saves_guard, guard, "ended_by" in result)
        print(f"{step}: interrupted ({what}); {left}", file=sys.stderr)
        result["outcome"] = "interrupted"
        decided = True
        return code
    finally:
        sr.restore_signal_handlers(old_handlers)
        if files:
            try:
                remove_placed(ledger, game_stopped, step)
            except Exception as exc:  # a failing cleanup must not mask the error already on its way out
                print(f"{step}: CLEANUP FAILED, the map script may still be placed ({type(exc).__name__}: {exc}); run "
                      f"`civ4-test spike uninstall --ledger {ledger}`", file=sys.stderr)
                if sys.exc_info()[1] is None and not decided:
                    raise
        if launched:
            try:   # read from the file: the owner's bytes are back, or they are not
                result["ini_restored"] = ready.ini.read_bytes() == original_bytes
            except OSError:
                result["ini_restored"] = False
            result["saves_restored"] = saves_guard.restored
            try:
                path = write_result(run_.run_dir, result)
                print(f"{step}: result {path} (outcome {result.get('outcome')}, ended by {result.get('ended_by')})")
            except (OSError, HarnessError) as exc:
                print(f"{step}: the result could not be written ({exc})", file=sys.stderr)


# ------------------------------------------------------------------------------------------------ make-save on new-game

def make_save(args: argparse.Namespace, name: str) -> int:
    """``make-save --start quickstart``: new-game, then a console save named ``name`` in the profile's single-player saves (never over a
    file; the sha256 and the read-back recorded in ``<work>/spike-saves/<name>.json`` by exclusive create)."""
    work = pathlib.Path(args.work_dir)
    state: dict = {}

    def preflight(run_, ready: LH.Ready) -> list[tuple[int, str]]:
        target = saves_folder(ready.ini.parent) / (name + SAVE_EXT)
        state.update(target=target, compat=ready.compatdata(), run_id=run_.run_id)
        if state["compat"] is None or L.windows_path_for_game(target, state["compat"], []) is None:
            return [(EXIT_IO, f"{target} is not inside the install's prefix (status names {ready.status.prefix})")]
        if os.path.lexists(target):
            return [(EXIT_REFUSED, f"{target} exists; a save is never overwritten (choose another --name)")]
        if os.path.lexists(record_path(work, name)):
            return [(EXIT_REFUSED, f"{record_path(work, name)} exists; a make-save record is never overwritten (choose another --name)")]
        return []

    def save(repl, observed: dict[str, str]) -> dict:
        target: pathlib.Path = state["target"]
        if os.path.lexists(target):
            raise HarnessError(f"{target} appeared during the launch; a save is never overwritten", EXIT_REFUSED)
        rc, out = repl.save_game(L.windows_path_for_game(target, state["compat"], []))
        if rc != 0 or "saved" not in out:
            raise HarnessError(f"the game did not save (exec rc={rc}: {out})", EXIT_REFUSED if "exists" in out else EXIT_REPL)
        L.wait_until(lambda: "saved" if L.stable_file(target) else None, args.save_timeout, sr.GameProc(None, any_game=True), f"the save file {target}",
                     poll=args.poll, sleep=time.sleep)
        sha = sha256_file(target)
        grid = {key: int(observed[key]) for key in ("grid_w", "grid_h") if observed.get(key, "").isdigit()}
        record = write_record(work, name, target, sha, map_script=state["plan_target"], run_id=state["run_id"], start="quickstart",
                              grid=grid if len(grid) == 2 else None, requested_size=args.size or None)
        print(f"make-save: saved {target} (sha256 {sha[:12]}...)" + (f", {record['grid_w']}x{record['grid_h']} plots" if "plots" in record else ""))
        return {"save": {"path": str(target), "sha256": sha, "record": str(record_path(work, name))}}

    state["plan_target"] = args.map_script
    return run(args, "make-save", after_game=save, preflight=preflight)


# ------------------------------------------------------------------------------------------------ CLI

def add_new_game_options(p: argparse.ArgumentParser, load_timeout: float = 600.0) -> None:
    """The options of new-game, shared with make-save."""
    p.add_argument("--map-script", default=mods.current().default_map_script,
                   help=f"the map script by module name (default {mods.current().default_map_script}); SizeProbe is the size probe")
    p.add_argument("--size", metavar="WxH", help="the map size in plots (each side a multiple of 4, 16 to 512): the size probe with that size, or "
                                                 "a wrapper that pins the script's getGridSize; the new game must have exactly that size")
    p.add_argument("--map-option", action="append", metavar="INDEX=VALUE",
                   help="a custom map option's default, pinned by the wrapper (repeatable; the option's index and the index of its value)")
    p.add_argument("--world-size", help="[GAME] WorldSize, for example WORLDSIZE_SMALL (default: as the ini has it)")
    p.add_argument("--sea-level", help="[GAME] SeaLevel (default: as the ini has it)")
    p.add_argument("--climate", help="[GAME] Climate (default: as the ini has it)")
    p.add_argument("--game-speed", help="[GAME] GameSpeed (default: as the ini has it)")
    p.add_argument("--era", help="[GAME] Era (default: as the ini has it)")
    p.add_argument("--handicap", help="[GAME] QuickHandicap, the difficulty (default: as the ini has it)")
    p.add_argument("--map-seed", type=int, help="[CONFIG] maprandseed for repeatable generation (its effect is [inferred]; recorded either way)")
    p.add_argument("--ini-set", action="append", metavar="S.K=V", help="any other ini key for the launch (repeatable; the key must exist)")
    p.add_argument("--menu-timeout", type=float, default=waits.MENU_TO_GAME,
                   help=f"seconds the new session may report context: menu before it is {NOT_HONOURED} (default {waits.MENU_TO_GAME:g})")
    p.add_argument("--quit-notice", type=float, default=HQ.QUIT_NOTICE_SECONDS,
                   help=f"seconds between the announcement of the planned quit (a line and a desktop notification: not a crash) and the quit (default {HQ.QUIT_NOTICE_SECONDS:g})")
    p.add_argument("--quit-accept-timeout", type=float, default=waits.MODULE_ACCEPT_TIMEOUT,
                   help=f"seconds without the module's `accepted` line before it is judged absent or disabled (the operator's Exit Game block; no escalation); default {waits.MODULE_ACCEPT_TIMEOUT:g}")
    p.add_argument("--keep-popups", action="store_true",
                   help="leave the new game's start screen (the Dawn of Man) up; by default the module's dismiss-popups command closes it")
    p.add_argument("--command-timeout", type=float, default=60.0, help="seconds for the module's answer to dismiss-popups (default 60)")
    p.add_argument("--dismiss-repeats", type=int, default=AL.DISMISS_REPEATS,
                   help=f"ask dismiss-popups again while it reports popups left, at most this many asks (default {AL.DISMISS_REPEATS})")
    p.add_argument("--dismiss-gap", type=float, default=AL.DISMISS_GAP, help=f"seconds between two dismiss-popups asks (default {AL.DISMISS_GAP:g})")
    p.add_argument("--dry-run", action="store_true", help="print the plan; place, launch and change nothing")
    sr.add_run_options(p, load_timeout=load_timeout)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="civ4-test new-game", description=__doc__.split("\n\n")[0])
    add_new_game_options(p, load_timeout=waits.LAUNCH_TO_GAME)   # `make-save` keeps 600 s: its new game is started by the operator by hand
    add_path_options(p)
    return p


def add_path_options(p: argparse.ArgumentParser) -> None:
    """The folders a new game needs, shared with map_census."""
    p.add_argument("--work-dir", default=str(config.work_dir()), help=f"the output root (default: {config.ENV_WORK} or [paths] work)")
    p.add_argument("--debug-tools", default=None, help=f"the civ4-debug-tools checkout (default: {config.ENV_DEBUG_TOOLS} or [paths] debug_tools)")
    p.add_argument("--mod-root", help=f"the installed mod (default: {config.ENV_MOD_ROOT} or [paths] mod_root)")


def main(argv: list[str] | None = None) -> int:
    try:
        args = build_parser().parse_args(argv)
        return run(args)
    except (L.RunError, HarnessError, ConfigError) as exc:
        print(f"new-game: {exc}", file=sys.stderr)
        return exc.code
    except OSError as exc:
        print(f"new-game: a file operation failed: {exc}", file=sys.stderr)
        return EXIT_IO


if __name__ == "__main__":
    raise SystemExit(main())

"""``civ4-test spike make-save`` and ``probe-load``: the saves a launch loads, made and checked inside a profile run (CEF-007).

Both run inside a profile run (``--run-dir D``, started with ``civ4-test profile apply``): the game is the run's, started through
civ4ml-manager's ``launch`` for the run's test profile (``launch_hold.prepare`` and ``launch_hold.start_game``: the run lock, the game
down, the run's profile applied with its digest and no drift, ``--launch-anyway`` only when the run was started with it), around the
``CivilizationIV.ini`` guard. Nothing here stops, signals or attaches to the game: ``probe-load`` and ``make-save --start operator`` leave
the exit to the operator, prompted by an Exit Game block, and wait on the reviewed game check (``make-save --start quickstart`` ends the
game through the automation module's ``quit``, with that block as its fallback). Nothing of the game folder is written but the ini (guarded) and the save the game itself
writes; ``--probe-size`` places the size probe into the installed mod's ``PrivateMaps/`` through the per-file ledger (a run-scoped
artefact) and removes it after.

``make-save`` saves a new game through AgentRepl write mode as ``Saves/single/civml-spike.CivBeyondSwordSave`` (``--large``:
``civml-spike-large``, FlexibleSpace on Giant; ``--name N``: ``N``). It never overwrites a save. ``--start quickstart`` (the default, owner
decision 2026-12-14) is ``civ4-test new-game`` plus the console save, unattended: the game starts through the ini's ``[CONFIG]
quickstart`` key and ends through the automation module's ``quit`` (``new_game.py``; ``--probe-size WxH`` is ``--map-script SizeProbe
--size WxH``). ``--start operator`` keeps the earlier flow as the explicit fallback: it sets the ini's [GAME] map script and size, waits
for the operator to start a new game, saves it and asks the operator to exit (the code below). Either way the save is made only when the
loaded map is exactly the requested size.

``probe-load`` loads a save (by hand from the Load Game menu, or ``--load-save``: the manager's ``--load-save`` with a verified copy) and
checks read only that the loaded game is the mod's (``--expect-size WxH``: and that size). Standard library only.
"""

from __future__ import annotations

import argparse
import contextlib
import os
import pathlib
import re
import signal
import sys
import time
from collections.abc import Callable, Iterator

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))  # python3 -I does not add the script folder
import config  # noqa: E402
import launch as L  # noqa: E402
import launch_hold as LH  # noqa: E402
import common  # noqa: E402
import mods  # noqa: E402
import own_game  # noqa: E402
import placement  # noqa: E402
import probe_size as ps  # noqa: E402
import profile_run as pr  # noqa: E402
import recovery  # noqa: E402
import run_lock  # noqa: E402
import saves_guard as SG  # noqa: E402
from common import EXIT_IO, EXIT_OK, EXIT_RUNNING, HarnessError, game_running  # noqa: E402
from guided.prompts import close_prompt, operator_banner  # noqa: E402
from repl_client import EXIT_REPL, in_game, make_repl, mod_root, parse_repl_status, repl_problems, repl_status_text  # noqa: E402
from saves import SAVE_EXT, SAVES_RECORD_DIR, expected_save_sha, prepare_save_copy, read_record, record_path, saves_folder, sha256_file, write_record  # noqa: E402

EXIT_FAILED, EXIT_USAGE, EXIT_REFUSED, EXIT_INTERRUPTED = 1, 2, 4, 130
MAIN_SAVE, LARGE_SAVE = "civml-spike", "civml-spike-large"
RUNBOOK_D_PLOTS = 52000
PROBE_LEDGER = "probe-ledger.json"   # in the run folder: the size probe's placement ledger
AUTOSAVE_SECTION, AUTOSAVE_VALUES = L.AUTOSAVE_OFF


class Interrupted(BaseException):  # noqa: N818 - like KeyboardInterrupt: not an error, a request to stop
    """SIGTERM or SIGHUP: unwinds like Ctrl-C so every finally runs."""


class GameProc:
    """The run's game as ``launch.wait_until`` watches it: running while its pid is in the process table (the harness's own seam,
    ``run_lock.PROC``). The manager returns no process; the pid is the one ``launch_hold.start_game`` recorded. ``any_game=True`` watches
    the harness's own game check instead (running while any game runs: ``common.game_running``), for a caller that holds no pid."""

    def __init__(self, pid: int | None, any_game: bool = False) -> None:
        self.pid = pid
        self.any_game = any_game
        self.returncode: str | None = None

    def poll(self) -> str | None:
        alive = common.game_running() if self.any_game else (self.pid is not None and (run_lock.PROC / str(self.pid)).exists())
        if alive:
            return None
        self.returncode = "unknown (the game process ended)"
        return self.returncode


def install_signal_handlers() -> dict:
    """SIGTERM and SIGHUP unwind like Ctrl-C (Interrupted), so every finally runs. Returns the handlers to restore."""
    def stop(signum, _frame):
        raise Interrupted(signum)
    old = {sig: signal.signal(sig, stop) for sig in (signal.SIGTERM, signal.SIGHUP)}
    old[signal.SIGINT] = signal.getsignal(signal.SIGINT)
    return old


def cleanup_signal_handlers(log: Callable[[str], None]) -> None:
    """During the cleanup a further SIGTERM, SIGHUP or Ctrl-C is logged and deferred, never unwinding."""
    def note(signum, _frame):
        log(f"signal {signum} during the cleanup; finishing the cleanup first (it stops by itself)")
    for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        signal.signal(sig, note)


@contextlib.contextmanager
def deferred_cleanup(log: Callable[[str], None]) -> Iterator[None]:
    """Listed after the guards in their ``with``, so left first: from then on a signal is logged and deferred, however the body ended."""
    try:
        yield
    finally:
        cleanup_signal_handlers(log)


def restore_signal_handlers(old: dict) -> None:
    for sig, handler in old.items():
        signal.signal(sig, handler)


def await_operator_exit(exit_timeout: float, step: str, run_dir: str | os.PathLike[str], sleep: Callable[[float], None] = time.sleep) -> None:
    """The game ends when the OPERATOR ends it (owner, 2026-12-03): one `Exit Game` block, then a wait on the reviewed game check until no
    game runs or lingers, at most `exit_timeout` seconds. Nothing signals the game: one still up then raises RunError(EXIT_RUNNING), and the
    caller leaves the ini and its backup. The operator is asked to exit the run's own game only: any other raises ``own_game.NotOwnGame``."""
    if not game_running():
        return
    own_game.require(run_dir)
    prompt = operator_banner(print, step, "Exit Game (quit to the desktop)",
                             [f"the script never stops the game; it waits up to {exit_timeout:.0f}s (`civ4-test status`) and then cleans up"])
    try:
        deadline = time.monotonic() + exit_timeout
        while game_running():
            if time.monotonic() > deadline:
                probe = pathlib.Path(run_dir) / PROBE_LEDGER
                placed = f"; the placed probe too: `civ4-test spike uninstall --ledger {probe}`" if probe.is_file() else ""
                raise L.RunError(f"the game is still running {exit_timeout:.0f}s after the Exit Game prompt; leaving it for the operator. The ini "
                                 f"and the Saves backup are left as they are; {recovery.steps(run_dir)}{placed}", EXIT_RUNNING)
            sleep(2)
    finally:
        close_prompt(prompt)


def after_interrupt(saves_guard: SG.SavesGuard | None, guard: L.IniGuard | None, ended: bool) -> tuple[str, int]:
    """What an interrupted launch really left, and its exit code: the game (``ended``: this command saw its game end), and the ``Saves`` folder
    and the ini, whose guards have left by now. One that was not put back is 5, as after a run that was not interrupted."""
    kept = []
    if saves_guard is not None and saves_guard.failed:
        kept.append("the Saves folder (its backup is still open, see above)" if saves_guard.left_open else "the Saves folder (see above)")
    if guard is not None and (guard.left or guard.failed):
        kept.append(f"the ini (its backup is {guard.backup})")
    game = "a game is still running and was not ended" if guard is not None and guard.left else "the game was ended" if ended else "no game was ended"
    if kept:
        return f"{game}; NOT restored: {' and '.join(kept)}", EXIT_IO
    return f"{game}; the Saves folder and the ini are as they were before", EXIT_INTERRUPTED


def hides_failed_restore(step: str, exc: Exception, saves_guard: SG.SavesGuard | None, guard: L.IniGuard | None, ended: bool) -> bool:
    """Whether ``exc``, on its way out after the guards have left, would hide a ``Saves`` folder or an ini that was not put back: then it is
    printed here, and the caller returns 5 (the guards named the files). Not so where the error's own code tells what was left: a game that is
    still up keeps both as they are (``guard.left``), and a launch that brought no game (``ended`` False) only keeps the Saves backup open."""
    if saves_guard is None or guard is None or guard.left:
        return False
    if not guard.failed and not (saves_guard.failed and (ended or not saves_guard.left_open)):
        return False
    print(f"{step}: " + (str(exc) if isinstance(exc, (HarnessError, L.RunError)) else f"{type(exc).__name__}: {exc}"), file=sys.stderr)
    return True


def load_prompt(step_id: str, save: pathlib.Path, timeout: float):
    """The operator's load block (one prompt channel); the caller closes the result when the wait for the load ends."""
    return operator_banner(print, step_id, f"Main Menu -> Load Game -> {save.stem}", [
        f"when the {mods.current().display} main menu appears (single player save: {save.name})",
        "do not save over it",
        f"the run waits up to {timeout:.0f}s for the game to load (a new AgentRepl session) and goes on by itself after that",
    ])


def d1_note(obs: dict[str, str] | None) -> str:
    size = f"{obs['grid_w']}x{obs['grid_h']} = {obs['plots']} plots" if obs and "plots" in obs else "the map"
    return (f"the large save is {size}: the largest stock map (FlexibleSpace on Giant, owner decision 2026-11-29), "
            f"below the runbook's {RUNBOOK_D_PLOTS:,}-plot target. The operator judges the screenshot.")


def default_save(args: argparse.Namespace, docs: pathlib.Path, work: pathlib.Path) -> list[tuple[int, str]]:
    """``--save`` defaults to the save ``make-save`` made, only while it matches the sha256 in make-save's record
    (<work>/spike-saves/<name>.json). A file of that name without a record, or that no longer matches, is refused, with the reason."""
    if getattr(args, "save", None):
        return []
    path = saves_folder(docs) / (MAIN_SAVE + SAVE_EXT)
    if not path.is_file():
        return []
    rec_path = record_path(work, MAIN_SAVE)
    rec = read_record(work, MAIN_SAVE)
    if rec is None:
        return [(EXIT_REFUSED, f"{path} exists but there is no make-save record for it ({rec_path}); it is not used by default: pass it "
                               "with --save if it is meant, or make one with a new --name")]
    if rec.get("sha256") != sha256_file(path):
        return [(EXIT_REFUSED, f"{path} does not match the make-save record {rec_path} (changed or partial since it was made); it is not "
                               "used by default")]
    args.save = str(path)
    return []


def remove_probe(ledger_path: pathlib.Path, game_stopped: bool) -> None:
    """Take the size probe out of the mod again; with the game possibly still running nothing is touched and the ledger stays."""
    if not game_stopped:
        print("make-save: the game may still be running; the size probe stays placed and its ledger is kept: run "
              f"`civ4-test spike uninstall --ledger {ledger_path}` once it is closed", file=sys.stderr)
        return
    rc = placement.uninstall(ledger_path, lambda m: print("make-save: " + m))
    if rc != EXIT_OK:
        print(f"make-save: the size probe cleanup left files behind (exit {rc}); `civ4-test spike uninstall --ledger {ledger_path}` "
              "finishes it", file=sys.stderr)


def _start(args: argparse.Namespace, step: str) -> tuple[pr.Run, object, LH.Ready]:
    """The run, its manager client and the checks of ``launch_hold.prepare`` (raises HarnessError)."""
    run_dir = pathlib.Path(os.path.abspath(args.run_dir))
    note = LH.Note(run_dir, echo=True)
    try:
        run = pr.Run.load(run_dir)
        client = pr.run_manager(run, getattr(args, "manager_bin", None), note)
        ready = LH.prepare(run, client)
    except (LH.Stop, pr.RunError) as exc:
        raise HarnessError(f"{step}: {exc}", exc.code) from exc
    problem = LH.leftover_ini_problem(run.run_dir, ready.ini)
    if problem:
        raise HarnessError(f"{step}: {problem}", EXIT_REFUSED)
    return run, client, ready


def _launch(run: pr.Run, client, ready: LH.Ready, args: argparse.Namespace, load_copy: pathlib.Path | None, guard: L.IniGuard) -> GameProc:
    """The launch of make-save, probe-load and new-game. When it fails or is interrupted with a game up (one that is not proven to be the
    run's, or one nobody can tell), the ini is left as it is under that game, with its backup."""
    note = LH.Note(run.run_dir, echo=True)
    mod = None if getattr(args, "no_mod", False) else (getattr(args, "mod", None) or mods.current().mod_name or None)
    try:
        pid = LH.start_game(run, client, mod, load_copy, note)
    except BaseException as exc:
        if game_running():
            guard.leave()
        if isinstance(exc, LH.Stop):
            raise HarnessError(str(exc), exc.code) from exc
        raise
    return GameProc(pid)


QUICKSTART_ONLY = ("size", "map_option", "game_speed", "era", "handicap", "map_seed", "ini_set")


def cmd_make_save(args: argparse.Namespace) -> int:
    """``make-save``: ``--start quickstart`` (the default) is ``civ4-test new-game`` plus a console save (``new_game.make_save``);
    ``--start operator`` is the earlier flow kept as the explicit fallback: the operator starts the game and exits it."""
    name = args.name or (LARGE_SAVE if args.large else MAIN_SAVE)
    if not re.fullmatch(r"[A-Za-z0-9_-]+", name):
        raise HarnessError(f"--name may only use letters, digits, '-' and '_': {name!r}", EXIT_USAGE)
    if args.probe_size and args.name is None:
        raise HarnessError("--probe-size needs --name (a save of a chosen size is never called the default one)", EXIT_USAGE)
    if args.probe_size and (args.large or getattr(args, "size", None)):
        raise HarnessError("--probe-size, --size and --large are ways to choose the size; use one", EXIT_USAGE)
    if getattr(args, "start", "quickstart") == "quickstart":
        import new_game  # noqa: PLC0415 - new_game imports this module
        if args.probe_size:
            if args.map_script not in (mods.current().default_map_script, *ps.PROBE_NAMES):
                raise HarnessError(f"--probe-size makes the map with {ps.PROBE_PROFILE}; --map-script {args.map_script} contradicts it",
                                   EXIT_USAGE)
            args.map_script, args.size = ps.PROBE_PROFILE, args.probe_size
        if args.large:
            args.world_size = args.world_size or "WORLDSIZE_GIANT"
        return new_game.make_save(args, name)
    given = [o for o in QUICKSTART_ONLY if getattr(args, o, None)]
    if given:
        raise HarnessError("--start operator takes the size from --probe-size only and the settings the operator picks; "
                           + ", ".join("--" + o.replace("_", "-") for o in given) + " apply to --start quickstart", EXIT_USAGE)
    size = ps.parse_probe_size(args.probe_size) if args.probe_size else None
    if size is not None:
        if args.map_script not in (mods.current().default_map_script, *ps.PROBE_NAMES):
            raise HarnessError(f"--probe-size makes the map with {ps.PROBE_PROFILE}; --map-script {args.map_script} contradicts it",
                               EXIT_USAGE)
        args.map_script = ps.PROBE_PROFILE
    world = args.world_size or ("WORLDSIZE_GIANT" if args.large else "WORLDSIZE_SMALL")
    ini_values = {"Map": args.map_script, "WorldSize": world, "SeaLevel": args.sea_level, "Climate": args.climate}
    if game_running():
        print("make-save: the game is running; not starting", file=sys.stderr)
        return EXIT_RUNNING
    run, client, ready = _start(args, "make-save")
    docs = ready.ini.parent
    work = pathlib.Path(args.work_dir)
    maps_dir = mod_root(args) / "PrivateMaps"
    probe_files: list = []
    if size is not None:
        copy = ps.write_probe(pathlib.Path(args.probe_source), size, run.run_dir / "probe") if not args.dry_run else pathlib.Path(args.probe_source)
        probe_files = ps.probe_files(copy, maps_dir)
    target = saves_folder(docs) / (name + SAVE_EXT)
    if os.path.lexists(target):
        raise HarnessError(f"{target} exists; a save is never overwritten (choose another --name)", EXIT_REFUSED)
    if os.path.lexists(record_path(work, name)):   # the record is written at the very end, exclusively: refuse before any game work, not after
        raise HarnessError(f"{record_path(work, name)} exists; a make-save record is never overwritten (choose another --name)", EXIT_REFUSED)
    compat = ready.compatdata()
    win = L.windows_path_for_game(target, compat, []) if compat is not None else None
    if win is None:
        raise HarnessError(f"{target} is not inside the install's prefix (status names {ready.status.prefix})", EXIT_IO)
    note = d1_note(None) if args.large else ""
    probs = repl_problems(parse_repl_status(repl_status_text(args)), need_write=True)
    if args.dry_run:
        print(f"make-save: DRY RUN -- nothing is launched or changed. The save would be {target}")
        if size is not None:
            print(f"size: {size[0]}x{size[1]} plots, exactly: a copy of the size probe with that size set is placed into {maps_dir} "
                  "through the ledger (never over an existing file; removed after the run), and the save is made only if the loaded "
                  "map has exactly that size")
        print("ini for the run (backed up, restored after): [GAME] " + " ".join(f"{k}={v}" for k, v in ini_values.items() if v)
              + f"; [{AUTOSAVE_SECTION}] " + " ".join(f"{k}={v}" for k, v in AUTOSAVE_VALUES.items()) + " (the Saves folder is backed up and put back)")
        print(f"launch: civ4ml-manager launch --profile {run.profile} --store {run.target.store} --game-dir {run.target.game_dir}")
        print(f"then: the operator starts a new game ({mods.current().new_game_banner}); the run waits up to {args.load_timeout:.0f}s "
              f"for a new AgentRepl session, saves through write mode as {win}, waits for the file, asks the operator to exit, "
              "restores the ini")
        if note:
            print("note: " + note)
        print("preflight: " + ("ok" if not probs else "a real run would STOP: " + "; ".join(probs)))
        return EXIT_OK
    if probs:
        for p in probs:
            print(f"make-save: {p}", file=sys.stderr)
        return EXIT_REPL
    repl = make_repl(args)
    rec_dir = work / SAVES_RECORD_DIR
    ledger_path = run.run_dir / PROBE_LEDGER
    old_handlers = install_signal_handlers()
    game_stopped, decided, probe = True, False, {}   # decided: the exit code stands, whatever the clean-up does
    saves_guard, guard, ended = None, None, False
    try:
        saves_guard = SG.SavesGuard(ready.ini.parent / "Saves", run.run_dir, lambda m: print("make-save: " + m))
        with saves_guard, L.IniGuard(ready.ini, run_dir=run.run_dir, tag=LH.BACKUP_TAG, log=lambda m: print("make-save: " + m), keep_backup=saves_guard.unseen,
                                     foreign=saves_guard.foreign) as guard, deferred_cleanup(print):
            original = (guard.original or b"").decode("latin-1")
            text, replaced = L.edit_ini_game(original, {k: v for k, v in ini_values.items() if v})
            text, auto = L.edit_ini(text, AUTOSAVE_SECTION, AUTOSAVE_VALUES, add_missing=True)
            guard.write(text.encode("latin-1"))
            print("make-save: set [GAME] " + ", ".join(f"{k}={v}" for k, v in sorted(replaced.items()))
                  + f"; [{AUTOSAVE_SECTION}] " + ", ".join(f"{k}={v}" for k, v in auto.items()) + " (the Saves folder is backed up and put back)")
            _rc, token_before = repl.status()
            if probe_files:
                if game_running():  # the check right before placing, not only the one at the start
                    raise HarnessError("the game is running (the owner may be playing); nothing was placed", EXIT_RUNNING)
                placement.install(probe_files, maps_dir, ledger_path, "make-save", print, pyc_siblings={d for _s, _p, d in probe_files})
            rec_dir.mkdir(parents=True, exist_ok=True)
            game_stopped = False
            proc = _launch(run, client, ready, args, None, guard)
            banner = [f"when the {mods.current().display} main menu appears, start a new game ({mods.current().new_game_banner}); "
                      f"it is saved as `{name}`", f"the run waits up to {args.load_timeout:.0f}s"]
            if size is not None:
                banner.insert(0, f"on the setup screen pick the map `{ps.PROBE_PROFILE}` (Earth Generator; size and options need no "
                                 f"change: the size, {size[0]}x{size[1]} plots, is set by the tool)")
            new_game_block = operator_banner(print, "make-save", f"start a new game ({mods.current().new_game_banner})", banner)
            try:
                L.wait_until(lambda: in_game(repl, token_before), args.load_timeout, proc,
                             f"a new game ({mods.current().new_game_banner})", poll=args.poll, sleep=time.sleep)
                probe = repl.probe() or {}
                wrong = ps.size_problem(size, probe)
                if wrong:
                    raise HarnessError(wrong, EXIT_REFUSED)
                rc, out = repl.save_game(win)
                if rc != 0 or "saved" not in out:
                    raise HarnessError(f"the game did not save (exec rc={rc}: {out})", EXIT_REFUSED if "exists" in out else EXIT_REPL)
                L.wait_until(lambda: "saved" if L.stable_file(target) else None, args.save_timeout, proc,
                             f"the save file {target}", poll=args.poll, sleep=time.sleep)
            finally:
                close_prompt(new_game_block)
                cleanup_signal_handlers(print)
                try:
                    await_operator_exit(args.exit_timeout, "make-save", run.run_dir)
                    game_stopped = ended = True
                except (L.RunError, own_game.NotOwnGame):
                    guard.leave()
                    raise
        grid = {k: probe[k] for k in ("grid_w", "grid_h") if k in probe}
        record = write_record(work, name, target, sha256_file(target), map_script=args.map_script, run_id=run.run_id, world_size=world,
                              grid=grid or None, requested_size=None if size is None else f"{size[0]}x{size[1]}")
        print(f"make-save: saved {target}" + (f" ({grid['grid_w']}x{grid['grid_h']} = {record['plots']} plots)" if grid else ""))
        if note:
            print("make-save: note: " + d1_note({k: str(v) for k, v in record.items()}))
        return EXIT_IO if saves_guard.failed or guard.failed else EXIT_OK
    except Exception as exc:
        if not hides_failed_restore("make-save", exc, saves_guard, guard, ended):
            raise
        decided = True
        return EXIT_IO
    except (Interrupted, KeyboardInterrupt) as exc:
        what = f"signal {exc.args[0]}" if isinstance(exc, Interrupted) and exc.args else "Ctrl-C"
        left, code = after_interrupt(saves_guard, guard, ended)
        print(f"make-save: interrupted ({what}); {left}; no save recorded", file=sys.stderr)
        decided = True
        return code
    finally:
        restore_signal_handlers(old_handlers)
        if probe_files and placement.ledger_is_ours(ledger_path):
            try:
                remove_probe(ledger_path, game_stopped)
            except Exception as exc:  # a failing cleanup must not mask the error already on its way out
                print(f"make-save: CLEANUP FAILED, the size probe may still be placed ({type(exc).__name__}: {exc}); "
                      f"run `civ4-test spike uninstall --ledger {ledger_path}`", file=sys.stderr)
                if sys.exc_info()[1] is None and not decided:
                    raise


def identity_verdict(found: dict | None, expect_size: tuple[int, int] | None) -> int:
    """probe-load's verdict on what the game reported: 0 the mod (and the size) confirmed, 1 otherwise."""
    if found and not mods.current().identity_type and found.get("mapscript") is not None:
        print(f"probe-load: the game answered (map script {found.get('mapscript')}, {found.get('buildings')} buildings); "
              f"mod target {mods.current().key} has no identity type, so WHICH MOD is loaded is not checked")
    elif found and isinstance(found.get("mod_era"), int) and found["mod_era"] >= 0:
        print(f"probe-load: {mods.current().display} loaded (identity index {found['mod_era']}, map script "
              f"{found.get('mapscript')}, {found.get('buildings')} buildings)")
    else:
        print(f"probe-load: the loaded game is NOT {mods.current().display}, or could not be read: {found}")
        return EXIT_FAILED
    if "grid_w" in found and "grid_h" in found:
        print(f"probe-load: the loaded map is {found['grid_w']}x{found['grid_h']} plots ({int(found['grid_w']) * int(found['grid_h'])} plots)")
    if expect_size is not None and (found.get("grid_w"), found.get("grid_h")) != expect_size:
        print(f"probe-load: the loaded map is NOT the expected {expect_size[0]}x{expect_size[1]} plots")
        return EXIT_FAILED
    return EXIT_OK


def cmd_probe_load(args: argparse.Namespace) -> int:
    """One launch of the run's game: load the save (by hand, or ``--load-save`` with a verified copy), confirm a NEW AgentRepl session,
    check read only that the loaded game is the mod's, let the operator exit, restore the ini. Exit 0 when confirmed, 1 when not."""
    if game_running():
        print("probe-load: the game is running; not starting", file=sys.stderr)
        return EXIT_RUNNING
    run, client, ready = _start(args, "probe-load")
    docs = ready.ini.parent
    work = pathlib.Path(args.work_dir)
    expect_size = ps.parse_probe_size(args.expect_size) if args.expect_size else None
    probs = default_save(args, docs, work)
    if not args.save and not probs:
        probs.append((EXIT_USAGE, "--save is needed (or make one with `civ4-test spike make-save`)"))
    probs += [(EXIT_REPL, p) for p in repl_problems(parse_repl_status(repl_status_text(args)), need_write=False)]
    load: LH.LoadPlan | None = None
    if args.save:
        try:
            load = LH.plan_load(args.save, args.save_copy_dir, run, work) if args.load_at_launch else None
            src = pathlib.Path(args.save)
            if load is None and (not src.is_file() or sha256_file(src) != expected_save_sha(src, work)):
                probs.append((EXIT_REFUSED, f"{src} is missing or does not match its make-save record (sha256); not used"))
        except LH.Stop as exc:
            probs.append((exc.code, str(exc)))
    if args.dry_run:
        print("probe-load: DRY RUN -- places nothing, launches nothing.")
        if load is not None:
            print(f"save: copy {load.src} -> {load.copy} (sha256 {load.sha[:12]}... checked; reused only when it matches), loaded at launch "
                  "by the manager's --load-save; checked unchanged after the launch")
        elif args.save:
            print(f"load by hand: the operator loads `{pathlib.Path(args.save).stem}` from Load Game; up to {args.load_timeout:.0f}s")
        print(f"launch: civ4ml-manager launch --profile {run.profile} --store {run.target.store} --game-dir {run.target.game_dir}")
        print(f"ini for the launch (backed up, restored after): [{AUTOSAVE_SECTION}] " + " ".join(f"{k}={v}" for k, v in AUTOSAVE_VALUES.items()))
        print("preflight: " + ("ok" if not probs else "a real run would STOP: " + "; ".join(p for _c, p in probs)))
        return EXIT_OK
    if probs:
        for _c, p in probs:
            print(f"probe-load: {p}", file=sys.stderr)
        return probs[0][0]
    repl = make_repl(args)
    src = pathlib.Path(args.save)
    loaded = prepare_save_copy(load.src, load.sha, load.copy.parent, print) if load else src
    sha = load.sha if load else sha256_file(src)
    found: dict | None = None
    saves_guard, guard, ended = None, None, False
    old_handlers = install_signal_handlers()
    try:
        saves_guard = SG.SavesGuard(ready.ini.parent / "Saves", run.run_dir, lambda m: print("probe-load: " + m))
        with saves_guard, L.IniGuard(ready.ini, run_dir=run.run_dir, tag=LH.BACKUP_TAG, log=lambda m: print("probe-load: " + m), keep_backup=saves_guard.unseen,
                                     foreign=saves_guard.foreign) as guard, deferred_cleanup(print):
            text, _auto = L.edit_ini((guard.original or b"").decode("latin-1"), AUTOSAVE_SECTION, AUTOSAVE_VALUES, add_missing=True)
            guard.write(text.encode("latin-1"))
            _rc, token_before = repl.status()
            proc = _launch(run, client, ready, args, loaded if load else None, guard)
            load_block = load_prompt("probe-load", src, args.load_timeout) if load is None else None
            try:
                L.wait_until(lambda: in_game(repl, token_before), args.load_timeout, proc,
                             "the loaded save (a new AgentRepl session)", poll=args.poll, sleep=time.sleep)
                found = repl.identify()
                print(f"probe-load: in game (new session); the game reports: {found}")
            finally:
                close_prompt(load_block)
                cleanup_signal_handlers(print)
                try:
                    await_operator_exit(args.exit_timeout, "probe-load", run.run_dir)
                    ended = True
                except (L.RunError, own_game.NotOwnGame):
                    guard.leave()
                    raise
        unchanged = loaded.is_file() and sha256_file(loaded) == sha
        print(f"probe-load: loaded save {loaded}: " + ("unchanged (sha256 verified)" if unchanged else
                                                      "CHANGED during the launch (the game must only read it)"))
        code = identity_verdict(found, expect_size) if unchanged else EXIT_REFUSED
        return EXIT_IO if saves_guard.failed or guard.failed else code
    except Exception as exc:
        if not hides_failed_restore("probe-load", exc, saves_guard, guard, ended):
            raise
        return EXIT_IO
    except (Interrupted, KeyboardInterrupt):
        left, code = after_interrupt(saves_guard, guard, ended)
        print(f"probe-load: interrupted; {left}", file=sys.stderr)
        return code
    finally:
        restore_signal_handlers(old_handlers)


def add_run_options(p: argparse.ArgumentParser, load_timeout: float) -> None:
    """The options make-save and probe-load share: the profile run, the mod, the timeouts."""
    p.add_argument("--run-dir", required=True, help="the profile run (`civ4-test profile apply --run-dir D ...`) whose game this launches")
    p.add_argument("--manager-bin", help=f"the civ4ml-manager to run (default: {config.ENV_MANAGER}, [paths] manager_bin, else PATH)")
    p.add_argument("--mod", help="the mod folder to launch (default: the mod target's own, see harness/mods.py)")
    p.add_argument("--no-mod", action="store_true", help="no mod argument: the unmodded game")
    p.add_argument("--save-copy-dir", default=None, help="where a save loaded at launch is copied (into its `civml saves` subfolder), beside (never inside) "
                                                          f"the mod, a fork or a git tree (default: {config.ENV_SAVE_COPY} or [paths] save_copy_dir)")
    p.add_argument("--load-timeout", type=float, default=load_timeout,
                   help=f"seconds to wait for the game, which the operator starts or loads by hand (default {load_timeout:.0f})")
    p.add_argument("--exit-timeout", type=float, default=900.0, help="seconds to wait for the operator to exit the game (default 900); the game is never stopped by the script")
    p.add_argument("--poll", type=float, default=5.0, help="seconds between polls (default 5)")
    p.add_argument("--repl-timeout", type=float, default=30.0, help="seconds per AgentRepl request (default 30)")


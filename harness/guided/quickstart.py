"""A new game by quickstart: the ini keys that ask for it and the wait that decides whether the game honoured it (CEF-005 item 20).

`[CONFIG] quickstart=1` with `[GAME] Map` (and `WorldSize`) makes the game start a single-player game with that map script by itself, with no
menu clicked. The keys go through the launch's ini guard (`launch_hold --ini-set`, restored after the launch); nothing here writes an ini.
`new_game` (one launch of its own) and `pack_phase5` (a launch of a guided run) both use them.

**Not honoured is a STOP, never a fallback.** A game that stays at the main menu for `menu_timeout`, or shows no started game in `timeout`,
is `quickstart-not-honoured` (exit 16, `EXIT_NOT_HONOURED`). No operator Custom Game block is offered in its place: the orchestrator asks the
owner whether that check runs again with an operator start (CEF-005 item 20, "no automatic fallback").

What counts as started is the caller's (`started`): the console's `context: game` where there is a console (Caveman2Cosmos with AgentRepl),
or the run's own log lines where there is none (the unmodded game: a map script's own generation or refusal line, and the loader's
`phase=map-event event=ready`). `at_menu` is True only on a positive `context: menu` from the console; silence is never the menu.
"""

from __future__ import annotations

import pathlib
import re
from collections.abc import Callable, Sequence

from .runner import Stop

NOT_HONOURED = "quickstart-not-honoured"
EXIT_NOT_HONOURED = 16
EXIT_GAME_GONE = 4


def ini_sets(map_value: str, world_size: str | None = None) -> list[tuple[str, str, str]]:
    """The (section, key, value) a quickstart launch sets: quickstart on, no Python error popup, single player, the map script (its module
    name, named directly: a save keeps that name), and the world size when given."""
    sets = [("CONFIG", "quickstart", "1"), ("CONFIG", "HidePythonExceptions", "1"), ("GAME", "gametype", "singlePlayer"), ("GAME", "Map", map_value)]
    if world_size is not None:
        sets.append(("GAME", "WorldSize", world_size))
    return sets


def await_start(started: Callable[[], str | None], at_menu: Callable[[], bool], running: Callable[[], bool | None], *,
                now: Callable[[], float], sleep: Callable[[float], None], poll: float, timeout: float, menu_timeout: float,
                say: Callable[[str], None], interrupted: Callable[[], bool] = lambda: False, what: str = "the quickstart",
                failure: Callable[[], str | None] = lambda: None) -> tuple[str, float]:
    """Wait until `started()` gives its evidence; returns (that evidence, seconds since the wait began). Raises Stop: `quickstart-not-honoured`
    (exit 16) for a main menu that lasts `menu_timeout` or nothing in `timeout`; the game process ending first (exit 4); an interrupt (130).
    Read only: it sends nothing to the game.

    The menu bound is measured from the FIRST sighting of `context: menu` and is never reset: a later poll where `at_menu()` is false (a stale
    heartbeat, a stalled game behind a modal dialog, an odd read) does not restart it (the aborted run of 2026-12-16 restarted the clock at every such
    poll and never stopped). Only `started()` ends the wait early."""
    start = now()
    menu_since: float | None = None
    while True:
        seen = started()
        if seen:
            return seen, now() - start
        t = now()
        why = failure()
        if why:
            raise Stop(f"{MAP_NOT_FOUND}: {why}", "NEXT: the game is not touched by this script; look at the game window (a modal 'Can't find map script' "
                       "dialog); `--cleanup` ends the run (the owner stops the game); then name a map script the game can find", EXIT_MAP_NOT_FOUND)
        if at_menu() and menu_since is None:
            menu_since = t
            say(f"{what}: the console reports context: menu {t - start:.0f} s after the launch; waiting up to {menu_timeout:.0f} s from now (the bound "
                "does not restart) for the game to start by itself")
        if menu_since is not None and t - menu_since >= menu_timeout:
            raise Stop(f"{NOT_HONOURED}: the game was at the main menu {menu_since - start:.0f} s after the launch and showed no started game "
                       f"{t - menu_since:.0f} s later ({what}); the quickstart did not start a game. Likely cause: the map script named in GAME.Map "
                       "was not found by the game (the game then shows a modal 'Can't find map script' dialog and the console goes stale) or another "
                       "modal dialog is open",
                       "NEXT: look at the game window and PythonDbg.log (a 'load_module ... import failed' line names a missing map script); no "
                       "fallback is taken (CEF-005 item 20): `--cleanup` ends the run (the game is not touched by this script); then fix the map "
                       "script or the profile and start a new run; an operator start (`--start operator`) is the owner's decision", EXIT_NOT_HONOURED)
        if running() is False:
            raise Stop(f"the game process ended before {what} showed a started game", "NEXT: read the launch's logs in the run folder; then --resume "
                       "(the launch runs again) or --cleanup", EXIT_GAME_GONE)
        if t - start >= timeout:
            raise Stop(f"{NOT_HONOURED}: {what} showed no started game in {timeout:.0f} s", "NEXT: no fallback is taken (CEF-005 item 20): the owner "
                       "decides whether this check runs again with an operator start (`--start operator`); `--resume` continues the run, `--cleanup` "
                       "ends it", EXIT_NOT_HONOURED)
        if interrupted():
            raise Stop(f"interrupted while waiting for {what} (the game was not touched)", "NEXT: --resume", 130)
        sleep(poll)


# ---------------------------------------------------------------------------------------------------------------- map script preflight
MAP_FOLDERS = ("PublicMaps", "PrivateMaps")
EXIT_MAP_NOT_FOUND = 17
MAP_NOT_FOUND = "map-script-not-found"


def map_search_dirs(game_dir: pathlib.Path, docs: pathlib.Path | None = None, mod_root: pathlib.Path | None = None) -> list[pathlib.Path]:
    """The folders the game looks a map script up in, from the harness's own knowledge of the layout (assumptions, none verified against the exe,
    which is not inspected): `game_dir` is the folder of the exe (`.../Beyond the Sword`, `launch.Launch.game_dir`), so its `PublicMaps` and
    `PrivateMaps` are the expansion's, the parent's are the base game's and `Warlords/` beside it the Warlords'; `docs` is the profile's
    `My Games/Beyond the Sword` (a user's `PublicMaps`; `pack_stubs.Layout.folders` places the pack's vanilla stub there); `mod_root` is the
    installed mod (`PrivateMaps`, `PublicMaps`; the pack's C2C stub is placed in its `PrivateMaps`). Whatever the applied profile installs is
    one of these folders (map-pack bodies under `civ4ml/packs/<id>/` are not search folders: a pack's script is reached by its stub), so the
    check belongs AFTER the profile apply. Returns the existing and the absent folders alike; `find_map_script` skips the absent."""
    bases = [game_dir, game_dir.parent, game_dir.parent / "Warlords"]
    out = [b / f for b in bases for f in MAP_FOLDERS]
    for extra in (docs, mod_root):
        if extra is not None:
            out += [extra / f for f in MAP_FOLDERS]
    return out


def find_map_script(name: str, dirs: Sequence[pathlib.Path]) -> pathlib.Path | None:
    """The first `<dir>/<name>.py` that is a regular file (a bare module name, as `GAME.Map` holds it); None when there is none."""
    for d in dirs:
        path = d / f"{name}.py"
        if path.is_file():
            return path
    return None


def plan_map_effects(plan_doc: dict | None) -> tuple[list[str], list[str]]:
    """(removed, installed): the targets, relative to the manager's game folder, of the plan's `remove` and `install` actions that are map
    scripts (`<...>/PublicMaps|PrivateMaps/<name>.py`), from a manager plan document (`profile plan --out DIR` gives `plan-only.json`;
    the apply's `plan-dry-run.json` has the same shape). A manager-installed pack stub that the profile does not list shows up as a `remove`."""
    removed: list[str] = []
    installed: list[str] = []
    for act in ((plan_doc or {}).get("plan") or {}).get("actions") or []:
        target = str(act.get("target", ""))
        parts = target.replace("\\", "/").split("/")
        if len(parts) < 2 or parts[-2] not in MAP_FOLDERS or not parts[-1].endswith(".py"):
            continue
        kind = act.get("kind")
        if kind == "remove":      # the manager's own words (civ4ml-manager plan.rs ActionKind::word): install, replace-adopted, remove, remove-compiled, ...
            removed.append(target)
        elif kind in ("install", "replace-adopted"):
            installed.append(target)
    return removed, installed


def _same_script(path: pathlib.Path, targets: Sequence[str]) -> bool:
    """Whether a plan target names `path`: the file name and its map folder's name agree (conservative: the manager's game folder and the mod
    folder the harness knows may be different paths to one place, so a path compare is not relied on)."""
    return any(pathlib.PurePosixPath(t.replace("\\", "/")).name == path.name
               and pathlib.PurePosixPath(t.replace("\\", "/")).parent.name == path.parent.name for t in targets)


def preflight_map(name: str, dirs: Sequence[pathlib.Path], removed: Sequence[str] = (), installed: Sequence[str] = ()) -> pathlib.Path | str:
    """Refuse a quickstart BEFORE the launch when the game cannot find the map script `name`: raises Stop `map-script-not-found` (exit 17)
    naming every folder looked in. The search set is the folders on disk MINUS what the profile plan removes (`removed`) PLUS what it installs
    (`installed`; their paths are the plan's, a script the plan places is accepted by name). Returns the file found (or, for a script only the
    plan installs, the plan's target text)."""
    if not name or "/" in name or "\\" in name or name.endswith(".py"):
        raise Stop(f"{MAP_NOT_FOUND}: GAME.Map must be a bare map script module name (no path, no .py): {name!r}", "NEXT: fix --map-script; nothing launched",
                   EXIT_MAP_NOT_FOUND)
    found = None
    dropped: list[str] = []
    for d in dirs:
        path = d / f"{name}.py"
        if path.is_file():
            if _same_script(path, removed):
                dropped.append(str(path))
                continue
            found = path
            break
    if found is None:
        for t in installed:
            if pathlib.PurePosixPath(t.replace("\\", "/")).name == f"{name}.py":
                return t
        extra = (f"; the profile plan REMOVES {', '.join(dropped)}: the profile does not list the pack that provides it (add the pack to the profile, "
                 "or name a script the mod or the game ships)") if dropped else ""
        raise Stop(f"{MAP_NOT_FOUND}: the quickstart map script {name}.py is in none of the folders the game searches ("
                   + ", ".join(str(d) for d in dirs) + f"){extra}; the game would show a modal 'Can't find map script' dialog and then generate an empty "
                   "map for minutes",
                   "NEXT: name a map script that is installed (a stock one needs no pack), or apply a profile that installs it; nothing was launched "
                   "or applied; `--resume` after the fix", EXIT_MAP_NOT_FOUND)
    return found


def map_import_failure(map_name: str, *log_texts: str | None) -> str | None:
    """A cause, or None: the game's own logs (PythonErr.log / PythonDbg.log of THIS launch) show the module `map_name` failing to import
    (`No module named <map>`, `Can't find module <map>`, `Failed to load python module <map>`, or `load_module <map>` followed by `import failed`)."""
    name = re.escape(map_name)
    patterns = (rf"No module named {name}\b", rf"Can'?t find module {name}\b", rf"Failed to load python module {name}\b")
    for text in log_texts:
        if not text:
            continue
        for pat in patterns:
            m = re.search(pat, text)
            if m:
                return f"the game's log shows the map script {map_name} failing to import ({m.group(0)!r}): the game cannot find it"
        m = re.search(rf"load_module {name}\s*\r?\n[^\n]*\r?\n?[^\n]*import failed", text)
        if m or re.search(rf"load_module {name}\b[\s\S]{{0,200}}?import failed", text):
            return f"the game's log shows `load_module {map_name}` ending in `import failed`: the game cannot find the map script"
    return None

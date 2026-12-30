"""OPTIONAL: make several maps in ONE game launch, by switching the size probe's size from inside the game.

The probe reads `SIZEPROBE_PLOTS` from `os.environ` on every `getGridSize` call (before its own `FIXED_PLOTS` line), so after one
map is saved the agent can set the next size through AgentRepl write mode and the operator starts the next Custom Game without a
relaunch. The first size is in the placed copy (`install-probe --size`): a game started through civ4ml-manager inherits no variable.
[gap] Unproven in game: whether the console may import os and write os.environ, whether the setting reaches the map
script, and whether the engine survives several 50,000-plot generations in one process. Every step below checks its own
result and stops on any surprise; the 8-launch path (`civ4-test spike make-save` in a profile run) is the fallback and is not affected.

Subcommands (a profile run with the loader and the module applied; the game is launched with `launch_hold.py --run-dir D`, and the
operator has switched write mode on):
  install-probe --size WxH [--probe-source F]   place a copy of the size probe with the first size set into the installed mod's
                                PrivateMaps through its own ledger
  remove-probe                  remove it again (the ledger's own files only), once the game is closed
  set-size WxH                  set the probe's size for the NEXT new game, then read it back
  save --name N --size WxH      the loaded map must be exactly WxH; saved through write mode, never over a file

Usage:  python3 -I multi_maps.py <subcommand> [...]
"""

from __future__ import annotations

import argparse
import json
import pathlib
import re
import sys
import time

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))  # python3 -I does not add the script folder: the harness folder

import common  # noqa: E402
import config  # noqa: E402
import launch as L  # noqa: E402
import placement  # noqa: E402
import probe_size as ps  # noqa: E402
import repl_client  # noqa: E402
import saves  # noqa: E402

EXIT_USAGE, EXIT_REFUSED, EXIT_REPL = 2, 4, repl_client.EXIT_REPL
PROBE_LEDGER = "multi-maps-probe-ledger.json"

WORK = config.saves_run_dir()
RECORDS = WORK / "spike-saves"


def set_size_code(size: tuple[int, int]) -> str:
    """The request that sets the probe's size for the next new game and prints what the process now holds."""
    return (f"import os\nos.environ['{ps.PROBE_SIZE_ENV}'] = '{size[0]}x{size[1]}'\n"
            f"print('size=%s' % os.environ.get('{ps.PROBE_SIZE_ENV}'))\n")


def set_size(repl: object, size: tuple[int, int]) -> str | None:
    """Set it and read it back; None when it took, else why not."""
    rc, out, err = repl.request(set_size_code(size), write=True)  # type: ignore[attr-defined]
    if rc != 0:
        return f"the game did not run the request (exit {rc}): {(out + err).strip()[:300]}"
    m = re.search(r"^size=(\S+)$", out, re.M)
    if not m or m.group(1) != f"{size[0]}x{size[1]}":
        return f"the game reports {m.group(1) if m else 'no value'}, not {size[0]}x{size[1]}"
    return None


def save_checked(repl: object, name: str, size: tuple[int, int], target: pathlib.Path, win: str,
                 timeout: float = 120.0, poll: float = 2.0, sleep=time.sleep) -> str | None:
    """Save the loaded game as `target` only if its map is exactly `size` and the file is new. None on success."""
    if target.exists():
        return f"{target.name} exists; nothing is overwritten"
    probe = repl.probe() or {}  # type: ignore[attr-defined]
    wrong = ps.size_problem(size, probe)
    if wrong:
        return wrong
    rc, out = repl.save_game(win)  # type: ignore[attr-defined]
    if rc != 0 or "saved" not in out:
        return f"the game did not save (exec rc={rc}: {out})"
    waited = 0.0
    while not L.stable_file(target):
        if waited >= timeout:
            return f"the save file {target.name} did not appear within {timeout:.0f}s"
        sleep(poll)
        waited += poll
    return None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    ip = sub.add_parser("install-probe")
    ip.add_argument("--probe-source", default=str(ps.DEFAULT_PROBE_SOURCE))
    ip.add_argument("--size", required=True, help="the first map's size (WxH plots), set in the placed copy")
    sub.add_parser("remove-probe")
    ss = sub.add_parser("set-size")
    ss.add_argument("size")
    sv = sub.add_parser("save")
    sv.add_argument("--name", required=True)
    sv.add_argument("--size", required=True)
    for p in (ip, ss, sv, sub.choices["remove-probe"]):
        L.add_launch_arguments(p)
        p.add_argument("--mod-root", default=None)
        p.add_argument("--debug-tools", default=None)
        p.add_argument("--repl-timeout", type=float, default=30.0)
    args = ap.parse_args(argv)
    ledger = WORK / PROBE_LEDGER
    try:
        if args.cmd == "install-probe":
            first = ps.parse_probe_size(args.size)
            if common.game_running():
                print("a Civ4 game is running (it may be; install the probe before the launch)", file=sys.stderr)
                return common.EXIT_RUNNING
            maps_dir = repl_client.mod_root(args) / "PrivateMaps"
            copy = ps.write_probe(pathlib.Path(args.probe_source), first, WORK / "probe")
            files = ps.probe_files(copy, maps_dir)
            WORK.mkdir(parents=True, exist_ok=True)
            placement.install(files, maps_dir, ledger, "multi-maps", print, pyc_siblings={d for _s, _p, d in files})
            return common.EXIT_OK
        if args.cmd == "remove-probe":
            if common.game_running():
                print("the game is running; close it first", file=sys.stderr)
                return common.EXIT_RUNNING
            return placement.uninstall(ledger, print)
        size = ps.parse_probe_size(args.size)
        repl = repl_client.make_repl(args)
        if args.cmd == "set-size":
            why = set_size(repl, size)
            print("set" if why is None else "FAILED: " + why)
            return common.EXIT_OK if why is None else EXIT_REPL
        if not re.fullmatch(r"[A-Za-z0-9_-]+", args.name):
            print("--name may only use letters, digits, '-' and '_'", file=sys.stderr)
            return EXIT_USAGE
        launch = L.resolve_launch(args)
        target = saves.saves_folder(launch.docs) / (args.name + saves.SAVE_EXT)
        win = L.windows_path_for_game(target, launch.compatdata, [])
        if win is None:
            print(f"{target} is not inside the prefix", file=sys.stderr)
            return common.EXIT_IO
        why = save_checked(repl, args.name, size, target, win)
        if why:
            print("NOT SAVED: " + why, file=sys.stderr)
            return EXIT_REFUSED
        RECORDS.mkdir(parents=True, exist_ok=True)
        rec = {"name": args.name, "path": str(target), "sha256": saves.sha256_file(target), "map_script": ps.PROBE_PROFILE,
               "grid_w": size[0], "grid_h": size[1], "plots": size[0] * size[1], "requested_size": args.size,
               "created": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
        with open(RECORDS / f"{args.name}.json", "x", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, indent=2) + "\n")
        print(f"saved {target.name} ({size[0]}x{size[1]} = {size[0] * size[1]} plots)")
        return common.EXIT_OK
    except (common.HarnessError, L.RunError, config.ConfigError) as exc:
        print(f"multi_maps.py: {exc}", file=sys.stderr)
        return getattr(exc, "code", EXIT_REFUSED)


if __name__ == "__main__":
    raise SystemExit(main())

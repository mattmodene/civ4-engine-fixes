"""``civ4-test spike place-markers``: the marker plots of FIX-001's overlay-alignment test, placed in a game the operator loaded.

``place-markers --map WxH --name N`` works on a game the operator has loaded from a probe-size save (it launches nothing): it stops with a
banner unless AgentRepl write mode is on (the owner runs ``civ4-test repl on --write``; this tool never creates ENABLE or ENABLE_WRITE),
snaps the five asymmetric marker plots to land within 3 plots (it asks nothing), reveals the plots, saves ``N-baseline``, creates one unit of one type on each plot, saves ``N-markers`` and writes
the marker list that ``tools/check-overlay-alignment.py`` reads. Nothing is overwritten. Standard library only.
"""

from __future__ import annotations

import argparse
import os
import pathlib
import re
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))  # python3 -I does not add the script folder
import config  # noqa: E402
import launch as L  # noqa: E402
from common import EXIT_IO, EXIT_OK, HarnessError  # noqa: E402
from guided.prompts import close_prompt, operator_banner  # noqa: E402
from launch import RunError  # noqa: E402
from probe_size import PROBE_LEGACY_NAMES, PROBE_NAMES, PROBE_PROFILE, parse_probe_size, size_problem  # noqa: E402
from repl_client import EXIT_REPL, make_repl, parse_repl_status, repl_problems, repl_status_text  # noqa: E402
from saves import SAVE_EXT, SAVES_RECORD_DIR, record_path, saves_folder, sha256_file, write_record  # noqa: E402

EXIT_FAILED, EXIT_USAGE, EXIT_REFUSED = 1, 2, 4
DEFAULT_ENGINE_FIXES = config.engine_fixes_root()


def engine_fixes(args: argparse.Namespace) -> pathlib.Path:
    """The civ4-engine-fixes checkout whose size-policy vectors give the size plan (``--engine-fixes``, else this checkout)."""
    return pathlib.Path(getattr(args, "engine_fixes", None) or DEFAULT_ENGINE_FIXES)


MARKER_UNIT = "UNIT_WORKER"  # a cheap non-combat unit both the base game and C2C define (FIX-001); looked up by name


SNAP_RADIUS = 3              # FIX-001: the nearest land plot within three plots, else stop


MARKER_PLOT_NAMES = ("m1", "m2", "m3", "m4", "m5")




def marker_plots(w: int, h: int) -> list[tuple[int, int]]:
    """FIX-001: the five asymmetric marker plots of a W x H grid (integer division), three plots from every edge."""
    return [(2, 2), (w - 3, h // 4), (w // 2, h - 3), (3 * w // 4, 3 * h // 4), (w // 5, h // 2)]


def snap_to_land(targets: list[tuple[int, int]], land: set[tuple[int, int]], w: int, h: int,
                 radius: int = SNAP_RADIUS) -> tuple[list[tuple[int, int]], list[str]]:
    """The nearest land plot within `radius` plots (a square) of each target: the target itself first, then by distance,
    ties by (x, y), so the choice is the same on every run. Returns (plots used, problems); a marker with no land near
    it, or two markers on one plot, is a problem and the caller stops."""
    used: list[tuple[int, int]] = []
    probs: list[str] = []
    for i, (tx, ty) in enumerate(targets):
        cands = [(dx * dx + dy * dy, tx + dx, ty + dy) for dx in range(-radius, radius + 1)
                 for dy in range(-radius, radius + 1)
                 if (tx + dx, ty + dy) in land and 0 <= tx + dx < w and 0 <= ty + dy < h]
        if not cands:
            probs.append(f"{MARKER_PLOT_NAMES[i]}: no land within {radius} plots of ({tx}, {ty})")
            continue
        _d, x, y = min(cands)
        used.append((x, y))
    if not probs and len(set(used)) != len(used):
        probs.append("two markers snapped onto one plot: " + ", ".join(f"({x}, {y})" for x, y in used))
    return used, probs


def marker_list_text(w: int, h: int, targets: list[tuple[int, int]], used: list[tuple[int, int]], baseline: str,
                     marked: str, scale: int, block: int) -> str:
    """The marker list tools/check-overlay-alignment.py reads: `grid W H`, `scale S` and `block B` (the size plan the
    tolerance depends on; the tool refuses a list without them), then one `marker NAME X Y` per plot."""
    lines = ["# FIX-001 overlay-alignment marker list, made by civ4-test spike place-markers",
             f"# baseline save: {baseline}", f"# marker save:   {marked}",
             "# plots used are the snapped ones; the formula plots are in the comments",
             f"grid {w} {h}", f"scale {scale}", f"block {block}"]
    for name, (tx, ty), (x, y) in zip(MARKER_PLOT_NAMES, targets, used):
        lines.append(f"marker {name} {x} {y}  # formula ({tx}, {ty})")
    return "\n".join(lines) + "\n"


def _save_and_wait(args: argparse.Namespace, repl, win: str, target: pathlib.Path, what: str) -> None:
    rc, out = repl.save_game(win)
    if rc != 0 or "saved" not in out:
        raise HarnessError(f"the game did not save the {what} (exec rc={rc}: {out})",
                         EXIT_REFUSED if "exists" in out else EXIT_REPL)
    L.wait_until(lambda: "saved" if L.stable_file(target) else None, args.save_timeout, None,
                 f"the {what} file {target.name}", poll=args.poll, sleep=time.sleep)


def _checked_lines(out: str, kind: str, plots: list[tuple[int, int]], minimum: int) -> str | None:
    """Why the game's answer to a reveal or create request is not what was asked (None: every plot reports >= minimum)."""
    got = {(int(a), int(b)): int(c) for a, b, c in re.findall(rf"^{kind} (\d+) (\d+) (-?\d+)$", out, re.M)}
    bad = [p for p in plots if got.get(p, -1) < minimum]
    return None if not bad else f"the game did not confirm {kind} on " + ", ".join(f"({x}, {y})" for x, y in bad)


def _unit_problem(out: str, plots: list[tuple[int, int]]) -> str | None:
    """Why the game's answer to the unit request is not "one new unit on every plot" (None: it is). A plot that already
    held a unit passes a bare "at least one" test with no unit created, so the count must rise by exactly one."""
    got = {(int(a), int(b)): (int(c), int(d))
           for a, b, c, d in re.findall(r"^unit (\d+) (\d+) (-?\d+) (-?\d+)$", out, re.M)}
    bad = [p for p in plots if p not in got or got[p][1] != got[p][0] + 1]
    return None if not bad else "the game did not confirm a new unit on " + ", ".join(f"({x}, {y})" for x, y in bad)


SIZE_VECTORS_REL = pathlib.Path("tests") / "minimap" / "size_policy_vectors.txt"


def size_vectors(engine_fixes: pathlib.Path) -> dict[tuple[int, int], tuple[int, int]]:
    """{(W, H): (scale, block)} from the engine-fixes checkout's committed size-policy vectors (FIX-001 item 5). The C++
    size policy is the authority and its test checks every line of that file, so this tool keeps no copy of the policy.
    Lines: `W H scale block image_w image_h tex_w tex_h`; blank lines and `#` lines are ignored."""
    path = engine_fixes / SIZE_VECTORS_REL
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as e:
        raise HarnessError(f"cannot read the size-policy vectors {path}: {e} (pass --scale and --block to skip them)",
                         EXIT_IO) from e
    table: dict[tuple[int, int], tuple[int, int]] = {}
    for n, line in enumerate(text.splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        parts = line.split()
        if len(parts) != 8 or not all(re.fullmatch(r"[0-9]+", x) for x in parts):
            raise HarnessError(f"{path}:{n}: not eight whole numbers: {line!r}", EXIT_IO)
        key, scale, block = (int(parts[0]), int(parts[1])), int(parts[2]), int(parts[3])
        if not (1 <= scale <= 64 and 1 <= block <= 4096) or (block > 1 and scale != 1):
            raise HarnessError(f"{path}:{n}: scale {scale} and block {block} are out of range (scale 1 to 64, block 1 to "
                             f"4096, and the scale is 1 with block sampling): {line!r}", EXIT_IO)
        if key in table:
            raise HarnessError(f"{path}:{n}: the grid {key[0]}x{key[1]} is listed twice", EXIT_IO)
        table[key] = (scale, block)
    return table


def size_plan(w: int, h: int, engine_fixes: pathlib.Path) -> tuple[int, int]:
    """(scale, block) the module's size policy plans for a W x H grid, read from the committed vectors; a grid that is
    not in the table is an error (add it there by running the policy; `--scale` and `--block` override)."""
    plan = size_vectors(engine_fixes).get((w, h))
    if plan is None:
        raise HarnessError(f"no size-policy vector for {w}x{h} in {engine_fixes / SIZE_VECTORS_REL}: add the grid there "
                         "(from the C++ policy), or give both --scale and --block", EXIT_USAGE)
    return plan


def cmd_place_markers(args: argparse.Namespace) -> int:
    base = args.name
    if not re.fullmatch(r"[A-Za-z0-9_-]+", base):
        raise HarnessError(f"--name may only use letters, digits, '-' and '_': {base!r}", EXIT_USAGE)
    w, h = parse_probe_size(args.map)
    if not re.fullmatch(r"[A-Z0-9_]+", args.unit):
        raise HarnessError(f"--unit must be an XML unit type name such as {MARKER_UNIT}: {args.unit!r}", EXIT_USAGE)
    names = (f"{base}-baseline", f"{base}-markers")
    if args.scale is not None and args.block is not None:
        scale, block = args.scale, args.block  # both given: the table is not needed
    else:
        scale, block = size_plan(w, h, engine_fixes(args))
        scale = args.scale if args.scale is not None else scale
        block = args.block if args.block is not None else block
    if not (1 <= scale <= 64 and 1 <= block <= 4096) or (block > 1 and scale != 1):
        raise HarnessError(f"--scale and --block must be 1 to 64 and 1 to 4096, and the scale is 1 with block sampling "
                         f"(got scale {scale}, block {block})", EXIT_USAGE)
    # Write mode first: it is the owner's switch, and without it nothing below can be asked of the game.
    probs = repl_problems(parse_repl_status(repl_status_text(args)), need_write=True)
    write_off = [p for p in probs if "write mode is off" in p]
    if write_off:
        # the tool stops right here (no wait): the block is the owner's switch to turn on; a dry run only prints it
        close_prompt(operator_banner(lambda m: print(m, file=sys.stderr), "place-markers", "run `civ4-test repl on --write` on a terminal",
                                     ["place-markers needs AgentRepl write mode; this tool never creates ENABLE or ENABLE_WRITE"],
                                     ack=False if args.dry_run else None))
        if not args.dry_run:
            return EXIT_REPL
    launch = L.resolve_launch(args)
    work = pathlib.Path(args.work_dir)
    saves = [saves_folder(launch.docs) / (n + SAVE_EXT) for n in names]
    rec_dir = work / SAVES_RECORD_DIR
    list_path = pathlib.Path(args.markers_out) if args.markers_out else rec_dir / f"{base}-markers.txt"
    records = [record_path(work, n) for n in names]
    for p in (*saves, list_path, *records):
        if os.path.lexists(p):
            raise HarnessError(f"{p} exists; nothing is ever overwritten (choose another --name)", EXIT_REFUSED)
    wins = []
    for t in saves:
        win = L.windows_path_for_game(t, launch.compatdata, [])
        if win is None:
            raise HarnessError(f"{t} is not inside the prefix", EXIT_IO)
        wins.append(win)
    targets = marker_plots(w, h)
    plan = [f"map {w}x{h}; unit {args.unit} for the active player's team (not changed) on five plots, each the nearest "
            f"land plot within {SNAP_RADIUS} of: " + ", ".join(f"({x}, {y})" for x, y in targets),
            f"1. reveal those plots  2. save {names[0]}  3. create the units  4. save {names[1]}  "
            f"5. write the marker list ({list_path.name}, with scale {scale} and block {block}: the size plan the "
            "overlay tool's tolerance uses)",
            "the active player, the turn, autoplay and every existing save are not touched"]
    if args.dry_run:
        print("spike place-markers: DRY RUN -- the game is not contacted and nothing changes")
        for line in plan:
            print("  " + line)
        print("preflight: " + ("ok" if not probs else "a real run would STOP: " + "; ".join(probs)))
        return EXIT_OK
    if probs:  # not write mode (handled above): not installed, exchange unsafe, console off
        for p in probs:
            print(f"spike: {p}", file=sys.stderr)
        return EXIT_REPL
    repl = make_repl(args)
    rc, token = repl.status()
    if rc != 0 or token is None:
        raise HarnessError("no game answers on AgentRepl: load the probe-size save first (Load Game; this tool "
                         "launches nothing)", EXIT_REPL)
    probe = repl.probe() or {}
    wrong = size_problem((w, h), probe)
    if wrong:
        raise HarnessError(wrong, EXIT_REFUSED)
    ident = repl.identify() or {}
    if ident.get("mapscript") not in PROBE_NAMES:  # the size alone cannot tell the owner's own 132x88 game from the probe
        raise HarnessError(f"the loaded game's map script is {ident.get('mapscript')!r}, not {PROBE_PROFILE!r} (or the legacy {PROBE_LEGACY_NAMES[0]!r}): this is "
                         "not a size-probe save (the owner's own game is never changed); load the save made by "
                         "`make-save --probe-size` and try again", EXIT_REFUSED)
    if probe.get("active", -1) < 0:
        raise HarnessError("the game reports no active player; not placing markers", EXIT_REFUSED)
    unit = repl.unit_type(args.unit)
    if unit is None or unit < 0:
        raise HarnessError(f"the game has no unit type {args.unit} (or did not answer); not placing markers",
                         EXIT_REFUSED)
    land = repl.land_around(targets, SNAP_RADIUS)
    if land is None:
        raise HarnessError("the game did not answer the land query", EXIT_REPL)
    used, problems = snap_to_land(targets, land, w, h)
    if problems:
        raise HarnessError("no marker set on this map: " + "; ".join(problems), EXIT_REFUSED)
    print("spike: marker plots (formula -> used): " + ", ".join(
        f"{n} ({tx}, {ty}) -> ({x}, {y})" for n, (tx, ty), (x, y) in zip(MARKER_PLOT_NAMES, targets, used)))
    rc, out = repl.reveal(used)
    bad = _checked_lines(out, "revealed", used, 1) if rc == 0 else f"reveal failed (exec rc={rc}: {out})"
    if bad:
        raise HarnessError(bad + "; no save was made", EXIT_REPL)
    _save_and_wait(args, repl, wins[0], saves[0], "baseline save")
    print(f"spike: saved {saves[0].name}")
    try:
        rc, out = repl.create_units(unit, used)
        bad = _unit_problem(out, used) if rc == 0 else f"unit creation failed (exec rc={rc}: {out})"
        if bad:
            raise HarnessError(bad + "; the marker save was not made", EXIT_REPL)
        _save_and_wait(args, repl, wins[1], saves[1], "marker save")
    except (HarnessError, RunError):
        print(f"spike: the baseline save {saves[0].name} exists; the marker save does not. The loaded game now "
              "carries marker units: do not save it", file=sys.stderr)
        raise
    text = marker_list_text(w, h, targets, used, names[0], names[1], scale, block)
    print("spike: marker list:\n" + text, end="")
    list_path.parent.mkdir(parents=True, exist_ok=True)
    rec_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    with open(list_path, "x", encoding="utf-8") as fh:
        fh.write(text)
    for n, path in zip(names, saves):
        write_record(work, n, path, sha256_file(path), grid={"grid_w": w, "grid_h": h}, created=stamp,
                     kind="marker-baseline" if n.endswith("baseline") else "markers", marker_list=str(list_path),
                     marker_list_sha256=sha256_file(list_path))
    print(f"spike: saved {saves[1].name}; marker list {list_path}")
    return EXIT_OK

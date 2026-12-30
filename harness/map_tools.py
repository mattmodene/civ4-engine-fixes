"""The map dump, render and diff commands (CEF-005 item 21, feature 3C), run as
``python3 -I harness/map_tools.py <dump|render|diff>``; the driver wires them as ``civ4-test spike mapdump``,
``spike maprender`` and ``spike mapdiff`` through ``map_tools.main(argv) -> int``.

Standard library only; no native code and no game launch of its own. The three halves are ``map_dump.py`` (the read-only
AgentRepl dump, made like ``row_census.py``'s census), ``map_render.py`` (dump to PNG) and ``map_diff.py`` (two dumps to a
difference picture and counts); ``map_png.py`` is the PNG writer.

``dump --out FILE [--name L] [--seed N] [--repl-timeout S] [--budget S] [--rows-per-request N] ...``
    Exit 0 written, 2 usage or an existing output, 5 a file error, 12 no game answers. Also writes ``<FILE stem>.timings.json``
    and prints the timing summary (spike S9's instrument; see ``map_dump.timings_report``).
``render DUMP --out FILE.png [--k N] [--layers LIST|all|none] [--no-legend] [--margin N]``
    Exit 0 written, 2 unreadable dump or bad options, 5 a file error.
``diff A B [--out FILE.png] [--counts FILE.json] [--k N] [--fields LIST]``
    Exit 0 equal, 1 differs, 2 unreadable dump, different grid or bad options, 5 a file error.

A relative ``--out`` goes under ``<output root>/map-dump/``, ``map-render/`` or ``map-diff/``; none is ever written inside
a git work tree or over an existing file.
"""

from __future__ import annotations

import argparse
import pathlib
import sys
from collections.abc import Callable
from typing import Any

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))  # python3 -I does not add the script folder

import common  # noqa: E402
import config  # noqa: E402
import map_diff  # noqa: E402
import map_dump as md  # noqa: E402
import map_render  # noqa: E402
import row_census as rc  # noqa: E402

EXIT_OK, EXIT_DIVERGED, EXIT_USAGE, EXIT_IO, EXIT_REPL = rc.EXIT_OK, rc.EXIT_DIVERGED, rc.EXIT_USAGE, rc.EXIT_IO, rc.EXIT_REPL


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="map_tools", description="Whole-map dump, render and diff (dump: read only).")
    sub = p.add_subparsers(dest="command", required=True)
    d = sub.add_parser("dump", help="read the loaded game through AgentRepl (read only) and write a map dump JSON")
    d.add_argument("--out", required=True, help="output file (relative: under <output root>/map-dump/; never overwritten)")
    d.add_argument("--name", default="", help="a label recorded in the file")
    d.add_argument("--seed", type=int, default=None, help="the map seed the run forced (recorded as 'declared')")
    d.add_argument("--repl-timeout", type=float, default=60.0, help="seconds to wait for each AgentRepl reply (default 60)")
    d.add_argument("--budget", type=float, default=8.0, help="in-game execution budget per request, <= 10 (default 8)")
    d.add_argument("--rows-per-request", type=int, default=4, help="rows asked per request (halved on a budget overrun; default 4)")
    d.add_argument("--debug-tools", default=None, help="civ4-debug-tools checkout (else CIV4DBG_REPO / local.ini)")
    d.add_argument("--mod-root", default=None, help="installed mod folder (else CIV4_MOD_ROOT / local.ini)")
    d.add_argument("--mod-name", default=None)
    d.add_argument("--work-dir", default=None, help="the driver's output root")
    r = sub.add_parser("render", help="draw a map dump as a PNG (same dump and options: same bytes)")
    r.add_argument("dump")
    r.add_argument("--out", required=True, help="output PNG (relative: under <output root>/map-render/; never overwritten)")
    r.add_argument("--k", type=int, default=4, help="pixels per plot (default 4)")
    r.add_argument("--layers", default=",".join(map_render.DEFAULT_LAYERS),
                   help=f"comma list of {', '.join(map_render.ALL_LAYERS)}, or all, or none (default {','.join(map_render.DEFAULT_LAYERS)})")
    r.add_argument("--no-legend", action="store_true", help="leave the legend out")
    r.add_argument("--margin", type=int, default=0, help="plots of the wrapped far side drawn faded beyond each seam (default 0)")
    r.add_argument("--work-dir", default=None, help="the driver's output root")
    f = sub.add_parser("diff", help="compare two map dumps: a difference picture and per-field counts (exit 0 equal, 1 differs)")
    f.add_argument("a")
    f.add_argument("b")
    f.add_argument("--out", default=None, help="difference PNG (relative: under <output root>/map-diff/; never overwritten)")
    f.add_argument("--counts", default=None, help="write the counts as JSON (same folder rule as --out)")
    f.add_argument("--k", type=int, default=4, help="pixels per plot (default 4)")
    f.add_argument("--fields", default=",".join(md.FIELDS), help=f"comma list of fields to compare (default all: {', '.join(md.FIELDS)})")
    f.add_argument("--work-dir", default=None, help="the driver's output root")
    return p


def _fields(text: str) -> tuple[str, ...]:
    given = [x.strip() for x in text.split(",") if x.strip()]
    bad = sorted(set(given) - set(md.FIELDS))
    if bad or not given:
        raise rc.CensusError(f"--fields: unknown field {', '.join(bad) or '(none given)'} (fields: {', '.join(md.FIELDS)})", EXIT_USAGE)
    return tuple(x for x in md.FIELDS if x in given)


def run_dump(args: argparse.Namespace, repl_factory: Callable[[argparse.Namespace], Any] | None) -> int:
    if not 0 < args.budget <= 10 or args.repl_timeout <= args.budget + 0.5 or args.rows_per_request < 1:
        raise rc.CensusError("--budget must be in (0, 10], --repl-timeout above the budget by more than 0.5 s, "
                             "--rows-per-request >= 1", EXIT_USAGE)
    path = rc.output_path(args.out, args.work_dir, md.FOLDER, "map dump")
    side = md.timings_path(path)
    for p in (path, side):
        if p.exists():
            raise rc.CensusError(f"{p} exists; a map dump is never overwritten (name another file)", EXIT_USAGE)
    repl = (repl_factory or rc.make_repl)(args)
    doc, timings = md.take_dump(repl, label=args.name, seed=args.seed, timeout=args.repl_timeout, budget=args.budget,
                                rows_per_request=args.rows_per_request)
    md.write_dump(doc, path)
    md.write_timings(timings, path)
    print(f"mapdump: wrote {path} ({doc['grid']['w']} x {doc['grid']['h']}, {len(doc['rows'])} rows) and {side}")
    print(md.timings_report(timings))
    return EXIT_OK


def run_render(args: argparse.Namespace) -> int:
    layers = map_render.parse_layers(args.layers)
    doc = md.load_dump(args.dump)
    path = rc.output_path(args.out, args.work_dir, "map-render", "map picture")
    data = map_render.render_png(doc, k=args.k, layers=layers, legend=not args.no_legend, margin=args.margin)
    rc.publish_new(path, data, "map picture")
    print(f"maprender: wrote {path} ({len(data)} bytes; k={args.k}, layers {','.join(layers) or 'none'})")
    return EXIT_OK


def run_diff(args: argparse.Namespace, out=None) -> int:
    out = out or sys.stdout
    fields = _fields(args.fields)
    a, b = md.load_dump(args.a), md.load_dump(args.b)
    result = map_diff.compare(a, b, fields)
    png_path = rc.output_path(args.out, args.work_dir, "map-diff", "map diff") if args.out else None
    counts_path = rc.output_path(args.counts, args.work_dir, "map-diff", "map diff") if args.counts else None
    for p in (png_path, counts_path):
        if p is not None and p.exists():
            raise rc.CensusError(f"{p} exists; a map diff is never overwritten (name another file)", EXIT_USAGE)
    if png_path is not None:
        rc.publish_new(png_path, map_diff.render_diff_png(a, result, k=args.k), "map diff")
        print(f"mapdiff: wrote {png_path}", file=out)
    if counts_path is not None:
        rc.publish_new(counts_path, map_diff.counts_json(result).encode("utf-8"), "map diff")
        print(f"mapdiff: wrote {counts_path}", file=out)
    print(map_diff.counts_text(result), end="", file=out)
    return EXIT_DIVERGED if result["header_diffs"] or result["plots_differing"] else EXIT_OK


def main(argv: list[str] | None = None, repl_factory: Callable[[argparse.Namespace], Any] | None = None) -> int:
    """Entry point for the driver. dump 0/2/5/12, render 0/2/5, diff 0/1/2/5. argparse's own usage error exits 2."""
    args = build_parser().parse_args(argv)
    try:
        if args.command == "dump":
            return run_dump(args, repl_factory)
        if args.command == "render":
            return run_render(args)
        return run_diff(args)
    except (rc.CensusError, common.HarnessError) as exc:   # a game that is not the run's own: exit 4, nothing was sent to it
        print(f"map_tools {args.command}: {exc}", file=sys.stderr)
        return exc.code
    except config.ConfigError as exc:
        print(f"map_tools {args.command}: {exc}", file=sys.stderr)
        return EXIT_USAGE


if __name__ == "__main__":
    sys.exit(main())

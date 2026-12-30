"""Whole-map dump of a loaded game, read only (CEF-005 item 21, feature 3C): ``civ4-test spike mapdump``.

Standard library only; ``main`` lives in ``map_tools.py``. The dump is a versioned JSON (``schema civ4-map-dump``,
``version 1``) that ``maprender`` draws and ``mapdiff`` compares. It is made like ``row_census.py``'s census, and reuses
its helpers (the AgentRepl client, header parsing, the output-path rule and the no-overwrite publish): the loaded game is
asked through the AgentRepl console, READ ONLY (every request passes civ4-debug-tools' ``check_readonly``; nothing here
asks for write mode and no request contains ``#@ write``), a few rows per request, and a request the game's in-game
execution budget refuses is asked again with half the rows, down to one row.

What a dump holds. The header: grid size, wrap flags, map script, mod identity (``mod_era``, ``buildings``), the seed as
declared by the caller (the game's seed is not readable: the RNG getters are refused, rightly, because reading them
advances the game's RNG), and the name tables the plot indexes point into. Per row ``y`` (0 is the southern row, as in the
game) its latitude as the game reports it (``getLatitude`` at x = 0), and per plot nine integers, in ``fields`` order:

    plot         0 peak, 1 hills, 2 land, 3 ocean (the ``plot`` table)
    terrain, feature, bonus, improvement, route
                 an index into the same-named table, -1 for none (a terrain is never -1)
    river        bit 1: ``isNOfRiver`` (a river runs along the plot's south edge), bit 2: ``isWOfRiver`` (along its east edge)
    owner        the owning player's id, -1 for none
    start        1 on a starting plot

The dump is deterministic: no timestamp, keys in sorted order, one line per row. How long it took is NOT in the dump (it
would make two dumps of one map differ); it goes to a sidecar ``<name>.timings.json`` and to the console (see
``timings_report``), which is what live spike S9 reads.

The in-game request is Python 2.4 syntax (the game's Python); the tests lint it with check_py24 and AgentRepl's checker
when the sibling checkouts are present.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
from collections.abc import Callable
from typing import Any

import common
import row_census as rc

CensusError = rc.CensusError

SCHEMA = "civ4-map-dump"
SCHEMA_VERSION = 1
TIMINGS_SCHEMA = "civ4-map-dump-timings"
FIELDS = ("plot", "terrain", "feature", "bonus", "river", "improvement", "route", "owner", "start")
PLOT_TABLE = ("PLOT_PEAK", "PLOT_HILLS", "PLOT_LAND", "PLOT_OCEAN")
TABLE_FIELDS = ("terrain", "feature", "bonus", "improvement", "route")  # fields whose value indexes a name table
FOLDER = "map-dump"

# ------------------------------------------------------------------------------------------------ the in-game requests


def build_tables_request() -> str:
    """The in-game code that prints one ``tbl NAME a,b,c`` line for each info table the plots index. Read only."""
    lines: list[str] = []
    for name, num, info in (("terrain", "getNumTerrainInfos", "getTerrainInfo"),
                            ("feature", "getNumFeatureInfos", "getFeatureInfo"),
                            ("bonus", "getNumBonusInfos", "getBonusInfo"),
                            ("improvement", "getNumImprovementInfos", "getImprovementInfo"),
                            ("route", "getNumRouteInfos", "getRouteInfo")):
        lines += [
            "n = []",
            "for i in range(gc.%s()):" % num,
            "    n.append(gc.%s(i).getType())" % info,
            "print('tbl %s ' + ','.join(n))" % name,
        ]
    return "\n".join(lines) + "\n"


def build_request(lo: int, hi: int) -> str:
    """The in-game code that prints one ``mrow Y LAT CELLS`` line for each row y in lo..hi-1.

    CELLS is the row's plots left to right, each as nine comma-separated integers (``FIELDS`` order), consecutive equal
    plots folded as ``cell*count`` and joined with ``;``. Python 2.4 syntax (no conditional expression, ``with`` or
    ``as``), and read only: only get*/is* calls, no import, ``append`` on lists made here.
    """
    lines = [
        "m = gc.getMap()",
        "W = m.getGridWidth()",
        "for y in range(%d, %d):" % (int(lo), int(hi)),
        "    cells = []",
        "    prev = ''",
        "    n = 0",
        "    for x in range(W):",
        "        p = m.plot(x, y)",
        "        k = p.getPlotType()",
        "        pt = 3",
        "        if k == PlotTypes.PLOT_PEAK:",
        "            pt = 0",
        "        elif k == PlotTypes.PLOT_HILLS:",
        "            pt = 1",
        "        elif k == PlotTypes.PLOT_LAND:",
        "            pt = 2",
        "        rv = 0",
        "        if p.isNOfRiver():",
        "            rv = rv + 1",
        "        if p.isWOfRiver():",
        "            rv = rv + 2",
        "        st = 0",
        "        if p.isStartingPlot():",
        "            st = 1",
        "        c = '%d,%d,%d,%d,%d,%d,%d,%d,%d' % (pt, p.getTerrainType(), p.getFeatureType(), p.getBonusType(-1), rv, "
        "p.getImprovementType(), p.getRouteType(), p.getOwner(), st)",
        "        if c == prev:",
        "            n = n + 1",
        "        else:",
        "            if n > 0:",
        "                cells.append('%s*%d' % (prev, n))",
        "            prev = c",
        "            n = 1",
        "    cells.append('%s*%d' % (prev, n))",
        "    print('mrow %d %d %s' % (y, m.plot(0, y).getLatitude(), ';'.join(cells)))",
    ]
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------------------------------------ reading the replies

_ROW_RE = re.compile(r"^mrow (-?\d+) (-?\d+) (\S+)$", re.M)
_TBL_RE = re.compile(r"^tbl (\w+) (\S*)$", re.M)
_CELL_RE = re.compile(r"^(-?\d+(?:,-?\d+){8})\*(\d+)$")


def parse_tables(output: str) -> dict[str, list[str]]:
    """The name tables of the tables request, plus the fixed plot table. A table the reply lacks is an error."""
    got = {name: [x for x in text.split(",") if x] for name, text in _TBL_RE.findall(output)}
    missing = [t for t in TABLE_FIELDS if t not in got]
    if missing:
        raise CensusError(f"the game did not return the info table(s) {', '.join(missing)}", rc.EXIT_REPL)
    return {"plot": list(PLOT_TABLE), **{t: got[t] for t in TABLE_FIELDS}}


def parse_rows(output: str, width: int) -> dict[int, tuple[int, list[list[int]]]]:
    """``{y: (latitude, cells)}`` for every well-formed ``mrow`` line of one reply. A line that does not expand to exactly
    ``width`` plots of nine integers (a cut-off reply) is left out, so the caller sees the row missing and asks again."""
    rows: dict[int, tuple[int, list[list[int]]]] = {}
    for m in _ROW_RE.finditer(output):
        cells: list[list[int]] = []
        for part in m.group(3).split(";"):
            c = _CELL_RE.match(part)
            if c is None:
                cells = []
                break
            cell = [int(v) for v in c.group(1).split(",")]
            cells.extend([cell] * int(c.group(2)))
            if len(cells) > width:
                break
        if len(cells) == width:
            rows[int(m.group(1))] = (int(m.group(2)), [list(c) for c in cells])
    return rows


# ------------------------------------------------------------------------------------------------ taking a dump

def take_dump(repl, *, label: str, seed: int | None, timeout: float, budget: float, rows_per_request: int,
              clock: Callable[[], float] = time.monotonic) -> tuple[dict[str, Any], dict[str, Any]]:
    """Read the loaded game and build ``(dump, timings)``. Refuses (CensusError, EXIT_REPL) when no game answers.

    A request the game refuses or answers short (the in-game budget ran out) is asked again with half the rows, down to
    one row; a row that fails alone is an error. ``timings`` records every request (the rows asked, the seconds it took,
    the bytes of reply, whether it was kept), the halvings and the totals: the figures of spike S9. ``clock`` is
    injectable; the dump itself never holds a time."""
    t_start = clock()
    t0 = clock()
    rc_, out, err = repl.request(repl.identify_code() + rc.HEADER_EXTRA, timeout=timeout, budget=budget)
    head = rc.parse_header(out)
    if rc_ != 0 or "grid_w" not in head or "grid_h" not in head:
        raise CensusError("AgentRepl is not answering from a loaded game (civ4-test repl status; the game must be at a "
                          f"map). civ4dbg exit {rc_}: {(err or out).strip()[:200]}", rc.EXIT_REPL)
    width, height = int(head["grid_w"]), int(head["grid_h"])
    if width <= 0 or height <= 0:
        raise CensusError(f"the game reports a map of {width} x {height}", rc.EXIT_REPL)
    rc_, out, err = repl.request(build_tables_request(), timeout=timeout, budget=budget)
    if rc_ != 0:
        raise CensusError(f"the game did not return the info tables (civ4dbg exit {rc_}): {(err or out).strip()[:200]}",
                          rc.EXIT_REPL)
    tables = parse_tables(out)
    header_seconds = clock() - t0

    got: dict[int, tuple[int, list[list[int]]]] = {}
    requests: list[dict[str, Any]] = []
    halvings = 0
    step = initial_step = max(1, min(rows_per_request, height))
    lo = 0
    while lo < height:
        hi = min(height, lo + step)
        t1 = clock()
        rc_, out, err = repl.request(build_request(lo, hi), timeout=timeout, budget=budget)
        seconds = clock() - t1
        rows = parse_rows(out, width) if rc_ == 0 else {}
        kept = rc_ == 0 and set(rows) >= set(range(lo, hi))
        requests.append({"lo": lo, "hi": hi, "rows": hi - lo, "seconds": round(seconds, 4), "reply_bytes": len(out),
                         "kept": kept, "exit": rc_})
        if kept:
            for y in range(lo, hi):
                got[y] = rows[y]
            lo = hi
            continue
        if step > 1 and rc_ != common.RAISED:  # too slow for the in-game budget, or a partial reply: ask for fewer rows
            step = max(1, step // 2)
            halvings += 1
            continue
        raise CensusError(f"row {lo}: the game did not return the row (civ4dbg exit {rc_}): {(err or out).strip()[-300:]}",
                          rc.EXIT_REPL)
    doc: dict[str, Any] = {
        "schema": SCHEMA, "version": SCHEMA_VERSION, "label": label,
        "mapscript": head.get("mapscript"), "mod_era": head.get("mod_era"), "buildings": head.get("buildings"),
        "grid": {"w": width, "h": height},
        "wrap": {"x": _flag(head.get("wrap_x")), "y": _flag(head.get("wrap_y"))},
        "seed": {"value": seed, "source": "declared" if seed is not None else "unreadable"},
        "tables": tables, "fields": list(FIELDS),
        "row_lat": [got[y][0] for y in range(height)],
        "rows": [got[y][1] for y in range(height)],
    }
    total = clock() - t_start
    kept_s = [r["seconds"] for r in requests if r["kept"]]
    timings: dict[str, Any] = {
        "schema": TIMINGS_SCHEMA, "version": 1, "label": label, "grid": {"w": width, "h": height},
        "plots": width * height, "initial_rows_per_request": initial_step, "final_rows_per_request": step,
        "halvings": halvings, "requests_total": len(requests), "requests_kept": len(kept_s),
        "header_seconds": round(header_seconds, 4), "total_seconds": round(total, 4),
        "rows_seconds": round(sum(r["seconds"] for r in requests), 4),
        "seconds_per_row": round(sum(r["seconds"] for r in requests) / height, 4),
        "max_request_seconds": round(max(r["seconds"] for r in requests), 4),
        "reply_bytes_total": sum(r["reply_bytes"] for r in requests if r["kept"]),
        "in_game_budget_seconds": budget, "requests": requests,
    }
    return doc, timings


def _flag(value: object) -> bool | None:
    return None if value is None else bool(value)


def timings_report(t: dict[str, Any]) -> str:
    """The lines ``mapdump`` prints: what spike S9 measures (time per row, total, halvings), for one dump."""
    g = t["grid"]
    return "\n".join([
        f"mapdump timing: {g['w']} x {g['h']} ({t['plots']} plots), {t['requests_total']} requests ({t['requests_kept']} kept)",
        f"  total {t['total_seconds']:.2f} s (header and tables {t['header_seconds']:.2f} s, rows {t['rows_seconds']:.2f} s)",
        f"  {t['seconds_per_row']:.3f} s per row, slowest request {t['max_request_seconds']:.2f} s "
        f"(in-game budget {t['in_game_budget_seconds']:g} s)",
        f"  rows per request: asked {t['initial_rows_per_request']}, ended at {t['final_rows_per_request']}, "
        f"halvings {t['halvings']}; reply bytes kept {t['reply_bytes_total']}",
    ])


# ------------------------------------------------------------------------------------------------ files

def dump_text(doc: dict[str, Any]) -> str:
    """The dump as text: keys sorted, no spaces, the rows one line each. The same dump gives the same text."""
    enc = json.JSONEncoder(sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    parts: list[str] = []
    for key in sorted(doc):
        if key == "rows":
            body = "[\n" + ",\n".join(enc.encode(r) for r in doc["rows"]) + "\n]"
        else:
            body = enc.encode(doc[key])
        parts.append(f'{json.dumps(key)}:{body}')
    return "{" + ",\n".join(parts) + "}\n"


def write_dump(doc: dict[str, Any], path) -> None:
    rc.publish_new(path, dump_text(doc).encode("ascii"), "map dump")


def timings_path(path):
    return path.with_suffix(".timings.json")


def write_timings(timings: dict[str, Any], path) -> None:
    rc.publish_new(timings_path(path), (json.dumps(timings, indent=1, sort_keys=True) + "\n").encode("utf-8"), "timings file")


def load_dump(path: str | os.PathLike[str]) -> dict[str, Any]:
    """A dump file, checked for the schema, the version and the shape (every row ``w`` cells of ``len(fields)`` integers);
    CensusError (exit 2) otherwise."""
    try:
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
    except (OSError, ValueError) as exc:
        raise CensusError(f"{path}: unreadable ({exc})", rc.UNREADABLE) from exc
    if not isinstance(doc, dict) or doc.get("schema") != SCHEMA:
        raise CensusError(f"{path}: not a {SCHEMA} file (schema {doc.get('schema') if isinstance(doc, dict) else None!r})",
                          rc.UNREADABLE)
    if doc.get("version") != SCHEMA_VERSION:
        raise CensusError(f"{path}: schema version {doc.get('version')!r}, this tool reads {SCHEMA_VERSION}", rc.UNREADABLE)
    grid, rows, tables, fields = doc.get("grid"), doc.get("rows"), doc.get("tables"), doc.get("fields")
    try:
        w, h = int(grid["w"]), int(grid["h"])
        ok = (fields == list(FIELDS) and isinstance(tables, dict) and all(isinstance(tables.get(k), list) for k in ("plot", *TABLE_FIELDS))
              and isinstance(rows, list) and len(rows) == h == len(doc["row_lat"]) and w > 0 and h > 0
              and all(isinstance(v, (int, float)) for v in doc["row_lat"])
              and isinstance(doc["wrap"], dict) and isinstance(doc["seed"], dict)
              and all(isinstance(r, list) and len(r) == w and all(isinstance(c, list) and len(c) == len(FIELDS)
                                                                  and all(isinstance(v, int) for v in c) for c in r) for r in rows))
    except (TypeError, KeyError, ValueError):
        ok = False
    if not ok:
        raise CensusError(f"{path}: malformed (grid, tables, fields or rows)", rc.UNREADABLE)
    return doc


def field_index(name: str) -> int:
    return FIELDS.index(name)


def name_of(doc: dict[str, Any], field: str, value: int) -> str | None:
    """The table name a cell value stands for (``None`` for -1 or an index the table lacks); raw fields give their number."""
    if field in doc["tables"]:
        table = doc["tables"][field]
        return table[value] if 0 <= value < len(table) else None
    return str(value)


if __name__ == "__main__":  # pragma: no cover - the entry point is map_tools.py
    sys.exit("run map_tools.py (or `civ4-test spike mapdump`)")

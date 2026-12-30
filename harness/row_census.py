"""Per-row latitude and climate census of a loaded game, and the comparison of two censuses (check 1 of the latitude session).

Standard library only. Two subcommands (``main(argv)`` returns the exit code; ``civ4-test spike row-census`` and
``row-compare`` are wired to ``census`` and ``compare``) and one helper:

``census --out FILE [--name LABEL] [--seed N] [--bonuses] [--repl-timeout S] ...``
    Reads the loaded game through AgentRepl, READ-ONLY (every request passes civ4-debug-tools' ``check_readonly``; the tool
    never asks for write mode). For each map row: the latitude the game reports (``CyPlot.getLatitude``, at the first
    plot, the middle plot and the row's extremes), the derived climate zone, and the terrain, feature, plot-type (and with
    ``--bonuses`` bonus) counts. Also the map size, the wrap flags, the map script and the mod identity.
``compare A B [--ignore CLASS,...] [--ignore-name NAME,...] [--count-tolerance N] [--latitude-only] [--rows LO..HI]``
    Exit 0 equal, 1 diverged (a per-row diff is printed), 2 a file is unreadable, has a schema mismatch or the options are
    wrong.
``probe-log LOG --out FILE``
    Builds a latitude-only census from the ``[LatitudeRowsProbe] row Y lat L`` lines of a PythonDbg.log (stock BTS has no
    AgentRepl), so it can be compared with ``compare --latitude-only``.

THE CLIMATE ZONE IS DERIVED, NOT READ. The game's own zone is not readable from Python: the C2C DLL exposes only
``CyMap.setClimateZone`` and there is no getter. ``zone_derived`` is therefore a label computed here from the reported
latitude with the thresholds the climate pass uses: polar when latitude > 66.5, tropical when < 23.5, else temperate.
Limit: it proves the two games feed the same latitudes to the same rule, not that the DLL applied the same zone. What the
zone DID is observable, so the per-row terrain counts (the polar and tropical water terrains among them) and feature counts
(ice) are recorded and compared; those are the evidence of the zone's effect.

Seed: the map seed is not readable (the RNG getters are refused by the read-only checker, rightly: reading them advances the
game's RNG). ``--seed N`` records the seed the caller forced (for example ``C2C_CENSUS_RNG_SEED``) as ``declared``; without
it the file says ``unreadable``.

Output goes under the driver's output root unless ``--out`` is absolute; it is never written inside a git work tree and
never replaces a file. The in-game request is Python 2.4 syntax (the game's Python); tests lint it with check_py24.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import pathlib
import re
import sys
import time
import uuid
from collections.abc import Callable
from typing import Any

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))  # python3 -I does not add the script folder

import common  # noqa: E402
import config  # noqa: E402

SCHEMA = "civ4-row-census"
SCHEMA_VERSION = 1
POLAR_ABOVE = 66.5
TROPICAL_BELOW = 23.5
ZONE_SOURCE = ("derived from getLatitude by the climate pass's thresholds (polar > 66.5, tropical < 23.5); the game's "
               "own zone is not readable from Python (CyMap has setClimateZone only)")

EXIT_OK, EXIT_DIVERGED, EXIT_USAGE = 0, 1, 2
EXIT_IO, EXIT_REPL = 5, 12  # the driver's codes (harness/common.py, spike.py) for a file error and "AgentRepl not answering"
UNREADABLE = 2  # compare: a file is unreadable or has a schema mismatch (same value as EXIT_USAGE by contract)

CLASSES = ("latitude", "zone", "terrain", "feature", "bonus", "plot", "wrap", "seed")
COUNT_CLASSES = ("terrain", "feature", "bonus")
PLOT_KEYS = ("peak", "hills", "land", "ocean")
LAT_FIELDS = ("lat", "lat_mid", "lat_min", "lat_max")


class CensusError(Exception):
    """A census that cannot be made or read; ``code`` is the exit code."""

    def __init__(self, message: str, code: int = EXIT_USAGE):
        super().__init__(message)
        self.code = code


def derive_zone(lat: float) -> str:
    """The zone label for a latitude: ``polar`` above 66.5, ``tropical`` below 23.5, else ``temperate``."""
    if lat > POLAR_ABOVE:
        return "polar"
    if lat < TROPICAL_BELOW:
        return "tropical"
    return "temperate"


# ------------------------------------------------------------------------------------------------ the in-game request

HEADER_EXTRA = ("print('wrap_x=%d' % m.isWrapX())\nprint('wrap_y=%d' % m.isWrapY())\n")


def build_request(lo: int, hi: int, bonuses: bool = False) -> str:
    """The in-game code that prints one ``row ...`` line for each row y in lo..hi-1.

    Python 2.4 syntax, and read only: only get*/is* calls, no import, item assignment only on dicts made here.
    Terrain, feature and bonus type names come from the game's own info tables, so no id is assumed.
    """
    lines = [
        "m = gc.getMap()",
        "W = m.getGridWidth()",
        "tn = []",
        "for i in range(gc.getNumTerrainInfos()):",
        "    tn.append(gc.getTerrainInfo(i).getType())",
        "fn = []",
        "for i in range(gc.getNumFeatureInfos()):",
        "    fn.append(gc.getFeatureInfo(i).getType())",
    ]
    if bonuses:
        lines += ["bn = []", "for i in range(gc.getNumBonusInfos()):", "    bn.append(gc.getBonusInfo(i).getType())"]
    lines += [
        "for y in range(%d, %d):" % (int(lo), int(hi)),
        "    t = {}",
        "    f = {}",
        "    b = {}",
        "    pk = 0",
        "    hl = 0",
        "    ld = 0",
        "    oc = 0",
        "    wt = 0",
        "    lmin = 1000",
        "    lmax = -1",
        "    for x in range(W):",
        "        p = m.plot(x, y)",
        "        a = p.getLatitude()",
        "        if a < lmin:",
        "            lmin = a",
        "        if a > lmax:",
        "            lmax = a",
        "        k = p.getTerrainType()",
        "        t[k] = t.get(k, 0) + 1",
        "        k = p.getFeatureType()",
        "        if k >= 0:",
        "            f[k] = f.get(k, 0) + 1",
    ]
    if bonuses:
        lines += ["        k = p.getBonusType(-1)", "        if k >= 0:", "            b[k] = b.get(k, 0) + 1"]
    lines += [
        "        if p.isWater():",
        "            wt = wt + 1",
        "        k = p.getPlotType()",
        "        if k == PlotTypes.PLOT_PEAK:",
        "            pk = pk + 1",
        "        elif k == PlotTypes.PLOT_HILLS:",
        "            hl = hl + 1",
        "        elif k == PlotTypes.PLOT_LAND:",
        "            ld = ld + 1",
        "        elif k == PlotTypes.PLOT_OCEAN:",
        "            oc = oc + 1",
        "    ts = []",
        "    for k in sorted(t.keys()):",
        "        ts.append('%s=%d' % (tn[k], t[k]))",
        "    fs = []",
        "    for k in sorted(f.keys()):",
        "        fs.append('%s=%d' % (fn[k], f[k]))",
    ]
    if bonuses:
        lines += ["    bs = []", "    for k in sorted(b.keys()):", "        bs.append('%s=%d' % (bn[k], b[k]))"]
    tail = "'row %d %d %d t:%s f:%s p:%d,%d,%d,%d,%d l:%d,%d' % (y, m.plot(0, y).getLatitude(), " \
           "m.plot(W // 2, y).getLatitude(), ','.join(ts), ','.join(fs), pk, hl, ld, oc, wt, lmin, lmax)"
    if bonuses:
        tail = "'row %d %d %d t:%s f:%s p:%d,%d,%d,%d,%d l:%d,%d b:%s' % (y, m.plot(0, y).getLatitude(), " \
               "m.plot(W // 2, y).getLatitude(), ','.join(ts), ','.join(fs), pk, hl, ld, oc, wt, lmin, lmax, " \
               "','.join(bs))"
    lines.append("    print(" + tail + ")")
    return "\n".join(lines) + "\n"


_ROW_RE = re.compile(r"^row (-?\d+) (-?\d+) (-?\d+) t:(\S*) f:(\S*) p:(\d+),(\d+),(\d+),(\d+),(\d+) l:(-?\d+),(-?\d+)"
                     r"(?: b:(\S*))?$", re.M)


def _counts(text: str) -> dict[str, int]:
    out: dict[str, int] = {}
    for item in filter(None, text.split(",")):
        name, _eq, num = item.rpartition("=")
        if not name or not num.isdigit():
            raise CensusError(f"malformed count {item!r} in a row line", EXIT_IO)
        out[name] = int(num)
    return out


def parse_rows(output: str, with_bonus: bool = False) -> dict[int, dict[str, Any]]:
    """The row records of one request's output, by y. Lines that are not ``row`` lines are ignored."""
    rows: dict[int, dict[str, Any]] = {}
    for m in _ROW_RE.finditer(output):
        y, lat0, latm = int(m.group(1)), int(m.group(2)), int(m.group(3))
        pk, hl, ld, oc, wt = (int(m.group(i)) for i in range(6, 11))
        row: dict[str, Any] = {
            "y": y, "lat": lat0, "lat_mid": latm, "lat_min": int(m.group(11)), "lat_max": int(m.group(12)),
            "zone_derived": derive_zone(lat0), "terrain": _counts(m.group(4)), "feature": _counts(m.group(5)),
            "plot": {"peak": pk, "hills": hl, "land": ld, "ocean": oc}, "water": wt,
        }
        if with_bonus:
            if m.group(13) is None:
                raise CensusError(f"row {y} has no bonus field", EXIT_IO)
            row["bonus"] = _counts(m.group(13))
        rows[y] = row
    return rows


def parse_header(output: str) -> dict[str, Any]:
    """The ``key=value`` lines of the identity request (the same shape Repl.identify reads), plus the wrap flags."""
    got: dict[str, Any] = {}
    for key, value in re.findall(r"^(\w+)=(.*)$", output, re.M):
        got[key] = int(value) if re.fullmatch(r"-?\d+", value) else value.strip()
    return got


# ------------------------------------------------------------------------------------------------ taking a census

def make_repl(args: argparse.Namespace):
    """The driver's AgentRepl client (spike.Repl) for the installed mod. Imported here, not at load: spike is the driver
    that wires this module in, and the two must not import each other at load."""
    import repl_client

    return repl_client.make_repl(args)


def _ask(repl, code: str, timeout: float, budget: float) -> tuple[int, str, str]:
    return repl.request(code, timeout=timeout, budget=budget)


def take_census(repl, *, label: str, seed: int | None, bonuses: bool, timeout: float, budget: float,
                rows_per_request: int, clock: Callable[[], float] = time.time) -> dict[str, Any]:
    """Read the loaded game and build the census record. Refuses (CensusError, EXIT_REPL) when no game answers.
    A request that exceeds the in-game execution budget is retried with half the rows, down to one row."""
    from_game = repl.identify_code() + HEADER_EXTRA
    rc, out, err = _ask(repl, from_game, timeout, budget)
    head = parse_header(out)
    if rc != 0 or "grid_w" not in head or "grid_h" not in head:
        raise CensusError("AgentRepl is not answering from a loaded game (civ4-test repl status; the game must be at a "
                          f"map). civ4dbg exit {rc}: {(err or out).strip()[:200]}", EXIT_REPL)
    width, height = int(head["grid_w"]), int(head["grid_h"])
    if width <= 0 or height <= 0:
        raise CensusError(f"the game reports a map of {width} x {height}", EXIT_REPL)
    rows: dict[int, dict[str, Any]] = {}
    step = max(1, min(rows_per_request, height))
    lo = 0
    while lo < height:
        hi = min(height, lo + step)
        rc, out, err = _ask(repl, build_request(lo, hi, bonuses), timeout, budget)
        got = parse_rows(out, bonuses) if rc == 0 else {}
        if rc == 0 and set(got) == set(range(lo, hi)):
            rows.update(got)
            lo = hi
            continue
        if step > 1:  # too slow for the in-game budget, or a partial reply: ask for fewer rows
            step = max(1, step // 2)
            continue
        raise CensusError(f"row {lo}: the game did not return the row (civ4dbg exit {rc}): {(err or out).strip()[:200]}",
                          EXIT_REPL)
    doc: dict[str, Any] = {
        "schema": SCHEMA, "version": SCHEMA_VERSION, "label": label,
        "taken_at": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(clock())),
        "mapscript": head.get("mapscript"), "mod_era": head.get("mod_era"),
        "grid": {"w": width, "h": height},
        "wrap": {"x": _flag(head.get("wrap_x")), "y": _flag(head.get("wrap_y"))},
        "seed": {"value": seed, "source": "declared" if seed is not None else "unreadable"},
        "zone": {"source": ZONE_SOURCE, "polar_above": POLAR_ABOVE, "tropical_below": TROPICAL_BELOW},
        "bonuses_recorded": bool(bonuses),
        "rows": [rows[y] for y in range(height)],
    }
    return doc


def _flag(value: object) -> bool | None:
    return None if value is None else bool(value)


# ------------------------------------------------------------------------------------------------ the stock probe's log

_PROBE_ROW_RE = re.compile(r"\[LatitudeRowsProbe\] row (\d+) lat (-?\d+)\s*$", re.M)
_PROBE_HAS_RE = re.compile(r"\[LatitudeRowsProbe\] beforeInit has=(\w+)\s*$", re.M)


def census_from_probe_log(text: str, label: str) -> dict[str, Any]:
    """A latitude-only census from a PythonDbg.log holding the probe's ``row Y lat L`` lines (the last generation in the
    log wins when it holds several). No terrain, feature or plot data: ``compare`` skips a class a row does not carry."""
    found: dict[int, int] = {}
    for m in _PROBE_ROW_RE.finditer(text):
        y, lat = int(m.group(1)), int(m.group(2))
        if y in found:  # a second generation starts again at a row already seen
            found = {}
        found[y] = lat
    if not found:
        raise CensusError("no '[LatitudeRowsProbe] row Y lat L' line in the log", EXIT_IO)
    height = max(found) + 1
    if set(found) != set(range(height)):
        raise CensusError("the probe's row lines are not a contiguous run from row 0", EXIT_IO)
    has = _PROBE_HAS_RE.findall(text)
    return {
        "schema": SCHEMA, "version": SCHEMA_VERSION, "label": label, "taken_at": None, "mapscript": "LatitudeRowsProbe",
        "mod_era": None, "grid": {"w": None, "h": height}, "wrap": {"x": None, "y": None},
        "seed": {"value": None, "source": "unreadable"},
        "zone": {"source": ZONE_SOURCE, "polar_above": POLAR_ABOVE, "tropical_below": TROPICAL_BELOW},
        "bonuses_recorded": False, "before_init_has": has[-1] if has else None,
        "rows": [{"y": y, "lat": found[y], "zone_derived": derive_zone(found[y])} for y in range(height)],
    }


# ------------------------------------------------------------------------------------------------ files

def output_path(out: str, work: str | None, folder: str = "row-census", what: str = "census") -> pathlib.Path:
    """``out`` as given when absolute, else under ``<output root>/<folder>/`` (``row-census``, or the folder a sibling tool
    such as the map dump names). Never inside a git work tree."""
    p = pathlib.Path(out)
    if not p.is_absolute():
        if ".." in p.parts:   # a relative name stays under the output root's folder; an absolute one is the caller's choice
            raise CensusError(f"{out}: a relative --out may not climb out of <output root>/{folder}/ (use an absolute path)", EXIT_USAGE)
        p = config.work_dir(work) / folder / p
    repo = config.inside_git_work_tree(p.parent if p.parent.exists() else p.parent.parent)
    if repo is not None:
        raise CensusError(f"{p} is inside the git work tree {repo}: {what} output is never committed", EXIT_USAGE)
    return p


def write_census(doc: dict[str, Any], path: pathlib.Path) -> None:
    """Publish the census JSON under ``path`` (``publish_new``: whole content or nothing, never over an existing file)."""
    def write(fh: Any) -> None:  # streams the JSON as text, as it always has
        text = io.TextIOWrapper(fh, encoding="utf-8")
        json.dump(doc, text, indent=1, sort_keys=True)
        text.write("\n")
        text.flush()
        text.detach()  # the binary file stays open for the fsync

    publish_new(path, write, "census")


def publish_new(path: pathlib.Path, data: bytes | Callable[[Any], None], what: str = "census") -> None:
    """Write ``data`` (bytes, or a function that writes to the open binary file) to a temporary sibling, fsync it, then
    publish it under ``path`` with ``os.link``.

    The same pattern as ``common.atomic_write`` (temp file in the same folder, fsync, rename), with one difference that
    keeps the no-overwrite rule: ``atomic_write`` replaces an existing file, this never does. ``os.link`` makes the
    name appear with the whole content or not at all, and fails with EEXIST when the name is taken. The temporary file
    is removed on every path, so a failure mid-write leaves nothing at ``path`` and nothing beside it. Shared with the
    map dump, render and diff (``map_tools.py``), which write new files the same way.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)  # 0o666 so the umask applies, as open() does
    except OSError as exc:
        raise CensusError(f"cannot write {path}: {exc}", EXIT_IO) from exc
    try:
        with os.fdopen(fd, "wb") as fh:
            if callable(data):
                data(fh)
            else:
                fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.link(tmp, path)
    except FileExistsError:
        raise CensusError(f"{path} exists; a {what} is never overwritten (name another file)", EXIT_USAGE) from None
    except OSError as exc:
        raise CensusError(f"cannot write {path}: {exc}", EXIT_IO) from exc
    finally:
        try:
            tmp.unlink()
        except FileNotFoundError:
            pass
        except OSError:
            pass  # the temporary name is left only if the folder itself refuses the removal; nothing is at ``path``


def load_census(path: str | os.PathLike[str]) -> dict[str, Any]:
    """A census file, checked for the schema name and version; CensusError (UNREADABLE) otherwise."""
    try:
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
    except (OSError, ValueError) as exc:
        raise CensusError(f"{path}: unreadable ({exc})", UNREADABLE) from exc
    if not isinstance(doc, dict) or doc.get("schema") != SCHEMA:
        raise CensusError(f"{path}: not a {SCHEMA} file (schema {doc.get('schema') if isinstance(doc, dict) else None!r})",
                          UNREADABLE)
    if doc.get("version") != SCHEMA_VERSION:
        raise CensusError(f"{path}: schema version {doc.get('version')!r}, this tool reads {SCHEMA_VERSION}", UNREADABLE)
    rows, grid = doc.get("rows"), doc.get("grid")
    if (not isinstance(rows, list) or not isinstance(grid, dict)
            or not all(isinstance(r, dict) and isinstance(r.get("y"), int) for r in rows)):
        raise CensusError(f"{path}: malformed (rows or grid)", UNREADABLE)
    return doc


# ------------------------------------------------------------------------------------------------ comparing

class Tolerance:
    """What a comparison lets through: whole classes, single names, and a count slack. Declared, and printed."""

    def __init__(self, ignore_classes: set[str] | None = None, ignore_names: set[str] | None = None,
                 count_tolerance: int = 0, only: set[str] | None = None):
        self.ignore_classes = set(ignore_classes or ())
        self.ignore_names = set(ignore_names or ())
        self.count_tolerance = count_tolerance
        self.only = only  # when set, only these classes are compared (the grid size always is)

    def compares(self, cls: str) -> bool:
        return cls not in self.ignore_classes and (self.only is None or cls in self.only)

    def describe(self) -> str:
        parts = []
        if self.only is not None:
            parts.append("only " + ",".join(sorted(self.only)))
        if self.ignore_classes:
            parts.append("ignore classes " + ",".join(sorted(self.ignore_classes)))
        if self.ignore_names:
            parts.append("ignore names " + ",".join(sorted(self.ignore_names)))
        if self.count_tolerance:
            parts.append(f"count tolerance {self.count_tolerance}")
        return "; ".join(parts) or "none (exact)"


def _count_diff(a: dict[str, int], b: dict[str, int], tol: Tolerance) -> list[str]:
    out = []
    for name in sorted(set(a) | set(b)):
        if name in tol.ignore_names:
            continue
        va, vb = a.get(name, 0), b.get(name, 0)
        if abs(va - vb) > tol.count_tolerance:
            out.append(f"{name} {va} != {vb}")
    return out


def row_divergences(ra: dict[str, Any], rb: dict[str, Any], tol: Tolerance) -> dict[str, list[str]]:
    """The divergences of one row, by class. A field a row of either side does not carry is not compared."""
    out: dict[str, list[str]] = {}
    if tol.compares("latitude"):
        d = [f"{k} {ra[k]} != {rb[k]}" for k in LAT_FIELDS if k in ra and k in rb and ra[k] != rb[k]]
        if d:
            out["latitude"] = d
    if tol.compares("zone") and "zone_derived" in ra and "zone_derived" in rb and ra["zone_derived"] != rb["zone_derived"]:
        out["zone"] = [f"zone {ra['zone_derived']} != {rb['zone_derived']}"]
    for cls in COUNT_CLASSES:
        if tol.compares(cls) and isinstance(ra.get(cls), dict) and isinstance(rb.get(cls), dict):
            d = _count_diff(ra[cls], rb[cls], tol)
            if d:
                out[cls] = d
    if tol.compares("plot") and isinstance(ra.get("plot"), dict) and isinstance(rb.get("plot"), dict):
        d = _count_diff(ra["plot"], rb["plot"], tol)
        if "water" in ra and "water" in rb and abs(ra["water"] - rb["water"]) > tol.count_tolerance:
            d.append(f"water {ra['water']} != {rb['water']}")
        if d:
            out["plot"] = d
    return out


def compare_docs(a: dict[str, Any], b: dict[str, Any], tol: Tolerance,
                 rows: tuple[int, int] | None = None) -> tuple[list[str], dict[str, list[int]], list[tuple[int, str, list[str]]]]:
    """(header divergences, rows by divergent class, per-row diffs as (y, class, details)). Nothing is equal when
    any list is non-empty."""
    header: list[str] = []
    ga, gb = a.get("grid", {}), b.get("grid", {})
    for k in ("w", "h"):
        if ga.get(k) is not None and gb.get(k) is not None and ga[k] != gb[k]:
            header.append(f"grid {k}: {ga[k]} != {gb[k]}")
    if tol.compares("wrap"):
        for k in ("x", "y"):
            wa, wb = a.get("wrap", {}).get(k), b.get("wrap", {}).get(k)
            if wa is not None and wb is not None and wa != wb:
                header.append(f"wrap {k}: {wa} != {wb}")
    if tol.compares("seed"):
        sa, sb = a.get("seed", {}).get("value"), b.get("seed", {}).get("value")
        if sa is not None and sb is not None and sa != sb:
            header.append(f"seed: {sa} != {sb}")
    ra = {r["y"]: r for r in a["rows"]}
    rb = {r["y"]: r for r in b["rows"]}
    by_class: dict[str, list[int]] = {}
    diffs: list[tuple[int, str, list[str]]] = []
    for y in sorted(set(ra) | set(rb)):
        if rows is not None and not rows[0] <= y <= rows[1]:
            continue
        if y not in ra or y not in rb:
            by_class.setdefault("rows", []).append(y)
            diffs.append((y, "rows", ["row present in only one file"]))
            continue
        for cls, det in row_divergences(ra[y], rb[y], tol).items():
            by_class.setdefault(cls, []).append(y)
            diffs.append((y, cls, det))
    return header, by_class, diffs


ROW_CLASS_FIELDS = {"latitude": "lat", "zone": "zone_derived", "terrain": "terrain", "feature": "feature",
                    "bonus": "bonus", "plot": "plot"}


def _both_carry(a: dict[str, Any], b: dict[str, Any], field: str) -> bool:
    """True when some row of each file has `field`: otherwise `compare` has nothing of that class to compare."""
    return all(any(field in r for r in doc["rows"]) for doc in (a, b))


def _parse_rows_range(text: str) -> tuple[int, int]:
    m = re.fullmatch(r"(\d+)\.\.(\d+)", text)
    if not m or int(m.group(1)) > int(m.group(2)):
        raise CensusError(f"--rows wants LO..HI with LO <= HI, got {text!r}", EXIT_USAGE)
    return int(m.group(1)), int(m.group(2))


def _csv(text: str | None) -> set[str]:
    return {x.strip() for x in (text or "").split(",") if x.strip()}


def run_compare(args: argparse.Namespace, out=None) -> int:
    out = out or sys.stdout
    ignore = _csv(args.ignore)
    unknown = ignore - set(CLASSES)
    if unknown:
        raise CensusError(f"--ignore: unknown class {', '.join(sorted(unknown))} (classes: {', '.join(CLASSES)})", EXIT_USAGE)
    if args.count_tolerance < 0:
        raise CensusError("--count-tolerance must be >= 0", EXIT_USAGE)
    rows = _parse_rows_range(args.rows) if args.rows else None
    a, b = load_census(args.a), load_census(args.b)
    tol = Tolerance(ignore, _csv(args.ignore_name), args.count_tolerance, {"latitude"} if args.latitude_only else None)
    header, by_class, diffs = compare_docs(a, b, tol, rows)
    print(f"row-compare A={args.a} (label {a.get('label')!r}) B={args.b} (label {b.get('label')!r})", file=out)
    print(f"tolerance: {tol.describe()}" + (f"; rows {rows[0]}..{rows[1]}" if rows else ""), file=out)
    skipped = [cls for cls in ROW_CLASS_FIELDS if tol.compares(cls) and not _both_carry(a, b, ROW_CLASS_FIELDS[cls])]
    if skipped:  # an EQUAL that rests on fewer classes than the caller may think is said so
        print(f"not compared (a file does not carry it): {', '.join(skipped)}", file=out)
    for h in header:
        print(f"DIVERGED header: {h}", file=out)
    for cls in (*CLASSES, "rows"):
        if cls in by_class:
            ys = by_class[cls]
            print(f"DIVERGED {cls}: {len(ys)} row(s), first y={ys[0]}", file=out)
    limit = args.max_diff_rows
    for n, (y, cls, det) in enumerate(diffs):
        if limit and n >= limit:
            print(f"... {len(diffs) - n} more divergent (row, class) entries; --max-diff-rows 0 shows all", file=out)
            break
        print(f"  row {y} {cls}: " + "; ".join(det), file=out)
    if header or diffs:
        print("RESULT: DIVERGED", file=out)
        return EXIT_DIVERGED
    print(f"RESULT: EQUAL ({len(a['rows'])} and {len(b['rows'])} rows)", file=out)
    return EXIT_OK


# ------------------------------------------------------------------------------------------------ command line

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="row_census", description="Per-row latitude and climate census (read only).")
    sub = p.add_subparsers(dest="command", required=True)
    c = sub.add_parser("census", help="read the loaded game through AgentRepl (read only) and write a census JSON")
    c.add_argument("--out", required=True, help="output file (relative: under <output root>/row-census/; never overwritten)")
    c.add_argument("--name", default="", help="a label recorded in the file")
    c.add_argument("--seed", type=int, default=None, help="the map seed the run forced (recorded as 'declared')")
    c.add_argument("--bonuses", action="store_true", help="also record per-row bonus counts (class 'bonus')")
    c.add_argument("--repl-timeout", type=float, default=60.0, help="seconds to wait for each AgentRepl reply (default 60)")
    c.add_argument("--budget", type=float, default=8.0, help="in-game execution budget per request, <= 10 (default 8)")
    c.add_argument("--rows-per-request", type=int, default=8, help="rows asked per request (halved on a budget overrun)")
    c.add_argument("--debug-tools", default=None, help="civ4-debug-tools checkout (else CIV4DBG_REPO / local.ini)")
    c.add_argument("--mod-root", default=None, help="installed mod folder (else CIV4_MOD_ROOT / local.ini)")
    c.add_argument("--mod-name", default=None)
    c.add_argument("--work-dir", default=None, help="the driver's output root")
    k = sub.add_parser("compare", help="compare two census files: exit 0 equal, 1 diverged, 2 unreadable")
    k.add_argument("a")
    k.add_argument("b")
    k.add_argument("--latitude-only", action="store_true", help="compare only latitudes (maps may differ)")
    k.add_argument("--ignore", default="", help=f"comma list of classes to skip: {', '.join(CLASSES)}")
    k.add_argument("--ignore-name", default="", help="comma list of terrain/feature/bonus names to skip")
    k.add_argument("--count-tolerance", type=int, default=0, help="allowed absolute difference of any count (default 0)")
    k.add_argument("--rows", default=None, help="only rows LO..HI")
    k.add_argument("--max-diff-rows", type=int, default=40, help="most per-row diff lines printed (0: all; default 40)")
    g = sub.add_parser("probe-log", help="a latitude-only census from a PythonDbg.log of LatitudeRowsProbe")
    g.add_argument("log")
    g.add_argument("--out", required=True)
    g.add_argument("--name", default="")
    g.add_argument("--work-dir", default=None)
    return p


def main(argv: list[str] | None = None, repl_factory: Callable[[argparse.Namespace], Any] | None = None) -> int:
    """Entry point for the driver. Returns the exit code: census 0/2/5/12, compare 0/1/2, probe-log 0/2/5.
    argparse's own usage error exits 2 through SystemExit, as the other harness tools do."""
    args = build_parser().parse_args(argv)
    try:
        if args.command == "compare":
            return run_compare(args)
        if args.command == "probe-log":
            try:
                text = pathlib.Path(args.log).read_text(encoding="utf-8", errors="replace")
            except OSError as exc:
                raise CensusError(f"{args.log}: unreadable ({exc})", EXIT_IO) from exc
            path = output_path(args.out, args.work_dir)
            write_census(census_from_probe_log(text, args.name), path)
            print(f"row-census: wrote {path}")
            return EXIT_OK
        if not 0 < args.budget <= 10 or args.repl_timeout <= args.budget + 0.5 or args.rows_per_request < 1:
            raise CensusError("--budget must be in (0, 10], --repl-timeout above the budget by more than 0.5 s, "
                              "--rows-per-request >= 1", EXIT_USAGE)
        path = output_path(args.out, args.work_dir)
        if path.exists():
            raise CensusError(f"{path} exists; a census is never overwritten (name another file)", EXIT_USAGE)
        repl = (repl_factory or make_repl)(args)
        doc = take_census(repl, label=args.name, seed=args.seed, bonuses=args.bonuses, timeout=args.repl_timeout,
                          budget=args.budget, rows_per_request=args.rows_per_request)
        write_census(doc, path)
        print(f"row-census: wrote {path} ({doc['grid']['w']} x {doc['grid']['h']}, {len(doc['rows'])} rows)")
        return EXIT_OK
    except CensusError as exc:
        print(f"row-census: {exc}", file=sys.stderr)
        return exc.code
    except common.HarnessError as exc:
        print(f"row-census: {exc}", file=sys.stderr)
        return exc.code
    except config.ConfigError as exc:
        print(f"row-census: {exc}", file=sys.stderr)
        return EXIT_USAGE


if __name__ == "__main__":
    sys.exit(main())

"""Two map dumps to a difference picture and per-field counts (CEF-005 item 21, feature 3C): ``civ4-test spike mapdiff``.

Standard library only. Plots are compared by field. The fields that index a name table (terrain, feature, bonus,
improvement, route) are compared by NAME, so two dumps whose tables number the same names differently still compare
equal; ``plot``, ``river``, ``owner`` and ``start`` are compared as the numbers they are. Two dumps of different grid
size cannot be compared plot by plot and are refused (exit 2).

The picture is the map, north up, at ``k`` pixels per plot: a plot that is the same in both is dark (navy under water in
A, grey on land), a plot that differs in one field is that field's colour, a plot that differs in more than one is white.
The counts are printed, and written as JSON with ``--counts``; the same two dumps always give the same picture bytes and
the same counts.
"""

from __future__ import annotations

import json
from typing import Any

import map_dump as md
import map_png as png
import row_census as rc

FIELD_COLORS: dict[str, tuple[int, int, int]] = {
    "plot": (255, 0, 0), "terrain": (255, 160, 0), "feature": (0, 200, 0), "bonus": (255, 230, 0), "river": (0, 120, 255),
    "improvement": (200, 0, 255), "route": (150, 100, 50), "owner": (0, 230, 230), "start": (255, 0, 255),
}
MULTI_COLOR, SAME_LAND, SAME_WATER = (255, 255, 255), (52, 52, 52), (24, 32, 60)
COUNTS_SCHEMA = "civ4-map-diff"
LEGEND_COL = 200
ROW_H = 10


def _key(doc: dict[str, Any], field: str, cell: list[int]) -> Any:
    v = cell[md.field_index(field)]
    return (md.name_of(doc, field, v) or "") if field in md.TABLE_FIELDS else v


def compare(a: dict[str, Any], b: dict[str, Any], fields: tuple[str, ...]) -> dict[str, Any]:
    """The counts: header differences, plots differing per field, plots differing in any / in several fields, the first
    plot (x, y) of each field, and the plots as a list of per-plot sets for the picture (``diff_fields``, by row)."""
    ga, gb = a["grid"], b["grid"]
    if (ga["w"], ga["h"]) != (gb["w"], gb["h"]):
        raise rc.CensusError(f"grids differ: {ga['w']} x {ga['h']} against {gb['w']} x {gb['h']} (a plot-by-plot diff needs one size)",
                             rc.EXIT_USAGE)
    header: list[str] = []
    for k in ("x", "y"):
        if a["wrap"].get(k) != b["wrap"].get(k):
            header.append(f"wrap {k}: {a['wrap'].get(k)} != {b['wrap'].get(k)}")
    for k in ("mapscript", "mod_era"):
        if a.get(k) != b.get(k):
            header.append(f"{k}: {a.get(k)} != {b.get(k)}")
    sa, sb = a["seed"].get("value"), b["seed"].get("value")
    if sa is not None and sb is not None and sa != sb:
        header.append(f"seed: {sa} != {sb}")
    by_field = {f: 0 for f in fields}
    first: dict[str, list[int]] = {}
    any_n = multi_n = 0
    diff_rows: list[list[tuple[str, ...]]] = []
    for y in range(ga["h"]):
        line: list[tuple[str, ...]] = []
        for x in range(ga["w"]):
            ca, cb = a["rows"][y][x], b["rows"][y][x]
            d = tuple(f for f in fields if _key(a, f, ca) != _key(b, f, cb))
            for f in d:
                by_field[f] += 1
                first.setdefault(f, [x, y])
            if d:
                any_n += 1
                multi_n += len(d) > 1
            line.append(d)
        diff_rows.append(line)
    return {"schema": COUNTS_SCHEMA, "version": 1, "a": a.get("label"), "b": b.get("label"),
            "grid": {"w": ga["w"], "h": ga["h"]}, "fields": list(fields), "header_diffs": header,
            "plots": ga["w"] * ga["h"], "plots_differing": any_n, "plots_differing_in_several_fields": multi_n,
            "by_field": by_field, "first_plot_by_field": {f: first[f] for f in sorted(first)}, "_diff_rows": diff_rows}


def counts_json(result: dict[str, Any]) -> str:
    return json.dumps({k: v for k, v in result.items() if not k.startswith("_")}, indent=1, sort_keys=True) + "\n"


def counts_text(result: dict[str, Any]) -> str:
    lines = [f"mapdiff A={result['a']!r} B={result['b']!r}: {result['grid']['w']} x {result['grid']['h']} "
             f"({result['plots']} plots), fields {','.join(result['fields'])}"]
    lines += [f"DIVERGED header: {h}" for h in result["header_diffs"]]
    for f in result["fields"]:
        n = result["by_field"][f]
        first = result["first_plot_by_field"].get(f)
        lines.append(f"  {f}: {n} plot(s)" + (f", first at x={first[0]} y={first[1]}" if first else ""))
    lines.append(f"  plots differing in any field: {result['plots_differing']} (in several fields: "
                 f"{result['plots_differing_in_several_fields']})")
    lines.append("RESULT: " + ("DIVERGED" if result["header_diffs"] or result["plots_differing"] else "EQUAL"))
    return "\n".join(lines) + "\n"


def render_diff_png(a: dict[str, Any], result: dict[str, Any], *, k: int = 4) -> bytes:
    if not 1 <= k <= 32:
        raise rc.CensusError("--k must be between 1 and 32 pixels per plot", rc.EXIT_USAGE)
    w, h = result["grid"]["w"], result["grid"]["h"]
    entries = [(FIELD_COLORS[f], f"{f.upper()} {result['by_field'][f]}") for f in result["fields"]]
    entries.append((MULTI_COLOR, f"SEVERAL FIELDS {result['plots_differing_in_several_fields']}"))
    img_w = max(w * k, LEGEND_COL)
    cols = max(1, img_w // LEGEND_COL)
    legend_h = 6 + ((len(entries) + cols - 1) // cols) * ROW_H
    if img_w * (h * k + legend_h) > 64_000_000:
        raise rc.CensusError(f"the picture would be {img_w} x {h * k + legend_h} pixels; lower --k", rc.EXIT_USAGE)
    canvas = png.Canvas(img_w, h * k + legend_h, (255, 255, 255))
    pi = md.field_index("plot")
    for y in range(h):
        for x in range(w):
            d = result["_diff_rows"][y][x]
            if not d:
                color = SAME_WATER if a["rows"][y][x][pi] == 3 else SAME_LAND
            else:
                color = MULTI_COLOR if len(d) > 1 else FIELD_COLORS[d[0]]
            canvas.fill_rect(x * k, (h - 1 - y) * k, k, k, color)
    for i, (color, text) in enumerate(entries):
        x, y = (i % cols) * LEGEND_COL + 2, h * k + 4 + (i // cols) * ROW_H
        canvas.fill_rect(x, y, 8, 8, color)
        canvas.text(x + 11, y, text, (0, 0, 0))
    return canvas.to_png()

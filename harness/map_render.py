"""Map dump to PNG (CEF-005 item 21, feature 3C): ``civ4-test spike maprender``.

Standard library only (``map_png.py`` writes the PNG). A schematic picture, one colour or marker per plot class, not the
game's art: ``k`` pixels per plot, north up (row 0 of the dump, the southern row, is the bottom of the picture), with
toggleable layers, a legend and, over the plots, the latitude band lines and the wrap seams.

Layers (``--layers`` takes a comma list; ``--layers all`` turns every one on):

    terrain      the base colour of each plot by terrain name (a fixed table by name; any other name gets a colour from
                 the CRC-32 of the name, so a mod's own terrain is still the same colour every time)
    plot         hills and peaks shaded over the terrain (with ``terrain`` off, the base colour is the plot type's)
    feature      forest, ice and the like: a marker in the lower-right quarter of the plot
    bonus        a gold marker in the upper-left quarter
    improvement  a brown marker in the upper-right quarter
    route        a dark marker in the lower-left quarter
    owner        a tint of the owning player's colour over the whole plot
    river        a blue line on the plot's south edge (``isNOfRiver``) and its east edge (``isWOfRiver``)
    start        a magenta plot with a black centre
    lat          a dashed line where the derived climate zone changes between two rows: red between temperate and polar
                 (latitude above 66.5), yellow between tropical and temperate (below 23.5); the zones are derived from
                 the row latitude exactly as ``row_census.derive_zone`` does
    wrap         the seams of a wrapping map: a cyan line on the left and right edges (wrapX), an orange line on the top
                 and bottom edges (wrapY). ``--margin N`` also draws N plots of the opposite side beyond each seam,
                 faded, so what continues across the seam is visible

Below 4 pixels per plot a marker would be unreadable, so each marker layer then blends its colour over the whole plot.
The same dump, options and ``k`` always give the same bytes: no timestamp, fixed palette, fixed compression (see
``map_png.py``), no dependence on a dictionary's or a set's order.
"""

from __future__ import annotations

import zlib
from typing import Any

import map_dump as md
import map_png as png
import row_census as rc

ALL_LAYERS = ("terrain", "plot", "feature", "bonus", "improvement", "route", "owner", "river", "start", "lat", "wrap")
DEFAULT_LAYERS = ("terrain", "plot", "feature", "river", "start", "lat", "wrap")
MAX_PIXELS = 64_000_000
LEGEND_COL = 200
SWATCH = 8
ROW_H = 10

Color = tuple[int, int, int]

TERRAIN_RULES: tuple[tuple[str, Color], ...] = (  # first substring that matches the name wins
    ("POLAR", (170, 210, 230)), ("TRENCH", (10, 30, 100)), ("DEEP", (15, 45, 120)), ("OCEAN", (30, 80, 160)),
    ("COAST", (80, 150, 210)), ("LAKE", (70, 140, 200)), ("SNOW", (245, 245, 250)), ("TUNDRA", (150, 160, 140)),
    ("DESERT", (225, 200, 120)), ("PLAINS", (190, 180, 80)), ("MARSH", (70, 120, 100)), ("GRASS", (80, 160, 60)),
)
FEATURE_RULES: tuple[tuple[str, Color], ...] = (
    ("FOREST", (20, 100, 30)), ("JUNGLE", (10, 130, 60)), ("ICE", (255, 255, 255)), ("FLOOD", (160, 120, 50)),
    ("OASIS", (0, 200, 160)),
)
PLOT_BASE: tuple[Color, ...] = ((110, 110, 110), (150, 110, 60), (170, 160, 90), (40, 90, 170))  # peak, hills, land, ocean
PEAK_SHADE, HILLS_SHADE = ((60, 60, 60), 140), ((110, 80, 40), 90)
BONUS_COLOR, IMPROVEMENT_COLOR, ROUTE_COLOR = (255, 215, 0), (120, 60, 20), (50, 50, 50)
RIVER_COLOR, START_COLOR = (20, 60, 220), (255, 0, 255)
SEAM_X, SEAM_Y = (0, 255, 255), (255, 140, 0)
POLAR_LINE, TROPIC_LINE = (220, 30, 30), (255, 230, 0)
OWNER_COLORS: tuple[Color, ...] = ((220, 40, 40), (40, 90, 220), (240, 200, 30), (40, 170, 60), (160, 60, 200), (240, 130, 30),
                                   (30, 190, 200), (200, 80, 140), (120, 80, 40), (150, 150, 150), (255, 120, 120),
                                   (120, 160, 255), (180, 220, 60), (100, 220, 160), (200, 160, 255), (255, 180, 80),
                                   (60, 100, 100), (130, 30, 60), (90, 90, 160), (210, 210, 100))
BACKGROUND, FADE = (255, 255, 255), 140


class RenderError(rc.CensusError):
    """Bad render options (exit 2)."""


def name_color(name: str, rules: tuple[tuple[str, Color], ...]) -> Color:
    up = name.upper()
    for key, color in rules:
        if key in up:
            return color
    h = zlib.crc32(name.encode("utf-8"))
    return 64 + (h & 0xFF) % 160, 64 + ((h >> 8) & 0xFF) % 160, 64 + ((h >> 16) & 0xFF) % 160


def parse_layers(text: str) -> tuple[str, ...]:
    """The layer names of ``--layers`` in a fixed order (the order of ``ALL_LAYERS``): ``all``, ``none`` or a comma list."""
    given = [x.strip() for x in text.split(",") if x.strip()]
    if given == ["all"]:
        return ALL_LAYERS
    if given == ["none"]:
        return ()
    bad = sorted(set(given) - set(ALL_LAYERS))
    if bad:
        raise RenderError(f"--layers: unknown layer {', '.join(bad)} (layers: {', '.join(ALL_LAYERS)}, all, none)", rc.EXIT_USAGE)
    return tuple(x for x in ALL_LAYERS if x in given)


def _mix(a: Color, b: Color, alpha_256: int) -> Color:
    return tuple((a[i] * (256 - alpha_256) + b[i] * alpha_256) >> 8 for i in range(3))  # type: ignore[return-value]


def _present(dump: dict[str, Any], field: str) -> dict[int, int]:
    """``{value: plots}`` for a field over the whole dump (iteration is by sorted value where it is used)."""
    i = md.field_index(field)
    counts: dict[int, int] = {}
    for row in dump["rows"]:
        for cell in row:
            counts[cell[i]] = counts.get(cell[i], 0) + 1
    return counts


def _short(name: str, prefix: str) -> str:
    return (name[len(prefix):] if name.startswith(prefix) else name)[:24]


def legend_entries(dump: dict[str, Any], layers: tuple[str, ...]) -> list[tuple[Color | None, str]]:
    """The legend as ``(swatch colour or None for a title, text)`` lines, only for layers that are on and values present."""
    out: list[tuple[Color | None, str]] = []
    t = dump["tables"]
    if "terrain" in layers:
        out.append((None, "TERRAIN"))
        for v, n in sorted(_present(dump, "terrain").items()):
            nm = md.name_of(dump, "terrain", v) or f"#{v}"
            out.append((name_color(nm, TERRAIN_RULES), f"{_short(nm, 'TERRAIN_')} {n}"))
    if "plot" in layers:
        out.append((None, "PLOT"))
        pc = _present(dump, "plot")
        out.append((_mix((170, 160, 90), PEAK_SHADE[0], PEAK_SHADE[1]), f"PEAK {pc.get(0, 0)}"))
        out.append((_mix((170, 160, 90), HILLS_SHADE[0], HILLS_SHADE[1]), f"HILLS {pc.get(1, 0)}"))
    if "feature" in layers:
        out.append((None, "FEATURE"))
        for v, n in sorted(_present(dump, "feature").items()):
            if v >= 0:
                nm = md.name_of(dump, "feature", v) or f"#{v}"
                out.append((name_color(nm, FEATURE_RULES), f"{_short(nm, 'FEATURE_')} {n}"))
    for layer, color in (("bonus", BONUS_COLOR), ("improvement", IMPROVEMENT_COLOR), ("route", ROUTE_COLOR)):
        if layer in layers:
            n = sum(c for v, c in _present(dump, layer).items() if v >= 0)
            out.append((color, f"{layer.upper()} {n} ({len(t[layer])} KINDS)"))
    if "owner" in layers:
        out.append((None, "OWNER"))
        for v, n in sorted(_present(dump, "owner").items()):
            if v >= 0:
                out.append((OWNER_COLORS[v % len(OWNER_COLORS)], f"PLAYER {v} {n}"))
    if "river" in layers:
        n = sum(c for v, c in _present(dump, "river").items() if v)
        out.append((RIVER_COLOR, f"RIVER EDGES ON {n} PLOTS"))
    if "start" in layers:
        out.append((START_COLOR, f"START {_present(dump, 'start').get(1, 0)}"))
    if "lat" in layers:
        out.append((POLAR_LINE, "ZONE LINE POLAR > 66.5"))
        out.append((TROPIC_LINE, "ZONE LINE TROPICAL < 23.5"))
    if "wrap" in layers:
        w = dump.get("wrap", {})
        out.append((SEAM_X, "SEAM WRAP X" + ("" if w.get("x") else " (OFF)")))
        out.append((SEAM_Y, "SEAM WRAP Y" + ("" if w.get("y") else " (OFF)")))
    return out


def render_png(dump: dict[str, Any], *, k: int = 4, layers: tuple[str, ...] = DEFAULT_LAYERS, legend: bool = True,
               margin: int = 0) -> bytes:
    """The picture of ``dump`` as PNG bytes. See the module docstring for the layers; ``margin`` is in plots."""
    if not 1 <= k <= 32:
        raise RenderError("--k must be between 1 and 32 pixels per plot", rc.EXIT_USAGE)
    if margin < 0:
        raise RenderError("--margin must be >= 0", rc.EXIT_USAGE)
    w, h = dump["grid"]["w"], dump["grid"]["h"]
    wrap_x, wrap_y = bool(dump["wrap"].get("x")), bool(dump["wrap"].get("y"))
    mx, my = (margin if wrap_x else 0), (margin if wrap_y else 0)
    map_w, map_h = (w + 2 * mx) * k, (h + 2 * my) * k
    entries = legend_entries(dump, layers) if legend else []
    img_w = max(map_w, LEGEND_COL if entries else 1)
    cols = max(1, img_w // LEGEND_COL)
    legend_h = 6 + ((len(entries) + cols - 1) // cols) * ROW_H if entries else 0
    if img_w * (map_h + legend_h) > MAX_PIXELS:
        raise RenderError(f"the picture would be {img_w} x {map_h + legend_h} pixels; lower --k or --margin", rc.EXIT_USAGE)
    canvas = png.Canvas(img_w, map_h + legend_h, BACKGROUND)

    fi = {name: md.field_index(name) for name in md.FIELDS}
    tn = [name_color(n, TERRAIN_RULES) for n in dump["tables"]["terrain"]]
    fn = [name_color(n, FEATURE_RULES) for n in dump["tables"]["feature"]]
    small = k < 4
    q = max(1, k // 2)
    on = set(layers)
    cache: dict[tuple[int, int, int], Color] = {}

    def base(cell: list[int]) -> Color:
        key = (cell[fi["plot"]], cell[fi["terrain"]], cell[fi["owner"]])
        got = cache.get(key)
        if got is None:
            pt, te, ow = key
            c = tn[te] if "terrain" in on and 0 <= te < len(tn) else PLOT_BASE[pt]
            if "plot" in on and "terrain" in on:
                if pt == 0:
                    c = _mix(c, PEAK_SHADE[0], PEAK_SHADE[1])
                elif pt == 1:
                    c = _mix(c, HILLS_SHADE[0], HILLS_SHADE[1])
            if "owner" in on and ow >= 0:
                c = _mix(c, OWNER_COLORS[ow % len(OWNER_COLORS)], 90)
            cache[key] = got = c
        return got

    def mark(px: int, py: int, slot: int, color: Color, base_color: Color) -> None:
        """A marker in quarter ``slot`` (0 TL, 1 TR, 2 BL, 3 BR) of the plot at (px, py), or a blend when k < 4."""
        if small:
            canvas.fill_rect(px, py, k, k, _mix(base_color, color, 128))
        else:
            canvas.fill_rect(px + (slot % 2) * (k - q), py + (slot // 2) * (k - q), q, q, color)

    for ry in range(-my, h + my):
        y = h - 1 - ry  # image row 0 is the northern row
        sy = y % h
        for cx in range(-mx, w + mx):
            cell = dump["rows"][sy][cx % w]
            px, py = (cx + mx) * k, (ry + my) * k
            c = base(cell)
            canvas.fill_rect(px, py, k, k, c)
            if "feature" in on and cell[fi["feature"]] >= 0 and cell[fi["feature"]] < len(fn):
                mark(px, py, 3, fn[cell[fi["feature"]]], c)
            if "bonus" in on and cell[fi["bonus"]] >= 0:
                mark(px, py, 0, BONUS_COLOR, c)
            if "improvement" in on and cell[fi["improvement"]] >= 0:
                mark(px, py, 1, IMPROVEMENT_COLOR, c)
            if "route" in on and cell[fi["route"]] >= 0:
                mark(px, py, 2, ROUTE_COLOR, c)
            if "river" in on and cell[fi["river"]]:
                rv, t = cell[fi["river"]], max(1, k // 4)
                if rv & 1:
                    canvas.fill_rect(px, py + k - t, k, t, RIVER_COLOR)
                if rv & 2:
                    canvas.fill_rect(px + k - t, py, t, k, RIVER_COLOR)
            if "start" in on and cell[fi["start"]]:
                canvas.fill_rect(px, py, k, k, START_COLOR)
                if k >= 3:
                    canvas.fill_rect(px + k // 2, py + k // 2, 1, 1, (0, 0, 0))
            if cx < 0 or cx >= w or ry < 0 or ry >= h:  # beyond a seam: the wrapped copy, faded
                canvas.blend_rect(px, py, k, k, BACKGROUND, FADE)

    if "lat" in on:
        zones = [rc.derive_zone(v) for v in dump["row_lat"]]
        for y in range(h - 1):  # boundary between row y and the row north of it, y + 1
            a, b = zones[y], zones[y + 1]
            if a != b:
                color = POLAR_LINE if "polar" in (a, b) else TROPIC_LINE
                canvas.hline(0, map_w, (h - 1 - y + my) * k, color, dash=2)
    if "wrap" in on:
        if wrap_x:
            canvas.vline(mx * k, 0, map_h, SEAM_X)
            canvas.vline((mx + w) * k - 1, 0, map_h, SEAM_X)
        if wrap_y:
            canvas.hline(0, map_w, my * k, SEAM_Y)
            canvas.hline(0, map_w, (my + h) * k - 1, SEAM_Y)

    ly = map_h + 4
    for i, (color, text) in enumerate(entries):
        x, y = (i % cols) * LEGEND_COL + 2, ly + (i // cols) * ROW_H
        if color is None:
            canvas.text(x, y, text, (0, 0, 0))
        else:
            canvas.fill_rect(x, y, SWATCH, SWATCH, color)
            canvas.text(x + SWATCH + 3, y, text, (0, 0, 0))
    return canvas.to_png()

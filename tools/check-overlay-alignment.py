#!/usr/bin/env python3
"""tools/check-overlay-alignment.py

Purpose: the analysis half of the deterministic overlay-alignment test (FIX-001, Verification, "Overlay
         alignment: the deterministic test"). Given a screenshot of the game window and a marker list
         (the plots that carry a marker), it finds each marker in the picture, works out where the plot
         coordinates and the chosen texture scale say it must be, and reports for each marker the expected
         and the found position, the error, the tolerance and a pass or fail.
Authors: Matt Modene (@mattmodene)

Standard library only; no clock, no random number, no environment input: the same two files and the same
options give the same report and the same exit status, byte for byte.

Usage:
    check-overlay-alignment.py SHOT MARKERS --rect X,Y,W,H [options]
    check-overlay-alignment.py SHOT MARKERS --rect auto --search X,Y,W,H --background R,G,B [options]

  SHOT      a PNG (8-bit grey, RGB or RGBA, no interlacing) or a binary PPM (P6) of the game window.
  MARKERS   the marker list (format below).
  --rect    the pixel rectangle the whole-grid image occupies in SHOT (left, top, width, height), or `auto`:
            the bounding box of every pixel inside --search that differs from --background by more than
            --bg-tol. Positions are compared as fractions of this rectangle, so the screenshot's size and
            the widget's place on the screen drop out.
  --baseline FILE   a second picture of the same view without the markers. A pixel is then a marker
            candidate when it differs from the baseline by more than --diff-tol, and the marker colour is
            not used. Without it a candidate is a pixel within --color-tol of the marker's colour.
  --block N / --scale S   optional. The size plan's block (plots per texel; 1 unless block sampling) and scale
            (texels per plot; 1 when block sampling) come from the marker list (`scale` and `block` lines,
            required, written by place-markers), so the tolerance travels with the list. A flag that differs
            from the list is refused (exit 2); one that agrees changes nothing.
  --px-slack P      the pixel floor of the tolerance (default 2.0, at most 4).
  --color-tol T, --diff-tol T, --bg-tol T   the largest per-channel difference (default 40, 24, 24; at most
            80, between 8 and 64, at most 80).
  --min-area A, --max-area A   the pixel count a blob must have to be a marker (default 2 and 4000; the
            largest at most 20000).

Marker list: one directive per line, `#` starts a comment.
    grid W H                      the grid in plots (once, before the markers)
    scale S                       texels per plot of the size plan (required; 1 when block sampling)
    block B                       plots per texel of the size plan (required; 1 unless block sampling)
    color R G B                   the default marker colour (0 to 255)
    marker NAME PLOT_X PLOT_Y [R G B]
Plot (0, 0) is the south-west corner. Row ty of the image counts down from the northern edge (FIX-001 item 1),
so a plot's expected position in the rectangle is
    u = (plot_x + 0.5) / W              v = (H - 1 - plot_y + 0.5) / H
(the texel scale cancels: the plot's centre sits at (plot_x + 0.5) * scale texels of a W * scale texel image).

Tolerance, per axis, in fractions of the rectangle: the larger of
    (0.5 * block + 1 / scale) / grid     half a plot (half a block) plus one texel of the engine's rounding
    px_slack / rectangle size            the picture's own resolution
A marker passes when both axis errors are within it. The run passes when every marker passes.

Clutter (owner decision, 2026-12-01, "inconclusive on clutter"): if the difference image (or the colour mask)
holds more changed blobs than there are markers plus EXTRA_BLOB_ALLOWANCE, or any marker has more than one blob
inside its tolerance, the picture cannot show which blob is the marker and the result is inconclusive (exit 2),
never a pass. A moving cursor, animated water or a clock all make clutter.

Exit status: 0 every marker passed; 1 at least one failed (or none could be matched); 2 the inputs are unusable or
the picture is inconclusive (unreadable picture, bad list, no scale or block in the list, a flag that contradicts
the list, rectangle outside the picture, a picture with no variation inside the rectangle, clutter).
"""

import argparse
import struct
import sys
import zlib

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"

# Owner decision (FIX-001, "The Deterministic Overlay-Alignment Test"): changed blobs beyond the markers plus this many make the
# result inconclusive. Two: a marker split by an overlay line into two blobs, plus one stray (a cursor).
EXTRA_BLOB_ALLOWANCE = 2
# Bounds on the knobs a caller can turn, so no flag can loosen the test without limit.
MAX_PX_SLACK = 4.0
MAX_COLOR_TOL = 80
MIN_DIFF_TOL, MAX_DIFF_TOL = 8, 64
MAX_BG_TOL = 80
MAX_MAX_AREA = 20000
MAX_PIXELS = 1 << 26     # a picture of more than 67 million pixels is refused (decompression bound)


class InputError(Exception):
    """The inputs cannot be analysed (exit status 2)."""


# ---------------------------------------------------------------------------------------------- pictures

class Picture:
    """An RGB picture: `rows[y]` is a bytes object of 3 * width bytes."""

    def __init__(self, width, height, rows):
        self.width = width
        self.height = height
        self.rows = rows

    def pixel(self, x, y):
        row = self.rows[y]
        i = 3 * x
        return row[i], row[i + 1], row[i + 2]


def _paeth(a, b, c):
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    return b if pb <= pc else c


def _unfilter(raw, width, height, bpp):
    stride = width * bpp
    if len(raw) != height * (stride + 1):
        raise InputError("PNG data has the wrong length for its size")
    rows = []
    prev = bytearray(stride)
    pos = 0
    for _ in range(height):
        ftype = raw[pos]
        cur = bytearray(raw[pos + 1:pos + 1 + stride])
        pos += 1 + stride
        if ftype == 0:
            pass
        elif ftype == 1:
            for i in range(bpp, stride):
                cur[i] = (cur[i] + cur[i - bpp]) & 255
        elif ftype == 2:
            for i in range(stride):
                cur[i] = (cur[i] + prev[i]) & 255
        elif ftype == 3:
            for i in range(stride):
                left = cur[i - bpp] if i >= bpp else 0
                cur[i] = (cur[i] + ((left + prev[i]) >> 1)) & 255
        elif ftype == 4:
            for i in range(stride):
                left = cur[i - bpp] if i >= bpp else 0
                upleft = prev[i - bpp] if i >= bpp else 0
                cur[i] = (cur[i] + _paeth(left, prev[i], upleft)) & 255
        else:
            raise InputError("PNG row with an unknown filter type %d" % ftype)
        rows.append(cur)
        prev = cur
    return rows


def decode_png(data):
    if data[:8] != PNG_SIGNATURE:
        raise InputError("not a PNG")
    pos = 8
    header = None
    idat = []
    while pos + 8 <= len(data):
        length, kind = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + length]
        crc = data[pos + 8 + length:pos + 12 + length]
        if len(body) != length or len(crc) != 4:
            raise InputError("truncated PNG")
        pos += 12 + length
        if kind == b"IHDR" and length != 13:
            raise InputError("PNG header chunk has the wrong length")
        if kind in (b"IHDR", b"IDAT") and struct.unpack(">I", crc)[0] != (zlib.crc32(kind + body) & 0xFFFFFFFF):
            raise InputError("PNG %s chunk fails its checksum" % kind.decode("ascii"))
        if kind == b"IHDR":
            header = struct.unpack(">IIBBBBB", body)
        elif kind == b"IDAT":
            idat.append(body)
        elif kind == b"IEND":
            break
    if header is None or not idat:
        raise InputError("PNG without a header or without image data")
    width, height, depth, ctype, _comp, _filt, interlace = header
    if depth != 8 or interlace != 0 or ctype not in (0, 2, 6):
        raise InputError("only 8-bit, non-interlaced grey, RGB and RGBA PNG are read")
    if width < 1 or height < 1:
        raise InputError("empty PNG")
    if width * height > MAX_PIXELS:
        raise InputError("PNG is larger than %d pixels" % MAX_PIXELS)
    bpp = {0: 1, 2: 3, 6: 4}[ctype]
    want = height * (width * bpp + 1)
    try:
        d = zlib.decompressobj()
        raw = d.decompress(b"".join(idat), want + 1)    # bounded: a bomb stops one byte past the size
    except zlib.error as exc:
        raise InputError("PNG data does not decompress: %s" % exc)
    if len(raw) > want:
        raise InputError("PNG data is longer than its size")
    if not d.eof:
        raise InputError("PNG data does not decompress: the stream is incomplete")
    rows = _unfilter(raw, width, height, bpp)
    out = []
    for r in rows:
        if ctype == 2:
            out.append(bytes(r))
        elif ctype == 6:
            b = bytearray(3 * width)
            b[0::3], b[1::3], b[2::3] = r[0::4], r[1::4], r[2::4]
            out.append(bytes(b))
        else:
            b = bytearray(3 * width)
            b[0::3] = b[1::3] = b[2::3] = r
            out.append(bytes(b))
    return Picture(width, height, out)


def decode_ppm(data):
    fields = []
    pos = 2
    while len(fields) < 3:
        while pos < len(data) and data[pos:pos + 1].isspace():
            pos += 1
        if data[pos:pos + 1] == b"#":
            while pos < len(data) and data[pos:pos + 1] != b"\n":
                pos += 1
            continue
        start = pos
        while pos < len(data) and not data[pos:pos + 1].isspace():
            pos += 1
        if start == pos:
            raise InputError("truncated PPM header")
        try:
            fields.append(int(data[start:pos]))
        except ValueError:
            raise InputError("bad PPM header")
    pos += 1  # the single whitespace after the maximum value
    width, height, maxval = fields
    if maxval != 255 or width < 1 or height < 1:
        raise InputError("only 8-bit binary PPM is read")
    body = data[pos:]
    if len(body) != 3 * width * height:
        raise InputError("PPM data has the wrong length for its size")
    return Picture(width, height, [bytes(body[3 * width * y:3 * width * (y + 1)]) for y in range(height)])


def load_picture(path):
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError as exc:
        raise InputError("cannot read %s: %s" % (path, exc.strerror))
    if data[:2] == b"P6":
        return decode_ppm(data)
    return decode_png(data)


def encode_png(width, height, rows, filter_type=0):
    """RGB PNG writer for the tests' synthetic pictures. `filter_type` 0 to 4 applies one filter to every row."""
    def chunk(kind, body):
        crc = zlib.crc32(kind + body) & 0xFFFFFFFF
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", crc)

    bpp, stride = 3, 3 * width
    raw = bytearray()
    prev = bytes(stride)
    for r in rows:
        r = bytes(r)
        line = bytearray(stride)
        for i in range(stride):
            left = r[i - bpp] if i >= bpp else 0
            up = prev[i]
            upleft = prev[i - bpp] if i >= bpp else 0
            if filter_type == 0:
                pred = 0
            elif filter_type == 1:
                pred = left
            elif filter_type == 2:
                pred = up
            elif filter_type == 3:
                pred = (left + up) >> 1
            else:
                pred = _paeth(left, up, upleft)
            line[i] = (r[i] - pred) & 255
        raw.append(filter_type)
        raw += line
        prev = r
    return (PNG_SIGNATURE + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(raw), 6)) + chunk(b"IEND", b""))


# ------------------------------------------------------------------------------------------ marker list

class Marker:
    def __init__(self, name, x, y, color):
        self.name, self.x, self.y, self.color = name, x, y, color


def _ints(fields, count, what, lineno):
    if len(fields) != count:
        raise InputError("marker list line %d: %s needs %d numbers" % (lineno, what, count))
    try:
        return [int(v) for v in fields]
    except ValueError:
        raise InputError("marker list line %d: %s needs whole numbers" % (lineno, what))


def _color(vals, lineno):
    if any(not 0 <= v <= 255 for v in vals):
        raise InputError("marker list line %d: a colour channel is outside 0 to 255" % lineno)
    return tuple(vals)


def parse_markers(text):
    """Returns (grid_w, grid_h, markers). Every marker has a colour or the list has a default one."""
    return parse_marker_list(text)[:3]


def parse_marker_list(text):
    """Returns (grid_w, grid_h, markers, scale, block); scale and block are None when the list has no such line."""
    grid = None
    default = None
    geometry = {}
    markers = []
    seen = set()
    for lineno, line in enumerate(text.splitlines(), 1):
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        parts = line.split()
        key = parts[0]
        if key == "grid":
            if grid is not None:
                raise InputError("marker list line %d: grid given twice" % lineno)
            w, h = _ints(parts[1:], 2, "grid", lineno)
            if not (1 <= w <= 65535 and 1 <= h <= 65535):
                raise InputError("marker list line %d: grid sides must be 1 to 65535" % lineno)
            grid = (w, h)
        elif key in ("scale", "block"):
            if key in geometry:
                raise InputError("marker list line %d: %s given twice" % (lineno, key))
            (val,) = _ints(parts[1:], 1, key, lineno)
            if not 1 <= val <= 4096:
                raise InputError("marker list line %d: %s must be 1 to 4096" % (lineno, key))
            geometry[key] = val
        elif key == "color":
            default = _color(_ints(parts[1:], 3, "color", lineno), lineno)
        elif key == "marker":
            if grid is None:
                raise InputError("marker list line %d: marker before grid" % lineno)
            if len(parts) not in (4, 7):
                raise InputError("marker list line %d: marker NAME X Y [R G B]" % lineno)
            name = parts[1]
            if name in seen:
                raise InputError("marker list line %d: duplicate marker name %s" % (lineno, name))
            seen.add(name)
            x, y = _ints(parts[2:4], 2, "plot", lineno)
            if not (0 <= x < grid[0] and 0 <= y < grid[1]):
                raise InputError("marker list line %d: plot (%d, %d) is outside the %dx%d grid"
                                 % (lineno, x, y, grid[0], grid[1]))
            color = _color(_ints(parts[4:7], 3, "colour", lineno), lineno) if len(parts) == 7 else default
            markers.append(Marker(name, x, y, color))
        else:
            raise InputError("marker list line %d: unknown directive %s" % (lineno, key))
    if grid is None:
        raise InputError("marker list has no grid line")
    if not markers:
        raise InputError("marker list has no markers")
    if geometry.get("block", 1) > 1 and geometry.get("scale", 1) != 1:
        raise InputError("marker list: with block sampling (block above 1) the scale is 1")
    return grid[0], grid[1], markers, geometry.get("scale"), geometry.get("block")


# -------------------------------------------------------------------------------------------- analysis

def expected_position(grid_w, grid_h, x, y):
    """Fractions of the image rectangle: u from the west edge, v from the north edge."""
    return (x + 0.5) / grid_w, (grid_h - 1 - y + 0.5) / grid_h


def tolerance(grid_w, grid_h, rect_w, rect_h, block, scale, px_slack):
    plots = 0.5 * block + 1.0 / scale
    return max(plots / grid_w, px_slack / rect_w), max(plots / grid_h, px_slack / rect_h)


def _cheb(a, b):
    return max(abs(a[0] - b[0]), abs(a[1] - b[1]), abs(a[2] - b[2]))


def auto_rect(pic, search, background, bg_tol):
    sx, sy, sw, sh = search
    xs, ys = [], []
    for y in range(sy, sy + sh):
        for x in range(sx, sx + sw):
            if _cheb(pic.pixel(x, y), background) > bg_tol:
                xs.append(x)
                ys.append(y)
    if not xs:
        raise InputError("--rect auto: nothing inside --search differs from the background")
    return min(xs), min(ys), max(xs) - min(xs) + 1, max(ys) - min(ys) + 1


def check_rect_inside(rect, pic, what):
    x, y, w, h = rect
    if w < 1 or h < 1 or x < 0 or y < 0 or x + w > pic.width or y + h > pic.height:
        raise InputError("%s %d,%d,%d,%d is not inside the %dx%d picture" % (what, x, y, w, h, pic.width, pic.height))


def check_not_blank(pic, rect):
    """A capture that is one flat colour inside the rectangle is a failed capture, not a failed alignment."""
    x, y, w, h = rect
    first = pic.pixel(x, y)
    for yy in range(y, y + h):
        row = pic.rows[yy]
        for xx in range(x, x + w):
            i = 3 * xx
            if (row[i], row[i + 1], row[i + 2]) != first:
                return
    raise InputError("the picture is one flat colour inside the rectangle: the capture failed, or the minimap "
                     "is not on screen")


def find_blobs(pic, rect, is_candidate, min_area, max_area):
    """4-connected blobs of candidate pixels inside `rect`, in scan order: (cx, cy, area), centres in pixels."""
    x0, y0, w, h = rect
    mask = [bytearray(w) for _ in range(h)]
    for y in range(h):
        for x in range(w):
            if is_candidate(x0 + x, y0 + y):
                mask[y][x] = 1
    blobs = []
    for y in range(h):
        for x in range(w):
            if mask[y][x] != 1:
                continue
            stack = [(x, y)]
            mask[y][x] = 2
            sx = sy = n = 0
            while stack:
                cx, cy = stack.pop()
                sx += cx
                sy += cy
                n += 1
                for nx, ny in ((cx + 1, cy), (cx - 1, cy), (cx, cy + 1), (cx, cy - 1)):
                    if 0 <= nx < w and 0 <= ny < h and mask[ny][nx] == 1:
                        mask[ny][nx] = 2
                        stack.append((nx, ny))
            if min_area <= n <= max_area:
                blobs.append((x0 + sx / n + 0.5, y0 + sy / n + 0.5, n))
    return blobs


class Result:
    def __init__(self, marker, expected, found, err, tol, passed, note, near=0):
        self.marker, self.expected, self.found = marker, expected, found
        self.err, self.tol, self.passed, self.note = err, tol, passed, note
        self.near = near    # how many blobs lie inside this marker's tolerance (1 is the only clean answer)


def analyse(pic, rect, grid_w, grid_h, markers, *, baseline=None, color_tol=40, diff_tol=24, block=1, scale=1,
            px_slack=2.0, min_area=2, max_area=4000):
    """Returns (results, unmatched_blob_count). Each marker is matched to at most one blob, nearest pairs first."""
    rx, ry, rw, rh = rect
    tol_u, tol_v = tolerance(grid_w, grid_h, rw, rh, block, scale, px_slack)
    results = []
    # Group markers by candidate rule, so markers of different colours do not claim each other's blobs.
    groups = {}
    for i, m in enumerate(markers):
        key = None if baseline is not None else m.color
        groups.setdefault(key, []).append(i)
    found_for = {}
    near_for = {}
    unmatched = 0
    for key in sorted(groups, key=lambda k: (k is None, k or ())):
        idxs = groups[key]
        if baseline is not None:
            def cand(x, y):
                return _cheb(pic.pixel(x, y), baseline.pixel(x, y)) > diff_tol
        else:
            if key is None:
                raise InputError("a marker has no colour and no default `color` line (or give --baseline)")

            def cand(x, y, key=key):
                return _cheb(pic.pixel(x, y), key) <= color_tol
        blobs = find_blobs(pic, rect, cand, min_area, max_area)
        pairs = []
        for i in idxs:
            eu, ev = expected_position(grid_w, grid_h, markers[i].x, markers[i].y)
            near_for[i] = 0
            for j, (bx, by, _n) in enumerate(blobs):
                du = (bx - rx) / rw - eu
                dv = (by - ry) / rh - ev
                pairs.append((du * du + dv * dv, i, j))
                if abs(du) <= tol_u and abs(dv) <= tol_v:
                    near_for[i] += 1
        pairs.sort()
        used_m, used_b = set(), set()
        for _d, i, j in pairs:
            if i in used_m or j in used_b:
                continue
            used_m.add(i)
            used_b.add(j)
            found_for[i] = blobs[j]
        unmatched += len(blobs) - len(used_b)
    for i, m in enumerate(markers):
        eu, ev = expected_position(grid_w, grid_h, m.x, m.y)
        if i not in found_for:
            results.append(Result(m, (eu, ev), None, None, (tol_u, tol_v), False, "not found", near_for[i]))
            continue
        bx, by, _n = found_for[i]
        fu, fv = (bx - rx) / rw, (by - ry) / rh
        err = (fu - eu, fv - ev)
        ok = abs(err[0]) <= tol_u and abs(err[1]) <= tol_v
        results.append(Result(m, (eu, ev), (fu, fv), err, (tol_u, tol_v), ok, "" if ok else "misplaced",
                              near_for[i]))
    return results, unmatched


def inconclusive_reason(results, unmatched):
    """None when the picture is clean enough to judge, else why it is not (FIX-001, "The Deterministic Overlay-Alignment Test")."""
    total = sum(1 for r in results if r.found) + unmatched
    allowed = len(results) + EXTRA_BLOB_ALLOWANCE
    if total > allowed:
        return ("clutter: %d changed blobs for %d markers (at most %d allowed): the picture differs from the "
                "other in more than the markers" % (total, len(results), allowed))
    crowded = [r.marker.name for r in results if r.near > 1]
    if crowded:
        return "ambiguous: more than one blob inside the tolerance of marker %s" % ", ".join(crowded)
    return None


def format_report(results, unmatched, rect, grid_w, grid_h, geometry=None, inconclusive=None):
    lines = ["rect %d,%d,%d,%d  grid %dx%d" % (rect + (grid_w, grid_h)),
             "%-10s %-9s %-19s %-19s %-19s %-19s %s" % ("marker", "plot", "expected (u,v)", "found (u,v)",
                                                       "error (du,dv)", "tolerance", "verdict")]
    for r in results:
        exp = "%.5f,%.5f" % r.expected
        found = "%.5f,%.5f" % r.found if r.found else "-"
        err = "%+.5f,%+.5f" % r.err if r.err else "-"
        tol = "%.5f,%.5f" % r.tol
        verdict = "PASS" if r.passed else "FAIL (%s)" % r.note
        lines.append("%-10s %-9s %-19s %-19s %-19s %-19s %s"
                     % (r.marker.name, "%d,%d" % (r.marker.x, r.marker.y), exp, found, err, tol, verdict))
    if geometry:
        scale, block, slack = geometry
        tu, tv = results[0].tol
        lines.insert(1, "scale %d  block %d  px-slack %g  tolerance %.3f x %.3f plots"
                     % (scale, block, slack, tu * grid_w, tv * grid_h))
    lines.append("unmatched blobs: %d (up to %d tolerated; more is inconclusive)" % (unmatched, EXTRA_BLOB_ALLOWANCE))
    failed = sum(1 for r in results if not r.passed)
    verdict = "INCONCLUSIVE" if inconclusive else ("PASS" if not failed else "FAIL")
    lines.append("RESULT: %s (%d of %d markers passed)" % (verdict, len(results) - failed, len(results)))
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------------------------------------- CLI

def _tuple(text, count, what):
    try:
        vals = [int(v) for v in text.split(",")]
    except ValueError:
        vals = []
    if len(vals) != count:
        raise InputError("%s needs %d comma-separated whole numbers" % (what, count))
    return tuple(vals)


def run(argv, out):
    ap = argparse.ArgumentParser(description="Deterministic overlay-alignment check of a game screenshot.")
    ap.add_argument("shot")
    ap.add_argument("markers")
    ap.add_argument("--rect", required=True)
    ap.add_argument("--search")
    ap.add_argument("--background")
    ap.add_argument("--baseline")
    ap.add_argument("--block", type=int)
    ap.add_argument("--scale", type=int)
    ap.add_argument("--px-slack", type=float, default=2.0)
    ap.add_argument("--color-tol", type=int, default=40)
    ap.add_argument("--diff-tol", type=int, default=24)
    ap.add_argument("--bg-tol", type=int, default=24)
    ap.add_argument("--min-area", type=int, default=2)
    ap.add_argument("--max-area", type=int, default=4000)
    try:
        args = ap.parse_args(argv)
    except SystemExit as exc:
        return 2 if exc.code else 0
    try:
        if not 0 < args.px_slack <= MAX_PX_SLACK or args.min_area < 1:
            raise InputError("--px-slack must be above 0 and at most %g, --min-area at least 1" % MAX_PX_SLACK)
        if not 0 <= args.color_tol <= MAX_COLOR_TOL or not MIN_DIFF_TOL <= args.diff_tol <= MAX_DIFF_TOL \
                or not 0 <= args.bg_tol <= MAX_BG_TOL or not args.min_area <= args.max_area <= MAX_MAX_AREA:
            raise InputError("--color-tol 0 to %d, --diff-tol %d to %d, --bg-tol 0 to %d, --max-area up to %d"
                             % (MAX_COLOR_TOL, MIN_DIFF_TOL, MAX_DIFF_TOL, MAX_BG_TOL, MAX_MAX_AREA))
        try:
            with open(args.markers, "r", encoding="utf-8") as f:
                text = f.read()
        except (OSError, UnicodeDecodeError) as exc:
            raise InputError("cannot read the marker list: %s" % exc)
        grid_w, grid_h, markers, scale, block = parse_marker_list(text)
        if scale is None or block is None:
            raise InputError("the marker list has no `scale` and `block` lines: the tolerance must travel with "
                             "the list (place-markers writes them)")
        for flag, name, listed in ((args.scale, "--scale", scale), (args.block, "--block", block)):
            if flag is not None and flag != listed:
                raise InputError("%s %d contradicts the marker list (%d)" % (name, flag, listed))
        pic = load_picture(args.shot)
        baseline = load_picture(args.baseline) if args.baseline else None
        if baseline is not None and (baseline.width, baseline.height) != (pic.width, pic.height):
            raise InputError("--baseline and the screenshot differ in size")
        if args.rect == "auto":
            if not args.search or not args.background:
                raise InputError("--rect auto needs --search and --background")
            search = _tuple(args.search, 4, "--search")
            check_rect_inside(search, pic, "--search")
            # The baseline has no markers to enlarge the box, so it is the better thing to measure.
            rect = auto_rect(baseline if baseline is not None else pic, search,
                             _tuple(args.background, 3, "--background"), args.bg_tol)
        else:
            rect = _tuple(args.rect, 4, "--rect")
        check_rect_inside(rect, pic, "--rect")
        check_not_blank(pic, rect)
        results, unmatched = analyse(pic, rect, grid_w, grid_h, markers, baseline=baseline,
                                     color_tol=args.color_tol, diff_tol=args.diff_tol, block=block,
                                     scale=scale, px_slack=args.px_slack, min_area=args.min_area,
                                     max_area=args.max_area)
        reason = inconclusive_reason(results, unmatched)
    except InputError as exc:
        sys.stderr.write("check-overlay-alignment: %s\n" % exc)
        return 2
    out.write(format_report(results, unmatched, rect, grid_w, grid_h, (scale, block, args.px_slack), reason))
    if reason:
        sys.stderr.write("check-overlay-alignment: inconclusive, %s\n" % reason)
        return 2
    return 0 if all(r.passed for r in results) else 1


if __name__ == "__main__":
    sys.exit(run(sys.argv[1:], sys.stdout))

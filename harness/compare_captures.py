"""Compare two captures of the game window inside one rectangle: the "204-row map is the stock path, byte for byte"
check (FIX-001 Verification), made on pictures of the SAME save taken with the module on and with it off/stock.

What a fair comparison is. The two pictures are of the same save, same window size, same view (the whole-grid minimap
open, the camera and interface untouched). The window also holds things that change between two loads for reasons
unrelated to the minimap (a turn clock, cursor, an animated unit), so the comparison is made only inside the minimap's
own rectangle (`--rect X,Y,W,H`, measured once from a baseline picture) and reported as: identical (every pixel equal),
or the count of differing pixels, the largest per-channel difference and the bounding box of the differing pixels. Only
`byte_identical` proves byte-for-byte (`identical` also holds for the tolerated blink and for at most FAINT_MAX_PIXELS pixels off by at most
FAINT_MAX_DELTA level, owner decision 2026-12-14; the result names them and always carries the raw count and the raw maximum); a difference is shown, not explained away: look at the picture. Exit 0 identical,
1 different, 2 not comparable (size mismatch, a bad rectangle, a file that is not a PNG). Standard library only; it
reads two files and prints.

The same-view assumption is checked, not trusted. Given `--search X,Y,W,H --background R,G,B` (the area the minimap
can occupy and the colour behind it, read once from a calibration picture), the image's own rectangle is found in BOTH
pictures (the bounding box of the pixels that differ from the background by more than `--bg-tol`, default 8) and the
comparison is refused (exit 2, "views differ") when the two rectangles differ in size or position, or when `--rect` does
not hold the found one. `--rect-only` skips that check and says so on the result line ("VIEW NOT CHECKED"): a match
reported that way is weaker, and the report must say it.

Usage:  python3 -I compare_captures.py A.png B.png --rect X,Y,W,H --search X,Y,W,H --background R,G,B [--bg-tol N]
        python3 -I compare_captures.py A.png B.png --rect X,Y,W,H --rect-only
"""

from __future__ import annotations

import argparse
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))  # python3 -I does not add the script folder

import capture as s  # noqa: E402


BLINK_MIN, BLINK_MAX = 8, 24   # the shortest and longest side, in pixels, of a tolerated blink blob (the real one is 15x13)
BLINK_BLOBS = 2       # at most this many blobs are tolerated in one picture pair
BLINK_GREY = 16       # a blink pixel is grey: its channels differ by at most this much
BLINK_BRIGHT = 150    # and bright: its lowest channel is at least this

# The faint-difference tolerance (owner decision, 2026-12-14): a compare passes when at most FAINT_MAX_PIXELS pixels differ and none by more
# than FAINT_MAX_DELTA levels in any channel. Why: wpf run 5's anti-aliasing compare found 1 differing pixel of 37,961, by 1 level per
# channel (124,166,166 against 125,167,167), at the edge of the view box, where a resample or a dither of the compositor can move a single
# pixel by one level and the minimap itself is unchanged. The count is 4 (four times what was seen), a handful and no more: a real
# difference (a texture drawn wrong) changes whole areas, far over four pixels. Applied after the blink tolerance, to what is left of it,
# and switched off together with it by `--strict` / `tolerate_blink=False`; the result always carries the raw count and the raw maximum.
FAINT_MAX_PIXELS = 4
FAINT_MAX_DELTA = 1


def _blink_blobs(diffs: set[tuple[int, int]]) -> list[tuple[int, int, int, int, set[tuple[int, int]]]]:
    """8-connected groups of differing pixels, each as (x0, y0, x1, y1, pixels)."""
    left, out = set(diffs), []
    while left:
        stack = [left.pop()]
        group = set(stack)
        while stack:
            cx, cy = stack.pop()
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    nb = (cx + dx, cy + dy)
                    if nb in left:
                        left.discard(nb)
                        group.add(nb)
                        stack.append(nb)
        xs, ys = [p[0] for p in group], [p[1] for p in group]
        out.append((min(xs), min(ys), max(xs), max(ys), group))
    return out


def _is_blink(blob, a, b) -> bool:
    """The selected-unit marker blinks between white and light grey: a small, filled rectangle at the same place that is
    near-white/grey in BOTH pictures, so only its brightness differs. Any colour, or a blob of another shape or size, is not."""
    x0, y0, x1, y1, pixels = blob
    bw, bh = x1 - x0 + 1, y1 - y0 + 1
    if not (BLINK_MIN <= bw <= BLINK_MAX and BLINK_MIN <= bh <= BLINK_MAX) or len(pixels) < 0.9 * bw * bh:
        return False
    for pic in (a, b):
        abpp, rows = pic[2], pic[3]
        for (x, y) in pixels:
            px = rows[y][x * abpp:x * abpp + 3]
            if max(px) - min(px) > BLINK_GREY or min(px) < BLINK_BRIGHT:
                return False
    return True


def compare(a: tuple[int, int, int, list[bytes]], b: tuple[int, int, int, list[bytes]],
            rect: tuple[int, int, int, int], tolerate_blink: bool = True) -> dict:
    """Compare two decoded PNGs (read_png's result) inside rect = (x, y, w, h). Raises ValueError when they cannot be.
    The blinking selected-unit square (see _is_blink) is not a difference when `tolerate_blink`; it is reported as
    `tolerated_blink` (bounding boxes), and `raw_different` counts every differing pixel. What is left is also not a difference when
    `tolerate_blink` and it is at most FAINT_MAX_PIXELS pixels each at most FAINT_MAX_DELTA levels off (see there): it is reported as
    `tolerated_faint` ({count, max_delta, pixels}) and `byte_identical` says whether any pixel differed at all. `raw_max_channel_difference`
    is the largest per-channel difference over every differing pixel, tolerated or not."""
    (aw, ah, abpp, arows), (bw, bh, bbpp, brows) = a, b
    if (aw, ah, abpp) != (bw, bh, bbpp):
        raise ValueError(f"the pictures differ in size or format: {aw}x{ah}x{abpp} against {bw}x{bh}x{bbpp}")
    x, y, w, h = rect
    if w <= 0 or h <= 0 or x < 0 or y < 0 or x + w > aw or y + h > ah:
        raise ValueError(f"the rectangle {rect} is not inside the {aw}x{ah} picture")
    diffs: set[tuple[int, int]] = set()
    worst: dict[tuple[int, int], int] = {}
    for row in range(y, y + h):
        ra = arows[row][x * abpp:(x + w) * abpp]
        rb = brows[row][x * abpp:(x + w) * abpp]
        if ra == rb:
            continue
        for i in range(w):
            pa, pb = ra[i * abpp:(i + 1) * abpp], rb[i * abpp:(i + 1) * abpp]
            if pa != pb:
                diffs.add((x + i, row))
                worst[(x + i, row)] = max(abs(p - q) for p, q in zip(pa, pb, strict=True))
    raw = len(diffs)
    tolerated: list[tuple[int, int, int, int]] = []
    if tolerate_blink and diffs:
        blobs = _blink_blobs(diffs)
        ok = [bl for bl in blobs if _is_blink(bl, a, b)]
        if len(ok) <= BLINK_BLOBS:
            for bl in ok:
                diffs -= bl[4]
                tolerated.append((bl[0], bl[1], bl[2], bl[3]))
    tolerated_faint = None
    if tolerate_blink and diffs and len(diffs) <= FAINT_MAX_PIXELS and max(worst[p] for p in diffs) <= FAINT_MAX_DELTA:
        tolerated_faint = {"count": len(diffs), "max_delta": max(worst[p] for p in diffs), "pixels": sorted(diffs),
                           "limit_pixels": FAINT_MAX_PIXELS, "limit_delta": FAINT_MAX_DELTA}
        diffs = set()
    diff = len(diffs)
    box = None
    if diffs:
        box = (min(p[0] for p in diffs), min(p[1] for p in diffs), max(p[0] for p in diffs), max(p[1] for p in diffs))
    return {"pixels": w * h, "different": diff, "max_channel_difference": max((worst[p] for p in diffs), default=0),
            "bounding_box": box, "identical": diff == 0, "raw_different": raw, "tolerated_blink": tolerated,
            "tolerated_faint": tolerated_faint, "byte_identical": raw == 0,
            "raw_max_channel_difference": max(worst.values(), default=0)}


def find_rect(pic: tuple[int, int, int, list[bytes]], search: tuple[int, int, int, int], background: tuple[int, int, int],
              tol: int = 8) -> tuple[int, int, int, int] | None:
    """(x, y, w, h) of the bounding box of the pixels inside `search` that differ from `background` by more than `tol`
    in any channel; None when there are none. Read from the first three channels (RGB)."""
    w, h, bpp, rows = pic
    sx, sy, sw, sh = search
    if bpp < 3 or sw <= 0 or sh <= 0 or sx < 0 or sy < 0 or sx + sw > w or sy + sh > h:
        raise ValueError(f"the search area {search} is not inside the {w}x{h} picture (or the picture has no colour)")
    x0, y0, x1, y1 = w, h, -1, -1
    for row in range(sy, sy + sh):
        r = rows[row]
        for i in range(sx, sx + sw):
            px = r[i * bpp:i * bpp + 3]
            if any(abs(px[c] - background[c]) > tol for c in range(3)):
                x0, y0, x1, y1 = min(x0, i), min(y0, row), max(x1, i), max(y1, row)
    return None if x1 < 0 else (x0, y0, x1 - x0 + 1, y1 - y0 + 1)


def ring_samples(pic: tuple[int, int, int, list[bytes]], search: tuple[int, int, int, int], offset: int = 8,
                 width: int = 8, step: int = 2) -> list[tuple[int, int, tuple[int, int, int]]]:
    """Sample points (x, y, rgb) of a band `width` pixels wide that starts `offset` pixels outside `search` (clipped to the
    picture): the panel frame beside the minimap. It is the same in every in-game frame and is not on a loading screen. It
    starts `offset` pixels out because the search area sits a few pixels inside the minimap panel: a ring that touched it
    would hold minimap interior, which changes with what the map shows (a fogged map is black, a revealed one is not).
    Taken every `step` pixels."""
    w, h, bpp, rows = pic
    sx, sy, sw, sh = search
    ox0, oy0, ox1, oy1 = sx - offset, sy - offset, sx + sw + offset, sy + sh + offset          # the inner edge of the band
    x0, y0, x1, y1 = max(0, ox0 - width), max(0, oy0 - width), min(w, ox1 + width), min(h, oy1 + width)
    out = []
    for y in range(y0, y1, step):
        r = rows[y]
        for x in range(x0, x1, step):
            if ox0 <= x < ox1 and oy0 <= y < oy1:
                continue
            out.append((x, y, (r[x * bpp], r[x * bpp + 1], r[x * bpp + 2])))
    return out


def ring_match(pic: tuple[int, int, int, list[bytes]], samples: list[tuple[int, int, tuple[int, int, int]]],
               tol: int = 24) -> float:
    """The fraction of the reference ring samples that this picture shows within `tol` in every channel."""
    if not samples:
        return 0.0
    w, h, bpp, rows = pic
    ok = 0
    for x, y, rgb in samples:
        if x >= w or y >= h:
            continue
        r = rows[y]
        if all(abs(r[x * bpp + c] - rgb[c]) <= tol for c in range(3)):
            ok += 1
    return ok / len(samples)


def background_fraction(pic: tuple[int, int, int, list[bytes]], search: tuple[int, int, int, int],
                        background: tuple[int, int, int], tol: int = 8) -> float:
    """The fraction of the pixels inside `search` within `tol` of the background colour."""
    w, h, bpp, rows = pic
    sx, sy, sw, sh = search
    n = 0
    for y in range(sy, sy + sh):
        r = rows[y]
        for x in range(sx, sx + sw):
            if all(abs(r[x * bpp + c] - background[c]) <= tol for c in range(3)):
                n += 1
    return n / (sw * sh)


def change_fraction(a: tuple[int, int, int, list[bytes]], b: tuple[int, int, int, list[bytes]],
                    search: tuple[int, int, int, int]) -> float:
    """The fraction of the pixels inside `search` that differ between two frames (1.0 when they cannot be compared). Only the
    search area is looked at, never the main view, whose water and idle units move."""
    try:
        res = compare(a, b, search)
    except ValueError:
        return 1.0
    return res["different"] / res["pixels"]


def frames_stable(a: tuple[int, int, int, list[bytes]], b: tuple[int, int, int, list[bytes]],
                  search: tuple[int, int, int, int], max_fraction: float = 0.02) -> bool:
    """Two frames are the same screen when at most `max_fraction` of the search area differs (a blinking box or unit is allowed)."""
    return change_fraction(a, b, search) <= max_fraction


def image_fills(pic: tuple[int, int, int, list[bytes]], search: tuple[int, int, int, int],
                background: tuple[int, int, int], tol: int = 8, minimum: float = 0.10) -> str | None:
    """Why the minimap image cannot be told from its background in this picture (None: it can). The image is fitted to the
    panel, so at least `minimum` of the search area must differ from the background colour. A near-black, fogged map gives
    only a few dots (a bounding box of dots proves nothing: dots at the corners span the panel), and an overlay control
    measured on that could not fail meaningfully."""
    shown = 1.0 - background_fraction(pic, search, background, tol)
    if shown < minimum:
        return (f"only {shown:.1%} of the {search[2]}x{search[3]} search area differs from the background "
                f"(least {minimum:.0%}): a fogged, near-black map")
    return None


def clips_image(pic: tuple[int, int, int, list[bytes]], rect: tuple[int, int, int, int], tol: int = 16,
                similar: float = 0.8) -> str | None:
    """The name of an edge of `rect` where the picture continues past the rectangle (None: it does not). Along each edge that
    is not on the picture's border, the pixel just inside and the pixel just outside are compared; when at least `similar` of
    them are within `tol` the minimap image goes on beyond the rectangle, so a bounding box found inside it is smaller than
    the image and every position measured against it is off. The panel frame round the image is a different colour, so a
    rectangle that is exactly the image (or has the black bars of a narrower map inside it) is not flagged."""
    w, h, bpp, rows = pic
    x, y, rw, rh = rect

    def px(i: int, j: int) -> tuple[int, int, int]:
        r = rows[j]
        return r[i * bpp], r[i * bpp + 1], r[i * bpp + 2]

    def close(a: tuple[int, int, int], b: tuple[int, int, int]) -> bool:
        return all(abs(a[k] - b[k]) <= tol for k in range(3))

    edges = []
    if x > 0:
        edges.append(("left", [(px(x, j), px(x - 1, j)) for j in range(y, y + rh)]))
    if x + rw < w:
        edges.append(("right", [(px(x + rw - 1, j), px(x + rw, j)) for j in range(y, y + rh)]))
    if y > 0:
        edges.append(("top", [(px(i, y), px(i, y - 1)) for i in range(x, x + rw)]))
    if y + rh < h:
        edges.append(("bottom", [(px(i, y + rh - 1), px(i, y + rh)) for i in range(x, x + rw)]))
    for name, pairs in edges:
        if pairs and sum(1 for a, b in pairs if close(a, b)) / len(pairs) >= similar:
            return name
    return None


def view_problem(a: tuple[int, int, int, list[bytes]], b: tuple[int, int, int, list[bytes]], rect: tuple[int, int, int, int],
                 search: tuple[int, int, int, int], background: tuple[int, int, int], tol: int = 8) -> str | None:
    """Why the two pictures are not of the same view (None: they are): the image's rectangle is missing in one, differs
    in size or position, or is not inside the rectangle that will be compared."""
    ra, rb = find_rect(a, search, background, tol), find_rect(b, search, background, tol)
    if ra is None or rb is None:
        return f"no minimap image found in the search area in {'A' if ra is None else 'B'}"
    if ra != rb:
        return f"views differ: the minimap is at {ra} in A and {rb} in B"
    x, y, w, h = rect
    if not (x <= ra[0] and y <= ra[1] and x + w >= ra[0] + ra[2] and y + h >= ra[1] + ra[3]):
        return f"--rect {rect} does not hold the minimap image found at {ra}"
    return None


# Where the minimap panel lies in the game window, as fractions of the window (read from the Steam build's 2048x1152 window, wpf run 4,
# 2026-12-14: the panel interior is 1800,986 to 2043,1147; the search area is kept a few pixels inside it so the frame is not in it).
PANEL_FRACTIONS = (0.8789, 0.8559, 0.1187, 0.1406)
SEARCH_FRACTIONS = (0.8818, 0.8611, 0.1055, 0.1302)


def _scaled(w: int, h: int, fractions: tuple[float, float, float, float]) -> list[int]:
    x, y, fw, fh = fractions
    return [round(w * x), round(h * y), round(w * fw), round(h * fh)]


def derive_view(pic: tuple[int, int, int, list[bytes]]) -> dict:
    """The ``view.json`` content (search area, background colour, panel) read off one in-game picture of the window, with no person
    in the loop: the search and panel rectangles are the minimap panel's place in the window scaled to this picture, the background is
    the most common colour inside the search area (the black behind the image). Raises ValueError when the picture is too small
    or has no colour. It does not judge the picture (``image_fills`` and ``find_rect`` do, later)."""
    w, h, bpp, rows = pic
    if bpp < 3:
        raise ValueError("the picture has no colour")
    search = _scaled(w, h, SEARCH_FRACTIONS)
    panel = _scaled(w, h, PANEL_FRACTIONS)
    sx, sy, sw, sh = search
    if sw < 8 or sh < 8 or sx + sw > w or sy + sh > h:
        raise ValueError(f"the {w}x{h} picture is too small to place the minimap search area {search}")
    counts: dict[tuple[int, int, int], int] = {}
    for y in range(sy, sy + sh):
        r = rows[y]
        for x in range(sx, sx + sw):
            key = (r[x * bpp], r[x * bpp + 1], r[x * bpp + 2])
            counts[key] = counts.get(key, 0) + 1
    background = max(counts.items(), key=lambda kv: kv[1])[0]
    return {"search": search, "background": list(background), "panel": panel}


POPUP_BOX = (0.32, 0.25, 0.36, 0.43)   # x, y, w, h fractions of the window where the game's modal dialogs (Dawn of Man) are drawn
POPUP_SHARE = 0.5                      # at least this share of the box in the dialog's colours means a dialog is up
POPUP_SPREAD = 70                      # a dialog pixel: blue is its largest channel, its channels differ by at most this, it is not black


def popup_problem(pic: tuple[int, int, int, list[bytes]]) -> str | None:
    """Why this picture is not a clear game screen (None: it is): a modal dialog covers the middle of the window. The dialogs'
    panels are blue-grey (blue the largest channel, a small spread); terrain is green or brown, ocean has a larger spread and a
    fogged map is black. A heuristic of the picture alone, never a reading of the game: the game has no call that says a dialog is up."""
    w, h, bpp, rows = pic
    if bpp < 3:
        return "the picture has no colour"
    bx, by, bw, bh = POPUP_BOX
    x0, x1, y0, y1 = round(w * bx), round(w * (bx + bw)), round(h * by), round(h * (by + bh))
    hits = total = 0
    for y in range(y0, y1):
        r = rows[y]
        for x in range(x0, x1):
            px = r[x * bpp:x * bpp + 3]
            total += 1
            hi = max(px)
            if px[2] == hi and hi >= 25 and hi - min(px) <= POPUP_SPREAD:
                hits += 1
    share = hits / total if total else 0.0
    if share >= POPUP_SHARE:
        return f"{share:.0%} of the middle of the window is in a dialog's colours: a popup (the Dawn of Man, an exception) seems to be up"
    return None


def region_compare(a: tuple[int, int, int, list[bytes]], b: tuple[int, int, int, list[bytes]],
                   rect: tuple[int, int, int, int] | None = None, search: tuple[int, int, int, int] | None = None,
                   background: tuple[int, int, int] | None = None, tol: int = 8) -> dict:
    """One region of two pictures compared, for a caller that has no command line (``spike device-reset``). With ``search`` and
    ``background`` (a ``view.json``) the image's rectangle is found in A, the same-view check is made, and that rectangle (or ``rect``,
    when given) is compared: ``view_checked`` True. With ``rect`` alone the view is not checked (``view_checked`` False, the weaker
    result). Raises ValueError when the pictures are not comparable or the views differ."""
    if search is not None and background is not None:
        found = find_rect(a, search, background, tol)
        if found is None:
            raise ValueError("no minimap image found in the search area of the first picture")
        use = rect or found
        why = view_problem(a, b, use, search, background, tol)
        if why:
            raise ValueError(why)
        return {**compare(a, b, use), "rect": list(use), "view_checked": True}
    if rect is None:
        raise ValueError("a region compare needs a rectangle or a search area with its background")
    return {**compare(a, b, rect), "rect": list(rect), "view_checked": False}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("a", type=pathlib.Path)
    ap.add_argument("b", type=pathlib.Path)
    ap.add_argument("--rect", required=True, help="X,Y,W,H of the minimap in the picture")
    ap.add_argument("--search", help="X,Y,W,H the minimap image can occupy (for the same-view check)")
    ap.add_argument("--background", help="R,G,B behind the image")
    ap.add_argument("--bg-tol", type=int, default=8)
    ap.add_argument("--strict", action="store_true", help="count the blinking selected-unit square and the faint differences (FAINT_MAX_PIXELS pixels of "
                    "FAINT_MAX_DELTA level) as differences")
    ap.add_argument("--rect-only", action="store_true", help="skip the same-view check (the result says so)")
    args = ap.parse_args(argv)

    def nums(text: str, n: int, what: str) -> tuple[int, ...]:
        parts = tuple(int(v) for v in text.split(","))
        if len(parts) != n:
            raise ValueError(f"{what} wants {n} whole numbers")
        return parts

    try:
        rect = nums(args.rect, 4, "--rect")
        a, b = s.read_png(args.a.read_bytes()), s.read_png(args.b.read_bytes())
        if args.rect_only:
            checked = "VIEW NOT CHECKED"
        else:
            if not args.search or not args.background:
                raise ValueError("the same-view check needs --search and --background (or say --rect-only)")
            why = view_problem(a, b, rect, nums(args.search, 4, "--search"), nums(args.background, 3, "--background"),  # type: ignore[arg-type]
                               args.bg_tol)
            if why:
                raise ValueError(why)
            checked = "view checked"
        result = compare(a, b, rect, tolerate_blink=not args.strict)  # type: ignore[arg-type]
    except (ValueError, OSError, s.CaptureProblem) as exc:
        print(f"not comparable: {exc}", file=sys.stderr)
        return 2
    note = (" (blinking selected-unit square tolerated)" if result["tolerated_blink"] else "") + (
        f" (faint difference tolerated: {result['tolerated_faint']['count']} pixel(s), at most {result['tolerated_faint']['max_delta']} level)"
        if result["tolerated_faint"] else "")
    print(("IDENTICAL" if result["identical"] else "DIFFERENT") + note + f" ({checked}): {result}")
    return 0 if result["identical"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

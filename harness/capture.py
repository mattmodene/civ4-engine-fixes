"""``civ4-test spike capture``: grab the game window to a PNG for FIX-001's overlay test (read only towards the game).

``capture --out-dir D --name P`` grabs the game window (``import -window``, ``xwd -id`` with ``xwininfo``, then ffmpeg ``x11grab``) into a PNG
outside every repository (or under the output root); ``--calibrate`` tries every method and records which worked and the window geometry. The
window manager's hints (`xprop`, read only) tell a minimised window (refused, exit 9) from one that is only not drawn (covered, another workspace: tried, with a warning). A
picture that is blank or near black is an inconclusive capture, never a pass. Also the PNG reader and writer the comparison tools share.
Standard library only.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import shutil
import struct
import subprocess
import sys
import zlib

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))  # python3 -I does not add the script folder
import config  # noqa: E402
from common import EXIT_OK, HarnessError  # noqa: E402

EXIT_USAGE, EXIT_REFUSED = 2, 4
NAME_RULE = re.compile(r"[A-Za-z0-9_-]+")   # the only names `spike capture --name` takes (a dot is exit 2: run 20261216-030154)


EXIT_CAPTURE = 9


CAPTURE_METHODS = ("import", "xwd", "ffmpeg")  # the order calibrated in game 2026-12-01: import and xwd gave pixels


DEFAULT_WINDOW_TITLE = "Civ IV: Beyond The Sword"  # the game's X window title, measured in game 2026-12-01


CAPTURE_MIN_SIZE = (320, 240)  # a game window smaller than this is not the game (a tooltip, a tab strip)


BLANK_DOMINANT = 0.99          # a picture where one colour fills this share of the sampled pixels is blank


NEAR_BLACK_MAX = 16            # with `near_black=True` (the rendered whole-map capture), a flat or dominant colour whose every channel is at most this is accepted


PNG_SIG = b"\x89PNG\r\n\x1a\n"


class CaptureProblem(Exception):
    """One capture method did not give a usable picture (the reason is reported, never swallowed)."""


MINIMISED, NOT_DRAWN, VIEWABLE = "minimised", "not-drawn", "viewable"


class WindowNotShown(CaptureProblem):
    """The game's window exists but X does not show it as viewable. ``kind`` is MINIMISED (the window manager's own hints say iconic or
    hidden) or NOT_DRAWN (unmapped, not minimised: covered by another window, on another workspace, or a compositor that stops drawing a
    hidden window; xwininfo reports ``IsUnMapped`` for each of them, so the map state alone cannot tell them apart)."""

    def __init__(self, kind: str, message: str) -> None:
        super().__init__(message)
        self.kind = kind


def capture_run(argv: list[str], timeout: float) -> tuple[int, str]:
    """Run a capture or window tool (a read-only X client): (exit code, stdout + stderr). The seam tests replace."""
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, env=dict(os.environ))
    except subprocess.TimeoutExpired:
        return 124, f"{argv[0]} did not return in {timeout:.0f}s"
    except OSError as exc:
        return 127, f"{argv[0]}: {exc}"
    return p.returncode, p.stdout + p.stderr


def write_png(path: pathlib.Path, width: int, height: int, rgb_rows: list[bytes]) -> None:
    """An 8-bit RGB PNG (filter 0 on every row)."""
    import struct
    import zlib

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    raw = b"".join(b"\x00" + r for r in rgb_rows)
    path.write_bytes(PNG_SIG + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))


def read_png(data: bytes) -> tuple[int, int, int, list[bytes]]:
    """(width, height, bytes per pixel, unfiltered rows) of an 8-bit grey, grey+alpha, RGB or RGBA PNG, not interlaced."""
    import struct
    import zlib
    if data[:8] != PNG_SIG:
        raise CaptureProblem("the file is not a PNG")
    pos, idat, head = 8, [], None
    while pos + 8 <= len(data):
        n, kind = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + n]
        pos += 12 + n
        if kind == b"IHDR":
            if n != 13:
                raise CaptureProblem("the PNG header chunk has the wrong length")
            head = struct.unpack(">IIBBBBB", body)
        elif kind == b"IDAT":
            idat.append(body)
        elif kind == b"IEND":
            break
    if head is None or not idat:
        raise CaptureProblem("the PNG has no header or no image data")
    w, h, depth, ctype, _c, _f, interlace = head
    bpp = {0: 1, 4: 2, 2: 3, 6: 4}.get(ctype)
    if depth != 8 or bpp is None or interlace or w < 1 or h < 1:
        raise CaptureProblem("the PNG is not 8-bit grey/RGB/RGBA without interlacing")
    stride = w * bpp
    if w * h > (1 << 26):
        raise CaptureProblem("the PNG is larger than 67 million pixels")
    want = h * (stride + 1)
    try:
        dec = zlib.decompressobj()
        raw = dec.decompress(b"".join(idat), want + 1)  # bounded: a decompression bomb stops one byte over
    except zlib.error as exc:
        raise CaptureProblem(f"the PNG data is corrupt: {exc}") from None
    if len(raw) != want or not dec.eof:
        raise CaptureProblem("the PNG data has the wrong length")
    rows: list[bytes] = []
    prev = bytearray(stride)
    for y in range(h):
        ft = raw[y * (stride + 1)]
        cur = bytearray(raw[y * (stride + 1) + 1:(y + 1) * (stride + 1)])
        if ft > 4:
            raise CaptureProblem("the PNG has an unknown filter type")
        if ft:
            for i in range(stride):
                a = cur[i - bpp] if i >= bpp else 0
                b = prev[i]
                c = prev[i - bpp] if i >= bpp else 0
                if ft == 1:
                    pred = a
                elif ft == 2:
                    pred = b
                elif ft == 3:
                    pred = (a + b) >> 1
                else:
                    pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
                    pred = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                cur[i] = (cur[i] + pred) & 255
        rows.append(bytes(cur))
        prev = cur
    return w, h, bpp, rows


def _is_near_black(colour: bytes, bpp: int) -> bool:
    """Whether a sampled pixel (``bpp`` bytes: grey, grey+alpha, RGB or RGBA) is black or nearly so (colour channels only)."""
    channels = colour[:3] if bpp >= 3 else colour[:1]
    return all(c <= NEAR_BLACK_MAX for c in channels)


def picture_facts(png: pathlib.Path, near_black: bool = False) -> dict:
    """Size and flatness of a captured PNG; a picture that is one flat colour (a blank frame) is a CaptureProblem.

    ``near_black=True`` (the rendered whole-map capture, CEF-005 item 39) accepts a picture whose flat or dominant colour is black or
    nearly black (every channel at most ``NEAR_BLACK_MAX``), because space and deep ocean are legitimately black there; a flat or
    dominant colour that is not near black is still refused. The result then says ``near_black`` true."""
    try:
        data = png.read_bytes()
    except OSError as exc:
        raise CaptureProblem(f"no picture was written ({exc})") from None
    if not data:
        raise CaptureProblem("the picture file is empty")
    w, h, bpp, rows = read_png(data)
    first = rows[0][:bpp]
    if all(r == first * w for r in rows):
        if near_black and _is_near_black(first, bpp):
            return {"width": w, "height": h, "distinct_colours_sampled": 1, "near_black": True}
        raise CaptureProblem(f"blank: the {w}x{h} picture is one flat colour (a failed capture, never a pass)")
    # A frame with one stray pixel or a cursor is as blank as a flat one: ffmpeg x11grab returned "ok" in game on
    # 2026-12-01 with one sampled colour. Sample a grid of about 128 x 128 points and count the commonest colour.
    counts: dict[bytes, int] = {}
    total = 0
    step = max(1, w // 128)
    for r in rows[:: max(1, h // 128)]:
        for i in range(0, w, step):
            c = r[i * bpp:(i + 1) * bpp]
            counts[c] = counts.get(c, 0) + 1
            total += 1
    top_colour = max(counts, key=counts.__getitem__)
    top = counts[top_colour]
    if top >= BLANK_DOMINANT * total:
        if near_black and _is_near_black(top_colour, bpp):
            return {"width": w, "height": h, "distinct_colours_sampled": len(counts), "near_black": True}
        raise CaptureProblem(f"blank: one colour fills {100 * top / total:.1f}% of the {w}x{h} picture's sampled "
                             f"pixels ({len(counts)} colours sampled): a failed capture, never a pass")
    return {"width": w, "height": h, "distinct_colours_sampled": len(counts)}


def xwd_to_png(src: pathlib.Path, dest: pathlib.Path) -> None:
    """Decode an xwd dump (32 or 24 bits per pixel TrueColor, 8-bit channels) into an RGB PNG."""
    import struct
    data = src.read_bytes()
    if len(data) < 100:
        raise CaptureProblem("the xwd file is truncated")
    (hdr, ver, _fmt, _depth, w, h, _xo, order, _bu, _bbo, _bp, bpp, bpl, _vc, rm, gm, bm, _brgb, _ce, ncol) = \
        struct.unpack(">20I", data[:80])
    if ver != 7 or bpp not in (24, 32) or w < 1 or h < 1:
        raise CaptureProblem(f"unsupported xwd (version {ver}, {bpp} bits per pixel)")
    start = hdr + ncol * 12
    nb = bpp // 8
    idx = []
    for mask in (rm, gm, bm):
        shift = (mask & -mask).bit_length() - 1 if mask else -1
        if shift < 0 or mask != 0xFF << shift or shift % 8:
            raise CaptureProblem("unsupported xwd channel masks")
        idx.append(shift // 8 if order == 0 else nb - 1 - shift // 8)
    if len(data) < start + bpl * h:
        raise CaptureProblem("the xwd file is truncated")
    rows = []
    for y in range(h):
        row = data[start + y * bpl:start + y * bpl + w * nb]
        out = bytearray(w * 3)
        for k in range(3):
            out[k::3] = row[idx[k]::nb][:w]
        rows.append(bytes(out))
    write_png(dest, w, h, rows)


def window_geometry(wid: str, timeout: float) -> tuple[dict[str, int], str, str]:
    """(geometry, name, map state) of one window from `xwininfo -id` (read only)."""
    if not re.fullmatch(r"(0x[0-9a-fA-F]+|[0-9]+)", wid):
        raise CaptureProblem(f"not a window id: {wid!r}")
    rc, out = capture_run(["xwininfo", "-id", wid], timeout)
    if rc != 0:
        raise CaptureProblem(f"xwininfo -id {wid} failed (rc {rc}): {out.strip()[:200]}")
    geo = {}
    for key, label in (("x", "Absolute upper-left X"), ("y", "Absolute upper-left Y"), ("width", "Width"),
                       ("height", "Height")):
        m = re.search(rf"^\s*{label}:\s*(-?\d+)", out, re.M)
        if m is None:
            raise CaptureProblem(f"xwininfo did not report {label}")
        geo[key] = int(m.group(1))
    if geo["width"] < 1 or geo["height"] < 1:
        raise CaptureProblem(f"the window reports a {geo['width']}x{geo['height']} size")
    m = re.search(r'Window id: \S+ "([^"]*)"', out)
    st = re.search(r"^\s*Map State:\s*(\w+)", out, re.M)
    return geo, (m.group(1) if m else ""), (st.group(1) if st else "")


def window_presence(wid: str, state: str, timeout: float) -> str:
    """VIEWABLE when xwininfo says ``IsViewable``. Otherwise ask the window manager (``xprop -id``, read only): MINIMISED when its hints say
    ``Iconic`` or ``_NET_WM_STATE_HIDDEN``, else NOT_DRAWN. Occlusion itself is never reported by X (a covered window is still
    ``IsViewable``), so NOT_DRAWN is what a covered window looks like on a setup whose compositor unmaps it; it is also what another
    workspace looks like. A missing or failing xprop gives NOT_DRAWN, never MINIMISED: nothing is claimed that was not read."""
    if not state or state == "IsViewable":
        return VIEWABLE
    rc, out = capture_run(["xprop", "-id", wid, "WM_STATE", "_NET_WM_STATE"], timeout) if shutil.which("xprop") else (127, "")
    if rc == 0 and ("window state: Iconic" in out or "_NET_WM_STATE_HIDDEN" in out):
        return MINIMISED
    return NOT_DRAWN


def geometry_problem(geo: dict[str, int], expect: tuple[int, int] | None) -> str | None:
    """The second criterion for a window: not tiny, and (when the run fixed a resolution) exactly that."""
    if expect is not None and (geo["width"], geo["height"]) != expect:
        return f"it is {geo['width']}x{geo['height']}, not the expected {expect[0]}x{expect[1]}"
    if geo["width"] < CAPTURE_MIN_SIZE[0] or geo["height"] < CAPTURE_MIN_SIZE[1]:
        return f"it is only {geo['width']}x{geo['height']} (a game window is at least {CAPTURE_MIN_SIZE[0]}x{CAPTURE_MIN_SIZE[1]})"
    return None


def _presence_problem(wid: str, state: str, timeout: float, allow_not_drawn: bool) -> tuple[str, WindowNotShown | None]:
    """(presence kind, the refusal or None)."""
    kind = window_presence(wid, state, timeout)
    if kind == MINIMISED:
        return kind, WindowNotShown(MINIMISED, f"it is minimised (map state {state}, the window manager's hints say iconic or hidden)")
    if kind == NOT_DRAWN and not allow_not_drawn:
        return kind, WindowNotShown(NOT_DRAWN, f"it is not drawn (map state {state}, not minimised: covered by another window, on another "
                                               "workspace, or hidden by the compositor)")
    return kind, None


def find_window(args: argparse.Namespace) -> tuple[str, dict[str, int], str]:
    """`locate_window` without the presence."""
    return locate_window(args)[:3]


def locate_window(args: argparse.Namespace) -> tuple[str, dict[str, int], str, str]:
    """(window id, geometry, name) of the game's window: --window-id, else the one window of `xwininfo -root -tree`
    whose name contains --window-title (default "Civ IV: Beyond The Sword") AND whose geometry passes
    `geometry_problem`. Read only. Several that pass: stop, the caller names one with --window-id. A window that is not viewable is a
    `WindowNotShown`: MINIMISED always, NOT_DRAWN (covered, another workspace) unless ``args.allow_not_drawn`` (the capture, which then tries
    it and reports what it gets)."""
    allow = bool(getattr(args, "allow_not_drawn", False))
    if not shutil.which("xwininfo"):
        raise CaptureProblem("xwininfo is not installed (needed to find the window and its geometry)")
    expect = parse_window_size(args.expect_size) if getattr(args, "expect_size", None) else None
    wid, name = args.window_id, ""
    if not wid:
        rc, out = capture_run(["xwininfo", "-root", "-tree"], args.capture_timeout)
        if rc != 0:
            raise CaptureProblem(f"xwininfo -root -tree failed (rc {rc}): {out.strip()[:200]}")
        want = args.window_title.lower()
        titled = {m.group(1): m.group(2) for m in re.finditer(r'^\s*(0x[0-9a-fA-F]+)\s+"([^"]*)"', out, re.M)
                  if want in m.group(2).lower()}
        if not titled:
            raise CaptureProblem(f"no window with {args.window_title!r} in its name (the game is not running on this "
                                 "X display, or the title differs: pass --window-title or --window-id)")
        found, rejected = {}, []
        shown_by: dict[str, WindowNotShown] = {}
        presence_of: dict[str, str] = {}
        for cid, cname in sorted(titled.items()):
            cgeo, _n, cstate = window_geometry(cid, args.capture_timeout)
            presence_of[cid], shown = _presence_problem(cid, cstate, args.capture_timeout, allow)
            why = geometry_problem(cgeo, expect)
            if shown is not None:
                shown_by[cid] = shown
                rejected.append(f"{cid} {cname!r}: {shown}")
            elif why:
                rejected.append(f"{cid} {cname!r}: {why}")
            else:
                found[cid] = cname
        if not found:
            if shown_by and len(shown_by) == len(rejected):   # every candidate is a window that is not shown: say which way
                kinds = {e.kind for e in shown_by.values()}
                raise WindowNotShown(MINIMISED if MINIMISED in kinds else NOT_DRAWN,
                                     "a window has the title but is not shown: " + "; ".join(rejected))
            raise CaptureProblem("a window has the title but not the geometry of the game's: " + "; ".join(rejected))
        if len(found) > 1:
            raise CaptureProblem("several windows match " + ", ".join(f"{i} {n!r}" for i, n in sorted(found.items()))
                                 + ": pass --window-id")
        ((wid, name),) = found.items()
        presence = presence_of[wid]
    geo, wname, state = window_geometry(wid, args.capture_timeout)
    presence, shown = _presence_problem(wid, state, args.capture_timeout, allow)
    if shown is not None:
        raise WindowNotShown(shown.kind, f"window {wid} is not shown: {shown}")
    why = geometry_problem(geo, expect)
    if why:
        raise CaptureProblem(f"window {wid} is not the game's: {why}")
    return wid, geo, name or wname, presence


def session_locked(timeout: float) -> bool:
    """Whether the desktop session is locked (``loginctl show-session -p LockedHint``, read only; the caller's own session, or
    ``XDG_SESSION_ID`` when set). An absent or failing loginctl is "not known to be locked": False."""
    argv = ["loginctl", "show-session"] + ([os.environ["XDG_SESSION_ID"]] if os.environ.get("XDG_SESSION_ID") else []) + ["-p", "LockedHint", "--value"]
    rc, out = capture_run(argv, timeout)
    return rc == 0 and out.strip().lower() == "yes"


def display_check(args: argparse.Namespace) -> tuple[str, dict[str, int], str]:
    """`display_check_presence` without the presence."""
    return display_check_presence(args)[:3]


def display_check_presence(args: argparse.Namespace) -> tuple[str, dict[str, int], str, str]:
    """The cheap, read-only pre-check before a capture or before anything is changed for one: the session is not locked and the game's window
    is shown. Returns what ``find_window`` returns; otherwise raises HarnessError(9) saying "display not available: session locked", "window
    minimised (...)" or "window not drawn (...)" (covered, another workspace; not the same as minimised; refused here unless
    ``args.allow_not_drawn``, which only the capture sets) or the window problem as it is. Nothing is written, mapped or raised."""
    if session_locked(args.capture_timeout):
        raise HarnessError("display not available: session locked (loginctl LockedHint=yes); no capture can work until it is unlocked", EXIT_CAPTURE)
    try:
        return locate_window(args)
    except CaptureProblem as exc:
        why = str(exc)
        if isinstance(exc, WindowNotShown):
            why = f"window {'minimised' if exc.kind == MINIMISED else 'not drawn'} ({exc})"
        raise HarnessError(f"display not available: {why}", EXIT_CAPTURE) from None


def parse_window_size(text: str) -> tuple[int, int]:
    m = re.fullmatch(r"([0-9]+)x([0-9]+)", text.strip().lower())
    if m is None or int(m.group(1)) < 1 or int(m.group(2)) < 1:
        raise HarnessError(f"--expect-size must look like 2048x1152: {text!r}", EXIT_USAGE)
    return int(m.group(1)), int(m.group(2))


def capture_with(method: str, wid: str, geo: dict[str, int], part: pathlib.Path, timeout: float, near_black: bool = False) -> dict:
    """One method into `part` (a PNG); returns the picture's facts or raises CaptureProblem. ``near_black`` is passed to
    `picture_facts` (the rendered whole-map capture accepts black frames)."""
    if not shutil.which(method):
        raise CaptureProblem(f"{method} is not installed")
    if method == "import":
        rc, out = capture_run(["import", "-window", wid, str(part)], timeout)
    elif method == "xwd":
        xwd = part.with_suffix(".xwd")
        rc, out = capture_run(["xwd", "-id", wid, "-silent", "-out", str(xwd)], timeout)
        if rc == 0:
            try:
                xwd_to_png(xwd, part)
            except OSError as exc:
                raise CaptureProblem(f"xwd: could not convert its dump ({exc})") from None
            finally:
                xwd.unlink(missing_ok=True)  # our own temporary file
    else:
        display = os.environ.get("DISPLAY")
        if not display:
            raise CaptureProblem("DISPLAY is not set, so ffmpeg x11grab has no screen to read")
        rc, out = capture_run(["ffmpeg", "-y", "-loglevel", "error", "-f", "x11grab", "-video_size",
                               f"{geo['width']}x{geo['height']}", "-i", f"{display}+{geo['x']},{geo['y']}",
                               "-frames:v", "1", str(part)], timeout)
    if rc != 0:
        raise CaptureProblem(f"{method} failed (rc {rc}): {out.strip()[:200]}")
    return picture_facts(part, near_black)


def outside_every_repo(path: pathlib.Path) -> str | None:
    """Why `path` may not receive a capture (None: it may). Outside every repository, or under the output root."""
    p = path.resolve()
    work = config.work_dir().resolve()
    if p == work or work in p.parents:
        return None
    for d in (p, *p.parents):
        if (d / ".git").exists() or (d / ".svn").exists():
            return f"{path} is inside a repository ({d}); captures go outside every repository or under the output root"
    return None


def cmd_capture(args: argparse.Namespace) -> int:
    if not NAME_RULE.fullmatch(args.name):
        raise HarnessError(f"--name may only use letters, digits, '-' and '_': {args.name!r}", EXIT_USAGE)
    out_dir = pathlib.Path(args.out_dir)
    why = outside_every_repo(out_dir)
    if why:
        raise HarnessError(why, EXIT_REFUSED)
    methods = [args.method] if args.method != "auto" else list(CAPTURE_METHODS)
    final = out_dir / f"{args.name}.png"
    cal = out_dir / f"{args.name}-calibration.json"
    per_method = {m: out_dir / f"{args.name}-{m}.png" for m in methods} if args.calibrate else {}
    for p in (final, cal, *per_method.values()):
        if os.path.lexists(p):
            raise HarnessError(f"{p} exists; a capture is never overwritten (choose another --name)", EXIT_REFUSED)
    args.allow_not_drawn = True   # a covered window is tried (see window_presence); a minimised one is still refused
    try:
        wid, geo, wname, presence = display_check_presence(args)
    except HarnessError as exc:   # display not available (code 9): nothing was written
        print(f"spike: capture failed: {exc}", file=sys.stderr)
        return exc.code
    print(f"spike: window {wid} {wname!r} {geo['width']}x{geo['height']} at {geo['x']},{geo['y']}")
    not_drawn = presence == NOT_DRAWN
    if not_drawn:
        print(f"spike: warning: the window is not drawn right now (map state is not IsViewable, and it is not minimised: covered by another "
              "window, on another workspace, or hidden by the compositor); trying the capture anyway", file=sys.stderr)
    out_dir.mkdir(parents=True, exist_ok=True)
    results: dict[str, dict] = {}
    winner: str | None = None
    for m in methods:
        part = out_dir / f"{args.name}.{m}.part.png"
        if os.path.lexists(part):
            raise HarnessError(f"{part} exists (left by an earlier run); not touched", EXIT_REFUSED)
        try:
            facts = capture_with(m, wid, geo, part, args.capture_timeout)
            facts["matches_window_size"] = (facts["width"], facts["height"]) == (geo["width"], geo["height"])
            results[m] = {"ok": True, **facts}
            target = per_method[m] if args.calibrate else final
            try:
                os.link(part, target)  # no replace: an existing file is never overwritten
            except OSError as exc:
                raise CaptureProblem(f"{m}: the picture could not be kept as {target.name} ({exc})") from None
            print(f"spike: {m}: ok, {facts['width']}x{facts['height']} -> {target.name}")
            winner = winner or m
        except CaptureProblem as exc:
            results[m] = {"ok": False, "reason": str(exc)}
            print(f"spike: {m}: {exc}", file=sys.stderr)
        finally:
            part.unlink(missing_ok=True)  # our own temporary file
        if winner and not args.calibrate:
            break
    if args.calibrate:
        record = {"window_id": wid, "window_name": wname, "geometry": geo, "methods": results, "first_working": winner,
                  "session": {"XDG_SESSION_TYPE": os.environ.get("XDG_SESSION_TYPE"),
                              "wayland_display_set": bool(os.environ.get("WAYLAND_DISPLAY")),
                              "display_set": bool(os.environ.get("DISPLAY"))},
                  "note": "FIX-001 gaps 1 (a capture method that returns the picture) and 3 (the widget's framing, "
                          "from the pictures' content) are settled by reading this and the pictures"}
        with open(cal, "x", encoding="utf-8") as fh:
            fh.write(json.dumps(record, indent=2, sort_keys=True) + "\n")
        print(f"spike: calibration written to {cal.name}")
    if winner is None and not_drawn:
        print("spike: the window is not drawn, so no method could read its pixels (X cannot read a window that is not mapped): raise the window "
              "above the terminal (or to this workspace) and capture again, or capture by hand (FIX-001, Capture).", file=sys.stderr)
        return EXIT_CAPTURE
    if winner is None:
        print("spike: no capture method gave a picture: an inconclusive capture, never a pass. The operator captures by "
              "hand (FIX-001, Capture).", file=sys.stderr)
        return EXIT_CAPTURE
    return EXIT_OK

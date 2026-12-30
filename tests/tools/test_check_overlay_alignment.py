#!/usr/bin/env python3
"""tests/tools/test_check_overlay_alignment.py

Purpose: the tests of tools/check-overlay-alignment.py (FIX-001 Verification, "Overlay alignment: the
         deterministic test"), offline, on synthetic pictures generated here. A picture is a dark minimap
         rectangle on a grey window with a red square at every marker's predicted place; the cases move,
         remove, mirror and rescale the squares and require the verdict to follow: the aligned picture
         passes, a marker moved by two plots fails, a missing marker fails, a mirrored overlay fails, an
         overlay drawn at the engine's scale over an image drawn at ours fails, a shift inside the tolerance
         passes. The decoder is tested over every PNG row filter and over PPM; the inputs the tool must
         refuse (blank capture, rectangle outside the picture, bad lists) exit 2; and two runs give the
         same bytes.
Authors: Matt Modene (@mattmodene)

Run through `make test` (python3 -I -B tests/tools/test_check_overlay_alignment.py, from the repository
root). Every picture is built in memory or in a temporary directory; no game screenshot and no game byte
is read or kept. There is no clock and no random number: the pictures are functions of the case. Exit 0
when every case behaves as expected, 1 otherwise.
"""

import importlib.util
import io
import os
import struct
import sys
import tempfile
import zlib

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOOL = os.path.join(ROOT, "tools", "check-overlay-alignment.py")
spec = importlib.util.spec_from_file_location("check_overlay_alignment", TOOL)
T = importlib.util.module_from_spec(spec)
sys.modules["check_overlay_alignment"] = T
spec.loader.exec_module(T)

failures = 0
cases = 0


def report(ok, what, detail=""):
    global failures, cases
    cases += 1
    if ok:
        print("ok    %s" % what)
    else:
        failures += 1
        print("FAIL  %s%s" % (what, (": " + detail) if detail else ""))


WINDOW = (1280, 720)
RECT = (100, 60, 800, 400)        # where the synthetic image sits in the window
GREY, DARK, RED = (90, 90, 90), (20, 20, 20), (255, 0, 0)


def marker_plots(w, h):
    """The marker plots of the design (FIX-001): five, none of them symmetric under a flip or a transpose."""
    return [("m1", 2, 2), ("m2", w - 3, h // 4), ("m3", w // 2, h - 3), ("m4", (3 * w) // 4, (3 * h) // 4),
            ("m5", w // 5, h // 2)]


def marker_text(w, h, plots=None, color=RED, geometry="scale 8\nblock 1\n"):
    lines = ["# synthetic list", "grid %d %d" % (w, h)] + geometry.splitlines() + ["color %d %d %d" % color]
    for name, x, y in (plots if plots is not None else marker_plots(w, h)):
        lines.append("marker %s %d %d" % (name, x, y))
    return "\n".join(lines) + "\n"


def make_rows(rect=RECT, squares=()):
    """Window rows: grey, the image rectangle dark, a 5x5 red square centred on each (x, y) in `squares`."""
    w, h = WINDOW
    px = [[GREY] * w for _ in range(h)]
    rx, ry, rw, rh = rect
    for y in range(ry, ry + rh):
        for x in range(rx, rx + rw):
            px[y][x] = DARK
    for cx, cy in squares:
        for y in range(int(cy) - 2, int(cy) + 3):
            for x in range(int(cx) - 2, int(cx) + 3):
                if 0 <= x < w and 0 <= y < h:
                    px[y][x] = RED
    return px


def to_bytes(px):
    return [bytes(c for p in row for c in p) for row in px]


def centres(w, h, plots, rect=RECT, mirror_x=False, mirror_y=False, fx=1.0, fy=1.0, dx=0.0, dy=0.0):
    """Pixel centre of each plot's marker, from the design's expected position, optionally distorted."""
    rx, ry, rw, rh = rect
    out = []
    for _n, x, y in plots:
        u, v = T.expected_position(w, h, x, y)
        if mirror_x:
            u = 1 - u
        if mirror_y:
            v = 1 - v
        out.append((rx + (u * fx) * rw + dx, ry + (v * fy) * rh + dy))
    return out


def picture(squares, rect=RECT):
    return T.Picture(WINDOW[0], WINDOW[1], to_bytes(make_rows(rect, squares)))


def verdicts(pic, text, rect=RECT, **kw):
    w, h, markers = T.parse_markers(text)
    results, unmatched = T.analyse(pic, rect, w, h, markers, **kw)
    return results, unmatched


def all_pass(results):
    return all(r.passed for r in results)


def write_png(path, pic, filter_type=0):
    with open(path, "wb") as f:
        f.write(T.encode_png(pic.width, pic.height, pic.rows, filter_type))


def cli(args):
    out = io.StringIO()
    err = io.StringIO()
    old = sys.stderr
    sys.stderr = err
    try:
        code = T.run(args, out)
    finally:
        sys.stderr = old
    return code, out.getvalue(), err.getvalue()


def main():
    G = (232, 224)  # a grid that stock draws wrongly (scale 8): the design's second map
    plots = marker_plots(*G)
    text = marker_text(*G)

    # 1. Aligned: every marker passes, and the expected positions are what the plot maths says.
    good = picture(centres(*G, plots))
    res, extra = verdicts(good, text, scale=8)
    report(all_pass(res) and len(res) == 5 and extra == 0, "aligned picture: all five markers pass")
    u, v = T.expected_position(232, 224, 2, 2)
    report(abs(u - 2.5 / 232) < 1e-12 and abs(v - (224 - 2 - 1 + 0.5) / 224) < 1e-12,
           "expected position: plot (2,2) is near the west edge and near the south (bottom) edge")

    # 2. Misplaced: one marker two plots east of where it belongs must fail, the others still pass.
    moved = list(centres(*G, plots))
    moved[1] = (moved[1][0] - 2 * RECT[2] / 232, moved[1][1])
    res, _ = verdicts(picture(moved), text, scale=8)
    report([r.passed for r in res] == [True, False, True, True, True] and res[1].note == "misplaced",
           "misplaced marker (two plots) fails, the others pass", str([r.passed for r in res]))

    # 3. Missing: a marker with no square must fail with "not found".
    gone = list(centres(*G, plots))
    del gone[3]
    res, _ = verdicts(picture(gone), text, scale=8)
    report([r.passed for r in res] == [True, True, True, False, True] and res[3].note == "not found",
           "missing marker fails as not found", str([(r.passed, r.note) for r in res]))

    # 4. A shift inside the tolerance passes (a quarter of a plot), one beyond it fails (a whole plot).
    cell_x = RECT[2] / 232
    res, _ = verdicts(picture(centres(*G, plots, dx=0.25 * cell_x)), text, scale=8)
    report(all_pass(res), "a quarter-plot shift is inside the tolerance")
    res, _ = verdicts(picture(centres(*G, plots, dx=1.0 * cell_x)), text, scale=8)
    report(not any(r.passed for r in res), "a whole-plot shift of every marker fails every marker")

    # 5. Mirrored overlay (flipped east-west, or north-south) must fail: the marker set is asymmetric.
    for kw, what in (({"mirror_x": True}, "east-west"), ({"mirror_y": True}, "north-south")):
        res, _ = verdicts(picture(centres(*G, plots, **kw)), text, scale=8)
        report(not all_pass(res), "overlay mirrored %s fails" % what, str([r.passed for r in res]))

    # 6. Scale mismatch: the overlay drawn at 80% of the image's extent (an engine scale of 8 against our 10, say).
    res, _ = verdicts(picture(centres(*G, plots, fx=0.8, fy=0.8)), text, scale=10)
    report(not all_pass(res) and not res[1].passed and not res[2].passed,
           "overlay at 80% of the image extent fails at the far markers")

    # 7. The tolerance formula: half a plot plus a texel; the pixel floor on a small rectangle.
    tu, tv = T.tolerance(232, 224, 800, 400, 1, 8, 2.0)
    report(abs(tu - max((0.5 + 0.125) / 232, 2 / 800)) < 1e-12 and abs(tv - max((0.5 + 0.125) / 224, 2 / 400)) < 1e-12,
           "tolerance: half a plot plus one texel, or the pixel floor")
    tu, _ = T.tolerance(512, 207, 100, 100, 1, 1, 2.0)
    report(abs(tu - 0.02) < 1e-12, "tolerance: the pixel floor wins when a plot is below a pixel")
    tu, _ = T.tolerance(400, 400, 4000, 4000, 3, 1, 2.0)
    report(abs(tu - 2.5 / 400) < 1e-12, "tolerance: block sampling widens it by half a block")

    # 8. Other sizes of the design: every marker of each aligned picture passes, and a mirrored one fails.
    for g in ((132, 88), (256, 204), (128, 400), (400, 128)):
        pl = marker_plots(*g)
        tx = marker_text(*g)
        res, _ = verdicts(picture(centres(*g, pl)), tx)
        mir, _ = verdicts(picture(centres(*g, pl, mirror_y=True)), tx)
        report(all_pass(res) and not all_pass(mir), "grid %dx%d: aligned passes, mirrored fails" % g,
               str(([r.passed for r in res], [r.passed for r in mir])))

    # 9. Baseline mode: the markers are the pixels that differ from a picture without them; colour is not used.
    base = picture([])
    bltext = "grid 232 224\nscale 8\nblock 1\n" + "".join("marker %s %d %d\n" % p for p in plots)
    res, _ = verdicts(good, bltext, baseline=base, scale=8)
    report(all_pass(res), "baseline mode: aligned passes with no marker colour given")
    res, _ = verdicts(picture(moved), bltext, baseline=base, scale=8)
    report(not res[1].passed, "baseline mode: a misplaced marker fails")

    # 10. Per-marker colours: two colours do not claim each other's blobs.
    blue = (0, 0, 255)
    sq = centres(*G, plots)
    px = make_rows(RECT, sq[:4])
    cx, cy = sq[4]
    for y in range(int(cy) - 2, int(cy) + 3):
        for x in range(int(cx) - 2, int(cx) + 3):
            px[y][x] = blue
    lines = text.splitlines()
    lines[-1] += " 0 0 255"
    res, _ = verdicts(T.Picture(WINDOW[0], WINDOW[1], to_bytes(px)), "\n".join(lines) + "\n", scale=8)
    report(all_pass(res), "per-marker colour: the blue marker is found by its own colour")

    # 11. Automatic rectangle: the image's bounding box is found from the background colour.
    w, h, markers = T.parse_markers(text)
    found = T.auto_rect(good, (50, 30, 1000, 500), GREY, 24)
    report(found == RECT, "auto rectangle equals the drawn rectangle", str(found))

    # 12. Determinism: two runs write the same bytes; every scan is a function of the inputs.
    r1 = T.format_report(*verdicts(good, text, scale=8), RECT, 232, 224)
    r2 = T.format_report(*verdicts(good, text, scale=8), RECT, 232, 224)
    report(r1 == r2 and r1.endswith("RESULT: PASS (5 of 5 markers passed)\n"), "two runs give the same report")

    # 13. Files, the decoder over every PNG filter and PPM, and the command line's exit statuses.
    with tempfile.TemporaryDirectory() as d:
        mlist = os.path.join(d, "markers.txt")
        with open(mlist, "w") as f:
            f.write(text)
        for ft in range(5):
            p = os.path.join(d, "good%d.png" % ft)
            write_png(p, good, ft)
            back = T.load_picture(p)
            report(back.rows == good.rows and (back.width, back.height) == WINDOW, "PNG filter %d round-trips" % ft)
        ppm = os.path.join(d, "good.ppm")
        with open(ppm, "wb") as f:
            f.write(b"P6\n# c\n%d %d\n255\n" % WINDOW + b"".join(good.rows))
        report(T.load_picture(ppm).rows == good.rows, "PPM reads")

        rect_arg = "%d,%d,%d,%d" % RECT
        png = os.path.join(d, "aligned.png")
        code, out1, _ = cli([png, mlist, "--rect", rect_arg, "--scale", "8"])
        report(code == 2, "unreadable picture exits 2", "exit %d" % code)
        write_png(png, good, 4)
        code, out1, _ = cli([png, mlist, "--rect", rect_arg, "--scale", "8"])
        code2, out2, _ = cli([png, mlist, "--rect", rect_arg, "--scale", "8"])
        report(code == 0 and out1 == out2 and "RESULT: PASS" in out1, "CLI: aligned picture exits 0, same output twice")

        bad = os.path.join(d, "bad.png")
        write_png(bad, picture(moved), 1)
        code, out, _ = cli([bad, mlist, "--rect", rect_arg, "--scale", "8"])
        report(code == 1 and "FAIL (misplaced)" in out and "RESULT: FAIL" in out, "CLI: misplaced marker exits 1")
        write_png(bad, picture(gone), 2)
        code, out, _ = cli([bad, mlist, "--rect", rect_arg, "--scale", "8"])
        report(code == 1 and "FAIL (not found)" in out, "CLI: missing marker exits 1")

        code, out, _ = cli([png, mlist, "--rect", "auto", "--search", "50,30,1000,500", "--background", "90,90,90",
                            "--scale", "8"])
        report(code == 0, "CLI: --rect auto passes the aligned picture")

        # Refusals, each exit 2.
        blank = os.path.join(d, "blank.png")
        write_png(blank, T.Picture(WINDOW[0], WINDOW[1], [bytes(GREY) * WINDOW[0]] * WINDOW[1]))
        code, _, err = cli([blank, mlist, "--rect", rect_arg])
        report(code == 2 and "flat colour" in err, "blank capture exits 2, not a failed alignment")
        code, _, _ = cli([png, mlist, "--rect", "1200,700,800,400"])
        report(code == 2, "rectangle outside the picture exits 2")
        for what, body in (("no grid", "scale 1\nblock 1\nmarker a 1 1 255 0 0\n"),
                           ("no scale", "grid 10 10\nblock 1\ncolor 255 0 0\nmarker a 1 1\n"),
                           ("no block", "grid 10 10\nscale 1\ncolor 255 0 0\nmarker a 1 1\n"),
                           ("scale and block both above 1", "grid 10 10\nscale 2\nblock 2\ncolor 255 0 0\nmarker a 1 1\n"),
                           ("plot off the grid", "grid 10 10\nscale 1\nblock 1\ncolor 255 0 0\nmarker a 10 1\n"),
                           ("duplicate name", "grid 10 10\nscale 1\nblock 1\ncolor 255 0 0\nmarker a 1 1\nmarker a 2 2\n"),
                           ("no colour", "grid 10 10\nscale 1\nblock 1\nmarker a 1 1\n"),
                           ("colour out of range", "grid 10 10\nscale 1\nblock 1\ncolor 300 0 0\nmarker a 1 1\n"),
                           ("no markers", "grid 10 10\nscale 1\nblock 1\ncolor 255 0 0\n"),
                           ("unknown directive", "grid 10 10\nscale 1\nblock 1\nfoo 1\n")):
            bl = os.path.join(d, "bad-list.txt")
            with open(bl, "w") as f:
                f.write(body)
            code, _, _ = cli([png, bl, "--rect", rect_arg])
            report(code == 2, "marker list refused (%s) exits 2" % what, "exit %d" % code)
        trunc = os.path.join(d, "trunc.png")
        with open(trunc, "wb") as f:
            f.write(T.encode_png(WINDOW[0], WINDOW[1], good.rows)[:200])
        code, _, _ = cli([trunc, mlist, "--rect", rect_arg])
        report(code == 2, "truncated PNG exits 2")

        # A header chunk of the wrong length is refused with exit 2, not an uncaught exception.
        short = os.path.join(d, "short-ihdr.png")
        with open(short, "wb") as f:
            f.write(T.PNG_SIGNATURE + b"\x00\x00\x00\x02IHDR\x00\x00\x00\x00\x00\x00"
                    + b"\x00\x00\x00\x00IDAT\x00\x00\x00\x00\x00\x00\x00\x00IEND\x00\x00\x00\x00")
        code, _, err = cli([short, mlist, "--rect", rect_arg])
        report(code == 2 and "header chunk" in err, "PNG header chunk of the wrong length exits 2", "exit %s" % code)

        # An infinite or NaN pixel floor would widen the tolerance to everything: refused, exit 2.
        for slack in ("inf", "nan", "-1"):
            code, _, _ = cli([bad, mlist, "--rect", rect_arg, "--scale", "8", "--px-slack", slack])
            report(code == 2, "--px-slack %s is refused (exit 2)" % slack, "exit %s" % code)


        # --- 2026-12-01 review fixes: clutter is inconclusive (O1), the list carries the geometry (O2),
        # --- the decoder is bounded and checked (O4), the auto rectangle follows the baseline (O5).
        bltxt = os.path.join(d, "bl-markers.txt")
        with open(bltxt, "w") as f:
            f.write("grid 232 224\nscale 8\nblock 1\n" + "".join("marker %s %d %d\n" % p for p in plots))
        basep = os.path.join(d, "base.png")
        write_png(basep, base)
        goodp = os.path.join(d, "good-bl.png")
        write_png(goodp, good)
        bl = [goodp, bltxt, "--rect", rect_arg, "--baseline", basep]
        code, out, _ = cli(bl)
        report(code == 0 and "RESULT: PASS" in out and "tolerance 0.625 x 1.120 plots" in out,
               "baseline CLI: aligned exits 0 and the report states the tolerance in plots", "exit %s" % code)

        # O1: a lattice of 2x2 dots with no marker placed used to pass; it is exit 2 now.
        rows = [bytearray(r) for r in base.rows]
        for y in range(RECT[1] + 2, RECT[1] + RECT[3] - 2, 3):
            for x in range(RECT[0] + 2, RECT[0] + RECT[2] - 2, 3):
                for dy in (0, 1):
                    for dx in (0, 1):
                        rows[y + dy][3 * (x + dx):3 * (x + dx) + 3] = bytes((255, 255, 255))
        noise = T.Picture(base.width, base.height, [bytes(r) for r in rows])
        res, extra = verdicts(noise, bltext, baseline=base, scale=8)
        report(T.inconclusive_reason(res, extra) is not None, "noise field: inconclusive_reason names clutter")
        noisep = os.path.join(d, "noise.png")
        write_png(noisep, noise)
        code, out, err = cli([noisep, bltxt, "--rect", rect_arg, "--baseline", basep])
        report(code == 2 and "INCONCLUSIVE" in out and "clutter" in err, "noise field: exit 2, never a pass",
               "exit %s" % code)

        # The allowance: the markers plus two stray blobs pass; a third stray one is inconclusive.
        def with_strays(n):
            sq = list(centres(*G, plots))
            return picture(sq + [(RECT[0] + 20 + 40 * k, RECT[1] + 200) for k in range(n)])
        for n, want in ((2, 0), (3, 2)):
            sp = os.path.join(d, "strays%d.png" % n)
            write_png(sp, with_strays(n))
            code, _, _ = cli([sp, bltxt, "--rect", rect_arg, "--baseline", basep])
            report(code == want, "%d stray blobs beside the five markers exit %d" % (n, want), "exit %s" % code)

        # A marker with two blobs inside its tolerance is ambiguous, not a pass.
        prow = make_rows(RECT, list(centres(*G, plots))[1:])     # every marker but m1 as a 5x5 square
        cx, cy = centres(*G, plots)[0]
        for ox in (-2, 1):       # two 2x2 blobs 3 px apart (a one-pixel gap), each within 2 px of m1's place
            for yy in (int(cy) - 1, int(cy)):
                for xx in (int(cx) + ox, int(cx) + ox + 1):
                    prow[yy][xx] = RED
        tp = os.path.join(d, "twin.png")
        write_png(tp, T.Picture(WINDOW[0], WINDOW[1], to_bytes(prow)))
        code, _, err = cli([tp, bltxt, "--rect", rect_arg, "--baseline", basep])
        report(code == 2 and "ambiguous" in err, "two blobs inside one marker's tolerance exit 2",
               "exit %s %s" % (code, err.strip()))

        # O2: the list carries the geometry; a list without it, and a flag against it, are refused.
        noscale = os.path.join(d, "noscale.txt")
        with open(noscale, "w") as f:
            f.write(text.replace("scale 8\nblock 1\n", ""))
        code, _, err = cli([png, noscale, "--rect", rect_arg])
        report(code == 2 and "scale" in err, "a list without scale and block is refused", "exit %s" % code)
        code, _, err = cli([png, mlist, "--rect", rect_arg, "--scale", "1"])
        report(code == 2 and "contradicts" in err, "--scale against the list's scale is refused", "exit %s" % code)
        code, _, err = cli([png, mlist, "--rect", rect_arg, "--block", "2"])
        report(code == 2 and "contradicts" in err, "--block against the list's block is refused", "exit %s" % code)
        code, _, _ = cli([png, mlist, "--rect", rect_arg, "--scale", "8", "--block", "1"])
        report(code == 0, "flags that agree with the list change nothing")
        for flag, val in (("--px-slack", "5"), ("--color-tol", "200"), ("--diff-tol", "200"), ("--diff-tol", "1"),
                          ("--max-area", "100000")):
            code, _, _ = cli([png, mlist, "--rect", rect_arg, flag, val])
            report(code == 2, "%s %s is outside the bound (exit 2)" % (flag, val), "exit %s" % code)

        # O4: a corrupted checksum and a decompression bomb are refused with exit 2.
        raw = bytearray(T.encode_png(WINDOW[0], WINDOW[1], good.rows))
        raw[100] ^= 0xFF  # inside IDAT's data
        badcrc = os.path.join(d, "badcrc.png")
        with open(badcrc, "wb") as f:
            f.write(bytes(raw))
        code, _, err = cli([badcrc, mlist, "--rect", rect_arg])
        report(code == 2 and "checksum" in err, "a corrupted PNG chunk is refused by its checksum", "exit %s" % code)

        def chunk(kind, body):
            return (struct.pack(">I", len(body)) + kind + body
                    + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF))
        bomb = os.path.join(d, "bomb.png")
        with open(bomb, "wb") as f:
            f.write(T.PNG_SIGNATURE + chunk(b"IHDR", struct.pack(">IIBBBBB", 4, 4, 8, 2, 0, 0, 0))
                    + chunk(b"IDAT", zlib.compress(bytes(50_000_000), 9)) + chunk(b"IEND", b""))
        code, _, err = cli([bomb, mlist, "--rect", "0,0,4,4"])
        report(code == 2 and "longer than its size" in err, "a decompression bomb is cut off at its size (exit 2)",
               "exit %s %s" % (code, err.strip()))

        # O6: RGBA and grey pictures decode to the same rows.
        def raw_png(ctype, bpp, pixel_rows):
            raw_data = b"".join(b"\x00" + bytes(r) for r in pixel_rows)
            return (T.PNG_SIGNATURE + chunk(b"IHDR", struct.pack(">IIBBBBB", len(pixel_rows[0]) // bpp,
                                                               len(pixel_rows), 8, ctype, 0, 0, 0))
                    + chunk(b"IDAT", zlib.compress(raw_data)) + chunk(b"IEND", b""))
        rgba = os.path.join(d, "rgba.png")
        with open(rgba, "wb") as f:
            f.write(raw_png(6, 4, [[10, 20, 30, 255, 40, 50, 60, 0], [1, 2, 3, 4, 5, 6, 7, 8]]))
        grey = os.path.join(d, "grey.png")
        with open(grey, "wb") as f:
            f.write(raw_png(0, 1, [[7, 200], [0, 255]]))
        a, g = T.load_picture(rgba), T.load_picture(grey)
        report(a.rows == [bytes([10, 20, 30, 40, 50, 60]), bytes([1, 2, 3, 5, 6, 7])]
               and g.rows == [bytes([7, 7, 7, 200, 200, 200]), bytes([0, 0, 0, 255, 255, 255])],
               "RGBA (alpha dropped) and grey (replicated) PNG decode")

        # O5: --rect auto measures the baseline, so a stray mark outside the image cannot enlarge it.
        stray = list(centres(*G, plots)) + [(RECT[0] + RECT[2] + 60, RECT[1] + 100)]
        sp = os.path.join(d, "outside.png")
        write_png(sp, picture(stray))
        code, out, _ = cli([sp, bltxt, "--rect", "auto", "--search", "50,30,1100,500", "--background", "90,90,90",
                            "--baseline", basep])
        report(code == 0 and out.splitlines()[0].startswith("rect %d,%d,%d,%d" % RECT),
               "--rect auto with a baseline measures the baseline, not the marker picture", "exit %s" % code)

    print("%d cases, %d failed" % (cases, failures))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())

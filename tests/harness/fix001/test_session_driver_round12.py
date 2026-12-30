"""The overlay measured the image inside the search area, which sits a few pixels inside the minimap panel; a revealed
minimap fills the panel, so the rectangle was too small and every marker "misplaced". The measuring area is now the whole panel
interior (view.json "panel"); a real revealed pair is the fixture. The reveal is automatic."""
import json
import random
import subprocess
import sys

import capture  # noqa: E402
import spike as s
import compare_captures as cc
import session_driver as d
from test_session_driver import Fake, drv, obs

from support import FIXTURES as FIX, panel_file, panel_png  # noqa: E402
LIST = FIX / "civml-mk-132x88-markers.txt"
# The real pair is cropped to x 1780-2048, y 960-1152 of the 2048x1152 window: the panel interior (1799,985,245,163) becomes
# (19,25,245,163), and the search area kept 4 px inside it (1803,993,236,150) becomes (23,33,236,150).
PANEL, INSET = (19, 25, 245, 163), (23, 33, 236, 150)


def run_tool(shot, base, search, lst=LIST):
    p = subprocess.run([sys.executable, "-I", str(d.OVERLAY_TOOL), str(shot), str(lst), "--rect", "auto", "--search",
                        ",".join(str(v) for v in search), "--background", "0,0,0", "--baseline", str(base)],
                       capture_output=True, text=True)
    return p.returncode, p.stdout + p.stderr


# ------------------------------------------------------------------ the real pair

def test_the_real_revealed_pair_passes_when_measured_in_the_whole_panel(tmp_path):
    rc, out = run_tool(panel_file(tmp_path, "panel-132x88-markers"), panel_file(tmp_path, "panel-132x88-baseline"), PANEL)
    assert rc == 0 and "RESULT: PASS (5 of 5 markers passed)" in out, out


def test_the_same_pair_measured_in_the_inset_area_is_misplaced_and_the_driver_says_why(tmp_path):
    rc, out = run_tool(panel_file(tmp_path, "panel-132x88-markers"), panel_file(tmp_path, "panel-132x88-baseline"), INSET)
    assert rc == 1 and "misplaced" in out                                    # the live failure, reproduced
    pic = capture.read_png(panel_png("panel-132x88-baseline"))
    assert cc.clips_image(pic, INSET) is not None                            # the inset area clips the image
    assert cc.clips_image(pic, PANEL) is None                                # the whole panel does not


def overlay_row(view, tmp_path):
    cap = tmp_path / "caps"
    cap.mkdir()
    for n, src in (("p-baseline", "panel-132x88-baseline"), ("p-markers", "panel-132x88-markers")):
        (cap / f"{n}.png").write_bytes(panel_png(src))
    st = d.Step("s", "x", (132, 88), "markers", base="civml-mk-132x88", min_wait=0, actions=("overlay:p",))
    env = Fake([(None, ""), (obs(132, 88), "")])
    env.run = lambda argv: (lambda p: (p.returncode, p.stdout + p.stderr))(
        subprocess.run(argv, capture_output=True, text=True))
    dr = drv(env, [st], view=view, cap_dir=cap)
    dr.marker_dir = FIX
    dr.cap_actual, dr.cap_bad = {"p-baseline": "p-baseline", "p-markers": "p-markers"}, set()
    dr.run()
    return dr.rows[0]


def test_the_driver_passes_the_real_pair_with_a_panel_in_view_json(tmp_path):
    row = overlay_row(d.View(INSET, (0, 0, 0), None, PANEL), tmp_path)
    assert row.status == "PASS", row.detail


def test_the_driver_refuses_a_search_area_that_clips_the_image_instead_of_failing_the_markers(tmp_path):
    row = overlay_row(d.View(INSET, (0, 0, 0)), tmp_path)
    assert row.status == "FAIL" and "clips the minimap image" in " ".join(row.detail) and '"panel"' in " ".join(row.detail)
    assert "FAIL (misplaced)" not in " ".join(row.detail)             # the tool never ran on the clipped rectangle


def test_view_json_reads_the_panel(tmp_path):
    f = tmp_path / "view.json"
    f.write_text(json.dumps({"search": [1, 2, 3, 4], "background": [0, 0, 0], "panel": [5, 6, 7, 8]}))
    v = d.View.load(f)
    assert v.panel == (5, 6, 7, 8) and v.panel_rect == (5, 6, 7, 8)
    f.write_text(json.dumps({"search": [1, 2, 3, 4], "background": [0, 0, 0]}))
    assert d.View.load(f).panel_rect == (1, 2, 3, 4)


# ------------------------------------------------------------------ synthetic pairs: the checker still fails

PLOTS = [(2, 2), (129, 22), (66, 85), (99, 66), (26, 44)]
PW, PH, PX, PY, PWID, PHT = 300, 200, 20, 20, 245, 162


def synthetic(tmp_path, move=None, missing=None):
    """A panel-sized revealed minimap (olive with noise, an ocean row top and bottom) and the same with 7x7 markers. `move` is
    (marker index, dx plots, dy plots); `missing` a marker index left out."""
    rnd = random.Random(7)
    img = [[(0, 0, 0)] * PW for _ in range(PH)]
    for y in range(PHT):
        for x in range(PWID):
            ocean = y < 6 or y >= PHT - 6
            c = (11, 28, 50) if ocean else tuple(max(0, v + rnd.randint(-6, 6)) for v in (80, 80, 30))
            img[PY + y][PX + x] = c
    base = [row[:] for row in img]
    for i, (px, py) in enumerate(PLOTS):
        if i == missing:
            continue
        if move and move[0] == i:
            px, py = px + move[1], py + move[2]
        cx = PX + int((px + 0.5) / 132 * PWID)
        cy = PY + int((88 - 1 - py + 0.5) / 88 * PHT)
        for y in range(cy - 3, cy + 4):
            for x in range(cx - 3, cx + 4):
                if 0 <= y < PH and 0 <= x < PW:
                    img[y][x] = (200, 210, 40)

    def save(name, pic):
        capture.write_png(tmp_path / name, PW, PH, [b"".join(bytes(c) for c in row) for row in pic])
    save("base.png", base)
    save("marks.png", img)
    return tmp_path / "marks.png", tmp_path / "base.png"


SYN = (PX, PY, PWID, PHT)


def test_a_synthetic_pair_with_every_marker_in_place_passes(tmp_path):
    rc, out = run_tool(*synthetic(tmp_path), SYN)
    assert rc == 0 and "5 of 5" in out, out


def test_a_marker_moved_by_three_plots_fails(tmp_path):
    rc, out = run_tool(*synthetic(tmp_path, move=(4, 3, 0)), SYN)
    assert rc == 1 and "misplaced" in out, out
    rc, out = run_tool(*synthetic(tmp_path, move=(1, 0, -3)), SYN)
    assert rc == 1 and "misplaced" in out, out


def test_a_marker_moved_by_one_plot_is_inside_the_documented_tolerance(tmp_path):
    """At about 2 px per plot the tool's tolerance (half a plot plus a texel, 1.08 plots here) cannot see a one-plot move;
    this documents that limit rather than claiming a finer test."""
    rc, out = run_tool(*synthetic(tmp_path, move=(3, 1, 0)), SYN)
    assert "tolerance 1.0" in out and rc == 0, out


def test_a_missing_marker_fails(tmp_path):
    rc, out = run_tool(*synthetic(tmp_path, missing=2), SYN)
    assert rc == 1, out

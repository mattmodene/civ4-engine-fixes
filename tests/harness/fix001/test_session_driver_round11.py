"""The in-game test must not depend on what the minimap shows (a fogged map is black, a revealed one is not); the
settle loop talks to the operator from the first failed attempt and keeps its frames when it fails."""
import random

import capture  # noqa: E402
import spike as s
import compare_captures as cc
import session_driver as d
from test_session_driver import Fake, drv, obs

# A picture of 120x90 with the panel frame around a minimap panel: the minimap interior is (30,30)-(90,70); the search area
# sits 4 px inside it, exactly as in the real frames (search 1803..2038 inside the panel 1799..2043).
PW, PH = 120, 90
PANEL = (30, 30, 60, 40)
SEARCH = (34, 34, 52, 32)
FRAME_BG = (40, 52, 90)


def panel_picture(inside, noise=0, seed=1):
    """The panel frame (a gradient, as the real left strip is) around an interior filled with `inside`: black (fogged), an
    olive map, or anything else. `inside=None` is a loading screen (no panel at all)."""
    rnd = random.Random(seed)
    rows = []
    for y in range(PH):
        row = bytearray()
        for x in range(PW):
            if inside is None:
                px = (200, 10, 10)
            elif PANEL[0] <= x < PANEL[0] + PANEL[2] and PANEL[1] <= y < PANEL[1] + PANEL[3]:
                px = tuple(max(0, min(255, c + rnd.randint(-noise, noise))) for c in inside) if noise else inside
            else:
                px = (FRAME_BG[0] + y % 7, FRAME_BG[1] + x % 5, FRAME_BG[2])
            row += bytes(px)
        rows.append(bytes(row))
    return PW, PH, 3, rows


def view_from(pic):
    v = d.View(SEARCH, (0, 0, 0))
    v._ring = cc.ring_samples(pic, SEARCH)
    v.reference = "x"
    return v


def test_the_ring_holds_no_minimap_interior():
    fogged = panel_picture((0, 0, 0))
    ring = cc.ring_samples(fogged, SEARCH)
    assert len(ring) > 100
    for x, y, _rgb in ring:
        assert not (PANEL[0] <= x < PANEL[0] + PANEL[2] and PANEL[1] <= y < PANEL[1] + PANEL[3]), (x, y)


def test_a_fogged_a_revealed_and_a_noisy_revealed_minimap_are_all_in_the_game_and_a_loading_screen_is_not():
    v = view_from(panel_picture((0, 0, 0)))
    assert v.in_game(panel_picture((0, 0, 0)))
    assert v.in_game(panel_picture((80, 80, 30)))
    assert v.in_game(panel_picture((80, 80, 30), noise=12))
    assert not v.in_game(panel_picture(None))
    assert v.ring_score(panel_picture(None)) < 0.1 and v.ring_score(panel_picture((80, 80, 30))) == 1.0


def test_a_revealed_minimap_has_content_and_a_fogged_one_does_not():
    assert cc.image_fills(panel_picture((80, 80, 30), noise=12), SEARCH, (0, 0, 0)) is None
    assert "fogged" in cc.image_fills(panel_picture((0, 0, 0)), SEARCH, (0, 0, 0))


def test_a_few_changed_pixels_in_the_search_area_are_stable_and_a_moving_picture_is_not():
    a = panel_picture((80, 80, 30))
    rows = [bytearray(r) for r in a[3]]
    for y in range(40, 43):                      # a blinking unit: 3x3 pixels
        for x in range(50, 53):
            rows[y][x * 3:x * 3 + 3] = bytes((255, 255, 255))
    b = (PW, PH, 3, [bytes(r) for r in rows])
    assert cc.frames_stable(a, b, SEARCH) and cc.change_fraction(a, b, SEARCH) < 0.02
    rows = [bytearray(r) for r in a[3]]
    for y in range(34, 50):                      # half the search area redrawn
        for x in range(34, 86):
            rows[y][x * 3:x * 3 + 3] = bytes((255, 255, 255))
    c = (PW, PH, 3, [bytes(r) for r in rows])
    assert not cc.frames_stable(a, c, SEARCH)


def test_changes_outside_the_search_area_do_not_count():
    a = panel_picture((80, 80, 30))
    rows = [bytearray(r) for r in a[3]]
    for y in range(0, 20):                       # the animated main view: far from the minimap panel
        for x in range(PW):
            rows[y][x * 3:x * 3 + 3] = bytes((9, 200, 9))
    b = (PW, PH, 3, [bytes(r) for r in rows])
    assert cc.change_fraction(a, b, SEARCH) == 0.0


# ------------------------------------------------------------------ the settle loop

class Shots(Fake):
    """A screen showing the scripted pictures, one per capture; the last stays."""
    def __init__(self, timeline, shots, folder, **kw):
        super().__init__(timeline, **kw)
        self.shots, self.folder = list(shots), folder

    def capture(self, name):
        pic = self.shots.pop(0) if len(self.shots) > 1 else self.shots[0]
        capture.write_png(self.folder / f"{name}.png", pic[0], pic[1], list(pic[3]))
        return super().capture(name)


def test_a_revealed_minimap_settles_and_the_operator_hears_from_the_first_failed_attempt(tmp_path):
    fog = panel_picture((0, 0, 0))
    view = view_from(fog)
    env = Shots([(None, ""), (obs(10, 10), "")],
                [panel_picture(None), panel_picture((80, 80, 30), noise=12), panel_picture((80, 80, 30), noise=12)], tmp_path)
    st = d.Step("s", "x", (10, 10), "plain", min_wait=0, captures=("shot",))
    dr = drv(env, [st], view=view, cap_dir=tmp_path)
    assert dr.run() == 0
    operator = [m for m in env.said if m.startswith("    · waiting for a settled in-game frame")]
    assert operator and "attempt 1 of" in operator[0] and "shot" in operator[0]
    assert not any(ch.isdigit() and "second" in m for m in operator for ch in m)       # no time figures
    assert (tmp_path / "shot.png").is_file() and not list(tmp_path.glob("shot-try*.png"))
    assert any("frame 2: panel match 1.00, in the game" in m for m in env.said)


def test_a_failed_settle_keeps_its_frames_and_prints_where(tmp_path):
    fog = panel_picture((0, 0, 0))
    env = Shots([(None, ""), (obs(10, 10), "")], [panel_picture(None)], tmp_path)
    st = d.Step("s", "x", (10, 10), "plain", min_wait=0, captures=("shot",))
    dr = drv(env, [st], view=view_from(fog), cap_dir=tmp_path)
    dr.MAX_FRAMES = 3
    assert dr.run() == 3
    kept = sorted(p.name for p in tmp_path.glob("shot-try*.png"))
    assert kept == ["shot-try1.png", "shot-try2.png", "shot-try3.png"]
    msg = [m for m in env.said if "the frames are kept for inspection" in m]
    assert msg and "shot-try1.png" in msg[0] and "shot-try3.png" in msg[0]


def test_a_second_failed_settle_does_not_collide_with_the_first_ones_frames(tmp_path):
    fog = panel_picture((0, 0, 0))
    for _ in range(2):
        env = Shots([(None, ""), (obs(10, 10), "")], [panel_picture(None)], tmp_path)
        st = d.Step("s", "x", (10, 10), "plain", min_wait=0, captures=("shot",))
        dr = drv(env, [st], view=view_from(fog), cap_dir=tmp_path)
        dr.MAX_FRAMES = 2
        dr.run()
        assert dr.rows[0].status == "NOT-EXERCISED", dr.rows[0].detail
    assert len(list(tmp_path.glob("shot*-try*.png"))) == 4

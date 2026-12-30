"""A capture is taken only from an in-game, settled frame (never a loading screen), under a fresh name; the overlay
control needs a minimap image with content; the marker saves already on disk are reused."""
import hashlib
import json

import compare_captures as cc
import capture  # noqa: E402
import spike as s
import session_driver as d
from test_session_driver import Fake, drv, obs

W, H, SEARCH_H = 40, 30, 20
BG, FRAME, SPLASH = (10, 20, 30), (50, 60, 70), (200, 10, 10)


def frame_rows(kind):
    rows = []
    for y in range(H):
        row = bytearray()
        for x in range(W):
            if kind == "splash":
                px = SPLASH
            elif y >= SEARCH_H:
                px = FRAME
            elif kind == "moving" and x < 12:
                px = (255, 255, 255)
            elif kind == "full":
                px = (20, 90, 160)
            else:
                px = BG
            row += bytes(px)
        rows.append(bytes(row))
    return rows


def png(path, kind):
    capture.write_png(path, W, H, frame_rows(kind))


def view_with_reference(tmp_path):
    ref = tmp_path / "reference.png"
    png(ref, "game")
    return d.View((0, 0, W, SEARCH_H), BG, str(ref))


class Cap(Fake):
    """A console whose screen shows the scripted frames, one per capture; the last one stays."""
    def __init__(self, timeline, frames, folder, **kw):
        super().__init__(timeline, **kw)
        self.frames, self.folder = list(frames), folder

    def capture(self, name):
        kind = self.frames.pop(0) if len(self.frames) > 1 else self.frames[0]
        png(self.folder / f"{name}.png", kind)
        return super().capture(name)


def picture(path):
    return capture.read_png(path.read_bytes())


# ------------------------------------------------------------------ the frame tests

def test_the_ring_tells_a_game_frame_from_a_loading_screen(tmp_path):
    v = view_with_reference(tmp_path)
    for kind, want in (("game", True), ("full", True), ("moving", True), ("splash", False)):
        png(tmp_path / "f.png", kind)
        assert v.in_game(picture(tmp_path / "f.png")) is want, kind


def test_without_a_reference_a_mostly_background_search_area_counts_as_in_game(tmp_path):
    v = d.View((0, 0, W, SEARCH_H), BG)
    png(tmp_path / "g.png", "game")
    png(tmp_path / "sp.png", "splash")
    assert v.in_game(picture(tmp_path / "g.png")) and not v.in_game(picture(tmp_path / "sp.png"))


def test_view_json_may_carry_a_reference(tmp_path):
    f = tmp_path / "view.json"
    f.write_text(json.dumps({"search": [1, 2, 3, 4], "background": [0, 0, 0], "reference": "x.png"}))
    assert d.View.load(f).reference == "x.png"
    f.write_text(json.dumps({"search": [1, 2, 3, 4], "background": [0, 0, 0]}))
    assert d.View.load(f).reference is None


def test_a_fogged_near_black_image_is_not_a_control_and_a_filled_one_is(tmp_path):
    png(tmp_path / "fog.png", "game")
    png(tmp_path / "full.png", "full")
    sr = (0, 0, W, SEARCH_H)
    assert "fogged" in cc.image_fills(picture(tmp_path / "fog.png"), sr, BG)
    assert cc.image_fills(picture(tmp_path / "full.png"), sr, BG) is None


def test_frames_are_stable_when_nearly_identical(tmp_path):
    png(tmp_path / "a.png", "game")
    png(tmp_path / "b.png", "moving")
    a, b = picture(tmp_path / "a.png"), picture(tmp_path / "b.png")
    sr = (0, 0, W, SEARCH_H)
    assert cc.frames_stable(a, a, sr) and not cc.frames_stable(a, b, sr)


# ------------------------------------------------------------------ the settled capture

def test_a_capture_waits_through_the_loading_screen_and_a_moving_frame(tmp_path):
    env = Cap([(None, ""), (obs(10, 10), "")], ["splash", "splash", "game", "moving", "full", "full"], tmp_path)
    st = d.Step("s", "x", (10, 10), "plain", min_wait=0, captures=("shot",))
    dr = drv(env, [st], view=view_with_reference(tmp_path), cap_dir=tmp_path)
    assert dr.run() == 0
    assert (tmp_path / "shot.png").is_file()
    assert picture(tmp_path / "shot.png")[3] == frame_rows("full")
    assert len(env.captures) >= 5 and "shot" not in env.captures and not list(tmp_path.glob("shot-try*.png"))
    assert "taken as shot" in " ".join(dr.rows[0].detail)


def test_no_in_game_frame_is_not_exercised_and_nothing_is_compared(tmp_path):
    env = Cap([(None, ""), (obs(10, 10), "")], ["splash"], tmp_path)
    st = d.Step("s", "x", (10, 10), "plain", min_wait=0, captures=("shot",), actions=("compare:shot:other",))
    dr = drv(env, [st], view=view_with_reference(tmp_path), cap_dir=tmp_path)
    dr.MAX_FRAMES = 3
    assert dr.run() == 3
    assert dr.rows[0].status == "NOT-EXERCISED" and not (tmp_path / "shot.png").exists()
    assert not any("compare_captures.py" in " ".join(a) for a in env.ran)


def test_every_capture_takes_a_fresh_name_and_the_newest_is_used(tmp_path):
    env = Cap([(None, ""), (obs(10, 10), "")], ["game"], tmp_path)
    dr = drv(env, [], view=view_with_reference(tmp_path), cap_dir=tmp_path)
    (tmp_path / "shot.png").write_bytes(b"splash")
    assert dr.fresh_name("shot") == "shot-r2"
    (tmp_path / "shot-r2.png").write_bytes(b"x")
    (tmp_path / "shot-r10.png").write_bytes(b"x")
    assert dr.fresh_name("shot") == "shot-r11"      # one above the highest in use: a lower number is never reused
    assert dr.resolve_cap("shot").name == "shot-r10.png"
    assert dr.resolve_cap("other").name == "other.png"
    assert dr.take("shot") == 0
    assert (tmp_path / "shot-r11.png").is_file() and (tmp_path / "shot.png").read_bytes() == b"splash"


def test_a_first_capture_without_a_view_takes_a_calibration_frame_and_waits_for_it(tmp_path):
    vf = tmp_path / "view.json"
    env = Cap([(None, ""), (obs(10, 10), "")], ["full"], tmp_path)
    orig = env.sleep

    def sleep(sec):
        orig(sec)
        if env.sleeps == 2:
            vf.write_text(json.dumps({"search": [0, 0, W, SEARCH_H], "background": list(BG),
                                      "reference": str(tmp_path / "shot-calib.png")}))
    env.sleep = sleep
    st = d.Step("s", "x", (10, 10), "plain", min_wait=0, captures=("shot",))
    dr = drv(env, [st], view_file=vf, cap_dir=tmp_path)
    assert dr.run() == 0
    assert any("VIEW NEEDED: read" in m and "shot-calib.png" in m and "not a loading screen" in m for m in env.said)
    assert env.captures[0] == "shot-calib"


# ------------------------------------------------------------------ the overlay control

def test_the_overlay_is_not_exercised_on_a_fogged_baseline(tmp_path):
    png(tmp_path / "p-baseline.png", "game")
    png(tmp_path / "p-markers.png", "game")
    st = d.Step("s", "x", (10, 10), "markers", base="b", min_wait=0, actions=("overlay:p",))
    env = Fake([(None, ""), (obs(10, 10), "")])
    dr = drv(env, [st], view=d.View((0, 0, W, SEARCH_H), BG), cap_dir=tmp_path)
    dr.cap_actual, dr.cap_bad = {"p-markers": "p-markers", "p-baseline": "p-baseline"}, set()   # pictures already on disk count as this run's
    dr.run()
    assert dr.rows[0].status == "NOT-EXERCISED" and "fogged" in " ".join(dr.rows[0].detail)
    assert not any("check-overlay-alignment.py" in " ".join(a) for a in env.ran)


def test_the_overlay_is_not_exercised_when_a_picture_of_this_run_is_missing(tmp_path):
    env = Cap([(None, ""), (obs(10, 10), "")], ["splash"], tmp_path)
    st = d.Step("s", "x", (10, 10), "markers", base="b", min_wait=0, captures=("p-markers",), actions=("overlay:p",))
    dr = drv(env, [st], view=view_with_reference(tmp_path), cap_dir=tmp_path)
    dr.MAX_FRAMES = 2
    dr.run()
    assert dr.rows[0].status == "NOT-EXERCISED"
    assert not any("check-overlay-alignment.py" in " ".join(a) for a in env.ran)


def test_the_marker_trio_reveals_before_its_pictures():
    steps = d.marker_trio("civml-mk-132x88", 132, 88, "c", False, True)
    assert steps[0].prep == () and steps[1].prep == ("reveal",) and steps[2].prep == ("reveal",)


def test_the_reveal_is_never_asked_for_and_runs_before_each_picture(tmp_path):
    a = d.Step("a", "x", (10, 10), "plain", min_wait=0, prep=("reveal",))
    b = d.Step("b", "y", (10, 10), "plain", min_wait=0, prep=("reveal",))
    env = Fake([(None, ""), (obs(10, 10, 1), ""), (obs(10, 10, 2), "")])
    dr = drv(env, [a, b])
    assert dr.run() == 0
    assert env.asked == [] and len([m for m in env.said if "revealing all 100 plots" in m]) == 2


# ------------------------------------------------------------------ the saves already on disk

def make_marker_files(folder, base="civml-mk-132x88", size=(132, 88)):
    saves = folder / "saves"
    saves.mkdir(exist_ok=True)
    (folder / f"{base}-markers.txt").write_text("grid 132 88\n")
    for kind, suffix in (("marker-baseline", "-baseline"), ("markers", "-markers")):
        sv = saves / f"{base}{suffix}.CivBeyondSwordSave"
        sv.write_bytes(b"save " + suffix.encode())
        (folder / f"{base}{suffix}.json").write_text(json.dumps({
            "name": base + suffix, "path": str(sv), "sha256": hashlib.sha256(sv.read_bytes()).hexdigest(),
            "grid_w": size[0], "grid_h": size[1], "kind": kind,
            "marker_list_sha256": hashlib.sha256((folder / f"{base}-markers.txt").read_bytes()).hexdigest()}))
    return saves


def empty_step():
    return d.Step("c0-empty", "civml-mk-132x88", (132, 88), "empty", "civml-mk-132x88", "landfull", actions=("place",))


def test_existing_marker_saves_are_reused_and_the_empty_save_is_not_asked_for(tmp_path):
    make_marker_files(tmp_path)
    env = Fake([(None, "")])
    dr = drv(env, [empty_step()])
    dr.marker_dir = tmp_path
    dr.run()
    assert dr.rows[0].status == "PASS" and "reused" in " ".join(dr.rows[0].detail)
    assert not any(m.startswith(">>> OPERATOR (step ") and "Exit Game" not in m for m in env.said) and env.ran == []


def test_a_changed_save_is_not_reused(tmp_path):
    saves = make_marker_files(tmp_path)
    (saves / "civml-mk-132x88-markers.CivBeyondSwordSave").write_bytes(b"changed")
    env = Fake([(None, ""), (obs(132, 88, 1, script="C2C_SizeProbe", top=3), "")])
    dr = drv(env, [empty_step()])
    dr.marker_dir = tmp_path
    assert dr.reuse_problem("civml-mk-132x88", (132, 88)) and "sha256" in dr.reuse_problem("civml-mk-132x88", (132, 88))
    dr.run()
    assert any(m.startswith(">>> OPERATOR (step ") for m in env.said) and any("place-markers" in " ".join(a) for a in env.ran)


def test_a_record_of_another_size_is_not_reused(tmp_path):
    make_marker_files(tmp_path, size=(256, 204))
    dr = drv(Fake([(None, "")]), [])
    dr.marker_dir = tmp_path
    assert "not a" in dr.reuse_problem("civml-mk-132x88", (132, 88))
    assert "no marker list" in dr.reuse_problem("civml-mk-400x128", (400, 128))


def test_the_overlay_never_pairs_a_picture_of_an_earlier_run(tmp_path):
    """Only the markers frame was captured in this run (a re-run of one step): the baseline on disk is an older run's."""
    png(tmp_path / "p-baseline.png", "game")        # an earlier run's baseline (a splash, an old view)
    png(tmp_path / "p-markers.png", "game")
    st = d.Step("s", "x", (10, 10), "markers", base="b", min_wait=0, actions=("overlay:p",))
    env = Fake([(None, ""), (obs(10, 10), "")])
    dr = drv(env, [st], view=d.View((0, 0, W, SEARCH_H), BG), cap_dir=tmp_path)
    dr.cap_actual, dr.cap_bad = {"p-markers": "p-markers"}, set()
    dr.run()
    assert dr.rows[0].status == "NOT-EXERCISED" and "not captured in this run" in " ".join(dr.rows[0].detail)
    assert not any("check-overlay-alignment.py" in " ".join(a) for a in env.ran)

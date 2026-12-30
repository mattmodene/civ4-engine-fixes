"""A blank minimap under the module is a FAIL (not a weak control), the marker list is hashed too, a freed -rN is
never reused."""
import json

import session_driver as d
from test_session_driver import Fake, drv, obs
from test_session_driver_round9 import Cap, SEARCH_H, W, empty_step, make_marker_files, png, view_with_reference  # noqa: F401


# ------------------------------------------------------------------ fresh names: the highest number plus one

def test_a_gap_in_the_numbers_is_never_filled(tmp_path):
    dr = drv(Fake([(None, "")]), [], cap_dir=tmp_path)
    (tmp_path / "shot.png").write_bytes(b"1")
    (tmp_path / "shot-r3.png").write_bytes(b"3")        # r2 is not there (freed, or never made)
    assert dr.fresh_name("shot") == "shot-r4"
    assert drv(Fake([(None, "")]), [], cap_dir=tmp_path / "nothing").fresh_name("shot") == "shot"
    (tmp_path / "only-r5.png").write_bytes(b"5")        # no plain name, a numbered one: still above it
    assert dr.fresh_name("only") == "only-r6"


# ------------------------------------------------------------------ the marker list is hashed against its record

def test_a_changed_marker_list_is_not_reused(tmp_path):
    make_marker_files(tmp_path)
    dr = drv(Fake([(None, "")]), [])
    dr.marker_dir = tmp_path
    assert dr.reuse_problem("civml-mk-132x88", (132, 88)) is None
    (tmp_path / "civml-mk-132x88-markers.txt").write_text("grid 132 88\n# edited\n")
    assert "markers.txt no longer has the sha256" in dr.reuse_problem("civml-mk-132x88", (132, 88))


def test_a_record_without_the_list_hash_is_not_reused(tmp_path):
    make_marker_files(tmp_path)
    rec = tmp_path / "civml-mk-132x88-baseline.json"
    data = json.loads(rec.read_text())
    del data["marker_list_sha256"]
    rec.write_text(json.dumps(data))
    dr = drv(Fake([(None, "")]), [])
    dr.marker_dir = tmp_path
    assert "holds no marker list hash" in dr.reuse_problem("civml-mk-132x88", (132, 88))


def test_place_markers_records_the_list_hash():
    import pathlib
    src = (pathlib.Path(__file__).resolve().parents[3] / "harness" / "markers.py").read_text()   # place-markers lives there
    assert "marker_list_sha256=sha256_file(list_path)" in src   # passed to saves.write_record, the one writer of the record


# ------------------------------------------------------------------ a blank minimap under the module is a FAIL

def weak_overlay_run(tmp_path, phase, earlier_kind):
    """`phase`, a baseline that is fogged (under 10% drawn); the same save's earlier baseline, a picture already on disk."""
    if earlier_kind:
        png(tmp_path / "c0-132x88-baseline.png", earlier_kind)
    st = d.Step("b-132-markers", "x", (10, 10), "markers", base="b", min_wait=0,
                captures=("b-132x88-baseline", "b-132x88-markers"), actions=("overlay:b-132x88",))
    env = Cap([(None, ""), (obs(10, 10), "")], ["game"], tmp_path)   # the run's own pictures: in the game, nothing drawn
    dr = drv(env, [st], view=view_with_reference(tmp_path), cap_dir=tmp_path)
    dr.phase = phase
    dr.run()
    return dr, env


def test_phase_b_fails_a_blank_baseline_when_the_c0_baseline_was_drawn(tmp_path):
    dr, env = weak_overlay_run(tmp_path, "B", "full")
    assert dr.rows[0].status == "FAIL"
    text = " ".join(dr.rows[0].detail)
    assert "BLANK MINIMAP" in text and "c0-132x88-baseline.png" in text and "module" in text
    assert not any("check-overlay-alignment.py" in " ".join(a) for a in env.ran)


def test_phase_c_fails_a_blank_baseline_against_c0(tmp_path):
    dr, _env = weak_overlay_run(tmp_path, "C", "full")
    assert dr.rows[0].status == "FAIL" and "BLANK MINIMAP" in " ".join(dr.rows[0].detail)


def test_a_weak_baseline_stays_not_exercised_when_the_earlier_one_was_weak_absent_or_a_splash(tmp_path):
    for earlier in ("game", None, "splash"):
        folder = tmp_path / str(earlier)
        folder.mkdir()
        dr, _env = weak_overlay_run(folder, "B", earlier)
        assert dr.rows[0].status == "NOT-EXERCISED", earlier


def test_in_phase_c0_a_weak_baseline_is_not_exercised(tmp_path):
    dr, _env = weak_overlay_run(tmp_path, "C0", "full")
    assert dr.rows[0].status == "NOT-EXERCISED"


def test_the_earlier_baseline_is_the_newest_numbered_one(tmp_path):
    png(tmp_path / "c0-132x88-baseline.png", "splash")          # the old splash
    png(tmp_path / "c0-132x88-baseline-r2.png", "full")         # the rerun
    dr, _env = weak_overlay_run(tmp_path, "B", None)
    assert dr.rows[0].status == "FAIL" and "c0-132x88-baseline-r2.png" in " ".join(dr.rows[0].detail)


def test_every_b_baseline_and_markers_picture_is_preceded_by_a_reveal():
    pairs = [st for st in d.phase_steps("B") if st.role in ("baseline", "markers") and st.id.startswith("b-") and "world" not in st.id
             and st.captures]
    assert len(pairs) >= 10
    for st in pairs:
        assert st.prep == ("reveal",), st.id

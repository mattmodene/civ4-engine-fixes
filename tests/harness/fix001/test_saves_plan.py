"""saves_plan: the plan is internally sound and its checks catch the faults they exist for."""
import pathlib

import markers  # noqa: E402
import spike as s
import saves_plan as p


def test_plan_has_the_fix001_cases():
    sizes = {(e.w, e.h) for e in p.PLAN}
    assert {(232, 208), (128, 300), (128, 400)} <= sizes                      # 208, 300, 400 rows
    marker = {(e.w, e.h) for e in p.PLAN if e.markers}
    assert marker == {(132, 88), (256, 204), (400, 128), (232, 224), (128, 400)}  # FIX-001's five


def test_every_size_is_makeable_and_under_the_memory_ceiling():
    for e in p.PLAN:
        assert markers.parse_probe_size(f"{e.w}x{e.h}") == (e.w, e.h)
        assert e.plots <= p.MEMORY_KNOWN_GOOD


def test_names_are_unique_and_valid():
    names = [e.name for e in p.PLAN] + [e.markers + sfx for e in p.PLAN if e.markers for sfx in ("-baseline", "-markers")]
    assert len(set(names)) == len(names)
    assert all(n.replace("-", "").replace("_", "").isalnum() for n in names)


def test_marker_grids_have_a_vector_line_in_the_real_table():
    """The single source: a marker grid with no line in size_policy_vectors.txt would stop place-markers."""
    vectors = markers.size_vectors(markers.DEFAULT_ENGINE_FIXES)
    assert all((e.w, e.h) in vectors for e in p.PLAN if e.markers)


def test_a_name_in_the_saves_folder_is_reported(tmp_path):
    (tmp_path / ("civml-mk-132x88-baseline" + p.SAVE_EXT)).write_bytes(b"x")
    assert any("civml-mk-132x88-baseline" in f for f in p.problems(saves_dir=tmp_path))
    assert not any("already exists" in f for f in p.problems(saves_dir=pathlib.Path("/nonexistent-saves-dir")))


def test_too_big_and_missing_vector_are_reported():
    big = (p.Entry("x-big", 320, 204, "x", "stock"), p.Entry("x-novec", 124, 332, "x", "landfull", "x-novec"))
    found = p.problems(big)
    assert any("memory failure" in f for f in found)
    assert any("no size-policy vector" in f for f in found)


def test_a_duplicate_name_is_reported():
    e = p.Entry("dup", 128, 204, "x", "stock")
    assert any("used twice" in f for f in p.problems((e, e)))


def test_table_and_commands_render():
    t = p.table()
    assert "(2, 2)" in t and "civml-tall-128x400" in t
    assert all(" --dry-run" in c for c in p.commands().splitlines())

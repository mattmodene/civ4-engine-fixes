"""The overlay check on a minimap that is under two pixels per plot (128x400: a strip about 53 px wide, a marker is one
pixel); overlay results are findings outside C0; --from resumes a phase in a fresh launch."""
import subprocess

import pytest

import capture  # noqa: E402
import spike as s
import session_driver as d
from test_session_driver import Fake, drv, obs

from support import FIXTURES as FIX, panel_png  # noqa: E402
PANEL = (19, 25, 245, 163)
INSET = (23, 33, 236, 150)


def pair_row(tmp_path, base_img=None, mark_img=None, size=(128, 400), save="civml-mk-128x400"):
    cap = tmp_path / "caps"
    cap.mkdir(exist_ok=True)
    (cap / "p-baseline.png").write_bytes((base_img.read_bytes() if base_img else panel_png("panel-128x400-baseline")))
    (cap / "p-markers.png").write_bytes((mark_img.read_bytes() if mark_img else panel_png("panel-128x400-markers")))
    st = d.Step("s", "x", size, "markers", base=save, min_wait=0, actions=("overlay:p",))
    env = Fake([(None, ""), (obs(*size), "")])
    env.run = lambda argv: (lambda p: (p.returncode, p.stdout + p.stderr))(subprocess.run(argv, capture_output=True, text=True))
    dr = drv(env, [st], view=d.View(INSET, (0, 0, 0), None, PANEL), cap_dir=cap)
    dr.marker_dir = FIX
    dr.cap_actual, dr.cap_bad = {"p-baseline": "p-baseline", "p-markers": "p-markers"}, set()
    dr.run()
    return dr.rows[0]


def test_the_real_128x400_pair_passes_with_the_small_scale_retry(tmp_path):
    row = pair_row(tmp_path)
    text = " ".join(row.detail)
    assert row.status == "PASS", text
    assert "5 of 5 markers passed" in text and "retried with min-area 1" in text


def shifted(tmp_path, dx, dy, name):
    """The real markers picture with the dot of marker m4 moved by (dx, dy) pixels (the dot is the one-pixel change)."""
    w, h, bpp, rows = capture.read_png(panel_png("panel-128x400-markers"))
    bw, bh, bbpp, brows = capture.read_png(panel_png("panel-128x400-baseline"))
    # m4 is the dot near panel (1935,1025) in the 2048 frame: crop (155,65); take the changed pixel(s) there
    rows = [bytearray(r) for r in rows]
    cx, cy = 1934 - 1780, 1025 - 960
    for x in range(cx - 1, cx + 3):
        old = rows[cy][x * bpp:x * bpp + 3]
        if bytes(old) != bytes(brows[cy][x * bpp:x * bpp + 3]):
            new = bytes(old)
            rows[cy][x * bpp:x * bpp + 3] = bytes(brows[cy][x * bpp:x * bpp + 3])    # take the dot off ...
            rows[cy + dy][(x + dx) * bpp:(x + dx) * bpp + 3] = new                   # ... and put it dx, dy away
    path = tmp_path / name
    capture.write_png(path, w, h, [bytes(r) for r in rows])
    return path


def test_a_missing_marker_on_the_128x400_pair_still_fails(tmp_path):
    w, h, bpp, rows = capture.read_png(panel_png("panel-128x400-markers"))
    bw, bh, bbpp, brows = capture.read_png(panel_png("panel-128x400-baseline"))
    rows = [bytearray(r) for r in rows]
    cx, cy = 1934 - 1780, 1025 - 960
    for x in range(cx - 1, cx + 3):
        rows[cy][x * bpp:x * bpp + 3] = brows[cy][x * bpp:x * bpp + 3]
    p = tmp_path / "missing.png"
    capture.write_png(p, w, h, [bytes(r) for r in rows])
    row = pair_row(tmp_path, mark_img=p)
    assert row.status == "FAIL" and "not found" in " ".join(row.detail)


@pytest.mark.parametrize("dx,dy", [(2, 0), (0, 3), (-3, 2)])
def test_a_marker_moved_by_two_pixels_or_more_still_fails(tmp_path, dx, dy):
    row = pair_row(tmp_path, mark_img=shifted(tmp_path, dx, dy, "moved.png"))
    assert row.status == "FAIL", row.detail            # 2 px is about 5 plots at 0.41 px per plot


def test_below_a_quarter_pixel_per_plot_the_check_is_not_exercised_not_failed(tmp_path):
    row = pair_row(tmp_path, size=(1200, 1200), save="civml-mk-132x88")      # 245/1200 = 0.20 px per plot
    assert row.status == "NOT-EXERCISED" and "below minimap resolution (0.14 px per plot)" in " ".join(row.detail)


def test_an_overlay_failure_outside_c0_does_not_stop_the_phase():
    for phase, expect_gate in (("C0", True), ("C", False), ("B", False)):
        gates = {st.id: st.gate for st in d.phase_steps(phase) if "overlay" in " ".join(st.actions)}
        assert gates, phase
        assert all(g is expect_gate for g in gates.values()), (phase, gates)


def test_the_gate_stops_c0_only(tmp_path):
    st = [d.Step("a", "x", (132, 88), "plain", min_wait=0, gate=False, checks=("no-warn",)),
          d.Step("b", "y", (132, 88), "plain", min_wait=0)]
    env = Fake([(None, ""), (obs(132, 88), "level=error boom\n"), (obs(132, 88, 11), "")])
    dr = drv(env, st)
    dr.run()
    assert dr.rows[0].status == "FAIL" and dr.rows[1].status == "PASS"      # no gate: the next step still runs


# ------------------------------------------------------------------ --from

def test_resume_steps_keeps_the_menu_and_records_the_earlier_steps():
    steps = d.phase_steps("B")
    kept, earlier = d.resume_steps(steps, "b-132-baseline")
    assert [k.id for k in kept][:2] == ["b-menu", "b-132-baseline"]
    assert "b-52k-1" in [r.step for r in earlier] and all(r.status == "EARLIER" for r in earlier)
    assert len(kept) + len(earlier) == len(steps)


def test_resume_refuses_an_unknown_or_repeated_id():
    steps = d.phase_steps("B")
    with pytest.raises(ValueError, match="no such step"):
        d.resume_steps(steps, "nope")
    with pytest.raises(ValueError, match="occurs once"):
        d.resume_steps(steps, "b-empty")


def test_a_resumed_run_has_the_earlier_rows_and_never_counts_them_as_failures():
    steps = [d.Step("s1", "a", (132, 88), "plain", min_wait=0), d.Step("s2", "b", (256, 204), "plain", min_wait=0)]
    kept, earlier = d.resume_steps(steps, "s2")
    env = Fake([(None, ""), (obs(256, 204), "")])
    dr = drv(env, kept, earlier=earlier)
    assert dr.run() == 0
    assert [(r.step, r.status) for r in dr.rows] == [("s1", "EARLIER"), ("s2", "PASS")]


def test_the_cap_check_counts_only_the_new_launch_log():
    # a launch whose log holds five fills and the cap line after the fourth passes, whatever an earlier launch held
    log = "".join("module=minimap fill drawn path=copied\n" for _ in range(4)) + d.sc.CAP_LINE + "\nmodule=minimap fill dropped\n"
    assert d.sc.cap_check(log)[0] == d.sc.PASS


def quiet_machine(argv, **_kw):
    """The preflight's own commands on a machine with no game and no ledger, answered here: the real `civ4-test spike status` reads the host's
    process table, which no test does."""
    text = "run lock: none\ngame running:    False\nENABLE_WRITE:    True\n" if list(argv)[1:3] == ["spike", "status"] else ""
    return subprocess.CompletedProcess(argv, 0, stdout=text, stderr="")


def test_main_resume_dry_run(capsys):
    assert d.main(["B", "--from", "b-132-baseline", "--dry-run"], run=quiet_machine) in (0, 4)
    out = capsys.readouterr().out
    assert "step b-52k-1: EARLIER" in out and "step b-132-baseline: load" in out
    assert d.main(["B", "--from", "b-empty", "--dry-run"], run=quiet_machine) == 4


# ------------------------------------------------------------------ the compare verdict

def test_compare_verdict_accepts_the_blink_note_and_refuses_the_rest():
    ok = "IDENTICAL (blinking selected-unit square tolerated) (view checked): {'identical': True}"
    assert d.compare_passed(0, ok) and d.compare_passed(0, "IDENTICAL (view checked): {'identical': True}")
    assert not d.compare_passed(1, "DIFFERENT (view checked): {'identical': False}")
    assert not d.compare_passed(0, "IDENTICAL (VIEW NOT CHECKED): {}")
    assert not d.compare_passed(0, "")
    assert not d.compare_passed(2, "IDENTICAL (view checked): {}")


def test_b_204_asks_the_same_view_question_like_c():
    for phase, sid in (("B", "b-204"), ("C", "c-204")):
        st = {x.id: x for x in d.phase_steps(phase)}[sid]
        assert [k for k, _ in st.operator_asks] == ["same-view"]


def test_phase_d_plan_and_reveal_is_automatic_without_a_prompt():
    steps = {st.id: st for st in d.phase_steps("D")}
    assert list(steps) == ["d-oracle", "d-52k-1", "d-52k-2", "d-52k-3"]
    assert steps["d-oracle"].save == "civml-spike-208x128-terrain" and "oracle" in steps["d-oracle"].checks
    assert "OK" not in steps["d-52k-3"].ask and "reveal" in steps["d-52k-3"].actions
    assert d.lifecycle_plan("D", "/r")["install"][0][-6:] == ["--module", "minimap@test", "--module", "reset-trace@test", "--module", "automation@automation"]


def test_phases_d_and_f_list_the_play_profile_so_the_test_changes_only_what_it_needs():
    """wpf-prep § 3: the play stage, the two pack stages, c2c-latitude and both packs ride along; there is no off leg."""
    on = d.PHASE_PROFILES["D"]
    assert on == d.PHASE_PROFILES["F"]
    for want in (["--stage", "play"], ["--stage", "pack:flexible_space"], ["--stage", "pack:rapid_rotator"], ["--module", "c2c-latitude@play"],
                 ["--pack", "flexible_space"], ["--pack", "rapid_rotator:target=mod:Caveman2Cosmos"], ["--stage", "automation"]):
        assert any(on[i:i + 2] == want for i in range(len(on))), want
    assert not any(w.startswith("/") for w in on)     # no machine path in the repository: profile_run resolves pack:<id>
    assert "minimap@test" in on
    assert not hasattr(d, "PHASE_F_OFF_PROFILE")      # the minimap's OFF is "its DLL absent" (CEF-002, 2026-12-14): there is no OFF leg to run

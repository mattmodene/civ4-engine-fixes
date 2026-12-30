"""Offline tests of the session driver: a fake game (scripted observations and log), fake capture and fake tool runs."""
import capture  # noqa: E402
import json
import pathlib

import pytest

import phase_a
import saves_plan
import session_driver as d
from fake_proc import standing_of
from guided import game

CREATE = "create takes over grid={w}x{h} scale=8 engine-scale=10 texture=2048x2048 route=direct n={n}"


def obs(w, h, units=10, top=0, turn=0, script="SizeProbe", active=0):
    return d.Obs(w, h, active, turn, units, top, script)


class Fake:
    """timeline: a list of states (Obs or None, text appended to the log on entering it). State 0 is the game before any
    prompt; every operator prompt ("NEXT" or "WRONG SAVE") is the operator acting, so it moves to the next state."""

    def __init__(self, timeline, answers=(), runs=None, cap_rc=0):
        self.timeline, self.i = list(timeline), 0
        self.log, self.said, self.captures, self.ran = timeline[0][1], [], [], []
        self.answers, self.runs, self.cap_rc = list(answers), runs or {}, cap_rc
        self.t, self.sleeps, self.asked, self.tty_rc = 0.0, 0, [], 0
        self.standing = None   # an `own_game.Standing` that says otherwise than "the run's own while it runs"

    def observe(self, plots=None):
        return self.timeline[self.i][0]

    def console_status(self): return "ok", ""
    def log_name(self): return "log1"
    def run_tty(self, argv): self.ran.append(argv); return self.tty_rc

    def log_text(self): return self.log
    def capture(self, name):
        if not capture.NAME_RULE.fullmatch(name):   # the real tool's name rule: exit 2 before any grab
            return capture.EXIT_USAGE
        self.captures.append(name)
        return self.cap_rc
    def run(self, argv):
        self.ran.append(argv)
        for key, val in self.runs.items():
            if key in " ".join(argv):
                return val
        return 0, "ok"
    def ask(self, prompt): self.asked.append(prompt); return self.answers.pop(0) if self.answers else "yes"
    def say(self, text):
        self.said.append(text)
        if (text.startswith(">>> OPERATOR (step ") and not any(w in text for w in ("wait at the main menu", "type PLACE", "Bring up", "Exit Game"))) and self.i < len(self.timeline) - 1:
            self.i += 1
            self.log += self.timeline[self.i][1]
    def game_running(self): return self.sleeps < 400
    def game_standing(self, run_dir): return self.standing or standing_of(self.game_running())
    def sleep(self, s): self.t += s; self.sleeps += 1
    def now(self): return self.t
    def rss_kb(self): return 3_000_000
    def comm(self): return "Civ4BeyondSwor"
    def reveal_all(self, w, h): return f"revealed {w * h} of {w * h} plots"


def pics(tmp_path, names=("p-baseline", "p-markers")):
    """A folder of in-game looking pictures (every pixel differs from the view's background), for the overlay action."""
    import spike as s
    for n in names:
        capture.write_png(tmp_path / f"{n}.png", 10, 10, [bytes([200, 100, 50]) * 10 for _ in range(10)])
    return tmp_path


def drv(env, steps, **kw):
    return d.Driver(env, "T", steps, cap_dir=kw.pop("cap_dir", pathlib.Path("/nonexistent")), verdicts=kw.pop("verdicts", None),
                    log_path=None, **kw)


def test_parse_obs_and_garbage():
    text = "w=232\nh=208\nactive=0\nturn=0\nunits=3\ntop=0\nscript=SizeProbe\n"
    assert game.parse_obs(text) == obs(232, 208, 3)
    assert game.parse_obs("nonsense") is None


def test_a_plain_load_is_recognised_and_checked_from_the_log():
    st = d.Step("s1", "civml-tall-232x208", (232, 208), "plain", probe="stock",
                checks=("route-direct", "textures", "no-warn"), min_wait=0)
    env = Fake([(None, ""), (obs(232, 208), "policy: level=info x\n" + CREATE.format(w=232, h=208, n=1) + "\n")])
    dr = drv(env, [st])
    rc = dr.run()
    assert dr.rows[0].status == "PASS" and rc == 0
    assert any(s.startswith(">>> OPERATOR (step s1): load civml-tall-232x208") for s in env.said)
    assert any("route-direct: PASS" in line for line in dr.rows[0].detail)


def test_a_wrong_save_is_flagged_at_once_and_the_right_one_is_then_accepted():
    st = d.Step("s1", "civml-tall-232x208", (232, 208), "plain", probe="stock", min_wait=0)
    env = Fake([(None, ""), (obs(128, 204, top=0), ""), (obs(232, 208), "")])
    dr = drv(env, [st])
    dr.run()
    assert any("WRONG SAVE: the map is 128x204, expected 232x208" in s for s in env.said)
    assert [r.status for r in dr.rows] == ["WRONG", "PASS"]


def test_the_plain_tall_save_is_told_from_the_marker_map_of_the_same_size():
    st = d.Step("s1", "civml-tall-128x400", (128, 400), "plain", probe="stock", min_wait=0)
    env = Fake([(None, ""), (obs(128, 400, top=40), ""), (obs(128, 400, top=0), "")])
    dr = drv(env, [st])
    dr.run()
    assert "land-to-the-top" in dr.rows[0].detail[0] and dr.rows[1].status == "PASS"


def test_baseline_and_markers_are_told_apart_by_the_unit_count():
    steps = d.marker_trio("civml-mk-132x88", 132, 88, "c", False, False)
    env = Fake([(None, ""), (obs(132, 88, 12, top=5), ""),            # the empty save, units 12
                (obs(132, 88, 17, top=5), ""),            # then the operator loaded MARKERS where baseline was asked
                (obs(132, 88, 12, top=5), ""),            # the baseline
                (obs(132, 88, 17, top=5), "")])           # markers
    dr = drv(env, steps)
    dr.run()
    status = [(r.step, r.status) for r in dr.rows]
    assert ("c-baseline", "WRONG") in status and ("c-baseline", "PASS") in status and ("c-markers", "PASS") in status
    assert any("looks like the markers save" in x for r in dr.rows for x in r.detail)
    assert any(c[-3:] == ["--name", "civml-mk-132x88"][-1:] or "place-markers" in c for c in (" ".join(a) for a in env.ran))


def test_a_reload_of_the_same_save_is_told_by_the_create_counter():
    s1 = d.Step("a", "civml-spike-52k", (256, 204), "plain", checks=("fill-first",), min_wait=0)
    s2 = d.Step("b", "civml-spike-52k", (256, 204), "plain", checks=("fill-again",), reload=True, min_wait=0)
    env = Fake([(None, ""), (obs(256, 204), CREATE.format(w=256, h=204, n=1) + "\nmodule=minimap fill drawn path=rendered\n"),
                (obs(256, 204), CREATE.format(w=256, h=204, n=2) + "\nmodule=minimap fill drawn path=copied\n")])
    dr = drv(env, [s1, s2])
    dr.run()
    assert [r.status for r in dr.rows] == ["PASS", "PASS"]


def test_route_direct_fails_on_a_wrong_grid_or_route():
    st = d.Step("s", "x", (232, 208), "plain", checks=("route-direct",), min_wait=0)
    env = Fake([(None, ""), (obs(232, 208), CREATE.format(w=200, h=208, n=1).replace("direct", "direct") + "\n")])
    dr = drv(env, [st])
    assert dr.run() == 1 and "expected 232x208" in dr.rows[0].detail[0]


def test_stock_path_fails_when_the_module_takes_over():
    st = d.Step("s", "x", (128, 204), "plain", checks=("stock-path",), min_wait=0)
    env = Fake([(None, ""), (obs(128, 204), CREATE.format(w=128, h=204, n=1) + "\n")])
    assert drv(env, [st]).run() == 1


def test_a_failed_control_stops_the_phase_and_says_so():
    s1 = d.Step("ctl", "x", (10, 10), "plain", checks=("stock-path",), gate=True, min_wait=0)
    s2 = d.Step("later", "y", (20, 20), "plain", min_wait=0)
    env = Fake([(None, ""), (obs(10, 10), CREATE.format(w=10, h=10, n=1) + "\n"), (obs(20, 20), "")])
    dr = drv(env, [s1, s2])
    assert dr.run() == 1
    assert [r.step for r in dr.rows] == ["ctl"]
    assert any("STOP: ctl is a control" in s for s in env.said)


def test_the_operator_saying_the_view_differs_fails_the_step():
    st = d.Step("s", "x", (10, 10), "plain", min_wait=0, operator_asks=(("same-view", "same?"),))
    env = Fake([(None, ""), (obs(10, 10), "")], answers=["no"])
    dr = drv(env, [st])
    assert dr.run() == 1 and "operator-same-view" in " ".join(dr.rows[0].detail)


def test_the_menu_step_reads_only_the_log():
    st = d.Step("m", "(menu)", None, "menu", checks=("disabled",), min_wait=0, max_wait=3)
    env = Fake([(None, ""), (None, "")])
    env.log = ("config: found=1 enabled=1\npolicy: level=info module=minimap not-loaded reason=enabled-false\n")
    dr = drv(env, [st])
    assert dr.run() == 0 and dr.rows[0].status == "PASS"


def test_checks_wait_for_a_late_log_line_then_report_not_exercised():
    st = d.Step("s", "x", (10, 10), "plain", checks=("fill-first",), min_wait=0, max_wait=9)
    env = Fake([(None, ""), (obs(10, 10), "")])
    dr = drv(env, [st])
    assert dr.run() == 3 and dr.rows[0].status == "NOT-EXERCISED"
    assert env.t >= 9


def test_the_game_exiting_before_a_load_is_reported_missed():
    st = d.Step("s", "x", (10, 10), "plain", min_wait=0)
    env = Fake([(None, ""), (None, "")])
    env.sleeps = 399
    dr = drv(env, [st])
    assert dr.run() == 3 and dr.rows[0].status == "MISSED"


def test_the_view_is_waited_for_and_then_used_by_the_comparison(tmp_path):
    vf = tmp_path / "view.json"
    env = Fake([(None, ""), (obs(10, 10), "")], runs={"compare_captures": (0, "IDENTICAL (view checked): {}\n")})
    orig = env.sleep

    def sleep(s):
        orig(s)
        if env.sleeps == 2:
            vf.write_text(json.dumps({"search": [0, 0, 10, 10], "background": [1, 2, 3]}))
    env.sleep = sleep
    st = d.Step("s", "x", (10, 10), "plain", min_wait=0, actions=("compare:a:b",))
    dr = drv(env, [st], view_file=vf, cap_dir=tmp_path)
    assert dr.run() == 0
    assert any("VIEW NEEDED" in s for s in env.said)
    argv = next(a for a in env.ran if "compare_captures.py" in " ".join(a))
    assert "--search" in argv and "--background" in argv and "1,2,3" in argv


def test_a_compare_that_is_not_identical_says_to_investigate():
    st = d.Step("s", "x", (10, 10), "plain", min_wait=0, actions=("compare:a:b",))
    env = Fake([(None, ""), (obs(10, 10), "")], runs={"compare_captures": (2, "")})
    dr = drv(env, [st], view=d.View((0, 0, 10, 10), (1, 2, 3)))
    assert dr.run() == 1 and "INVESTIGATE" in " ".join(dr.rows[0].detail)


def test_a_failed_overlay_check_is_a_fail_with_the_tools_words(tmp_path):
    st = d.Step("s", "x", (10, 10), "markers", base="b", min_wait=0, actions=("overlay:p",))
    env = Fake([(None, ""), (obs(10, 10), "")], runs={"check-overlay": (1, "marker 3 FAIL\n")})
    dr = drv(env, [st], view=d.View((0, 0, 10, 10), (1, 2, 3)), cap_dir=pics(tmp_path))
    dr.cap_actual, dr.cap_bad = {"p-markers": "p-markers", "p-baseline": "p-baseline"}, set()   # pictures already on disk count as this run's
    assert dr.run() == 1 and "marker 3 FAIL" in " ".join(dr.rows[0].detail)


def test_rss_comm_and_reveal_actions():
    st = d.Step("s", "x", (10, 10), "plain", min_wait=0, actions=("rss", "comm", "reveal"))
    env = Fake([(None, ""), (obs(10, 10), "")])
    dr = drv(env, [st])
    dr.run()
    text = " ".join(dr.rows[0].detail)
    assert "VmRSS 2929 MiB" in text and "Civ4BeyondSwor" in text and "revealed 100 of 100" in text


def test_verdicts_are_written(tmp_path):
    st = d.Step("s", "x", (10, 10), "plain", min_wait=0)
    env = Fake([(None, ""), (obs(10, 10), "")])
    drv(env, [st], verdicts=tmp_path / "v.md").run()
    assert "| s | x | PASS |" in (tmp_path / "v.md").read_text()


# ---- the phase tables

@pytest.mark.parametrize("phase", ["C0", "C", "B", "D"])
def test_every_phase_builds_and_names_known_saves_with_matching_sizes(phase):
    known = {e.name for e in saves_plan.PLAN} | set(saves_plan.EXISTING) | {"civml-spike-208x128-terrain", "civml-spike"}
    for st in d.phase_steps(phase):
        if st.role == "menu":
            continue
        base = st.save.removesuffix("-baseline").removesuffix("-markers")
        assert base in known, st.save
        m = [e for e in saves_plan.PLAN if e.name == base]
        if m and st.size:
            assert (m[0].w, m[0].h) == st.size, st.id
        for chk in st.checks:
            assert chk.rstrip("?") in d.CHECKS
        for act in st.actions:
            assert act.split(":")[0] in ("place", "overlay", "compare", "rss", "comm", "reveal", "msave", "setsize")


def test_c0_comes_with_the_control_gate_and_b_covers_every_acceptance_case():
    c0 = d.phase_steps("C0")
    assert any(s.gate for s in c0)
    b = {s.save for s in d.phase_steps("B")}
    for need in ("civml-tall-232x208", "civml-tall-128x300", "civml-tall-128x400", "civml-spike-wide-232x204",
                 "civml-spike-204rows-128x204", "civml-spike-52k", "civml-mk-232x224-markers", "civml-mk-128x400-markers",
                 "civml-mk-132x88-markers", "civml-mk-256x204-markers", "civml-mk-400x128-markers"):
        assert need in b
    assert any("cap" in s.checks for s in d.phase_steps("B"))
    assert d.phase_steps("D")[0].save == "civml-spike-208x128-terrain" and "oracle" in d.phase_steps("D")[0].checks


def test_big_grids_must_be_taken_over_and_small_ones_are_only_reported():
    assert "route-direct" in d.route_checks(232, 208) and "route-report" in d.route_checks(256, 204)


def test_lifecycle_plans_keep_the_reviewed_gates():
    """Every phase runs on one profile run: apply its test profile, check it in place (`--expect-run`), launch through launch_hold on
    the same run folder, end with `profile restore`. C0 is the empty profile (the stock control)."""
    c0 = d.lifecycle_plan("C0", "/r")
    assert c0["install"][0][-4:] == ["profile", "apply", "--run-dir", "/r"] and "--no-shim" not in c0["launch"]
    c = d.lifecycle_plan("C", "/r")
    assert not any("minimap" in w or "enabled" in w for w in c["install"][0]) and c["install"][0][-3:] == ["--stage", "play", "--loader"]
    assert c["verify"][0][-5:] == ["profile", "status", "--run-dir", "/r", "--expect-run"]
    assert d.lifecycle_plan("B", "/r")["install"][0][-1] == "minimap@play"
    assert d.lifecycle_plan("D", "/r")["install"][0][-6:] == ["--module", "minimap@test", "--module", "reset-trace@test", "--module", "automation@automation"][-6:]
    assert d.lifecycle_plan("F", "/r")["install"][0] == d.lifecycle_plan("D", "/r")["install"][0]
    assert all(p["launch"][2].endswith("launch_hold.py") and p["launch"][3:5] == ["--run-dir", "/r"]
               for p in (d.lifecycle_plan(x, "/r") for x in ("C", "B", "D")))
    assert all(p["uninstall"] == [[p["install"][0][0], "profile", "restore", "--run-dir", "/r"]]
               for p in (d.lifecycle_plan(x, "/r") for x in ("C0", "C", "B", "D", "F")))


class Done:
    def __init__(self, rc=0, out="", err=""):
        self.returncode, self.stdout, self.stderr = rc, out, err


STATUS_CLEAN = "run lock: none\ngame running:    False\nENABLE:          True\nENABLE_WRITE:    True\n"


def fake_run(status=STATUS_CLEAN, install_rc=0, calls=None):
    def run(cmd, **kw):
        if calls is not None:
            calls.append(cmd)
        if cmd[-1] == "status":
            return Done(0, status)
        return Done(install_rc if "--dry-run" in cmd else 0)
    return run


def test_preflight_and_dry_runs(tmp_path, capsys):
    assert d.preflight("B", tmp_path / "none.json") and not d.preflight("C0", tmp_path / "none.json")
    assert d.main(["C", "--dry-run", "--view-file", str(tmp_path / "none.json")], run=fake_run()) == 4
    assert d.main(["C0", "--dry-run"], run=fake_run()) == 0
    out = capsys.readouterr().out
    assert "launch: " in out and "launch_hold.py --run-dir <run folder>" in out and "--no-shim" not in out
    assert "profile apply --run-dir <run folder>\n" in out          # C0: the empty test profile (the stock control)


# ---- phase A

def test_phase_a_groups_and_commands():
    assert [e.name for e in phase_a.entries("stock")] == ["civml-tall-232x208", "civml-tall-128x300", "civml-tall-128x400"]
    assert len(phase_a.entries("landfull")) == 5
    cmds = phase_a.per_launch_commands(phase_a.entries("landfull"))
    assert all("--probe-source" in c for c in cmds) and "--probe-source" not in phase_a.per_launch_commands(phase_a.entries("stock"))[0]
    steps = phase_a.multi_steps(phase_a.entries("landfull"))
    assert steps[0].actions == ("msave:civml-mk-132x88:132x88", "setsize:256x204") and len(steps[-1].actions) == 1


def test_phase_a_multi_needs_a_group_and_the_per_launch_path_stops_at_the_first_failure(tmp_path, capsys):
    import argparse
    a = argparse.Namespace(multi=True, group="all", dry_run=False)
    assert phase_a.main(a, run=fake_run(), env=Fake([(None, "")])) == 2

    calls = []
    makes = iter([0, 5])

    def run(cmd, **kw):
        calls.append(list(cmd))
        if cmd[-1] == "status":
            return fake_run()(cmd)
        if "make-save" in cmd:
            return Done(next(makes))
        return Done()

    a = argparse.Namespace(multi=False, group="stock", dry_run=False, phase="A")
    gone = Fake([(None, '')])
    gone.sleeps = 400   # the game is gone
    assert phase_a.main(a, run=run, env=gone) == 1
    names = [c[1:3] for c in calls if len(c) > 2]
    made = [c for c in calls if "make-save" in c]
    assert [c[c.index("--name") + 1] for c in made] == ["civml-tall-232x208", "civml-tall-128x300"]
    assert all(c[c.index("--run-dir") + 1] == c[c.index("--run-dir") + 1] for c in made)
    assert ["profile", "apply"] in names and names[-1] == ["profile", "restore"]       # the run ends whatever failed
    assert "STOP: civml-tall-128x300 failed" in capsys.readouterr().err


def test_a_picture_without_the_minimap_asks_for_it_and_captures_again(tmp_path):
    import spike as s
    view = d.View((0, 0, 40, 30), (10, 20, 30))

    class Cap(Fake):
        def capture(self, name):
            capture.write_png(tmp_path / f"{name}.png", 40, 30, [bytes([10, 20, 30]) * 40 for _ in range(30)])
            return super().capture(name)
    env = Cap([(None, ""), (obs(10, 10), "")])
    st = d.Step("s", "x", (10, 10), "plain", min_wait=0, captures=("shot",))
    dr = drv(env, [st], view=view, cap_dir=tmp_path)
    dr.run()
    assert env.captures == ["shot-try1", "shot-try2", "shot-again"] and any("whole-grid minimap" in a for a in env.asked)

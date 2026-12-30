"""Re-running selected steps of the latitude session (`--rerun`, `--rerun-launch`, `--revalidate`): the scope each step's
declarations give, superseding (a FAIL stays recorded, the new attempt is current), the inputs from earlier steps, the old-build
labelling, the reconcile-first of a repeated risky step, the new names of a re-run's files, and a dry run that writes nothing."""

from __future__ import annotations

import hashlib
import json
import os

import latitude_checks as chk
import latitude_phases as ph
import latitude_session as ls
import pytest
from guided import report
from guided import rerun as rr
from guided.runner import Act, Runner, State, Step, Stop


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def steps_of(s):
    return ph.sitting1(s)


def scope_of(s, **kw):
    kw.setdefault("rerun", ())
    return rr.plan_scope(steps_of(s), ph.SETTLE, **kw)


# ------------------------------------------------------------------------------------------------ the scope

def test_every_declared_id_is_a_step_and_every_artifact_has_a_maker(world):
    ids = {x.id for x in steps_of(world[0])}
    tables = [*ph.NEEDS, *(i for v in ph.NEEDS.values() for i in v), *(i for v in ph.LAUNCH_STEPS.values() for i in v), *ph.ROLE, *ph.SETTLES,
              *ph.INPUTS, *(i for v in ph.SETTLE.values() for i in v), *(i for _k, i in ph.ARTIFACTS.values())]
    assert set(tables) <= ids
    assert {k for v in ph.INPUTS.values() for k in v} <= set(ph.ARTIFACTS)
    assert set(ph.SETTLES.values()) and all(c in chk.BUILD_LABELS for v in ph.SETTLES.values() for c in v)


def test_rerun_launch_l3_runs_the_launch_with_what_it_needs_and_nothing_of_l1_or_l2(world):
    sc = scope_of(world[0], launch="L3")
    assert sc.run == ["S1-A.01", "S1-A.02", "S1-A.03", "S1-D.09", "S1-D.10", "S1-F.18", "S1-F.19", "S1-H.27", "S1-H.27b", "S1-H.29",
                      "S1-H.30", "S1-H.30b", "S1-H.31"]
    assert sc.why["S1-F.18"].startswith("needed by") and sc.why["S1-H.31"] == "launch L3" and sc.launches == ["L3"]


def test_only_a_step_of_the_launch_runs_with_its_needs_and_the_settling_steps_not_its_siblings(world):
    sc = scope_of(world[0], launch="L3", only=("S1-H.27b",))
    assert "S1-H.27" in sc.run and "S1-H.27b" in sc.run and "S1-H.30b" in sc.run and "S1-H.31" in sc.run
    assert "S1-H.29" not in sc.run and "S1-H.30" not in sc.run
    assert sc.why["S1-H.31"] == "settles launch L3"


def test_only_the_lan_step_reruns_the_lan_step_and_settles_only_its_checks(world):
    """The re-run after the false pass of S1-H.29 (2026-12-03): the LAN step and the L3 settle steps run, the cold load and the
    PBEM step are carried, and of the L3 checks only the two the LAN step decides (MP-1, MP-3) are evaluated again."""
    s = world[0]
    sc = scope_of(s, launch="L3", only=("S1-H.29",))
    assert "S1-H.29" in sc.run and "S1-H.30b" in sc.run and "S1-H.31" in sc.run
    assert "S1-H.27b" not in sc.run and "S1-H.30" not in sc.run
    s.set_steps(steps_of(s))
    s.rerun_steps = set(sc.run)
    assert [c for c in ("G1-02", "MP-1", "MP-3", "MP-7") if s.check_in_scope(c)] == ["MP-1", "MP-3"]


def test_a_rerun_of_l4_does_not_touch_l3_and_names_the_swap_and_install_it_stands_on(world):
    sc = scope_of(world[0], launch="L4")
    assert {"S1-I.32", "S1-I.33", "S1-I.34", "S1-I.36", "S1-F.18", "S1-F.19", "S1-D.09"} <= set(sc.run)
    assert not any(i.startswith("S1-H.") or i.startswith("S1-I.35") for i in sc.run)


def test_named_steps_bring_their_launch_and_settling_steps(world):
    sc = scope_of(world[0], rerun=("S1-G.20", "S1-G.22"))
    assert {"S1-G.20a", "S1-G.20", "S1-G.22", "S1-G.25", "S1-G.26", "S1-F.19"} <= set(sc.run)
    assert "S1-G.23" not in sc.run and sc.launches == ["L2"]


@pytest.mark.parametrize("kw", [{"rerun": ("S1-Z.99",)}, {"launch": "L9"}, {"launch": "L3", "only": ("S1-G.20",)}, {"only": ("S1-H.27b",)},
                                {"launch": "L3", "rerun": ("S1-H.27",)}, {}])
def test_a_bad_selection_is_a_usage_refusal(world, kw):
    with pytest.raises(Stop) as e:
        scope_of(world[0], **kw)
    assert e.value.code == 2


# ------------------------------------------------------------------------------------------------ superseding

def test_a_rerun_supersedes_a_fail_and_the_fail_stays_recorded(tmp_path):
    st = report.VerdictStore(tmp_path / "v.json", tmp_path / "v.md", chk.CHECK_TITLES)
    st.begin({"module c2c-latitude.dll": "aa"})
    st.record("G1-02", report.V_FAIL, "coldload latitudes differ")
    st.record("MP-1", report.V_PASS, "inert")
    st2 = report.VerdictStore(tmp_path / "v.json", tmp_path / "v.md", chk.CHECK_TITLES)
    st2.begin({"module c2c-latitude.dll": "bb"}, rerun=True, note="re-run (S1-H.27b)")
    v = st2.record("G1-02", report.V_PASS, "cold-load latitudes equal")
    assert v.status == report.V_PASS and [a["status"] for a in v.history] == [report.V_FAIL, report.V_PASS]
    assert [a["attempt"] for a in v.history] == [1, 2] and v.history[0]["evidence"] == ["coldload latitudes differ"]
    assert v.history[0]["build"] != v.history[1]["build"]
    assert st2.status_of("MP-1") == report.V_PASS and len(st2.items["MP-1"].history) == 1     # untouched: carried as it was
    md = (tmp_path / "v.md").read_text()
    assert "attempt 1: FAIL at" in md and "attempt 2: PASS at" in md and "(attempt 2 of 2)" in md and "coldload latitudes differ" in md
    again = report.VerdictStore(tmp_path / "v.json", tmp_path / "v.md")      # kept on disk, FAIL included
    assert [a["status"] for a in again.items["G1-02"].history] == [report.V_FAIL, report.V_PASS]


def test_two_records_of_one_check_in_one_rerun_session_are_one_attempt(tmp_path):
    st = report.VerdictStore(tmp_path / "v.json", tmp_path / "v.md")
    st.begin({"x": "1"})
    st.record("WPM1", report.V_PASS, "fork")
    st2 = report.VerdictStore(tmp_path / "v.json", tmp_path / "v.md")
    st2.begin({"x": "2"}, rerun=True)
    st2.record("WPM1", report.V_PASS, "a")
    st2.record("WPM1", report.V_PASS, "b")
    assert len(st2.items["WPM1"].history) == 2 and st2.items["WPM1"].evidence == ["a", "b"]


def test_a_normal_run_still_never_clears_a_fail(tmp_path):
    st = report.VerdictStore(tmp_path / "v.json", tmp_path / "v.md")
    st.record("G1-01", report.V_FAIL, "differs")
    assert st.record("G1-01", report.V_PASS, "later").status == report.V_FAIL


def test_a_verdict_file_from_before_attempts_loads_as_attempt_one_with_no_recorded_build(tmp_path):
    (tmp_path / "v.json").write_text(json.dumps({"schema": 1, "verdicts": {"MP-5": {"check": "MP-5", "status": "PASS", "evidence": ["ok"]}}}))
    st = report.VerdictStore(tmp_path / "v.json", tmp_path / "v.md")
    assert st.items["MP-5"].history == [{"attempt": 1, "status": "PASS", "evidence": ["ok"], "at": None, "build": None, "note": ""}]
    assert st.stale_fn is None and st.stale({"module c2c-latitude.dll": "x"}) == {}
    st.stale_fn = chk.stale_labels
    assert st.stale({"module c2c-latitude.dll": "x"}) == {"MP-5": ["?"]}
    assert st.fill_unrecorded({"module c2c-latitude.dll": "x"}, "named") == 1 and st.stale({"module c2c-latitude.dll": "x"}) == {}


# ------------------------------------------------------------------------------------------------ old builds

def test_the_build_sensitivity_is_declared_per_check():
    assert chk.build_sensitive("G1-02") and chk.build_sensitive("CLASS") and not chk.build_sensitive("G1-06") and not chk.build_sensitive("MP-8b")
    then = {"module c2c-latitude.dll": "a", "module minimap.dll": "m", "F core.dll": "c"}
    now = {**then, "module c2c-latitude.dll": "b"}
    assert chk.stale_labels("G1-02", then, now) == ["module c2c-latitude.dll"]
    assert chk.stale_labels("G1-06", then, now) == []                       # not build-sensitive
    assert chk.stale_labels("WPL2", then, now) == []                        # depends on the loader's files only
    assert chk.stale_labels("CLASS", then, {**now, "F core.dll": "z"}) == ["module c2c-latitude.dll"]
    assert chk.stale_labels("G1-02", None, now) == ["?"]
    assert chk.stale_labels("G1-07a", then, {**then, "module minimap.dll": "n"}) == ["module minimap.dll"]


def test_a_pass_taken_with_an_older_build_is_labelled_and_a_rerun_one_is_not(tmp_path):
    st = report.VerdictStore(tmp_path / "v.json", tmp_path / "v.md", chk.CHECK_TITLES)
    st.stale_fn = chk.stale_labels
    st.begin({"module c2c-latitude.dll": "old"})
    st.record("MP-4", report.V_PASS, "hotseat")
    st.record("G1-02", report.V_FAIL, "differs")
    st.record("MP-6", report.V_PASS, "no codec error")
    now = {"module c2c-latitude.dll": "new"}
    st.begin(now, rerun=True)
    st.record("G1-02", report.V_PASS, "equal")
    assert st.stale(now) == {"MP-4": ["module c2c-latitude.dll"]}          # a FAIL is not reused; MP-6 does not depend on the adapter
    md = st.render(now)
    assert "PASS [old build: module c2c-latitude.dll]" in md and "## Carried from an older build" in md and "- MP-4:" in md
    assert md.count("[old build:") == 1 and "| MP-6 |" in md


def test_stale_verdicts_use_the_build_named_for_a_run_that_recorded_none(tmp_path):
    st = report.VerdictStore(tmp_path / "v.json", tmp_path / "v.md")
    st.record("MP-5", report.V_PASS, "ok")
    now = {"module c2c-latitude.dll": "new"}
    assert ls.stale_verdicts(st, now, None) == {"MP-5": ["?"]}
    assert ls.stale_verdicts(st, now, {"module c2c-latitude.dll": "old"}) == {"MP-5": ["module c2c-latitude.dll"]}
    assert ls.stale_verdicts(st, now, now) == {}


def test_every_attempt_carries_the_staged_build_hashes_in_the_json_and_the_md(world):
    s, _env, plan, t = world
    f = t / "c2c.dll"
    f.write_bytes(b"adapter-1")
    plan["stage_hashes"] = {"module c2c-latitude.dll": [str(f), sha(b"adapter-1")]}
    s.store.begin(s.builds())
    s.rec([chk.Res("MP-5", report.V_PASS, "ok")])
    data = json.loads((t / "v.json").read_text())
    bid = data["verdicts"]["MP-5"]["history"][0]["build"]
    assert data["build_sets"][bid] == {"module c2c-latitude.dll": sha(b"adapter-1")}
    assert sha(b"adapter-1") in (t / "v.md").read_text()


# ------------------------------------------------------------------------------------------------ inputs

def test_an_input_that_matches_its_recorded_hash_is_fine_missing_or_changed_refuses(world):
    s, _env, _p, t = world
    s.census_dir.mkdir(parents=True)
    (s.census_dir / "wpg1s1-adapter-t0.json").write_text("{}")
    s.record_artifact("wpg1s1-adapter-t0.json")
    ok, bad = s.check_inputs(["wpg1s1-adapter-t0.json"], adopt=False)
    assert ok and not bad and "matches the hash recorded" in ok[0]
    (s.census_dir / "wpg1s1-adapter-t0.json").write_text('{"changed": 1}')
    ok, bad = s.check_inputs(["wpg1s1-adapter-t0.json"], adopt=False)
    assert not ok and "changed since it was made" in bad[0]
    (s.census_dir / "wpg1s1-adapter-t0.json").unlink()
    ok, bad = s.check_inputs(["wpg1s1-adapter-t0.json"], adopt=False)
    assert not ok and "missing" in bad[0]


def test_an_input_from_before_hashes_were_kept_counts_as_unchanged_only_when_older_than_its_step(world):
    s, _env, _p, t = world
    s.census_dir.mkdir(parents=True)
    f = s.census_dir / "wpg1s1-adapter-t0.json"
    f.write_text("{}")
    os.utime(f, (1_000_000_000, 1_000_000_000))
    s.state.mark_done("S1-G.20", "PASS", "x")
    ok, bad = s.check_inputs(["wpg1s1-adapter-t0.json"], adopt=False)
    assert ok and not bad and "would be recorded" in ok[0] and s.state.get("artifacts") is None      # a dry run records nothing
    ok, bad = s.check_inputs(["wpg1s1-adapter-t0.json"], adopt=True)
    assert s.state.get("artifacts")["wpg1s1-adapter-t0.json"]["sha256"] == sha(b"{}")
    f2 = s.census_dir / "wpg1s1-coldload.json"
    f2.write_text("{}")                                                                              # newer than the step that made it
    s.state.d["done"]["S1-H.27b"] = {"status": "PASS", "msg": "", "at": "2001-01-01T00:00:00"}
    ok, bad = s.check_inputs(["wpg1s1-coldload.json"], adopt=True)
    assert not ok and "modified after step S1-H.27b finished" in bad[0]


def test_a_rerun_with_a_changed_input_is_refused_before_anything_changes(world, tmp_path):
    s, env, plan, t = world
    plan["stage_hashes"] = {}
    for x in steps_of(s):
        s.state.mark_done(x.id, "PASS", "x")
    s.census_dir.mkdir(parents=True)
    (s.census_dir / "wpg1s1-adapter-t0.json").write_text("{}")
    s.record_artifact("wpg1s1-adapter-t0.json")
    (s.census_dir / "wpg1s1-adapter-t0.json").write_text("changed")
    ns = ls.build_parser().parse_args(["--plan", "p", "--sitting", "1", "--rerun-launch", "L3"])
    s.set_steps(steps_of(s))
    scope, stop, problems = ls.rerun_prepare(s, steps_of(s), ns, None, lambda m: None, adopt=False)
    assert any("wpg1s1-adapter-t0.json" in p and "changed" in p for p in problems)
    assert "S1-H.31" in s.state.d["done"] and not s.state.d.get("history")                           # nothing was touched


def test_a_refused_rerun_adopts_no_hash_of_an_input_that_was_fine(world):
    # "refused, nothing was changed": the adoption of a pre-hash input is written only once EVERY input is fine
    s, _env, plan, _t = world
    plan["stage_hashes"] = {}
    for x in steps_of(s):
        s.state.mark_done(x.id, "PASS", "x")
    s.state.d["done"]["S1-E.13"]["at"] = "2030-01-01T00:00:00"
    s.census_dir.mkdir(parents=True)
    f = s.census_dir / "wpg1s1-oracle.json"
    f.write_text("{}")
    os.utime(f, (1_000_000_000, 1_000_000_000))                                    # fine: older than the step that made it
    # logs:L1 was never collected: the other input is missing, so the run is refused
    ns = ls.build_parser().parse_args(["--plan", "p", "--sitting", "1", "--rerun", "S1-G.22"])
    s.set_steps(steps_of(s))
    _sc, _stop, problems = ls.rerun_prepare(s, steps_of(s), ns, None, lambda m: None, adopt=True)
    assert any("logs:L1" in p and "missing" in p for p in problems)
    assert s.state.get("artifacts") is None                                          # nothing adopted by a refused run
    (s.work / "L1").mkdir(parents=True)
    (s.work / "L1" / "loader.log").write_text("x")
    s.state.d["done"]["S1-E.15"]["at"] = "2999-01-01T00:00:00"
    _sc, _stop, problems = ls.rerun_prepare(s, steps_of(s), ns, None, lambda m: None, adopt=True)
    assert not problems and set(s.state.get("artifacts")) == {"wpg1s1-oracle.json", "logs:L1"}


def test_an_unreadable_verdicts_file_is_kept_not_replaced_by_an_empty_one(tmp_path):
    (tmp_path / "v.json").write_text('{"verdicts": {"G1-01": {"status": "FAIL"')    # a torn write
    st = report.VerdictStore(tmp_path / "v.json", tmp_path / "v.md")
    assert st.items == {} and st.preserved == tmp_path / "v.json.unreadable-1"
    assert st.preserved.read_text() == '{"verdicts": {"G1-01": {"status": "FAIL"'    # the bytes survive the first save
    st.record("MP-5", report.V_PASS, "ok")
    assert st.preserved.read_text().startswith('{"verdicts"') and (tmp_path / "v.json").read_text() != st.preserved.read_text()
    (tmp_path / "v.json").write_text("[1, 2]")                                       # valid JSON of the wrong shape: the same
    again = report.VerdictStore(tmp_path / "v.json", tmp_path / "v.md")
    assert again.preserved == tmp_path / "v.json.unreadable-2" and again.preserved.read_text() == "[1, 2]"


def test_a_resumed_process_gets_the_launch_time_of_the_game_that_is_already_up(world):
    # a new process starts with launch_epoch = its own start; the loader log of the running game is older than that, so without this
    # the game's decision lines would read as absent and no load or new game could be proven from the logs
    s, env, _p, _t = world
    env.launch_epoch = 5000.0
    env.run_state = "False"
    s.state.put("launch_epoch_L2", 1000.0)
    s.state.put("launch_epoch_L3-r2", 3000.0)
    assert s.restore_launch_epoch() is None and env.launch_epoch == 5000.0     # no game running: the next launch marks its own
    env.run_state = "True"
    assert s.restore_launch_epoch() == 3000.0 and env.launch_epoch == 3000.0   # the latest recorded launch
    del env.launch_epoch                                                         # an env with no epoch (a dry run's): nothing to do
    assert s.restore_launch_epoch() is None


def test_a_rerun_needs_the_earlier_steps_it_does_not_repeat_to_have_passed(world):
    s, *_ = world
    for x in steps_of(s):
        if x.id < "S1-H":
            s.state.mark_done(x.id, "PASS", "x")
    del s.state.d["done"]["S1-G.26"]
    ns = ls.build_parser().parse_args(["--plan", "p", "--sitting", "1", "--rerun-launch", "L3"])
    s.set_steps(steps_of(s))
    _sc, _stop, problems = ls.rerun_prepare(s, steps_of(s), ns, None, lambda m: None, adopt=False)
    assert any("S1-G.26" in p and "not done" in p for p in problems)


# ------------------------------------------------------------------------------------------------ the runner

def mk(log, sid, risky=False, reconcile=None):
    return Step(sid, "A", sid, [Act("AGENT", sid, lambda _c: log.append(sid))], risky=risky, reconcile=reconcile)


def test_a_repeated_risky_step_is_reconciled_first_and_not_repeated_when_in_place(tmp_path):
    st = State(tmp_path / "s.json")
    log = []
    steps = [mk(log, "swap", True, lambda c: "done"), mk(log, "install", True, lambda c: "redo"), mk(log, "launch")]
    Runner(steps, st, None, lambda m: None).run()
    log.clear()
    st.supersede(["swap", "install", "launch"])
    assert not st.is_done("swap") and st.d["history"]["swap"][0]["status"] == "PASS"
    said = []
    Runner(steps, st, None, said.append, rerun_ids={"swap", "install", "launch"}).run()
    assert log == ["install", "launch"] and any("RECONCILE swap: the real state says done" in m for m in said)


def test_stop_after_ends_the_run_after_that_step_even_when_it_is_carried(tmp_path):
    st = State(tmp_path / "s.json")
    log = []
    steps = [mk(log, "a"), mk(log, "b"), mk(log, "c")]
    Runner(steps, st, None, lambda m: None, stop_after="b").run()
    assert log == ["a", "b"]
    log.clear()
    Runner(steps, State(tmp_path / "s.json"), None, lambda m: None, stop_after="a").run()    # a is done: skipped, the run still ends there
    assert log == []
    with pytest.raises(Stop):
        Runner(steps, st, None, lambda m: None, stop_after="zz").run()


# ------------------------------------------------------------------------------------------------ names, attempts, checks

def test_a_rerun_launch_gets_its_own_logs_census_and_save_names_and_the_old_ones_stay(world):
    s, env, plan, t = world
    assert s.lt("L3") == "L3" and s.logdir("L3") == s.work / "L3" and s.census_out("L3")[0].name == "wpg1s1-L3-census.json"
    s.state.put("attempts", {"L3": 2})
    assert s.lt("L3") == "L3-r2" and s.logdir("L3") == s.work / "L3-r2" and s.census_out("L3")[0].name == "wpg1s1-L3-r2-census.json"
    assert s.logdir("L2") == s.work / "L2"
    assert s.cname("wpg1s1-coldload.json") == "wpg1s1-coldload-r2.json" and s.cname("wpg1s1-adapter-t0.json") == "wpg1s1-adapter-t0.json"
    s.state.put("attempts", {"L2": 2})
    assert s.sname("wpg1-adapter-t1") == "wpg1-adapter-t1-r2"
    s.state.put("save_names", {})
    operator = [a for x in ph.sitting1(s) if x.id == "S1-H.27b" for a in x.acts if a.kind == "OPERATOR"][0]
    assert operator.label.endswith("then wait")                           # the steps are built again after a re-run begins
    assert "wpg1-adapter-t1-r2" in s.load_prompt("wpg1-adapter-t1", "Main Menu -> Load Game -> wpg1-adapter-t1")


def test_a_reruns_census_and_save_take_the_suffix_and_are_recorded(world):
    s, env, plan, t = world
    env.run_state = "True"          # the game that saves is running (a dead one is a STOP in every wait)
    s.state.put("attempts", {"L3": 2})
    s.set_steps(steps_of(s))
    s.current_step = "S1-H.27b"
    s.census_dir.mkdir(parents=True)
    env.calls.clear()
    s.census("wpg1s1-coldload.json", "coldload", seed=False)
    argv = env.calls[-1]
    assert argv[argv.index("--out") + 1] == "wpg1s1-coldload-r2.json" and argv[argv.index("--name") + 1] == "coldload-r2"
    assert s.cname("wpg1s1-coldload.json") == "wpg1s1-coldload-r2.json"
    (s.census_dir / "wpg1s1-coldload-r2.json").write_text("{}")
    s.compare("wpg1s1-adapter-t0.json", "wpg1s1-coldload.json", "rc_coldload")
    cmp = [c for c in env.calls if "row-compare" in c][-1]
    files = [a for a in cmp if a.endswith(".json")]
    assert files[1].endswith("wpg1s1-coldload-r2.json") and files[0].endswith("wpg1s1-adapter-t0.json")
    s.current_step = "S1-G.20"
    s.state.put("attempts", {"L3": 2, "L2": 2})
    s.make_save("wpg1-adapter-t1", "t1")
    assert "wpg1-adapter-t1-r2.CivBeyondSwordSave" in env.saved[-1] and s.sname("wpg1-adapter-t1") == "wpg1-adapter-t1-r2"
    assert (s.state.get("artifacts") or {}).get("wpg1-adapter-t1", {}).get("path", "").endswith("wpg1-adapter-t1-r2.CivBeyondSwordSave")


def test_begin_rerun_moves_done_records_to_history_bumps_the_launch_and_clears_the_save_fingerprints(world):
    s, env, plan, t = world
    for x in steps_of(s):
        if x.id < "S1-I":
            s.state.mark_done(x.id, "PASS", "x")
    s.state.put("fp_t1", {"digest": "d"})
    ns = ls.build_parser().parse_args(["--plan", "p", "--sitting", "1", "--rerun-launch", "L3"])
    sc = rr.plan_scope(steps_of(s), ph.SETTLE, launch="L3")
    ls.begin_rerun(s, sc, ns, None)
    assert s.state.get("attempts") == {"L3": 2} and s.state.get("fp_t1") == {"digest": "d"}      # L2 was not run again
    assert all(not s.state.is_done(i) for i in sc.run) and len(s.state.d["history"]["S1-H.27b"]) == 1
    assert s.state.is_done("S1-G.20") and s.state.is_done("S1-E.17")
    assert s.rerun_steps == set(sc.run) and s.store.rerun
    ns2 = ls.build_parser().parse_args(["--plan", "p", "--sitting", "1", "--revalidate", "S1-G.20", "S1-G.22"])
    ls.begin_rerun(s, rr.plan_scope(steps_of(s), ph.SETTLE, rerun=("S1-G.20", "S1-G.22")), ns2, None)
    assert s.state.get("attempts") == {"L3": 2, "L2": 2} and s.state.get("fp_t1") is None and s.state.get("fp_t0") is None


def test_only_the_checks_whose_steps_all_re_ran_are_evaluated_again(world):
    s, *_ = world
    s.set_steps(steps_of(s))
    s.rerun_steps = set(rr.plan_scope(steps_of(s), ph.SETTLE, launch="L3", only=("S1-H.27b",)).run)
    rows = lambda: [chk.Res("G1-02", report.V_PASS, "equal"), chk.Res("MP-1", report.V_FAIL, "stale log"), chk.Res("MP-7", report.V_PASS, "x")]
    s.store.begin(s.builds(), rerun=True)
    s.eval_one(rows, "L3")                                  # MP-1 would FAIL on these logs but its step did not re-run: not evaluated again
    assert s.store.status_of("G1-02") == report.V_PASS and s.store.status_of("MP-1") is None and s.store.status_of("MP-7") is None
    s.rerun_steps = None
    with pytest.raises(Stop) as e:
        s.eval_one(rows, "L3")
    assert "--rerun-launch" in e.value.next_line and "MP-1" in e.value.message


def test_a_revalidation_of_the_new_game_and_the_parity_re_evaluates_only_what_they_decide(world):
    s, *_ = world
    s.set_steps(steps_of(s))
    sc = rr.plan_scope(steps_of(s), ph.SETTLE, rerun=("S1-G.20", "S1-G.22"))
    again = {c for c, need in s.check_steps.items() if set(need) <= set(sc.run)}
    assert again == {"G1-01", "G1-07a", "MP-5", "MP-6", "WPL2", "CLASS"}          # hotseat, Play Now, regen (MP-4, MP-8, START) and WPM1 stay


def test_the_launch_refuses_a_profile_that_l4_left_rewritten(world):
    s, env, *_ = world
    s.state.put("profile_config", s.profile_key("shipped", ["c2c-latitude"]))     # L4's configuration is the run's profile now
    with pytest.raises(Stop) as e:
        s.launch("L3")
    assert "configured as shipped off=c2c-latitude" in e.value.message and "--restore" in e.value.next_line
    assert not any(any("launch_hold.py" in a for a in c) for c in env.calls)


# ------------------------------------------------------------------------------------------------ the command

def make_run_folder(s, t, plan):
    run = t / "rr"
    run.mkdir()
    state = State(run / "state-s1.json")
    for x in steps_of(s):
        if x.id < "S1-H.31":
            state.mark_done(x.id, "PASS", "x")
    state.save()
    store = report.VerdictStore(run / "verdicts-s1.json", run / "verdicts-s1.md", chk.CHECK_TITLES)
    store.record("G1-02", report.V_FAIL, "coldload latitudes differ")
    store.record("MP-5", report.V_PASS, "ok")
    store.record("CLASS", report.V_PASS, "ok")
    return run


def test_the_dry_run_of_a_rerun_shows_run_carried_and_old_build_and_writes_nothing(world, tmp_path, capsys, monkeypatch):
    s, env, plan, t = world

    def no_game_folder(_plan):
        raise RuntimeError("no game folder in a test")
    monkeypatch.setattr(ls, "real_env", no_game_folder)   # the machine's own saves are never looked at
    f = t / "c2c.dll"
    f.write_bytes(b"adapter-2")
    plan["stage_hashes"] = {"module c2c-latitude.dll": [str(f), sha(b"adapter-2")]}
    for k in ls.REQUIRED_S2:
        plan.setdefault(k, "x")
    plan_file = t / "plan.json"
    plan_file.write_text(json.dumps(plan))
    run = make_run_folder(s, t, plan)
    (t / "old.json").write_text(json.dumps({"stage_hashes": {"module c2c-latitude.dll": [str(f), sha(b"adapter-1")]}}))
    s.census_dir.mkdir(parents=True)
    (s.census_dir / "wpg1s1-adapter-t0.json").write_text("{}")
    os.utime(s.census_dir / "wpg1s1-adapter-t0.json", (1_000_000_000, 1_000_000_000))
    (t / "fix").mkdir()

    def snapshot():
        return sorted((str(p), p.stat().st_mtime_ns, p.stat().st_size) for p in run.rglob("*"))
    before = snapshot()
    # the save input: the dry run asks the game folder where saves are; with no game folder configured it says it cannot find it
    rc = ls.main(["latitude", "--plan", str(plan_file), "--sitting", "1", "--rerun-launch", "L3", "--dry-run", "--run-dir", str(run),
                  "--taken-with", str(t / "old.json")])
    out = capsys.readouterr().out
    assert snapshot() == before                                                    # nothing written
    assert "  RUN     S1-H.27b" in out and "  CARRIED S1-G.20" in out and "[old build: module c2c-latitude.dll]" in out
    assert "THEN    S1-I.32" in out and "evaluated again" in out and "G1-02" in out
    assert rc == report.EXIT_STOP and "WOULD REFUSE" in out and "wpg1-adapter-t1" in out   # the save of the fake world cannot be found
    assert not any(c for c in env.calls if "launch_hold" in " ".join(c))


def test_a_rerun_with_no_state_file_or_with_both_selections_is_refused(world, tmp_path, capsys):
    s, env, plan, t = world
    plan_file = t / "plan.json"
    plan_file.write_text(json.dumps(plan))
    base = ["latitude", "--plan", str(plan_file), "--sitting", "1", "--run-dir", str(t / "none")]
    assert ls.main([*base, "--rerun-launch", "L3", "--dry-run"]) == report.EXIT_STOP
    assert "no readable state file" in capsys.readouterr().err
    assert ls.main([*base, "--rerun-launch", "L3", "--revalidate", "S1-G.20"]) == 2
    assert ls.main([*base, "--only", "S1-H.27b"]) == 2
    assert ls.main(["latitude", "--plan", str(plan_file), "--sitting", "2", "--rerun-launch", "L3"]) == 2
    assert ls.main([*base, "--rerun-launch", "L3", "--restore"]) == 2


def test_the_help_names_the_rerun_options():
    h = ls.build_parser().format_help()
    for opt in ("--rerun ", "--rerun-launch", "--only", "--revalidate", "--stop-after", "--taken-with"):
        assert opt in h


# ------------------------------------------------------------------------------------------------ steps that run fresh after a re-run

def test_the_steps_that_run_fresh_after_a_rerun_write_their_checks(world):
    """Defect A (live, 2026-12-03 09:19): `--rerun-launch L3 --only S1-H.29` went on to L4 and L5, and S1-I.36 logged `0 check(s)
    written, none failed`, because the scope filter counted only the re-run steps. A step that has never run (a THEN step) is part
    of the run: its checks are written. A carried check (a sibling that did not re-run) still is not."""
    s, *_ = world
    for x in steps_of(s):
        if x.id < "S1-I.32":
            s.state.mark_done(x.id, "PASS", "x")
    s.set_steps(steps_of(s))
    ns = ls.build_parser().parse_args(["--plan", "p", "--sitting", "1", "--rerun-launch", "L3", "--only", "S1-H.29"])
    scope, _stop, _problems = ls.rerun_prepare(s, steps_of(s), ns, None, lambda m: None, adopt=False)
    assert "S1-I.36" in scope.fresh and "S1-I.36" not in scope.run and "S1-H.27b" not in scope.fresh
    ls.begin_rerun(s, scope, ns, None)
    assert {"S1-I.36", "S1-H.29"} <= s.rerun_steps and "S1-H.27b" not in s.rerun_steps
    assert [c for c in ("G1-02", "MP-1", "G1-03", "G1-04", "G1-07c") if s.check_in_scope(c)] == ["MP-1", "G1-03", "G1-04", "G1-07c"]
    rows = lambda: [chk.Res("G1-03", report.V_PASS, "equal"), chk.Res("G1-04", report.V_PASS, "equal"), chk.Res("G1-07c", report.V_PASS, "ok")]
    msg = s.eval_one(rows, "L4/L5")
    assert msg == "3 check(s) written, none failed"
    assert [s.store.status_of(c) for c in ("G1-03", "G1-04", "G1-07c")] == [report.V_PASS] * 3


def test_a_step_past_the_stop_after_is_not_fresh(world):
    s, *_ = world
    for x in steps_of(s):
        if x.id < "S1-I.32":
            s.state.mark_done(x.id, "PASS", "x")
    ns = ls.build_parser().parse_args(["--plan", "p", "--sitting", "1", "--rerun-launch", "L3", "--only", "S1-H.29", "--stop-after", "L3"])
    scope, stop, _p = ls.rerun_prepare(s, steps_of(s), ns, None, lambda m: None, adopt=False)
    assert stop == "S1-H.31" and scope.fresh == []


# ------------------------------------------------------------------------------------------------ a checks-only re-run

def test_the_checks_step_alone_is_a_checks_only_scope_and_a_launch_is_not(world):
    s = world[0]
    sc = scope_of(s, rerun=("S1-I.36",))
    assert sc.run == ["S1-I.36"] and sc.checks_only
    assert not scope_of(s, launch="L4").checks_only and not scope_of(s, rerun=("S1-H.31",)).checks_only


def checks_only_world(world):
    from test_latitude_session import restore_world
    plan_file, env, t = restore_world(world, swapped=False, installed=False)
    run = t / "rr"
    run.mkdir()
    state = State(run / "state-s1.json")
    for x in steps_of(world[0]):
        state.mark_done(x.id, "PASS", "x")
    state.save()
    return plan_file, env, t, run


@pytest.mark.parametrize("busy", ["game", "swap", "lock"])
def test_a_checks_only_rerun_is_refused_while_a_game_a_swap_or_a_run_lock_exists_and_changes_nothing(world, busy):
    plan_file, env, t, run = checks_only_world(world)
    if busy == "game":
        env.run_state = "True"
    elif busy == "swap":
        env.swap = "OUTSTANDING (state swapped)"
    else:
        env.lock = "held"
    before = sorted((str(p), p.stat().st_mtime_ns) for p in run.rglob("*"))
    env.calls.clear()
    rc = ls.main(["latitude", "--plan", str(plan_file), "--sitting", "1", "--rerun", "S1-I.36", "--run-dir", str(run), "--poll", "1"],
                 env=env, sleep=env.sleep)
    assert rc == report.EXIT_STOP and any("checks-only re-run" in m and "is refused" in m for m in env.said)
    assert sorted((str(p), p.stat().st_mtime_ns) for p in run.rglob("*") if p.name != "session.log") == [x for x in before if not x[0].endswith("session.log")]
    assert not any("row-compare" in " ".join(c) for c in env.calls)


def test_a_checks_only_rerun_at_rest_never_asks_the_console_launches_installs_or_swaps(world):
    plan_file, env, t, run = checks_only_world(world)
    env.en = env.enw = "False"       # a console switch that is off matters to a game step, not to a re-evaluation
    env.calls.clear()
    ls.main(["latitude", "--plan", str(plan_file), "--sitting", "1", "--rerun", "S1-I.36", "--run-dir", str(run), "--poll", "1"],
            env=env, sleep=env.sleep)
    joined = [" ".join(c) for c in env.calls]
    assert not any(k in j for j in joined for k in ("launch_hold", "swap-dll", "install-session", "uninstall"))
    assert any("CHECKS ONLY (S1-I.36)" in m for m in env.said)
    assert not any("repl on" in m for m in env.said)
    assert env.requests == []        # the fake world holds no census or logs, so an input may refuse the run; what matters is what was not done

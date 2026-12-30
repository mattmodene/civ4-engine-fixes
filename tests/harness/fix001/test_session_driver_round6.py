"""The reviewer's findings D1 to D13 and the testing gaps (run_session, RealEnv, Signals, replay of real logs)."""
import os
import pathlib
import signal

import phase_a
import pytest

import launch_hold as lh
import session_checks as sc
import session_driver as d
from guided import game as gm
from test_session_driver import CREATE, Done, Fake, drv, fake_run, obs, pics, STATUS_CLEAN

from support import FIXTURES as FIX  # noqa: E402


# ------------------------------------------------------------------ replay of real loader logs (D2)

def segments(text):
    """Split a real log into one text per create line (the lines of one load)."""
    out, cur = [], []
    for ln in text.splitlines():
        if "create takes over" in ln and cur and any("create takes over" in x for x in cur):
            out.append("\n".join(cur) + "\n")
            cur = []
        cur.append(ln)
    out.append("\n".join(cur) + "\n")
    return out


def ctx(step, delta, full=None):
    return d.Ctx(step, delta, full if full is not None else delta)


def test_replay_steam_release_session_through_the_new_checks():
    text = (FIX / "steam-release-M.log").read_text()
    seg = segments(text)
    assert [c["grid"] for c in d._creates(text)] == ["232x204", "256x204", "256x204", "208x128"]
    wide = d.Step("w", "civml-spike-wide-232x204", (232, 204), "plain")
    big1 = d.Step("a", "civml-spike-52k", (256, 204), "plain")
    assert d.CHECKS["route-direct"](ctx(wide, seg[-4]))[0] == d.PASS if len(seg) >= 4 else True
    # the first 52k load drew `rendered`, the unchanged reload `copied`: the real sequence
    paths = d._paths(text, "fill")
    assert paths == ["rendered", "rendered", "copied", "rendered"]
    first = [s for s in seg if "grid=256x204" in s and "rendered" in s][0]
    again = [s for s in seg if "grid=256x204" in s and "copied" in s][0]
    assert d.CHECKS["fill-first"](ctx(big1, first))[0] == d.PASS
    assert d.CHECKS["fill-again"](ctx(big1, again))[0] == d.PASS
    assert d.CHECKS["route-direct"](ctx(big1, first))[0] == d.PASS
    assert d.CHECKS["textures"](ctx(big1, first))[0] == d.PASS
    assert d.CHECKS["no-warn"](ctx(big1, text))[0] == d.PASS
    assert d.CHECKS["init"](ctx(big1, "", text))[0] == d.PASS          # optional=6/6 on the release build
    # one create per big load on Steam: the checks never count creates
    assert len(d._creates(first)) == 1


def test_replay_oracle_terrain_logs_real_sequence_is_rendered_then_partial_not_copied():
    gog = (FIX / "gog-oracle-terrain.log").read_text()
    steam = (FIX / "steam-oracle-terrain.log").read_text()
    st = d.Step("o", "civml-spike-208x128-terrain", (208, 128), "plain")
    assert d._paths(gog, "test") == ["rendered", "partial"]
    assert d._paths(steam, "test") == ["rendered"]
    first, again = segments(gog)[0], segments(gog)[1]
    assert d.CHECKS["timing-first"](ctx(st, first))[0] == d.PASS
    assert d.CHECKS["timing-again"](ctx(st, again))[0] == d.PASS
    assert d.CHECKS["timing"](ctx(st, gog))[0] == d.PASS
    # what the round-5 check demanded (`fill drawn path=copied`) is not in these logs: it could never have passed here
    import re
    assert re.search(r"fill drawn path=copied\b", gog) is None and re.search(r"fill drawn path=copied\b", steam) is None
    # the oracle line is real too: stride 24 is the smallest stride that fits the 4096-sample cap on that image (the
    # earlier expectation of 25 was wrong)
    rc, msg = d.sc.oracle_check(steam, legacy=True)       # these logs are of the build before the G1 correction
    assert rc == d.PASS and "stride=24" in msg
    assert d.CHECKS["oracle"](ctx(st, steam))[0] == d.FAIL   # the corrected build's rule: stride 25 and phase fields


def test_replay_b_order_reaches_every_path_check_before_the_cap():
    """The release log keeps four fills. Build the log a B run would write from REAL lines (the Steam session's 52k pair
    first, then more loads), add the cap line the build writes at the fifth fill, and run the B table over it."""
    real = (FIX / "steam-release-M.log").read_text()
    seg = segments(real)
    pair = [s for s in seg if "grid=256x204" in s]
    assert len(pair) == 2
    steps = {s.id: s for s in d.phase_steps("B")}
    assert d.CHECKS["fill-first"](ctx(steps["b-52k-1"], pair[0]))[0] == d.PASS
    assert d.CHECKS["fill-again"](ctx(steps["b-52k-2"], pair[1]))[0] == d.PASS
    # past the cap there is no fill line, and no later step asks for one
    later = [s for s in d.phase_steps("B") if s.id not in ("b-52k-1", "b-52k-2")]
    assert not any(c in ("fill-first", "fill-again") for s in later for c in s.checks)
    full = real + sc.CAP_LINE + "\n"
    assert d.CHECKS["cap"](ctx(steps["b-cap"], "", full))[0] == d.PASS      # four real fill lines, then the cap line
    assert d.CHECKS["cap"](ctx(steps["b-cap"], "", real))[0] == d.NOTEX     # four fills only: not exercised, not a pass


def test_the_old_order_could_not_pass_past_the_cap():
    """The reviewer's D2 in one picture: a fifth load has no `fill drawn` line, so a path check there is never satisfied."""
    log = "".join(f"module=minimap create takes over grid=1x1 route=direct n={i}\nmodule=minimap fill drawn path=rendered\n"
                  for i in range(1, 5)) + sc.CAP_LINE + "\nmodule=minimap create takes over grid=256x204 route=direct n=5\n"
    last = log.split(sc.CAP_LINE + "\n")[1]
    st = d.Step("x", "civml-spike-52k", (256, 204), "plain")
    assert d.CHECKS["fill-again"](ctx(st, last))[0] == d.NOTEX


def test_phase_tables_after_the_fix():
    b = d.phase_steps("B")
    ids = [s.id for s in b]
    assert ids[:3] == ["b-menu", "b-52k-1", "b-52k-2"]
    assert not any("fill-rendered" in s.checks or "fill-copied" in s.checks for s in d.phase_steps("B") + d.phase_steps("D"))
    dd = d.phase_steps("D")
    assert "timing-first" in dd[0].checks and "timing-first" in dd[1].checks and "timing-again" in dd[2].checks
    assert any("cap" in s.checks for s in b)


# ------------------------------------------------------------------ D1, D3, D5, D7

def test_d1_the_marker_list_path_is_where_place_markers_writes_it(tmp_path):
    assert d.MARKER_LISTS.name == "spike-saves" and d.MARKER_LISTS.parent.name == "work"
    st = d.Step("s", "x", (10, 10), "markers", base="civml-mk-132x88", min_wait=0, actions=("overlay:p",))
    env = Fake([(None, ""), (obs(10, 10), "")])
    dr = drv(env, [st], view=d.View((0, 0, 10, 10), (1, 2, 3)), cap_dir=pics(tmp_path))
    dr.cap_actual, dr.cap_bad = {"p-markers": "p-markers", "p-baseline": "p-baseline"}, set()   # pictures already on disk count as this run's
    dr.marker_dir = d.MARKER_LISTS
    dr.run()
    argv = next(a for a in env.ran if "check-overlay-alignment.py" in " ".join(a))
    assert str(d.MARKER_LISTS / "civml-mk-132x88-markers.txt") in argv


def test_d3_a_run_that_never_sees_the_game_exits_three_not_zero():
    env = Fake([(None, "")])
    env.sleeps = 400
    dr = drv(env, [d.Step("s", "x", (10, 10), "plain")])
    assert dr.run() != 0 and dr.rows[0].status == "NOT-EXERCISED"


def test_d5_disabled_check_waits_for_the_loader_config_line():
    st = d.Step("m", "(menu)", None, "menu", checks=("disabled",), min_wait=0, max_wait=0)
    assert d.CHECKS["disabled"](ctx(st, "", "no config yet\n"))[0] == d.NOTEX


def test_d5_a_log_that_changes_or_shrinks_resets_the_mark():
    env = Fake([(None, "")])
    dr = drv(env, [])
    env.log, env.name = "x" * 100, "a"
    env.log_name = lambda: env.name
    dr.sync_log()
    dr.log_mark = 100
    env.log, env.name = "y" * 30, "b"                  # a different file, shorter
    dr.sync_log()
    assert dr.log_mark == 0 and dr.log_name == "b"
    dr.log_mark = 20
    env.log = "z" * 10                                  # the same name but shrunk (replaced)
    dr.sync_log()
    assert dr.log_mark == 0


def test_d5_only_logs_of_this_launch_count(tmp_path):
    game = tmp_path
    (game / "civ4ml").mkdir()
    old = game / "civ4ml" / "civ4ml-version-20261202T054154Z-0000000336.log"
    new = game / "civ4ml" / "civ4ml-version-20261202T060000Z-0000000400.log"
    old.write_text("old launch: create takes over grid=1x1\n")
    since = gm.log_stamp(new)
    assert gm.log_stamp(old) < since
    env = d.RealEnv(object(), game, tmp_path, launch_epoch=since)
    assert env.log_text() == "" and env.log_name() == ""            # the new launch has not written yet: nothing leaks
    new.write_text("fresh\n")
    assert env.log_text() == "fresh\n" and env.log_name() == new.name


def test_d7_a_non_yes_answer_to_renders_fails_the_step_and_an_empty_one_too():
    for ans in ("no", "", "kind of"):
        st = d.Step("s", "x", (10, 10), "plain", min_wait=0, operator_asks=(("renders", "q"),))
        env = Fake([(None, ""), (obs(10, 10), "")], answers=[ans])
        dr = drv(env, [st])
        assert dr.run() == 1 and "operator-renders" in " ".join(dr.rows[0].detail)
    st = d.Step("s", "x", (10, 10), "plain", min_wait=0, operator_asks=(("renders", "q"),))
    assert drv(Fake([(None, ""), (obs(10, 10), "")], answers=["yes"]), [st]).run() == 0


# ------------------------------------------------------------------ D4, D9

def test_d4_baseline_and_markers_are_told_apart_on_every_load_by_the_marker_plots(tmp_path, monkeypatch):
    lst = tmp_path / "civml-mk-132x88-markers.txt"
    lst.write_text("grid 132 88\nscale 8\nblock 1\n" + "".join(f"marker m{i} {i + 3} {i + 4}  # formula\n" for i in range(5)))
    monkeypatch.setattr(d, "MARKER_LISTS", tmp_path)
    base = d.Step("b", "civml-mk-132x88-baseline", (132, 88), "baseline", "civml-mk-132x88", "landfull", min_wait=0)
    mk = d.Step("m", "civml-mk-132x88-markers", (132, 88), "markers", "civml-mk-132x88", "landfull", min_wait=0)
    env = Fake([(None, ""), (d.Obs(132, 88, 0, 0, 20, 5, "x", marked=5), ""),   # markers loaded for baseline: WRONG
                (d.Obs(132, 88, 0, 0, 15, 5, "x", marked=0), ""),               # the baseline
                (d.Obs(132, 88, 0, 0, 20, 5, "x", marked=5), "")])              # the markers
    dr = drv(env, [base, mk])
    assert dr.run() == 0
    assert [r.status for r in dr.rows] == ["WRONG", "PASS", "PASS"]
    assert "5 of the 5 marker plots hold a unit" in dr.rows[0].detail[0]
    assert dr.plots_for(base) == [(3, 4), (4, 5), (5, 6), (6, 7), (7, 8)]


def test_d4_the_probe_code_asks_only_get_names_and_includes_the_plots():
    code = gm.probe_code([(3, 4), (9, 10)])
    assert "getNumUnits" in code and "(3, 4), (9, 10)" in code and "print('marked=%d' % k)" in code
    assert gm.parse_obs("w=1\nh=2\nactive=0\nturn=0\nunits=3\ntop=0\nscript=x\nmarked=4\n").marked == 4
    assert gm.parse_obs("w=1\nh=2\nactive=0\nturn=0\nunits=3\ntop=0\nscript=x\n").marked == -1


def test_d9_a_wrong_load_does_not_poison_the_next_step():
    st = d.Step("s", "civml-tall-232x208", (232, 208), "plain", probe="stock", checks=("route-direct",), min_wait=0)
    wrong_log = CREATE.format(w=128, h=204, n=1) + "\n"
    right_log = CREATE.format(w=232, h=208, n=2) + "\n"
    env = Fake([(None, ""), (obs(128, 204), wrong_log), (obs(232, 208), right_log)])
    dr = drv(env, [st])
    assert dr.run() == 0                      # the wrong grid's create line is not in the right load's delta
    assert [r.status for r in dr.rows] == ["WRONG", "PASS"]


# ------------------------------------------------------------------ D8, D13

def test_d8_the_reveal_is_automatic_logged_and_never_asked():
    st = d.Step("s", "x", (10, 10), "plain", min_wait=0, actions=("reveal",))
    called = []
    env = Fake([(None, ""), (obs(10, 10), "")], answers=["no"])
    env.reveal_all = lambda w, h: called.append((w, h)) or "revealed 100 of 100"
    dr = drv(env, [st])
    assert dr.run() == 0
    assert called == [(10, 10)] and env.asked == []
    assert any("revealing all 100 plots" in m and "automatic" in m for m in env.said)
    assert "automatic, in memory, never saved" in " ".join(dr.rows[0].detail)

def test_d13_a_rejected_probe_stops_with_a_clear_line():
    env = Fake([(None, "")])
    env.console_status = lambda: ("rejected", "the console refused the probe request (exit 5): readonly: x")
    dr = drv(env, [d.Step("s", "x", (10, 10), "plain")])
    assert dr.run() == 1
    assert any(s.startswith("CONSOLE PROBE FAILED: the console refused") for s in env.said)
    assert any("Exit Game: the driver cannot read the game" in s for s in env.said) and env.ran == []


def test_d13_a_console_that_is_still_starting_is_waited_for():
    env = Fake([(None, ""), (obs(10, 10), "")])
    answers = iter([("waiting", "exit 3"), ("waiting", "exit 3"), ("ok", "")])
    env.console_status = lambda: next(answers)
    st = d.Step("s", "x", (10, 10), "plain", min_wait=0)
    assert drv(env, [st]).run() == 0


class FakeRepl:
    def __init__(self, rc=0, out="", err=""):
        self.rc, self.out, self.err, self.calls = rc, out, err, []

    def request(self, code, *, timeout=None, budget=None):
        self.calls.append((code,))
        self.timeouts = getattr(self, "timeouts", []) + [timeout]
        return self.rc, self.out, self.err


@pytest.mark.parametrize("rc,expect", [(0, "ok"), (5, "rejected"), (4, "off"), (3, "waiting"), (1, "waiting")])
def test_realenv_console_status(tmp_path, rc, expect):
    env = d.RealEnv(FakeRepl(rc, "w=1\nh=1\nactive=0\nturn=0\nunits=0\ntop=0\nscript=x\n", "boom"), tmp_path, tmp_path)
    assert env.console_status()[0] == expect


def test_realenv_observe_parses_and_treats_width_zero_as_no_game(tmp_path):
    good = "w=232\nh=208\nactive=0\nturn=0\nunits=3\ntop=0\nscript=C2C_SizeProbe\nmarked=2\n"
    env = d.RealEnv(FakeRepl(0, good), tmp_path, tmp_path)
    assert env.observe([(1, 2)]) == d.Obs(232, 208, 0, 0, 3, 0, "C2C_SizeProbe", 2)
    assert "(1, 2)" in env.repl.calls[0][-1]
    assert env.repl.timeouts == [8]   # the public request, with its 8 s wait
    assert d.RealEnv(FakeRepl(0, good.replace("w=232", "w=0")), tmp_path, tmp_path).observe() is None
    assert d.RealEnv(FakeRepl(3, ""), tmp_path, tmp_path).observe() is None


def test_realenv_reads_proc_for_rss_and_comm(tmp_path, monkeypatch):
    env = d.RealEnv(FakeRepl(), tmp_path, tmp_path)
    monkeypatch.setattr(env, "_pid", lambda: os.getpid())
    assert env.rss_kb() > 0 and env.comm()
    monkeypatch.setattr(env, "_pid", lambda: None)
    assert env.rss_kb() is None and env.comm() is None


def test_realenv_reveal_all_reports_failure_and_success(tmp_path):
    class R:
        def __init__(self, ok):
            self.ok = ok

        def reveal(self, plots):
            return 0, "\n".join(f"revealed {x} {y} {1 if self.ok else 0}" for x, y in plots)
    assert d.RealEnv(R(True), tmp_path, tmp_path).reveal_all(20, 10).startswith("revealed 200 of 200")
    assert d.RealEnv(R(False), tmp_path, tmp_path).reveal_all(20, 10).startswith("FAILED")


def test_place_markers_runs_on_the_terminal_not_captured():
    st = d.Step("s", "x", (10, 10), "empty", base="b", min_wait=0, actions=("place",))
    env = Fake([(None, ""), (obs(10, 10), "")])
    drv(env, [st]).run()
    assert any("place-markers" in " ".join(a) for a in env.ran)         # went through run_tty (recorded the same way)
    env2 = Fake([(None, ""), (obs(10, 10), "")])
    env2.tty_rc = 1
    dr = drv(env2, [st])
    assert dr.run() == 1 and "its own message is above" in " ".join(dr.rows[0].detail)


# ------------------------------------------------------------------ D6, D10, D12, run_session

class FakeLauncher:
    def __init__(self, polls_until_exit=1, returncode=0):
        self.n, self.after, self.returncode = 0, polls_until_exit, returncode

    def poll(self):
        self.n += 1
        return None if self.n <= self.after else self.returncode


class Session:
    """A recorder for run_session: run() and popen() calls in order."""

    def __init__(self, fail_on=None, gone=True):
        self.calls, self.fail_on, self.gone = [], fail_on, gone

    def run(self, cmd, **kw):
        self.calls.append(" ".join(str(c) for c in cmd[1:]))
        return Done(1 if self.fail_on and self.fail_on in self.calls[-1] else 0)

    def popen(self, cmd, **kw):
        self.calls.append("LAUNCH " + " ".join(str(c) for c in cmd[2:]))
        return FakeLauncher()


def run_session(tmp_path, label, plan_, steps, view_file, **k):
    return d.run_session(label, plan_, steps, view_file, tmp_path / "run", **k)


RESTORE = "profile restore --run-dir /r"


def plan():
    return d.lifecycle_plan("B", "/r")


def session_env(game_gone=True):
    env = Fake([(None, ""), (obs(10, 10), "")])
    if game_gone:
        env.sleeps = 0
    return env


def test_run_session_order_install_verify_launch_watch_uninstall(tmp_path, monkeypatch):
    ses, env = Session(), Fake([(None, ""), (obs(10, 10), "")])
    st = [d.Step("s", "x", (10, 10), "plain", min_wait=0)]
    up = {"v": True}                       # the game is up while the driver watches, gone when it asks about cleanup
    env.game_running = lambda: up["v"]
    real_run = d.Driver.run

    def run_then_close(self):
        out = real_run(self)
        up["v"] = False
        return out
    monkeypatch.setattr(d.Driver, "run", run_then_close)
    rc = run_session(tmp_path, "B", plan(), st, tmp_path / "v.json", env=env, run=ses.run, popen=ses.popen, signals=d.DriverSignals(),
                       say=lambda m: None)
    kinds = [c.split()[0] if not c.startswith("LAUNCH") else "LAUNCH" for c in ses.calls]
    assert kinds[:3] == ["profile", "profile", "LAUNCH"] and "profile apply --run-dir /r" in ses.calls[0]
    assert ses.calls[1] == "profile status --run-dir /r --expect-run" and "--run-dir /r" in ses.calls[2]
    assert ses.calls[-1] == RESTORE and rc in (0, 3)


def test_d6_a_failed_verify_uninstalls_through_the_game_absent_gate(tmp_path):
    ses, env, said = Session(fail_on="profile status"), session_env(), []
    env.game_running = lambda: False
    rc = run_session(tmp_path, "B", plan(), [], tmp_path / "v.json", env=env, run=ses.run, popen=ses.popen, signals=d.DriverSignals(),
                       say=said.append)
    assert rc == 4 and ses.calls[-1] == RESTORE and not any(c.startswith("LAUNCH") for c in ses.calls)
    assert any("nothing was launched" in m for m in said)


def test_d6_a_failed_install_with_a_game_present_does_not_uninstall_and_exits_five(tmp_path):
    ses, env, said = Session(fail_on="profile apply"), session_env(), []
    env.game_running = lambda: True
    rc = run_session(tmp_path, "B", plan(), [], tmp_path / "v.json", env=env, run=ses.run, popen=ses.popen, signals=d.DriverSignals(),
                       say=said.append)
    assert rc == d.EXIT_CLEANUP and RESTORE not in ses.calls
    assert any("NOT running" in m for m in said)


def test_d6_an_uninstall_that_fails_makes_the_exit_nonzero(tmp_path):
    ses, env = Session(fail_on=RESTORE), session_env()
    env.game_running = lambda: False
    rc = run_session(tmp_path, "B", plan(), [], tmp_path / "v.json", env=env, run=ses.run, popen=ses.popen, signals=d.DriverSignals(),
                       say=lambda m: None)
    assert rc in (d.EXIT_CLEANUP,) or rc == 3


def test_an_exception_in_the_driver_still_runs_the_gated_cleanup(tmp_path, monkeypatch):
    ses, env = Session(), session_env()
    env.game_running = lambda: False
    monkeypatch.setattr(d.Driver, "run", lambda self: (_ for _ in ()).throw(RuntimeError("boom")))
    with pytest.raises(RuntimeError):
        run_session(tmp_path, "B", plan(), [], tmp_path / "v.json", env=env, run=ses.run, popen=ses.popen, signals=d.DriverSignals(),
                      say=lambda m: None)
    assert ses.calls[-1] == RESTORE


def test_a_launcher_that_failed_makes_the_exit_nonzero(tmp_path):
    ses, env = Session(), session_env()
    env.game_running = lambda: False
    ses.popen = lambda cmd, **kw: FakeLauncher(0, returncode=4)
    said = []
    rc = run_session(tmp_path, "B", plan(), [], tmp_path / "v.json", env=env, run=ses.run, popen=ses.popen, signals=d.DriverSignals(),
                       say=said.append)
    assert rc != 0 and any("launcher exited 4" in m for m in said)


def test_d10_a_signal_stops_the_watch_prints_cleans_up_gated_and_exits_130(tmp_path, capfd):
    ses, env = Session(), Fake([(None, ""), (None, "")])
    sig = d.DriverSignals()
    orig = env.sleep

    def sleep(s):
        orig(s)
        if env.sleeps == 3:
            sig._handler(signal.SIGTERM, None)          # a SIGTERM arrives while the driver waits for a load
    env.sleep = sleep
    env.game_running = lambda: env.sleeps < 400 and not (sig.count and env.sleeps > 6)
    rc = run_session(tmp_path, "B", plan(), [d.Step("s", "x", (10, 10), "plain")], tmp_path / "v.json", env=env, run=ses.run,
                       popen=ses.popen, signals=sig, say=lambda m: None)
    assert rc == d.EXIT_INTERRUPTED
    assert "SIGTERM received by the driver" in capfd.readouterr().err
    assert any("The game is NOT stopped" in s for s in env.said)


def test_driver_signals_are_flag_only_install_and_restore():
    before = signal.getsignal(signal.SIGTERM)
    sig = d.DriverSignals()
    sig.install()
    try:
        sig._handler(signal.SIGHUP, None)
        sig._handler(signal.SIGHUP, None)               # twice: nothing raised, nothing escapes
        assert sig.count == 2 and sig.last == "SIGHUP"
        assert signal.getsignal(signal.SIGTERM) == sig._handler
    finally:
        sig.restore()
    assert signal.getsignal(signal.SIGTERM) == before
    assert isinstance(sig, lh.Signals)


def test_d12_dry_run_refuses_when_a_game_runs_or_a_profile_run_holds_the_lock(tmp_path, capsys):
    running = STATUS_CLEAN.replace("game running:    False", "game running:    True (state: running, pids [1])")
    assert d.main(["C0", "--dry-run"], run=fake_run(running)) == 4
    assert "game is running" in capsys.readouterr().out
    held = STATUS_CLEAN.replace("run lock: none", "run lock: held (run r1, pid 7)")
    assert d.main(["C0", "--dry-run"], run=fake_run(held)) == 4
    assert "holds the run lock" in capsys.readouterr().out
    assert d.main(["C0", "--dry-run"], run=fake_run(STATUS_CLEAN)) == 0


def test_d12_the_dry_run_applies_nothing_and_prints_the_apply(tmp_path, capsys, monkeypatch):
    man = tmp_path / "MANIFEST.sha256"
    man.write_text("ab" * 32 + "  ./civ4ml/modules/minimap.dll\n")
    monkeypatch.setattr(d, "T_MANIFEST", man)
    calls = []
    assert d.main(["D", "--dry-run"], run=fake_run(STATUS_CLEAN, calls=calls)) == 0
    assert not any("profile" in c for c in calls)                    # a dry run starts no profile run
    assert "install: " in capsys.readouterr().out


def test_d12_a_real_run_refuses_before_any_install_when_a_game_runs(tmp_path, capsys):
    calls = []
    running = STATUS_CLEAN.replace("game running:    False", "game running:    True")
    assert d.main(["D"], run=fake_run(running, calls=calls)) == 4
    assert not any("profile" in c for c in calls)


# ------------------------------------------------------------------ the pre-existing message (D14)

def test_the_lingering_message_has_no_time_figure():
    import common as cc
    msg = cc.GameState(cc.STATE_LINGERING, (), "x").message
    assert "minute" not in msg and "Wait for those processes to exit" in msg


def test_a_new_game_phase_a_dry_run_runs_the_preflight(tmp_path, capsys):
    import argparse
    import phase_a
    a = argparse.Namespace(multi=True, group="stock", dry_run=True)
    running = STATUS_CLEAN.replace("game running:    False", "game running:    True")
    assert phase_a.main(a, run=fake_run(running), env=Fake([(None, "")])) == 4
    assert "WOULD STOP" in capsys.readouterr().out


def test_uninstall_waits_while_the_launcher_is_alive_even_with_no_game_yet():
    """A launcher still running with no game process is a game being STARTED: nothing is uninstalled under it."""
    ran, said = [], []
    env = Fake([(None, "")])
    env.sleeps = 0
    env.game_running = lambda: False

    def run(cmd, **kw):
        ran.append(cmd)
        return Done(0)
    cmds = [["civ4-test", "profile", "restore", "--run-dir", "/r"]]
    assert d.gated_uninstall(cmds, env, said.append, run, busy=lambda: True) is False
    assert not ran and any("NOT running" in m for m in said)
    assert d.gated_uninstall(cmds, env, said.append, run, busy=lambda: False) is True and len(ran) == 1


# ------------------------------------------------------------------ L2, L4

def test_l2_fill_again_ignores_a_stray_line_before_this_reloads_own_create():
    st = d.Step("b-52k-2", "civml-spike-52k", (256, 204), "plain")
    stray = "module=minimap fill drawn path=partial image=1x1\n"            # the previous load's late second fill
    own = CREATE.format(w=256, h=204, n=2) + "\n"
    assert d.CHECKS["fill-again"](ctx(st, stray + own))[0] == d.NOTEX         # the reload drew nothing yet
    assert d.CHECKS["fill-again"](ctx(st, stray))[0] == d.NOTEX               # no create at all
    assert d.CHECKS["fill-again"](ctx(st, stray + own + "module=minimap fill drawn path=copied image=1x1\n"))[0] == d.PASS
    # the same for the test build's lines
    t_stray = "module=minimap CIV4CEF-TEST-FILL n=1 path=partial rect=1x1 us=5\n"
    assert d.CHECKS["timing-again"](ctx(st, t_stray + own))[0] == d.NOTEX
    assert d.CHECKS["timing-again"](ctx(st, t_stray + own + t_stray.replace("n=1", "n=2")))[0] == d.PASS


def test_l2_in_the_engine_a_borrowed_partial_makes_the_reload_step_not_exercised():
    first = d.Step("a", "civml-spike-52k", (256, 204), "plain", checks=("fill-first",), min_wait=0)
    again = d.Step("b", "civml-spike-52k", (256, 204), "plain", checks=("fill-again",), reload=True, min_wait=0, max_wait=6)
    env = Fake([(None, ""),
                (obs(256, 204), CREATE.format(w=256, h=204, n=1) + "\nmodule=minimap fill drawn path=rendered\n"),
                # the previous load's second fill arrives late, then the reload's create with NO fill of its own
                (obs(256, 204), "module=minimap fill drawn path=partial\n" + CREATE.format(w=256, h=204, n=2) + "\n")])
    dr = drv(env, [first, again])
    assert dr.run() == 3 and [r.status for r in dr.rows] == ["PASS", "NOT-EXERCISED"]


def test_l4_the_self_test_runs_the_marker_plot_probe_and_a_refusal_fails_loudly(tmp_path):
    class R(FakeRepl):
        def request(self, code, *, timeout=None, budget=None):
            self.calls.append((code,))
            if "getNumUnits() > 0" in code:
                return 5, "", "readonly: attribute 'getNumUnits' not allowed"
            return 0, "w=1\nh=1\nactive=0\nturn=0\nunits=0\ntop=0\nscript=x\n", ""
    env = d.RealEnv(R(), tmp_path, tmp_path)
    status, detail = env.console_status()
    assert status == "rejected" and "marker-plot probe" in detail and "exit 5" in detail
    assert len(env.repl.calls) == 2
    # the same through the driver: it says CONSOLE PROBE FAILED and watches nothing
    fake = Fake([(None, "")])
    fake.console_status = env.console_status
    dr = drv(fake, [d.Step("s", "x", (10, 10), "plain")])
    assert dr.run() == 1 and any("CONSOLE PROBE FAILED: the console refused the marker-plot probe" in s for s in fake.said)


def test_l4_a_remote_error_of_the_plot_probe_is_not_a_refusal(tmp_path):
    class R(FakeRepl):
        def request(self, code, *, timeout=None, budget=None):
            return (1, "", "no map yet") if "getNumUnits() > 0" in code else (0, "w=0\nh=0\nactive=-1\nturn=0\nunits=0\ntop=0\nscript=\n", "")
    assert d.RealEnv(R(), tmp_path, tmp_path).console_status()[0] == "ok"


# ------------------------------------------------------------------ the first instruction, the log mark, the wording

def test_r8_the_first_next_is_printed_before_any_console_answer():
    """The console answers only once a game is running: the first NEXT must not wait for it."""
    env = Fake([(None, ""), (obs(10, 10), "")])
    order = []
    real_say = env.say
    env.say = lambda t: (order.append(t), real_say(t))[1]
    env.console_status = lambda: order.append("STATUS") or ("ok", "")
    drv(env, [d.Step("s", "x", (10, 10), "plain", min_wait=0)]).run()
    first_next = next(i for i, t in enumerate(order) if t.startswith(">>> OPERATOR (step "))
    assert "STATUS" not in order[:first_next]
    assert any("waiting for the game and its console" in t for t in order[:first_next])


def test_r8_a_silent_console_is_waited_for_with_a_line_every_15_seconds():
    env = Fake([(None, "")])
    env.observe = lambda plots=None: obs(10, 10) if env.t >= 60 else None
    env.console_status = lambda: ("waiting", "exit 3")
    dr = drv(env, [d.Step("s", "x", (10, 10), "plain", min_wait=0)])
    assert dr.run() == 0
    notes = [s for s in env.said if "still waiting for the console" in s]
    assert 3 <= len(notes) <= 6


def test_r8_a_create_line_written_before_the_first_poll_is_still_judged():
    st = d.Step("s1", "civml-tall-232x208", (232, 208), "plain", probe="stock", checks=("route-direct", "textures", "no-warn"),
                min_wait=0)
    env = Fake([(None, CREATE.format(w=232, h=208, n=1) + "\n"), (obs(232, 208), "")])
    dr = drv(env, [st])
    assert dr.run() == 0 and dr.rows[0].status == "PASS", dr.rows[0].detail


def new_game_driver(tmp_path, records):
    st = d.Step("a-mk", "civml-mk-132x88", (132, 88), "newgame", probe="landfull", min_wait=0,
                ask="Custom Game, map SizeProbe, change nothing, Start")
    env = Fake([(None, ""), (obs(232, 208, top=0), ""), (obs(132, 88, top=3), "")])
    dr = drv(env, [st])
    dr.records = records
    return dr, env


def test_r8_a_loaded_save_on_a_new_game_step_is_named_and_never_told_to_load(tmp_path):
    rec = tmp_path / "spike-saves"
    rec.mkdir()
    (rec / "civml-tall-232x208.json").write_text('{"name": "civml-tall-232x208", "grid_w": 232, "grid_h": 208}')
    dr, env = new_game_driver(tmp_path, rec)
    assert dr.run() == 0
    wrong = [s for s in env.said if s.startswith(">>> OPERATOR (step ") and "WRONG" in s]
    assert len(wrong) == 1
    assert "existing save civml-tall-232x208 was loaded" in wrong[0] and "Exit to the main menu and start a new Custom Game" in wrong[0]
    assert "Load " not in wrong[0]
    assert any("wrong game: 232x208" in s and "SizeProbe" in s for s in env.said)


def test_r8_an_unknown_wrong_new_game_still_says_start_a_new_game(tmp_path):
    dr, env = new_game_driver(tmp_path, tmp_path / "none")
    dr.run()
    wrong = [s for s in env.said if s.startswith(">>> OPERATOR (step ") and "WRONG" in s][0]
    assert "not the new game wanted" in wrong and "start a new Custom Game" in wrong and "Load " not in wrong


def test_r8_a_load_step_keeps_the_load_wording():
    st = d.Step("s", "x", (10, 10), "plain", min_wait=0)
    env = Fake([(None, ""), (obs(20, 20), ""), (obs(10, 10), "")])
    drv(env, [st]).run()
    assert any(s.startswith(">>> OPERATOR (step ") and "WRONG SAVE: the map is 20x20, expected 10x10. Load x." in s for s in env.said)



def test_r8_the_full_self_test_runs_on_the_first_answer_before_any_verdict():
    env = Fake([(None, ""), (obs(10, 10), "")])
    env.console_status = lambda: ("rejected", "the console refused the marker-plot probe request (exit 5): x")
    dr = drv(env, [d.Step("s", "x", (10, 10), "plain", min_wait=0)])
    assert dr.run() == 1
    assert any(s.startswith("CONSOLE PROBE FAILED") for s in env.said)
    assert [r.step for r in dr.rows] == ["console"] and env.ran == []


def test_r8_the_self_test_runs_once():
    env = Fake([(None, ""), (obs(10, 10), "")])
    calls = []
    env.console_status = lambda: calls.append(1) or ("ok", "")
    assert drv(env, [d.Step("s", "x", (10, 10), "plain", min_wait=0)]).run() == 0
    assert calls == [1]


def test_realenv_look_tells_no_answer_from_no_map_from_a_map(tmp_path):
    from guided.game import Sight
    good = "w=232\nh=208\nactive=0\nturn=0\nunits=3\ntop=0\nscript=C2C_SizeProbe\n"
    assert d.RealEnv(FakeRepl(0, good), tmp_path, tmp_path).look().state is Sight.MAP
    assert d.RealEnv(FakeRepl(0, good.replace("w=232", "w=0")), tmp_path, tmp_path).look().state is Sight.NO_MAP
    for rc, out in ((3, ""), (4, "off"), (0, "garbage")):
        assert d.RealEnv(FakeRepl(rc, out), tmp_path, tmp_path).look().state is Sight.NO_ANSWER


# ------------------------------------------------------------------ the run folder (the harness asks for no approval)

def test_run_session_hands_its_run_folder_to_the_launcher(tmp_path):
    ses, env = Session(), session_env()
    env.game_running = lambda: False
    run_session(tmp_path, "B", plan(), [], tmp_path / "v.json", env=env, run=ses.run, popen=ses.popen, signals=d.DriverSignals(), say=lambda m: None)
    launch = next(c for c in ses.calls if c.startswith("LAUNCH"))
    assert launch.endswith("launch_hold.py --run-dir /r")          # the plan's run folder


def test_main_builds_the_plan_on_the_new_run_folder_it_gives_run_session(tmp_path, monkeypatch):
    got = {}
    monkeypatch.setattr(d, "run_session", lambda label, plan, steps, view_file, run_dir, *a, **k: got.update(plan=plan, run_dir=run_dir) or 0)
    monkeypatch.setattr(d, "RUN", tmp_path / "runs")
    assert d.main(["C0"], run=fake_run(STATUS_CLEAN)) == 0
    run_dir = str(got["run_dir"])
    assert got["run_dir"].parent == tmp_path / "runs" and got["run_dir"].name.startswith("fix001-C0-")
    assert got["plan"]["launch"][-2:] == ["--run-dir", run_dir] and run_dir in got["plan"]["install"][0]


def test_every_invocation_is_a_new_run_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(d, "RUN", tmp_path / "runs")
    first = d.new_run_dir("C0", now=1000.0)
    first.mkdir(parents=True)
    second = d.new_run_dir("C0", now=1000.0)
    assert second != first and second.name == first.name + "-2" and not second.exists()


def test_main_takes_no_approval_option(capsys):
    with pytest.raises(SystemExit):
        d.main(["C0", "--" + "approval", "owner: yes"], run=fake_run(STATUS_CLEAN))
    capsys.readouterr()


def test_phase_a_make_saves_share_the_phases_one_go_ahead(tmp_path):
    cmds = phase_a.per_launch_commands(phase_a.entries("stock"), tmp_path / "led")
    assert all(c[c.index("--run-dir") + 1] == str(tmp_path / "led") for c in cmds)


def test_a_game_that_is_not_the_runs_own_is_not_watched_driven_or_uninstalled_under(tmp_path, monkeypatch):
    import own_game

    ses, env, said = Session(), session_env(), []
    env.game_running = lambda: True
    env.standing = own_game.Standing(own_game.FOREIGN, "pid 7: a game is running that no launch of this run recorded as its own")
    monkeypatch.setattr(d, "Driver", lambda *_a, **_kw: pytest.fail("a driver was made for a game that is not the run's"))
    rc = run_session(tmp_path, "B", plan(), [], tmp_path / "v.json", env=env, run=ses.run, popen=ses.popen, signals=d.DriverSignals(),
                       say=said.append)
    assert rc == d.EXIT_CLEANUP and RESTORE not in ses.calls
    assert any("STOP" in m and "pid 7" in m and "left running" in m and "--restore-saves" in m for m in said)

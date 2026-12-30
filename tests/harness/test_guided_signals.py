"""The operator's signals of the guided library: a step completed by detection says so (a line, a desktop notification through an injected
notifier, the reply of `session ack`), the ack command printed in a block names the exact ack folder, a step the run found impossible is skipped.
No real display client is ever started: the notifier is a fake, or a `DesktopNotifier` over injected `which`, `run` and `environ`."""

from __future__ import annotations

import pathlib
import subprocess

import pytest
from guided import notify
from guided.flow import Flow
from guided.prompts import ACK_COMMAND, AckChannel, ack_channel, ack_main, ack_reply
from guided.runner import Act, Runner, State, Step


class FakeNotifier:
    """Records each signal (kind, step, text) and answers as a notifier that showed it."""

    def __init__(self):
        self.calls: list[tuple[str, str, str]] = []

    def notify(self, kind, step, text=""):
        self.calls.append((kind, step, text))
        return notify.Notice(True, "handed to the fake")


class Clock:
    """The env of `operator_action`: a clock and a sleep that runs a scripted action."""

    def __init__(self, on_sleep=None):
        self.t, self.on_sleep, self.n = 0.0, on_sleep, 0

    def now(self): return self.t

    def sleep(self, s):
        self.t += s
        self.n += 1
        assert self.n < 100, "stuck"
        if self.on_sleep:
            self.on_sleep(self.n)


def make_flow(tmp_path, on_sleep=None, default=True):
    notifier = FakeNotifier()
    ack = AckChannel(tmp_path, default_dir=tmp_path if default else tmp_path / "elsewhere", notifier=notifier)
    said: list[str] = []
    return Flow(Clock(on_sleep), ack, said.append, poll=1.0), ack, notifier, said


# ---- the signal on detection

def test_a_step_completed_by_detection_is_announced_notified_and_marked(tmp_path):
    state = {"seen": False}
    flow, ack, notifier, said = make_flow(tmp_path, lambda n: state.update(seen=n >= 2))
    how, got = flow.operator_action("do it", lambda: "the console shows it" if state["seen"] else None, step="S1")
    assert (how, got) == ("detected", "the console shows it")
    assert [c for c in notifier.calls if c[0] == "detected"] == [("detected", "S1", "the console shows it")]
    assert any("DETECTED S1: no ack needed" in s for s in said)
    assert ack.read_mark()["state"] == "detected" and ack.read_mark()["step"] == "S1"


def test_a_step_ended_by_an_ack_or_not_offered_is_not_announced_as_detected(tmp_path):
    flow, ack, notifier, said = make_flow(tmp_path, lambda n: AckChannel(tmp_path).post("not offered: nope"))
    how, _got = flow.operator_action("do it", lambda: None, step="S2")
    assert how == "not-offered" and [c for c in notifier.calls if c[0] == "detected"] == [] and not any("DETECTED" in s for s in said)
    assert ack.read_mark()["state"] == "idle"


def test_the_first_block_retired_by_the_console_is_a_detection_too(tmp_path):
    from guided.game import Look, Sight
    flow, _ack, notifier, said = make_flow(tmp_path)
    flow.env.look = lambda: Look(Sight.MENU) if hasattr(Sight, "MENU") else Look(Sight.NO_ANSWER)
    if flow.env.look().state is Sight.NO_ANSWER:
        pytest.skip("this build has no MENU sight")
    assert flow.first_block("S0") is not None and ("detected", "S0", "the console answers") in notifier.calls


# ---- the noted message and the ack command in the block

def test_the_noted_message_names_not_offered_only_where_it_is_taken(tmp_path):
    for allow, expect in ((True, "takes `not offered`"), (False, "it takes no ack")):
        said: list[str] = []
        ack = AckChannel(tmp_path / str(allow), default_dir=tmp_path / str(allow))
        posted = {"n": 0}

        def sleep(n, ack=ack, posted=posted):
            if n == 1:
                ack.post("hello")
            if n == 3:
                posted["n"] = 1
        flow = Flow(Clock(sleep), ack, said.append, poll=1.0)
        flow.operator_action("do it", lambda p=posted: "ok" if p["n"] else None, allow_not_offered=allow, step="S")
        noted = [s for s in said if "noted" in s]
        assert noted and expect in noted[0]
        assert (("`not offered`" in noted[0]) == allow)


def test_the_block_prints_the_exact_ack_command_with_run_dir_only_for_a_non_default_folder(tmp_path):
    assert AckChannel(tmp_path, default_dir=tmp_path).command() == ACK_COMMAND
    assert AckChannel(tmp_path / "x", default_dir=tmp_path).command() == f"{ACK_COMMAND} --run-dir {tmp_path / 'x'}"
    for default in (True, False):
        flow, ack, _n, said = make_flow(tmp_path, lambda n: AckChannel(tmp_path).post("done"), default=default)
        flow.operator_action("do it", lambda: None, ack_ok=True, step="S")
        block = "\n".join(said)
        assert f"`{ack.command()}`" in block and (("--run-dir" in block) == (not default))


# ---- the reply of `session ack`

def run_ack(tmp_path, text="ok"):
    import contextlib
    import io
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        assert ack_main(["--run-dir", str(tmp_path), text], tmp_path) == 0
    return out.getvalue()


def test_ack_replies_that_a_detected_step_needed_no_ack(tmp_path):
    AckChannel(tmp_path).mark("detected", "S1", text="console: 48x32")
    out = run_ack(tmp_path)
    assert "NOT NEEDED: step S1 was already completed by detection" in out and "48x32" in out


def test_ack_replies_when_the_step_takes_no_ack_and_when_it_does(tmp_path):
    ch = AckChannel(tmp_path)
    ch.mark("waiting", "S2", accepts_ack=False, not_offered=True)
    assert "NOT TAKEN: step S2 takes no ack" in run_ack(tmp_path) and "`not offered`" in run_ack(tmp_path)
    assert run_ack(tmp_path, "not offered: x").startswith("ack written") and "taken: step S2 is waiting and takes `not offered`" in run_ack(tmp_path, "not offered")
    ch.mark("waiting", "S3", accepts_ack=False, not_offered=False)
    assert "takes no ack" in run_ack(tmp_path) and "`not offered`" not in run_ack(tmp_path).split("\n", 1)[1]
    ch.mark("waiting", "S4", accepts_ack=True)
    assert "taken: step S4 is waiting for an answer" in run_ack(tmp_path)
    ch.mark("idle", "S4")
    assert "no operator block is open" in run_ack(tmp_path)


def test_ack_says_nothing_extra_when_no_run_marked_anything(tmp_path):
    assert run_ack(tmp_path).count("\n") == 1 and ack_reply(None, "ok") is None


# ---- the desktop notifier over fakes

def test_the_desktop_notifier_calls_notify_send_with_the_step_and_no_ack_needed(tmp_path):
    calls = []
    n = notify.DesktopNotifier(which=lambda name: "/bin/notify-send", run=lambda argv, **kw: calls.append((argv, kw)), environ={"DISPLAY": ":0"})
    assert n.detected("C-c2c-make.new", "console: 48x32").shown is True
    argv, kw = calls[0]
    assert argv[0] == "/bin/notify-send" and "civ4-test: C-c2c-make.new" in argv and any("detected, no ack needed" in a for a in argv)
    assert kw["timeout"] == notify.TIMEOUT and kw["check"] is False


@pytest.mark.parametrize("environ,which", [({}, "/bin/notify-send"), ({"DISPLAY": ":0"}, None), ({"WAYLAND_DISPLAY": ""}, "/bin/x")])
def test_the_desktop_notifier_degrades_silently_with_no_display_or_no_program(environ, which):
    calls = []
    n = notify.DesktopNotifier(which=lambda name: which, run=lambda *a, **k: calls.append(a), environ=environ)
    assert n.detected("S", "t").shown is False and calls == []


@pytest.mark.parametrize("exc", [OSError("gone"), subprocess.TimeoutExpired("notify-send", 5), subprocess.SubprocessError("bad")])
def test_the_desktop_notifier_swallows_a_failing_call(exc):
    def boom(*a, **k):
        raise exc
    n = notify.DesktopNotifier(which=lambda name: "/bin/notify-send", run=boom, environ={"WAYLAND_DISPLAY": "wayland-0"})
    assert n.detected("S").shown is False


def test_a_live_channel_has_the_desktop_notifier_and_a_plain_one_says_nothing(tmp_path):
    assert isinstance(ack_channel(tmp_path, tmp_path, live=True).notifier, notify.DesktopNotifier)
    assert isinstance(AckChannel(tmp_path).notifier, notify.NullNotifier)
    assert notify.find_program("notify-send") is None   # the conftest: no test finds a real client


# ---- a step the run found impossible

def test_a_skipped_step_runs_no_act_and_is_recorded_done_as_skipped(tmp_path):
    ran = []
    steps = [Step("A", "p", "a", [Act("AGENT", "x", lambda c: ran.append("A"))], skip=lambda c: "BLOCKED: no save"),
             Step("B", "p", "b", [Act("AGENT", "x", lambda c: ran.append("B") or "ok")], skip=lambda c: None)]
    said: list[str] = []
    st = State(tmp_path / "state.json")
    assert Runner(steps, st, object(), said.append).run() == 0
    assert ran == ["B"] and st.d["done"]["A"]["status"] == "SKIPPED" and st.d["done"]["B"]["status"] == "PASS"
    assert any(s.startswith("SKIPPED A") and "BLOCKED: no save" in s for s in said)
    said.clear()
    assert Runner(steps, State(tmp_path / "state.json"), object(), said.append).run() == 0 and ran == ["B"]


# ---- one source for the ack command in a block, and a stale ack-state

def test_every_ack_command_in_a_block_comes_from_the_channel_with_its_run_dir(tmp_path):
    from guided.prompts import ACK_TOKEN, LiveOperator, operator_block
    other = AckChannel(tmp_path / "x", default_dir=tmp_path)
    said: list[str] = []
    live = LiveOperator(said.append, other.command)
    live.show("k", f"answer `{ACK_TOKEN} not offered` or {ACK_TOKEN} \"popup said: x\"", "S1", (f"say {ACK_TOKEN} go",))
    text = "\n".join(said)
    assert ACK_TOKEN not in text and text.count(f"{ACK_COMMAND} --run-dir {tmp_path / 'x'}") == 3
    assert ACK_COMMAND + " " not in text.replace(f"{ACK_COMMAND} --run-dir", "")
    assert "\n".join(operator_block(f"{ACK_TOKEN} ok")) .count(f"`{ACK_COMMAND}") == 0 and ACK_COMMAND in "\n".join(operator_block(f"{ACK_TOKEN} ok"))


@pytest.mark.parametrize("prog,args", [("psp", ["--dry-run", "--stock"]), ("p5", ["--dry-run"]), ("p5", ["--dry-run", "--start", "operator"])])
def test_the_dry_runs_print_no_ack_command_without_the_run_dir_of_a_non_default_ack_folder(prog, args, tmp_path, capsys):
    import test_pack_phase5 as t5
    import test_pack_spikes as t1
    lay = t1.Layouts(tmp_path)
    (tmp_path / "maps" / "tools").mkdir(parents=True)
    (tmp_path / "maps" / "packs").mkdir()
    (tmp_path / "maps" / "tools" / "stage_pack.py").write_text("# the tool\n")
    (tmp_path / "maps" / "packs" / "rapid_rotator.json").write_text("{}\n")
    common = ["--ack-dir", str(tmp_path / "run"), "--spikes-dir", str(tmp_path / "spikes")]
    if prog == "psp":
        assert t1.psp.main(args + common, layout=lay.layout) == 0
    else:
        assert t5.p5.main(args + common, layout=lay.layout, repo=tmp_path / "maps") == 0
    out = capsys.readouterr().out
    import re
    bad = [ln for ln in out.splitlines() if re.search(r"civ4-test session ack(?! --run-dir)", ln)]
    if prog == "p5":   # the trimmed phase 5 takes no ack at all: its one operator block answers itself (the game ends)
        assert bad == [] and "session ack" not in out.replace("answer a block with", "")
    else:
        assert bad == [] and f"session ack --run-dir {tmp_path / 'run'}" in out


def test_a_state_of_a_dead_writer_is_stale_and_ack_claims_nothing_from_it(tmp_path):
    import os
    ch = AckChannel(tmp_path)
    ch.mark("detected", "S1", text="x")
    rec = ch.read_mark()
    assert rec["pid"] == os.getpid() and "run" in rec
    rec["pid"] = 2 ** 22 + 12345   # not a live process
    ch.state_path.write_text(__import__("json").dumps(rec))
    out = run_ack(tmp_path)
    assert "no live run is waiting; the state is from a run that ended" in out and "NOT NEEDED" not in out and "NOT TAKEN" not in out
    ch.mark("waiting", "S2", accepts_ack=True)   # this very process is alive: the reply is the usual one
    assert "taken: step S2" in run_ack(tmp_path)


def test_the_state_is_cleared_when_the_run_ends_cleanly(tmp_path):
    ch = AckChannel(tmp_path)
    ch.mark("waiting", "S2")
    ch.clear()
    assert ch.read_mark() is None and not ch.state_path.exists()
    ch.clear()   # nothing there: no error


# ---- review round: the state of every block, a notifier that fails, the staleness logic

def test_a_block_shown_outside_operator_action_marks_what_an_ack_does_there_and_goes_idle_when_confirmed(tmp_path):
    from guided.prompts import LiveOperator
    ch = AckChannel(tmp_path)
    live = LiveOperator(lambda t: None, ch.command, ch.mark)
    live.show("quit", "Exit Game", "S5")   # the quit blocks wait for the game to end: an ack does nothing there
    assert ch.read_mark()["state"] == "waiting" and ch.read_mark()["accepts_ack"] is False and ch.read_mark()["step"] == "S5"
    assert "NOT TAKEN: step S5 takes no ack" in run_ack(tmp_path)
    live.confirm()
    assert ch.read_mark()["state"] == "idle"


def test_a_live_channel_clears_the_state_an_earlier_run_left_and_a_plain_one_does_not(tmp_path):
    AckChannel(tmp_path).mark("detected", "S1")
    assert ack_channel(tmp_path, tmp_path).read_mark() is not None
    assert ack_channel(tmp_path, tmp_path, live=True).read_mark() is None


def test_one_helper_gives_the_ack_folder_or_the_default(tmp_path):
    assert ack_channel(None, tmp_path).command() == ACK_COMMAND
    assert ack_channel(tmp_path / "x", tmp_path).command() == f"{ACK_COMMAND} --run-dir {tmp_path / 'x'}"


def test_a_notifier_that_raises_never_stops_the_flow_and_the_real_one_swallows_a_value_error(tmp_path):
    class Boom:
        def notify(self, kind, step, text=""):
            raise RuntimeError("no")
    ack = AckChannel(tmp_path, default_dir=tmp_path, notifier=Boom())
    flow = Flow(Clock(), ack, lambda t: None, poll=1.0)
    assert flow.operator_action("do it", lambda: "seen", step="S1") == ("detected", "seen")
    n = notify.DesktopNotifier(which=lambda name: "/bin/notify-send", run=lambda *a, **k: (_ for _ in ()).throw(ValueError("embedded null byte")),
                               environ={"DISPLAY": ":0"})
    assert n.detected("S1", "text with \x00 in it").shown is False


def test_a_live_writer_that_is_not_the_one_that_wrote_the_state_is_stale(tmp_path):
    # the pid-reuse case: this pid is alive, but it started at another time than the writer recorded
    import json
    import os
    ch = AckChannel(tmp_path)
    ch.mark("waiting", "S2", accepts_ack=True)
    rec = json.loads(ch.state_path.read_text())
    assert rec["pid"] == os.getpid() and rec["started"]
    for change in ({"started": str(int(rec["started"]) + 1)}, {"boot": "another-boot"}):
        ch.state_path.write_text(json.dumps({**rec, **change}))
        assert "no live run is waiting" in run_ack(tmp_path)
    ch.state_path.write_text(json.dumps({**rec, "started": None}))   # no start time recorded: the pid alone decides
    assert "taken: step S2" in run_ack(tmp_path)


def test_proc_start_counts_fields_after_the_last_paren_and_a_zombie_is_dead(tmp_path, monkeypatch):
    from guided import prompts
    stat = "1234 (a b) c) S 1 1234 1234 0 -1 4194560 100 0 0 0 1 2 0 0 20 0 1 0 987654 1000 10 18446744073709551615"
    real = pathlib_read = prompts.pathlib.Path.read_text

    def fake(self, *a, **k):
        return stat if str(self) == "/proc/1234/stat" else real(self, *a, **k)
    monkeypatch.setattr(prompts.pathlib.Path, "read_text", fake)
    assert prompts.proc_start(1234) == ("S", "987654") and pathlib_read is real
    monkeypatch.setattr(prompts.pathlib.Path, "read_text", lambda self, *a, **k: stat.replace(") S", ") Z") if str(self) == "/proc/1234/stat" else real(self, *a, **k))
    assert prompts.proc_start(1234)[0] == "Z" and not prompts.writer_alive({"pid": 1234, "started": "987654"})


def test_a_skipped_step_runs_again_on_a_resume_once_its_skip_no_longer_holds(tmp_path):
    ran: list[str] = []
    flag = {"blocked": True}
    steps = [Step("B", "p", "b", [Act("AGENT", "x", lambda c: ran.append("B"))], skip=lambda c: "BLOCKED" if flag["blocked"] else None)]
    assert Runner(steps, State(tmp_path / "state.json"), object(), lambda t: None).run() == 0 and ran == []
    assert State(tmp_path / "state.json").d["done"]["B"]["status"] == "SKIPPED"
    assert Runner(steps, State(tmp_path / "state.json"), object(), lambda t: None).run() == 0 and ran == []   # still blocked: stays skipped
    flag["blocked"] = False   # the operator can do it now
    st = State(tmp_path / "state.json")
    assert Runner(steps, st, object(), lambda t: None).run() == 0
    assert ran == ["B"] and st.d["done"]["B"]["status"] == "PASS" and st.d["history"]["B"][0]["status"] == "SKIPPED"


# ---- trimmed phase 5 (2026-12-16): the notifier's result is on record, its urgency, a signal per new block, the planned quit

def test_the_notifiers_result_is_written_to_the_session_log_whether_it_showed_or_not(tmp_path):
    """Re-run 2: whether the notification went out was nowhere on record (`detected()`'s True/False was dropped)."""
    flow, ack, _n, said = make_flow(tmp_path)
    ack.notifier = notify.NullNotifier()
    flow.operator_action("do it", lambda: "seen", step="S1")
    assert any("notification (detected, S1): not shown: this run has no desktop notifier" in s for s in said)
    said.clear()
    ack.notifier = notify.DesktopNotifier(which=lambda name: "/bin/notify-send", run=lambda argv, **kw: subprocess.CompletedProcess(argv, 0),
                                          environ={"DISPLAY": ":0"})
    flow.operator_action("do it", lambda: "seen", step="S2")
    assert any("notification (detected, S2): handed to notify-send (urgency normal, expires after 8 s)" in s for s in said)
    said.clear()
    ack.notifier = notify.DesktopNotifier(which=lambda name: None, environ={"DISPLAY": ":0"})
    flow.operator_action("do it", lambda: "seen", step="S3")
    assert any("notification (detected, S3): not shown: notify-send is not on the PATH" in s for s in said)


def test_an_operator_block_is_critical_with_no_expiry_and_a_detection_or_a_quit_is_normal_and_expires():
    calls = []
    n = notify.DesktopNotifier(which=lambda name: "/bin/notify-send", run=lambda argv, **kw: calls.append(argv) or subprocess.CompletedProcess(argv, 0),
                               environ={"WAYLAND_DISPLAY": "wayland-1"})
    assert n.notify("operator", "P1-vanilla.exit", "Exit Game").shown
    assert n.notify("detected", "P2.new", "x").shown and n.notify("quit", "P2-c2c.exit", "in 5 s").shown
    op, det, quit_ = calls
    assert op[op.index("--urgency") + 1] == "critical" and "--expire-time" not in op
    assert det[det.index("--urgency") + 1] == "normal" and det[det.index("--expire-time") + 1] == "8000"
    assert quit_[quit_.index("--urgency") + 1] == "normal" and "--expire-time" in quit_ and any("planned quit (not a crash)" in a for a in quit_)
    assert "low" not in op + det + quit_


def test_a_notify_send_that_exits_non_zero_is_not_shown_and_says_so():
    n = notify.DesktopNotifier(which=lambda name: "/bin/notify-send", run=lambda argv, **kw: subprocess.CompletedProcess(argv, 1),
                               environ={"DISPLAY": ":0"})
    got = n.notify("operator", "S", "t")
    assert not got and got.why == "notify-send exited 1"


def test_each_new_operator_block_signals_the_operator_once_and_the_result_is_logged(tmp_path):
    from guided.prompts import live_operator
    notifier = FakeNotifier()
    ch = AckChannel(tmp_path, default_dir=tmp_path, notifier=notifier)
    said: list[str] = []
    live = live_operator(said.append, ch)
    live.show("k1", "Exit Game", "P1-vanilla.exit")
    live.show("k1", "Exit Game", "P1-vanilla.exit")   # the same block shown again: no second signal
    live.reprint()
    assert [c[:2] for c in notifier.calls] == [("operator", "P1-vanilla.exit")]
    assert any("notification (operator, P1-vanilla.exit): handed to the fake" in s for s in said)
    live.confirm()
    live.show("k2", "Load it", "P4.load")
    assert [c[:2] for c in notifier.calls] == [("operator", "P1-vanilla.exit"), ("operator", "P4.load")]


def test_the_pack_scripts_live_operator_writes_every_block_to_the_ack_state(tmp_path):
    """Re-run 2: `pack_spikes.py:278` built its LiveOperator with no `mark`, so no block ever wrote `waiting`, and `session ack` replied from a
    stale `detected` (`NOT NEEDED ... This ack answers nothing`) while the screens block was waiting for exactly that ack."""
    import pack_results as pr
    import pack_spikes as psp
    ch = AckChannel(tmp_path, default_dir=tmp_path)
    ch.mark("detected", "C-c2c-make.new", text="console: 48x32")
    pk = psp.Pack(None, State(None), pr.Results(None), ch, tmp_path / "run", lambda t: None, None, None, psp.Opts())
    pk.live.show("C-c2c-make.screens", "In the game just started: ... Then ack", "C-c2c-make.screens", accepts_ack=True)
    assert ch.read_mark()["state"] == "waiting" and ch.read_mark()["step"] == "C-c2c-make.screens"
    assert "taken: step C-c2c-make.screens is waiting for an answer" in run_ack(tmp_path)


def test_no_script_builds_a_live_operator_by_hand_so_none_can_drop_the_mark():
    """The one way to build the live operator of a channel is `prompts.live_operator`, which wires the command, the mark and the signal: a
    construction by hand is how `pack_spikes.py:278` lost its mark."""
    import re
    here = pathlib.Path(__file__).resolve().parents[2] / "harness"
    bad = [f"{f.relative_to(here)}:{i}" for f in sorted(here.rglob("*.py")) if f.name != "prompts.py"
           for i, ln in enumerate(f.read_text().splitlines(), 1) if re.search(r"\bLiveOperator\(", ln)]
    assert bad == []


def test_a_default_desktop_notifier_never_runs_notify_send_under_pytest_even_without_the_conftest_replacement(monkeypatch):
    """The guard of the live channel itself, for any script built on the harness (a spike suite once sent real critical notifications from a test that
    reached `ack_channel(live=True)`): the conftest's `find_program` replacement is undone here, as it is in a suite without one, and a client "is found"
    on a display; the run seam is a recorder, so nothing real executes whatever the code does."""
    monkeypatch.setattr(notify, "find_program", lambda name: "/usr/bin/notify-send")
    monkeypatch.setenv("DISPLAY", ":0")
    calls: list[list[str]] = []
    recorder = lambda argv, **kw: calls.append(argv)  # noqa: E731

    direct = notify.DesktopNotifier(run=recorder)
    channel = ack_channel(None, pathlib.Path("unused-ack-dir"), live=True)
    assert isinstance(channel.notifier, notify.DesktopNotifier)
    channel.notifier.run = recorder
    notices = [direct.notify("operator", "S1", "x"), channel.notifier.notify("detected", "S2")]

    assert calls == [], f"a test run reached the run seam of a default DesktopNotifier: {calls}"
    assert all(not n.shown and "pytest" in n.why for n in notices), notices
    logged: list[str] = []
    channel.signal("operator", "S3", "x", logged.append)
    assert "pytest" in logged[0] and "not shown" in logged[0]


def test_an_injected_which_is_the_tests_own_seam_and_still_reaches_the_run_under_pytest():
    calls: list[list[str]] = []
    notifier = notify.DesktopNotifier(which=lambda name: "/fake/notify-send", run=lambda argv, **kw: calls.append(argv),
                                      environ={"DISPLAY": ":0"})
    assert notifier.notify("detected", "S1").shown and len(calls) == 1


def test_the_guard_is_off_outside_pytest(monkeypatch):
    monkeypatch.delenv("PYTEST_CURRENT_TEST")
    monkeypatch.setattr(notify, "find_program", lambda name: "/usr/bin/notify-send")
    calls: list[list[str]] = []
    notifier = notify.DesktopNotifier(run=lambda argv, **kw: calls.append(argv), environ={"DISPLAY": ":0"})
    assert notifier.notify("detected", "S1").shown and len(calls) == 1


class TestAckRecordsWho:
    """H9: an ack records who gave it, in a log beside ack.txt, tied to the answer by its position in ack.txt; the answer line keeps its shape."""

    def test_the_ack_command_records_the_name_given_and_whether_a_terminal_was_there(self, tmp_path):
        ch = AckChannel(tmp_path)
        assert ack_main(["--run-dir", str(tmp_path), "--by", "owner", "done", "here"], tmp_path) == 0
        assert ch.poll() == "done here"                      # the reader of ack.txt is unchanged
        rec = ch.who_acked("done here")
        assert rec is not None and rec["by"] == "owner" and rec["text"] == "done here"
        assert rec["via"] in ("tty", "no-tty")               # pytest has no terminal on stdin: the value says so, it is never guessed from the environment
        assert "T" in rec["at"]

    def test_an_ack_without_a_name_is_recorded_as_unspecified_not_guessed(self, tmp_path):
        ch = AckChannel(tmp_path)
        ack_main(["--run-dir", str(tmp_path), "ok"], tmp_path)
        ch.poll()
        assert ch.who_acked("ok")["by"] == "unspecified"

    def test_each_answer_gets_its_own_record_even_with_equal_text(self, tmp_path):
        ch = AckChannel(tmp_path)
        ch.post("go", by="a", via="tty")
        ch.post("go", by="b", via="no-tty")
        assert ch.poll() == "go" and ch.who_acked("go")["by"] == "a"
        assert ch.poll() == "go" and ch.who_acked("go")["by"] == "b"
        assert ch.who_acked("never said") is None

    def test_an_answer_appended_straight_to_ack_txt_is_not_attributed_to_an_older_record(self, tmp_path):
        ch = AckChannel(tmp_path)
        ch.post("ok", by="someone", via="tty")
        assert ch.poll() == "ok" and ch.who_acked("ok")["by"] == "someone"
        with open(tmp_path / "ack.txt", "a", encoding="utf-8") as fh:
            fh.write("ok\n")                                 # the documented plain append: no record
        assert ch.poll() == "ok"
        assert ch.who_acked("ok") is None

    def test_a_record_older_than_the_channel_is_not_this_runs(self, tmp_path):
        old = AckChannel(tmp_path)
        old.post("ok", by="yesterday", via="tty")
        ch = AckChannel(tmp_path, offset=0)
        ch.created = "9999-01-01T00:00:00"
        assert ch.poll() == "ok" and ch.who_acked("ok") is None

    def test_a_missing_or_garbled_log_is_no_record_and_no_error(self, tmp_path):
        ch = AckChannel(tmp_path)
        assert ch.who_acked("x") is None
        (tmp_path / "ack.txt").write_text("x\n")
        (tmp_path / "ack-log.jsonl").write_text("not json\n")
        ch.poll()
        assert ch.who_acked("x") is None

"""guided/flow.py ``Flow.load_named`` (AUT-002) and the context-aware console (``RealEnv.look``, ``Flow.first_block``): each route (the console
in a game, the relaunch from the menu of an agent-launched run, the OPERATOR block for an attached game or a route refusal such as `not-in-game`; a Stop for `gate-kind` and `not-run-save`), the tainted-process
rule, and the rule that "no answer" is never "at the main menu". A fake game console and a fake relaunch; nothing reaches a game."""

from __future__ import annotations

import os
import types

import pytest

import console_load as CL
import run_record as rr
from fake_proc import record_own_game
from guided import game as gmod
from guided import loading as ld
from guided.flow import Flow
from guided.game import Look, RealEnv, Sight
from guided.lifecycle import Relaunch
from guided.prompts import AckChannel, LiveOperator
from guided.runner import Stop
from test_console_load import GAME_STATUS, WIN
from test_map_tools import World, dump_of
from test_quick_slot import Profile

RISE = {**GAME_STATUS, "game_epoch": "5"}
MENU_STATUS = {**GAME_STATUS, "context": "menu"}


class Console:
    """A fake game: ``status`` is what AgentRepl's status says now; ``script`` moves it by the number of status reads (a load happening);
    ``request`` answers the console load request and counts it."""

    def __init__(self, status, script=None, reply=(0, "called\n", "")):
        self.status, self.script, self.reply, self.reads, self.requests = dict(status), script, reply, 0, []

    def status_fields(self):
        self.reads += 1
        if self.script is not None:
            self.status = {**self.status, **self.script(self.reads)}
        return (0, dict(self.status)) if self.status else (3, {})

    def request(self, code, write=False, timeout=None):
        self.requests.append((code, write))
        return self.reply


class FakeEnv:
    """The seam of a flow: what the console sees (``looks``: the next looks, the last repeats) and a clock the sleeps move."""

    def __init__(self, looks):
        self.looks, self.t, self.said, self.marked = list(looks), 0.0, [], 0

    def look(self, plots=None):
        return self.looks.pop(0) if len(self.looks) > 1 else self.looks[0]

    def observe(self, plots=None):
        return self.look(plots).obs

    def now(self):
        return self.t

    def sleep(self, s):
        self.t += s

    def game_running(self):
        return True

    def log_text(self):
        return ""

    def mark_launch(self):
        self.marked += 1


def look(state, context=None):
    return Look(state, None, context)


class Recorder:
    """``lifecycle.quit_and_relaunch`` as a recorder: what it was given, and what it returns."""

    def __init__(self, result=None, on_call=None):
        self.calls, self.result, self.on_call = [], result or Relaunch(True, "module", pid=4343), on_call

    def __call__(self, run, client, repl, tail, **kw):
        self.calls.append(kw)
        if self.on_call:
            self.on_call()
        return self.result


@pytest.fixture(autouse=True)
def no_real_time_and_no_real_relaunch(monkeypatch):
    """A flow that is given no ``relaunch`` falls back to the REAL ``lifecycle.quit_and_relaunch`` (``ctx.relaunch or ...``), whose waits
    (30 s, 300 s, 900 s) run on the real clock; and any seam left out of a test leaves a real ``time.sleep``. Either one turns a regression
    (or a mutant) into a test that hangs for minutes instead of one that fails. Here both fail at once, loudly."""
    import time

    from guided import lifecycle

    def real_sleep(seconds):
        raise AssertionError(f"a real time.sleep({seconds}) in a flow test: a clock or sleep seam was not injected")

    def real_relaunch(*args, **kwargs):
        raise AssertionError("the real lifecycle.quit_and_relaunch was reached: the test did not give the flow its relaunch seam")

    monkeypatch.setattr(time, "sleep", real_sleep)
    monkeypatch.setattr(lifecycle, "quit_and_relaunch", real_relaunch)


@pytest.fixture
def rig(tmp_path):
    prof = Profile(tmp_path)
    save = prof.run_save()
    prof.run.mkdir(parents=True, exist_ok=True)
    (prof.run / "run.json").write_text("{}")
    expect = dump_of(World(6, 5), label="expect")
    return types.SimpleNamespace(prof=prof, save=save, expect=expect, tmp=tmp_path)


def build(rig, env, console, *, agent=False, relaunch=None, dump=None, timeout=20.0, tail=None, witness=None):
    if agent:
        record_own_game(rig.prof.run)
    said: list[str] = []
    # a wait that never ends (an operator block nothing satisfies) is a failed test, not a hung one: the fake clock gives up after 5000 s
    flow = Flow(env, AckChannel(rig.tmp / "ack"), said.append, poll=2.0, live=LiveOperator(said.append), interrupted=lambda: env.t > 5000)
    ctx = ld.LoadContext(repl=console, tail=tail or object(), witness=witness, run_dir=rig.prof.run, profile=rig.prof.root, work=rig.prof.work, to_windows=lambda p: WIN,
                         dump=dump or (lambda: rig.expect), run=object(), client=object(), save_copy_dir="C:\\with space", timeout=timeout, poll=2.0,
                         relaunch=relaunch)
    return flow, ctx, said


def operator_blocks(said):
    return [m for m in said if m.startswith(">>> OPERATOR")]


# ------------------------------------------------------------------------------------------------ in a game: the console route

def test_in_a_game_the_console_route_loads_and_the_verdict_decides(rig):
    console = Console(GAME_STATUS, script=lambda n: {"game_epoch": "5"} if n >= 4 else {})
    relaunch = Recorder()
    flow, ctx, said = build(rig, FakeEnv([look(Sight.MAP, "game")]), console, relaunch=relaunch)
    result = flow.load_named(rig.save, rig.expect, ctx)
    assert result.ok and result.route == ld.ROUTE_CONSOLE and result.word == "loaded"
    ((code, write),) = console.requests
    assert write and "exitingToMainMenu(p, False)" in code and relaunch.calls == [] and operator_blocks(said) == []


def test_called_with_no_load_is_not_a_success_it_is_not_loaded(rig):
    flow, ctx, _said = build(rig, FakeEnv([look(Sight.MAP, "game")]), Console(GAME_STATUS), timeout=10.0)
    result = flow.load_named(rig.save, rig.expect, ctx)
    assert not result.ok and result.word == "not-loaded" and result.route == ld.ROUTE_CONSOLE


def test_not_in_game_is_a_route_refusal_and_goes_to_the_operator_load_game_block(rig):
    word = "not-in-game"
    console = Console(GAME_STATUS, reply=(0, word + "\n", ""), script=lambda n: {"game_epoch": "5"} if n >= 8 else {})
    relaunch = Recorder()
    flow, ctx, said = build(rig, FakeEnv([look(Sight.MAP, "game")]), console, relaunch=relaunch)
    result = flow.load_named(rig.save, rig.expect, ctx)
    assert result.ok and result.route == ld.ROUTE_OPERATOR and result.refusal == word and relaunch.calls == []
    (block,) = operator_blocks(said)
    assert f"Main Menu > Load Game > {rig.save.stem}" in block and len(console.requests) == 1


@pytest.mark.parametrize("word", ["gate-kind", "not-run-save"])
def test_gate_kind_and_not_run_save_end_in_a_stop_never_an_operator_load_block(rig, word):
    """AUT-002 Decision 3 / games/Civ4/AGENTS.md: a network, PBEM or hotseat game, or a save the run did not make, is never loaded by a person
    asked by the script: the message is halted verbatim with a NEXT line (exit 4), nothing is relaunched and no OPERATOR block is printed."""
    console = Console(GAME_STATUS, reply=(0, word + "\n", ""), script=lambda n: {"game_epoch": "5"} if n >= 8 else {})
    relaunch = Recorder()
    flow, ctx, said = build(rig, FakeEnv([look(Sight.MAP, "game")]), console, relaunch=relaunch)
    with pytest.raises(Stop) as exc:
        flow.load_named(rig.save, rig.expect, ctx)
    assert exc.value.code == 4 and word in exc.value.message and exc.value.next_line.startswith("NEXT:")
    assert operator_blocks(said) == [] and relaunch.calls == [] and len(console.requests) == 1


def test_write_mode_off_is_a_refusal_too_and_the_operator_is_asked(rig):
    console = Console({**GAME_STATUS, "ENABLE_WRITE": "absent"}, script=lambda n: {"game_epoch": "5"} if n >= 6 else {})
    flow, ctx, said = build(rig, FakeEnv([look(Sight.MAP, "game")]), console)
    result = flow.load_named(rig.save, rig.expect, ctx)
    assert result.route == ld.ROUTE_OPERATOR and result.refusal == CL.WRITE_OFF and console.requests == [] and operator_blocks(said)


def test_a_lost_reply_is_decided_by_the_verdict_and_no_operator_block_is_put_over_a_load_that_may_be_under_way(rig):
    """The call may have been made: the verdict from the baseline read before it decides. No load seen = not-loaded, never a pass."""
    flow, ctx, said = build(rig, FakeEnv([look(Sight.MAP, "game")]), Console(GAME_STATUS, reply=(3, "", "no answer")), timeout=10.0)
    result = flow.load_named(rig.save, rig.expect, ctx)
    assert result.word == "not-loaded" and not result.ok and result.refusal == CL.UNKNOWN_REPLY and "lost reply" in result.detail
    assert operator_blocks(said) == []


def test_a_lost_reply_over_a_load_that_did_happen_is_loaded_by_the_verdict_alone(rig):
    console = Console(GAME_STATUS, reply=(3, "", "no answer"), script=lambda n: {"game_epoch": "5"} if n >= 4 else {})
    flow, ctx, said = build(rig, FakeEnv([look(Sight.MAP, "game")]), console)
    result = flow.load_named(rig.save, rig.expect, ctx)
    assert result.ok and result.route == ld.ROUTE_CONSOLE and operator_blocks(said) == []


def test_a_taint_record_that_cannot_be_read_is_a_stop_not_a_traceback_and_not_a_relaunch(rig):
    rr.taint_path(rig.prof.run).write_text("not json")
    relaunch = Recorder()
    console = Console(GAME_STATUS)
    flow, ctx, _ = build(rig, FakeEnv([look(Sight.MAP, "game")]), console, agent=True, relaunch=relaunch)
    with pytest.raises(Stop) as exc:
        flow.load_named(rig.save, rig.expect, ctx)
    assert exc.value.code == 4 and "taint record" in exc.value.message and console.requests == [] and relaunch.calls == []


def test_the_operator_route_never_takes_a_baseline_of_zero_from_a_stale_status(rig):
    """The attached game is at the menu (its console answered a moment ago) and AgentRepl's status goes stale: with no baseline the game that is
    already up, here the very map wanted at a risen epoch, could not be told from a load. Stop (12) after the bounded wait; no OPERATOR block."""
    class Stale(Console):
        def status_fields(self):
            self.reads += 1
            return (0, dict(MENU_STATUS)) if self.reads == 1 else (3, {})   # the flow's own first read, then silence

    console = Stale(MENU_STATUS)
    flow, ctx, said = build(rig, FakeEnv([look(Sight.MENU, "menu")]), console, agent=False)
    with pytest.raises(Stop) as exc:
        flow.load_named(rig.save, rig.expect, ctx)
    assert exc.value.code == 12 and "baseline" in exc.value.message and operator_blocks(said) == []


def test_the_operator_route_waits_for_a_fresh_status_and_reads_the_real_baseline(rig):
    class Late(Console):
        def status_fields(self):
            self.reads += 1
            if self.reads in (2, 3):
                return 3, {}                               # the baseline read is stale twice, then fresh
            self.status = {**self.status, **({"context": "game", "game_epoch": "9"} if self.reads >= 7 else {})}
            return 0, dict(self.status)

    console = Late({**MENU_STATUS, "game_epoch": "4"})
    flow, ctx, _ = build(rig, FakeEnv([look(Sight.MENU, "menu")]), console, agent=False)
    assert flow.load_named(rig.save, rig.expect, ctx).ok


def test_a_fail_is_never_gone_past_even_when_a_relaunch_object_says_ok(rig):
    """Defensive: ``ok`` True with a FAIL verdict (a result not built by ``Relaunch``) is still the recorded FAIL; no verdict is run."""
    odd = types.SimpleNamespace(ok=True, verdict="FAIL", reason="hung-quit", why="the ladder ended the game", pid=4343)
    dumps = []
    flow, ctx, _ = build(rig, FakeEnv([look(Sight.MENU, "menu")]), Console(MENU_STATUS), agent=True, relaunch=Recorder(odd),
                         dump=lambda: dumps.append(1) or rig.expect)
    result = flow.load_named(rig.save, rig.expect, ctx)
    assert result.word == "FAIL" and not result.ok and dumps == []


# ------------------------------------------------------------------------------------------------ at the menu

def test_at_the_menu_of_an_agent_launched_run_it_quits_and_relaunches_and_never_calls_the_named_load(rig):
    console = Console(MENU_STATUS, script=lambda n: {"context": "game", "game_epoch": "1", "session": "s-2"} if relaunch.calls else {})
    relaunch = Recorder()
    env = FakeEnv([look(Sight.MENU, "menu")])
    flow, ctx, said = build(rig, env, console, agent=True, relaunch=relaunch)
    result = flow.load_named(rig.save, rig.expect, ctx)
    assert result.ok and result.route == ld.ROUTE_RELAUNCH
    (call,) = relaunch.calls
    assert call["load_save"] == rig.save and call["save_copy_dir"] == "C:\\with space" and call["step"] == "load"
    assert console.requests == [] and operator_blocks(said) == []        # exitingToMainMenu is never called at the menu
    assert env.marked == 1                                              # a new launch: only its loader logs count


def test_the_relaunch_verdict_counts_from_zero_for_the_new_process(rig):
    """After a relaunch the epoch of the new process restarts; a game_epoch of 1 above the baseline 0 with the equal map is loaded."""
    console = Console(MENU_STATUS, script=lambda n: {"context": "game", "game_epoch": "1", "session": "s-2"} if relaunch.calls else {})
    relaunch = Recorder()
    flow, ctx, _ = build(rig, FakeEnv([look(Sight.MENU, "menu")]), console, agent=True, relaunch=relaunch)
    result = flow.load_named(rig.save, rig.expect, ctx)
    assert result.ok


def test_a_relaunch_that_loaded_a_different_game_is_wrong_game_not_success(rig):
    other = dump_of(World(6, 5).set(1, 1, terrain=1, plot=0))
    console = Console(MENU_STATUS, script=lambda n: {"context": "game", "game_epoch": "1"} if relaunch.calls else {})
    relaunch = Recorder()
    flow, ctx, _ = build(rig, FakeEnv([look(Sight.MENU, "menu")]), console, agent=True, relaunch=relaunch, dump=lambda: other)
    result = flow.load_named(rig.save, rig.expect, ctx)
    assert result.word == "wrong-game" and not result.ok


def test_a_hung_quit_is_a_recorded_fail_and_nothing_goes_on(rig):
    relaunch = Recorder(Relaunch(False, "hung-quit", verdict="FAIL", reason="hung-quit", why="the ladder ended the game"))
    console = Console(MENU_STATUS)
    flow, ctx, said = build(rig, FakeEnv([look(Sight.MENU, "menu")]), console, agent=True, relaunch=relaunch)
    result = flow.load_named(rig.save, rig.expect, ctx)
    assert result.word == "FAIL" and "hung-quit" in result.detail and not result.ok and operator_blocks(said) == []


def refused_ladder_fail():
    """What ``quit_and_relaunch`` returns when the ladder REFUSED (a tracer, winedbg, ...): a FAIL ``hung-quit`` with the ladder's own words,
    and no relaunch (AUT-004 Decision 6: none follows a hung quit, not even after an operator's exit)."""
    out = Relaunch(False, "operator", verdict="FAIL", reason="hung-quit", why="the quit hung (TracerPid 31337: a debugger may be attached)")
    assert out.ok is False and not out.relaunched
    return out


def test_a_refused_ladder_is_a_recorded_fail_with_the_ladders_words_and_the_flow_neither_relaunches_nor_verifies(rig):
    dumps = []
    console = Console(MENU_STATUS, script=lambda n: {"context": "game", "game_epoch": "1", "session": "s-2"} if relaunch.calls else {})
    relaunch = Recorder(refused_ladder_fail())
    env = FakeEnv([look(Sight.MENU, "menu")])
    flow, ctx, said = build(rig, env, console, agent=True, relaunch=relaunch, dump=lambda: dumps.append(1) or rig.expect)
    result = flow.load_named(rig.save, rig.expect, ctx)
    assert result.word == "FAIL" and not result.ok and result.route == ld.ROUTE_RELAUNCH
    assert "hung-quit" in result.detail and "TracerPid 31337" in result.detail, result.detail
    assert dumps == [], "the load verdict was run after a hung-quit FAIL"
    assert len(relaunch.calls) == 1 and console.requests == [] and operator_blocks(said) == []   # no second relaunch, no named load, no extra block


def test_a_relaunch_that_was_not_made_is_a_stop_with_the_reason(rig):
    relaunch = Recorder(Relaunch(False, "module", why="the relaunch was not made: the run's profile is not the one in place"))
    flow, ctx, _ = build(rig, FakeEnv([look(Sight.MENU, "menu")]), Console(MENU_STATUS), agent=True, relaunch=relaunch)
    with pytest.raises(Stop) as exc:
        flow.load_named(rig.save, rig.expect, ctx)
    assert "profile is not the one in place" in exc.value.message


def test_at_the_menu_of_an_attached_game_the_operator_block_is_the_route_and_nothing_is_relaunched(rig):
    console = Console(MENU_STATUS, script=lambda n: {"context": "game", "game_epoch": "4"} if n >= 5 else {})
    relaunch = Recorder()
    flow, ctx, said = build(rig, FakeEnv([look(Sight.MENU, "menu")]), console, agent=False, relaunch=relaunch)
    result = flow.load_named(rig.save, rig.expect, ctx)
    assert result.ok and result.route == ld.ROUTE_OPERATOR and relaunch.calls == [] and console.requests == []
    assert len(operator_blocks(said)) == 1 and "Load Game" in operator_blocks(said)[0]


def test_the_operator_route_is_not_accepted_for_a_wrong_game_and_says_so(rig):
    docs = [dump_of(World(6, 5).set(2, 2, terrain=1, plot=0)), rig.expect]
    calls = []

    def dump():
        calls.append(1)
        return docs[0] if len(calls) < 2 else docs[1]

    console = Console(MENU_STATUS, script=lambda n: {"context": "game", "game_epoch": "4"} if n >= 3 else {})
    flow, ctx, said = build(rig, FakeEnv([look(Sight.MENU, "menu")]), console, dump=dump)
    result = flow.load_named(rig.save, rig.expect, ctx)
    assert result.ok and any("WRONG GAME" in m for m in said) and len(calls) >= 2


def test_in_worldbuilder_the_console_route_is_not_tried_and_the_operator_is_asked(rig):
    console = Console({**GAME_STATUS, "context": "worldbuilder"}, script=lambda n: {"context": "game", "game_epoch": "5"} if n >= 4 else {})
    relaunch = Recorder()
    flow, ctx, said = build(rig, FakeEnv([look(Sight.WORLDBUILDER, "worldbuilder")]), console, agent=True, relaunch=relaunch)
    result = flow.load_named(rig.save, rig.expect, ctx)
    assert result.route == ld.ROUTE_OPERATOR and result.refusal == CL.NOT_IN_GAME and console.requests == [] and relaunch.calls == []


@pytest.mark.parametrize("state", [Sight.NO_ANSWER, Sight.NO_MAP])
def test_no_answer_is_never_the_main_menu_nothing_is_called_or_relaunched(rig, state):
    relaunch = Recorder()
    console = Console(GAME_STATUS)
    flow, ctx, said = build(rig, FakeEnv([look(state)]), console, agent=True, relaunch=relaunch)
    with pytest.raises(Stop) as exc:
        flow.load_named(rig.save, rig.expect, ctx)
    assert "silence is not the main menu" in exc.value.message
    assert console.requests == [] and relaunch.calls == [] and operator_blocks(said) == []


# ------------------------------------------------------------------------------------------------ the tainted process

def test_a_tainted_agent_launched_process_is_relaunched_even_in_a_game_before_any_further_load(rig):
    CL.mark_tainted(rig.prof.run, "s-1", rig.save, "a named call was made at the menu")
    console = Console(GAME_STATUS, script=lambda n: {"session": "s-2", "game_epoch": "1"} if relaunch.calls else {})
    relaunch = Recorder()
    flow, ctx, said = build(rig, FakeEnv([look(Sight.MAP, "game")]), console, agent=True, relaunch=relaunch)
    result = flow.load_named(rig.save, rig.expect, ctx)
    assert result.ok and result.route == ld.ROUTE_RELAUNCH and result.tainted and len(relaunch.calls) == 1
    assert console.requests == []                                       # the console route was not used on the tainted process
    assert any("tainted" in m for m in said)
    assert CL.taint_stop(rig.prof.run, "s-2") is None                  # the new process is clean


def test_a_tainted_attached_game_is_a_stop_that_tells_the_developer(rig):
    CL.mark_tainted(rig.prof.run, "s-1", rig.save, "a named call was made at the menu")
    relaunch = Recorder()
    console = Console(GAME_STATUS)
    flow, ctx, _ = build(rig, FakeEnv([look(Sight.MAP, "game")]), console, agent=False, relaunch=relaunch)
    with pytest.raises(Stop) as exc:
        flow.load_named(rig.save, rig.expect, ctx)
    assert "STOP and tell the developer" in exc.value.message and exc.value.code == 4
    assert console.requests == [] and relaunch.calls == []


def test_a_tainted_process_entry_is_accepted_only_by_the_verdict_against_the_intended_save(rig):
    CL.mark_tainted(rig.prof.run, "s-1", rig.save, "x")
    other = dump_of(World(6, 5).set(0, 0, terrain=1, plot=0))
    console = Console(GAME_STATUS, script=lambda n: {"session": "s-2", "game_epoch": "1"} if relaunch.calls else {})
    relaunch = Recorder()
    flow, ctx, _ = build(rig, FakeEnv([look(Sight.MAP, "game")]), console, agent=True, relaunch=relaunch, dump=lambda: other)
    assert flow.load_named(rig.save, rig.expect, ctx).word == "wrong-game"


# ------------------------------------------------------------------------------------------------ the console reads context first

class StatusRepl:
    def __init__(self, fields, probe=(0, "w=6\nh=5\nactive=0\nturn=2\nunits=1\ntop=0\nscript=Fake\n", "")):
        self.fields, self.probe, self.requests = fields, probe, []

    def status_fields(self):
        return (0, dict(self.fields)) if self.fields else (3, {})

    def request(self, code, write=False, timeout=None, no_budget=False):
        self.requests.append(code)
        return self.probe


def real(fields, tmp_path, **kw):
    return RealEnv(StatusRepl(fields, **kw), tmp_path, tmp_path)


@pytest.mark.parametrize("context,sight", [("menu", Sight.MENU), ("worldbuilder", Sight.WORLDBUILDER)])
def test_at_menu_and_worldbuilder_nothing_is_sent_and_observe_is_none(tmp_path, context, sight):
    env = real({**GAME_STATUS, "context": context}, tmp_path)
    got = env.look()
    assert got.state is sight and got.context == context and got.obs is None
    assert env.observe() is None and env.repl.requests == []             # only a game answers a game read
    assert env.console_status() == ("ok", "") and env.repl.requests == []


def test_in_a_game_the_probe_is_sent_and_the_map_is_returned(tmp_path):
    env = real(GAME_STATUS, tmp_path)
    got = env.look()
    assert got.state is Sight.MAP and got.context == "game" and got.obs.w == 6 and len(env.repl.requests) == 1


@pytest.mark.parametrize("fields", [{}, {**GAME_STATUS, "context": "None"}, {"session": "s"}])
def test_a_stale_missing_or_unknown_context_is_no_answer_never_the_main_menu(tmp_path, fields):
    env = real(fields, tmp_path)
    got = env.look()
    assert got.state is Sight.NO_ANSWER and got.state is not Sight.MENU and env.repl.requests == []


def test_a_console_client_with_no_status_reader_is_asked_the_probe_as_before(tmp_path):
    class Plain:
        def request(self, code, write=False, timeout=None):
            return 0, "w=0\nh=0\nactive=-1\nturn=0\nunits=0\ntop=0\nscript=\n", ""

    assert RealEnv(Plain(), tmp_path, tmp_path).look().state is Sight.NO_MAP


def test_the_probe_failing_in_a_game_is_no_answer_with_the_context_kept(tmp_path):
    env = real(GAME_STATUS, tmp_path, probe=(3, "", "x"))
    got = env.look()
    assert got.state is Sight.NO_ANSWER and got.context == "game"


# ------------------------------------------------------------------------------------------------ the first OPERATOR block

def first(rig, looks, timeout=None):
    env = FakeEnv(looks)
    flow, _ctx, said = build(rig, env, Console(GAME_STATUS))
    return flow, env, said


def test_the_first_block_disappears_when_the_menu_console_answers(rig):
    flow, env, said = first(rig, [look(Sight.NO_ANSWER)] * 3 + [look(Sight.MENU, "menu")])
    got = flow.first_block("S1-A.01")
    assert got.state is Sight.MENU and flow.live.key is None
    assert any(m.startswith(">>> OPERATOR (step S1-A.01): Load any game or start one") for m in said)


def test_silence_never_retires_the_block_a_timeout_leaves_it_live(rig):
    flow, env, said = first(rig, [look(Sight.NO_ANSWER)])
    assert flow.first_block("S1-A.01", timeout=300.0) is None
    assert flow.live.key == "first-block" and env.t >= 300.0             # 5 minutes of silence: still the operator's block
    assert len([m for m in said if m.startswith(">>> OPERATOR")]) >= 2     # and printed again while it waited


def test_a_game_answer_and_a_worldbuilder_answer_retire_it_too(rig):
    for answer in (look(Sight.MAP, "game"), look(Sight.WORLDBUILDER, "worldbuilder"), look(Sight.NO_MAP)):
        flow, _env, _said = first(rig, [look(Sight.NO_ANSWER), answer])
        assert flow.first_block("S1-A.01").state is answer.state and flow.live.key is None


def test_an_interrupt_leaves_the_block_live_and_stops(rig):
    flow, _env, _said = first(rig, [look(Sight.NO_ANSWER)])
    flow.interrupted = lambda: True
    with pytest.raises(Stop) as exc:
        flow.first_block("S1-A.01")
    assert exc.value.code == 130 and flow.live.key == "first-block"


def test_the_menu_console_counts_as_left_for_the_transition_proof(rig):
    from guided.flow import Transition

    flow, env, _ = first(rig, [look(Sight.MAP, "game")])
    tr = Transition(flow, exempt=True)
    tr.note(look(Sight.MENU, "menu"))
    assert tr.left
    tr = Transition(flow, exempt=True)
    tr.note(look(Sight.WORLDBUILDER, "worldbuilder"))
    assert tr.left
    tr = Transition(flow, exempt=True)
    tr.note(look(Sight.NO_ANSWER))
    assert not tr.left and tr.silent == 1                                # silence is counted and never proof


def test_sight_has_the_five_answers_and_look_carries_the_context():
    assert {s.value for s in Sight} == {"no-answer", "no-map", "map", "menu", "worldbuilder"}
    assert gmod.Look(Sight.MENU, context="menu").context == "menu" and gmod.Look(Sight.NO_ANSWER).context is None


# ------------------------------------------------------------------------------------------------ an unsatisfied wait is bounded

def test_an_operator_load_nothing_satisfies_ends_at_the_interrupt_on_the_fake_clock_and_quickly(rig):
    """The OPERATOR Load Game wait has no timeout of its own (it follows ``operator_action``): only the caller's ``interrupted`` ends it. In
    this file that is the fake clock's 5000 s. The wait must then cost the test no real time worth the name (a mutant or a regression that
    leaves it unsatisfied must FAIL here, not stall a ``make check`` for minutes): 2500 polls of the verdict on a 6x5 map in well under 30 s."""
    import time

    real = time.monotonic
    flow, ctx, _said = build(rig, FakeEnv([look(Sight.MENU, "menu")]), Console(MENU_STATUS), agent=False)
    t0 = real()
    with pytest.raises(Stop) as exc:
        flow.load_named(rig.save, rig.expect, ctx)
    spent = real() - t0
    assert exc.value.code == 130
    assert spent < 30.0, f"an unsatisfied operator wait took {spent:.1f} s of real time"


# ------------------------------------------------------------------------------------------------ the automation module's map line (owner ruling 2026-12-15)

import load_witness as lw  # noqa: E402

def ready_line(loads, missed=0):
    """The automation module's line for the `loads`-th map the loader's watch closed as a load in this process."""
    return ("seq=1 2026-12-15T07:47:30.860Z tid=340 INFO core mod: level=info module=automation automation: map-ready origin=load "
            f"game={loads} new-maps=0 loads={loads} resets=0 missed={missed}\n")


def log_game(tmp, name="civ4ml-version-20261215T074135Z-0000000336.log", lines=0):
    game = tmp / "game"
    (game / "civ4ml").mkdir(parents=True, exist_ok=True)
    log = game / "civ4ml" / name
    log.write_text("".join(ready_line(n) for n in range(1, lines + 1)))
    return game, log


class LoggingConsole(Console):
    """A console whose load request makes the module log one more load and moves no game_epoch: a same-turn reload."""

    def __init__(self, status, log, **kw):
        super().__init__(status, **kw)
        self.log = log

    def request(self, code, write=False, timeout=None):
        text = self.log.read_text()
        self.log.write_text(text + ready_line(text.count("map-ready") + 1))
        return super().request(code, write, timeout)


def test_a_load_context_builds_its_own_witness_from_the_tail_game_folder(rig):
    game, _log = log_game(rig.tmp)
    ctx = ld.LoadContext(repl=None, tail=types.SimpleNamespace(game_dir=game), run_dir=rig.prof.run, profile=rig.prof.root, work=rig.prof.work,
                         to_windows=lambda p: WIN, dump=lambda: rig.expect)
    assert isinstance(ctx.witness, lw.LoadWitness) and ctx.witness.game_dir == game
    plain = ld.LoadContext(repl=None, tail=object(), run_dir=rig.prof.run, profile=rig.prof.root, work=rig.prof.work, to_windows=lambda p: WIN,
                           dump=lambda: rig.expect)
    assert plain.witness is None   # a tail with no game folder gives no witness (and none is guessed)


def test_the_console_route_accepts_a_same_turn_reload_by_the_module_line(rig):
    game, log = log_game(rig.tmp, lines=1)
    console = LoggingConsole(GAME_STATUS, log)          # the epoch never moves
    flow, ctx, _said = build(rig, FakeEnv([look(Sight.MAP, "game")]), console, tail=types.SimpleNamespace(game_dir=game))
    result = flow.load_named(rig.save, rig.expect, ctx)
    assert result.ok and result.word == "loaded" and result.route == ld.ROUTE_CONSOLE and "automation module" in result.detail


def test_the_same_turn_reload_is_not_loaded_without_the_witness(rig):
    game, log = log_game(rig.tmp, lines=1)
    console = LoggingConsole(GAME_STATUS, log)
    flow, ctx, _said = build(rig, FakeEnv([look(Sight.MAP, "game")]), console, timeout=10.0)
    assert flow.load_named(rig.save, rig.expect, ctx).word == "not-loaded"


def test_a_relaunch_never_counts_the_dead_sessions_log_as_a_new_game(rig):
    """The dead session's log holds the module's load lines; the relaunched process has written no log yet and its epoch stayed 0. With since_epoch=0 and
    an equal map that must not pass."""
    game, _log = log_game(rig.tmp, lines=3)
    console = Console(MENU_STATUS, script=lambda n: {"context": "game", "session": "s-2", "game_epoch": "0"} if relaunch.calls else {})
    relaunch = Recorder()
    flow, ctx, _said = build(rig, FakeEnv([look(Sight.MENU, "menu")]), console, agent=True, relaunch=relaunch, timeout=10.0,
                             tail=types.SimpleNamespace(game_dir=game))
    result = flow.load_named(rig.save, rig.expect, ctx)
    assert not result.ok and result.word == "not-loaded"


def test_a_relaunched_process_that_logs_a_load_in_its_own_log_is_loaded(rig):
    game, _log = log_game(rig.tmp, lines=3)

    def new_process():
        log_game(rig.tmp, name="civ4ml-version-20261215T090000Z-0000000400.log", lines=1)

    console = Console(MENU_STATUS, script=lambda n: {"context": "game", "session": "s-2", "game_epoch": "0"} if relaunch.calls else {})
    relaunch = Recorder(on_call=new_process)
    flow, ctx, _said = build(rig, FakeEnv([look(Sight.MENU, "menu")]), console, agent=True, relaunch=relaunch,
                             tail=types.SimpleNamespace(game_dir=game))
    assert flow.load_named(rig.save, rig.expect, ctx).word == "loaded"

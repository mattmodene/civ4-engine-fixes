"""harness/auto.py (``civ4-test auto status|menu|quit|load``): the refusal when write mode is off (a reason word, nothing sent or created),
the receipt wait (AgentRepl's ``auto_taken`` and the module's loader-log lines, matched by order, counts compared), the quit that goes
through ``hung_quit.quit_game`` only, and the console load with its verdict. No game, no console: a fake AgentRepl, a fake loader log."""

from __future__ import annotations

import load_witness
import ast
import json
import pathlib
import types

import pytest

import auto
import automation_log as AL
import console_load as CL
import hung_quit as hq
import run_record as rr
from fake_proc import record_own_game
from guided import prompts
from test_console_load import GAME_STATUS, WIN
from test_map_tools import World, dump_of, written
from test_quick_slot import Profile

M = "seq=0000000001 10:00:00 tid=1 INFO core mod: level=info module=automation automation: "
LOG = "civ4ml-game-20261214T100000Z-0000000001.log"
ACCEPTED = M + "accepted command=menu seq=1\n"
RESULT = M + "command=menu seq=1 result=called\n"


class Repl:
    """AgentRepl's client over a fake game: ``request`` records the request and runs ``on_request`` (which may write the loader log and move
    the status); ``status_fields`` returns the current fields."""

    def __init__(self, fields=None, reply=(0, "staged=1\n", ""), on_request=None):
        self.fields = dict(GAME_STATUS if fields is None else fields)
        self.reply, self.on_request, self.requests = reply, on_request, []

    def status_fields(self):
        return (0, dict(self.fields)) if self.fields else (3, {})

    def request(self, code, write=False, timeout=None):
        self.requests.append((code, write))
        if self.on_request is not None:
            self.on_request(self, code)
        return self.reply


class Env:
    def __init__(self, tmp: pathlib.Path, repl: Repl, expect=None) -> None:
        self.tmp, self.r = tmp, repl
        self.game = tmp / "game"
        (self.game / "civ4ml").mkdir(parents=True)
        self.log_path = self.game / "civ4ml" / LOG
        self.log_path.write_text("")
        self.t = 0.0
        self.go_aheads = 0
        self.prof = Profile(tmp)
        self.save = self.prof.run_save()
        self.prof.run.mkdir(parents=True, exist_ok=True)
        (self.prof.run / "run.json").write_text(json.dumps({"run_id": "r1"}))
        self.run_obj = types.SimpleNamespace(target=types.SimpleNamespace(game_dir=self.game), prefix=None, run_dir=self.prof.run)
        self.dump_doc = expect

    def log(self, text):
        with open(self.log_path, "a") as fh:
            fh.write(text)

    def go_ahead(self, run_dir):
        self.go_aheads += 1
        return {"pid": 4242, "pid_start": "1"}

    def run(self, run_dir):
        return self.run_obj

    def repl(self):
        return self.r

    def tail(self, game_dir):
        return AL.LogTail(game_dir)

    def witness(self, game_dir):
        return load_witness.LoadWitness(game_dir)

    def profile(self):
        return self.prof.root

    def work(self):
        return self.prof.work

    def to_windows(self, run):
        return lambda p: WIN

    def dump(self, repl):
        return lambda: self.dump_doc

    def sleep(self, s):
        self.t += s

    def clock(self):
        return self.t


def go(env, *argv) -> int:
    return auto.main([argv[0], *argv[1:], "--run-dir", str(env.prof.run), "--poll", "0.5", "--timeout", "5", "--settle", "4"], env)


def taking(seq=1, cmd="menu", lines="", context_after=None):
    """An ``on_request`` that plays the module: the receipt in the status, the loader-log lines, and (optionally) the next context."""
    def play(repl, code):
        repl.fields["auto_taken"] = f"{seq} {cmd}"
        if context_after:
            repl.fields["context"] = context_after
        repl.env.log(lines)
    return play


def make(tmp_path, fields=None, on_request=None, **kw) -> Env:
    armed = kw.pop("armed", True)   # the loader's map watch is armed in the log (a load witness exists); False: a bare loader log
    repl = Repl(fields, on_request=on_request, **kw)
    env = Env(tmp_path, repl)
    if armed:
        env.log("seq=0000000001 2026-12-14T10:00:00.000Z tid=1 INFO core module: phase=map-watch interposing exports=3 path=getprocaddress "
                "writes=exe-only\n")
    repl.env = env
    return env


# ------------------------------------------------------------------------------------------------ write mode off: the reason word

@pytest.mark.parametrize("sub", ["menu", "quit", "load"])
def test_a_command_that_stages_refuses_with_the_reason_word_when_enable_write_is_absent(tmp_path, sub, capsys):
    env = make(tmp_path, {**GAME_STATUS, "ENABLE_WRITE": "absent"})
    extra = (str(env.save), "--expect", str(written(tmp_path, "e.json", dump_of(World(6, 5))))) if sub == "load" else ()
    if sub == "quit":
        env.run_obj.target.game_dir = env.game
    code = go(env, sub, *extra)
    err = capsys.readouterr().err
    assert code == auto.EXIT_REPL == 12 and "write-mode-off" in err and "civ4-test repl on --write" in err
    assert env.r.requests == []                                              # nothing was staged
    assert not list(tmp_path.rglob("ENABLE*"))                               # and nothing was created


def test_status_needs_no_write_mode_and_stages_nothing(tmp_path, capsys):
    env = make(tmp_path, {**GAME_STATUS, "ENABLE_WRITE": "absent", "auto_taken": "4 menu"})
    env.log(M + "accepted command=menu seq=4\n" + M + "command=menu seq=4 result=called\n")
    assert go(env, "status") == 0
    out = capsys.readouterr().out
    assert "auto: context: game" in out and "auto: game_epoch: 3" in out and "auto: auto_taken: 4 menu" in out and "auto: taint: none" in out
    assert "result=called" in out and env.r.requests == []


def test_status_names_the_taint_of_this_process_and_not_of_another(tmp_path, capsys):
    env = make(tmp_path)
    rr.mark_tainted(env.prof.run, session="s-1", reason="a named call at the menu")
    assert go(env, "status") == 0 and "TAINTED (a named call at the menu)" in capsys.readouterr().out
    env.r.fields["session"] = "s-2"
    go(env, "status")
    assert "auto: taint: none" in capsys.readouterr().out


def test_status_with_a_stale_heartbeat_is_exit_12_and_never_a_context(tmp_path, capsys):
    env = make(tmp_path, fields={})
    assert go(env, "status") == 12 and "no-answer" in capsys.readouterr().err


# ------------------------------------------------------------------------------------------------ menu: the receipt wait

def test_menu_stages_one_write_request_waits_for_the_receipt_and_the_log_lines_and_for_the_menu_context(tmp_path, capsys):
    env = make(tmp_path, on_request=taking(lines=ACCEPTED + RESULT, context_after="menu"))
    assert go(env, "menu") == 0
    assert env.r.requests == [("print('staged=%d' % automationStage('menu'))\n", True)]
    out = capsys.readouterr().out
    assert "auto_taken: 1 menu" in out and "a receipt, not a result" in out and "counts agree: 1 staged, 1 accepted" in out and "context: menu" in out
    assert env.go_aheads == 1


def test_menu_without_the_receipt_is_no_answer_exit_6(tmp_path, capsys):
    env = make(tmp_path, on_request=lambda repl, code: repl.env.log(ACCEPTED + RESULT))   # the module logs, AgentRepl never says it handed it over
    assert go(env, "menu") == 6
    assert "receipt `auto_taken: 1 menu` did not appear" in capsys.readouterr().err


def test_a_receipt_of_another_command_or_seq_is_not_the_receipt(tmp_path):
    env = make(tmp_path, {**GAME_STATUS, "auto_taken": "1 quit"}, on_request=lambda repl, code: repl.env.log(ACCEPTED + RESULT))
    assert go(env, "menu") == 6


def test_the_receipt_of_an_earlier_menu_with_another_seq_is_not_this_stages_receipt(tmp_path, capsys):
    env = make(tmp_path, {**GAME_STATUS, "auto_taken": "7 menu"}, on_request=lambda repl, code: repl.env.log(ACCEPTED + RESULT))   # a menu staged earlier
    assert go(env, "menu") == 6 and "receipt `auto_taken: 1 menu` did not appear" in capsys.readouterr().err


def test_menu_with_the_receipt_but_no_module_line_is_no_answer_exit_6(tmp_path, capsys):
    env = make(tmp_path, on_request=taking(lines=""))
    assert go(env, "menu") == 6 and "module did not answer" in capsys.readouterr().err


def test_menu_counts_must_agree_two_accepted_lines_for_one_stage_fail(tmp_path, capsys):
    both = ACCEPTED + RESULT + M + "accepted command=menu seq=2\n"
    env = make(tmp_path, on_request=taking(lines=both, context_after="menu"))
    assert go(env, "menu") == 1 and "counts disagree" in capsys.readouterr().err


def test_called_but_the_context_never_reaches_menu_is_not_a_success(tmp_path, capsys):
    env = make(tmp_path, on_request=taking(lines=ACCEPTED + RESULT))
    assert go(env, "menu") == 1 and "menu-not-observed" in capsys.readouterr().err


@pytest.mark.parametrize("word,exit_code", [("gate-kind", 4), ("not-in-game", 4), ("text-unknown", 14), ("interface-not-captured", 14),
                                            ("route-removed", 1), ("never-heard-of-it", 1)])
def test_a_module_refusal_maps_to_an_exit_code_by_its_word(tmp_path, word, exit_code):
    env = make(tmp_path, on_request=taking(lines=M + f"command=menu seq=1 result={word}\n"))
    assert go(env, "menu") == exit_code


@pytest.mark.parametrize("context", ["menu", "worldbuilder", "None", None])
def test_menu_is_sent_only_in_a_game_never_at_the_menu_in_worldbuilder_or_unknown(tmp_path, capsys, context):
    fields = {**GAME_STATUS, "context": context} if context is not None else {k: v for k, v in GAME_STATUS.items() if k != "context"}
    env = make(tmp_path, fields)
    assert go(env, "menu") == 4 and env.r.requests == [] and "not-in-game" in capsys.readouterr().err


def test_no_go_ahead_stops_before_anything_is_read_or_sent(tmp_path):
    env = make(tmp_path)
    env.go_ahead = lambda run_dir: (_ for _ in ()).throw(auto.HarnessError("NO GO-AHEAD: not the run's game", 4))
    assert go(env, "menu") == 4 and env.r.requests == []


# ------------------------------------------------------------------------------------------------ quit: only through hung_quit.quit_game

def test_quit_goes_through_the_hung_quit_module_and_nothing_else(tmp_path, monkeypatch, capsys, fake_proc):
    fake_proc.running(4242)
    env = make(tmp_path)
    seen = {}

    def fake_quit(repl, tail, run, **kw):
        seen.update(repl=repl, tail=tail, run=run, step=kw["step"])
        return hq.QuitOutcome("module")

    monkeypatch.setattr(hq, "quit_game", fake_quit)
    assert go(env, "quit") == 0
    assert seen["repl"] is env.r and seen["run"] is env.run_obj and seen["step"] == "auto quit" and env.go_aheads == 1
    assert env.r.requests == []        # auto.py itself staged nothing: the one staging is quit_game's


@pytest.mark.parametrize("route,code", [("gone", 0), ("module", 0), ("operator", 4), ("hung-quit", 1), ("unattributed", 4)])
def test_quit_routes_map_to_exit_codes(tmp_path, monkeypatch, route, code, capsys):
    env = make(tmp_path)
    monkeypatch.setattr(hq, "quit_game", lambda repl, tail, run, **kw: hq.QuitOutcome(route, "why"))
    assert go(env, "quit") == code
    err = capsys.readouterr().err
    if route == "hung-quit":
        assert "hung-quit" in err
    if route == "operator":
        assert "OPERATOR" in err and "nothing was signalled" in err
    if route == "unattributed":
        assert "not attributable to the module quit" in err and "nothing was signalled" in err


@pytest.mark.parametrize("when", ["before the block", "during the wait"])
@pytest.mark.parametrize("hung", [False, True])
def test_the_operator_is_never_asked_to_exit_another_game_and_a_hung_quit_stays_a_fail(tmp_path, monkeypatch, capsys, fake_proc, when, hung):
    env, shown = make(tmp_path), []
    record_own_game(env.prof.run, 4242)
    fake_proc.running(*([4242] if when == "during the wait" else [4242, 777]))
    monkeypatch.setattr(hq, "quit_game", lambda *_a, **_kw: hq.QuitOutcome("operator", "why", types.SimpleNamespace() if hung else None))
    monkeypatch.setattr(prompts, "operator_banner", lambda _say, _step, action, _lines, **_kw: shown.append(action))
    slept = env.sleep

    def sleep(s):
        slept(s)
        fake_proc.gone(4242)
        fake_proc.running(777)
        assert env.t < 100, "the wait goes on for another game"

    env.sleep = sleep
    assert go(env, "quit") == (1 if hung else 4)
    err = capsys.readouterr().err
    assert "pid 777" in err and "left running" in err and ("FAIL hung-quit" in err) == hung
    assert len(shown) == (when == "during the wait")


def test_auto_py_has_no_way_to_signal_a_process():
    text = pathlib.Path(auto.__file__).read_text()
    for needle in ("os.kill", "signal.", "killpg", "pthread_kill", "SIGTERM", "SIGKILL", "subprocess", "psutil"):
        assert needle not in text


# ------------------------------------------------------------------------------------------------ load: the console route and its verdict

def expect_file(tmp_path, world=None):
    doc = dump_of(world or World(6, 5), label="expect")
    return written(tmp_path, "e.json", doc), doc


def test_load_sends_the_template_only_never_channel_p_and_reads_the_verdict(tmp_path, capsys):
    path, doc = expect_file(tmp_path)
    env = make(tmp_path, reply=(0, "called\n", ""))
    env.dump_doc = doc
    rise = {**GAME_STATUS, "game_epoch": "5"}
    states = iter([GAME_STATUS, GAME_STATUS, rise, rise, rise])
    env.r.status_fields = lambda: (0, dict(next(states, rise)))
    code = go(env, "load", str(env.save), "--expect", str(path), "--load-timeout", "30", "--verdict-poll", "2")
    out = capsys.readouterr().out
    assert code == 0 and "verdict=loaded" in out and "called (not a load yet)" in out
    ((request, write),) = env.r.requests
    assert write is True and "exitingToMainMenu(p, False)" in request and "automationStage" not in request
    assert "SAVES_DIR" not in request and "ALTROOT" not in request


def test_load_of_the_same_turn_is_loaded_by_the_module_line_when_the_epoch_stays(tmp_path, capsys):
    """Run s5-20261215: a same-turn quick-load never moves game_epoch; the automation module's `map-ready` line is the proof (owner
    ruling 2026-12-15)."""
    path, doc = expect_file(tmp_path)
    env = make(tmp_path, reply=(0, "called\n", ""), armed=False)   # the module's line is the only witness here
    env.dump_doc = doc
    line = ("seq=9 2026-12-15T07:47:30.860Z tid=1 INFO core mod: level=info module=automation automation: map-ready origin=load game=2 "
            "new-maps=1 loads=1 resets=1 missed=0\n")
    env.log("seq=3 2026-12-15T07:47:00.000Z tid=1 INFO core mod: level=info module=automation automation: map-watch state=on game=1 loads=0 missed=0\n")
    env.r.on_request = lambda repl, code: env.log(line)
    code = go(env, "load", str(env.save), "--expect", str(path), "--load-timeout", "30", "--verdict-poll", "2")
    out = capsys.readouterr().out
    assert code == 0 and "verdict=loaded" in out and "automation module" in out


def test_load_called_with_no_epoch_rise_is_not_loaded_exit_22(tmp_path, capsys):
    path, doc = expect_file(tmp_path)
    env = make(tmp_path, reply=(0, "called\n", ""))
    env.dump_doc = doc
    assert go(env, "load", str(env.save), "--expect", str(path), "--load-timeout", "10", "--verdict-poll", "2") == 22
    assert "verdict=not-loaded" in capsys.readouterr().out


def test_load_with_a_rise_and_a_different_map_is_wrong_game_exit_21(tmp_path, capsys):
    path, _doc = expect_file(tmp_path)
    env = make(tmp_path, reply=(0, "called\n", ""))
    env.dump_doc = dump_of(World(6, 5).set(2, 2, terrain=1, plot=0))
    rise = {**GAME_STATUS, "game_epoch": "5"}
    states = iter([GAME_STATUS, GAME_STATUS, rise, rise, rise])
    env.r.status_fields = lambda: (0, dict(next(states, rise)))
    assert go(env, "load", str(env.save), "--expect", str(path), "--load-timeout", "30", "--verdict-poll", "2") == 21
    assert "verdict=wrong-game" in capsys.readouterr().out


@pytest.mark.parametrize("reply,context,word,exit_code", [
    ((0, "not-in-game\n", ""), "game", "not-in-game", 4), ((0, "gate-kind\n", ""), "game", "gate-kind", 4),
    ((0, "not-run-save\n", ""), "game", "not-run-save", 4), (None, "menu", "not-in-game", 4)])
def test_load_refusals_are_words_exit_4_and_no_verdict_is_run(tmp_path, capsys, reply, context, word, exit_code):
    path, _doc = expect_file(tmp_path)
    env = make(tmp_path, {**GAME_STATUS, "context": context}, reply=reply or (0, "called\n", ""))
    assert go(env, "load", str(env.save), "--expect", str(path)) == exit_code
    err = capsys.readouterr().err
    assert f"auto: load: {word}" in err and "verdict=" not in capsys.readouterr().out


def test_load_of_a_save_the_run_did_not_make_is_not_run_save_and_sends_nothing(tmp_path, capsys):
    path, _doc = expect_file(tmp_path)
    env = make(tmp_path)
    owner = env.prof.put("Saves/single/Owners.CivBeyondSwordSave", b"owner")
    assert go(env, "load", str(owner), "--expect", str(path)) == 4 and env.r.requests == []
    assert "not-run-save" in capsys.readouterr().err


def test_load_needs_the_save_and_the_expected_dump(tmp_path):
    env = make(tmp_path)
    assert go(env, "load") == 2
    assert go(env, "load", str(env.save)) == 2 and env.r.requests == []


def test_the_other_commands_take_no_save(tmp_path):
    env = make(tmp_path)
    assert go(env, "menu", str(env.save)) == 2


def test_load_over_channel_p_does_not_exist_anywhere():
    with pytest.raises(ValueError):
        AL.stage_code("load")
    assert "load" not in AL.COMMANDS
    # neither the CLI nor the console load holds an executable string that names `automationStage` (docstrings explain the absence)
    for module in (auto, CL):
        tree = ast.parse(pathlib.Path(module.__file__).read_text())
        docstrings = {id(n.body[0].value) for n in ast.walk(tree) if isinstance(n, (ast.Module, ast.FunctionDef, ast.ClassDef)) and n.body
                      and isinstance(n.body[0], ast.Expr) and isinstance(n.body[0].value, ast.Constant)}
        strings = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docstrings]
        assert not [t for t in strings if "automationStage" in t or "SAVES_DIR" in t or "ALTROOT" in t], module.__name__


def test_a_tainted_process_refuses_load_with_a_word_and_sends_nothing(tmp_path, capsys):
    path, _doc = expect_file(tmp_path)
    env = make(tmp_path)
    rr.mark_tainted(env.prof.run, session="s-1", reason="a named call at the menu")
    assert go(env, "load", str(env.save), "--expect", str(path)) == 4 and env.r.requests == []
    assert "tainted" in capsys.readouterr().err


def test_an_unreadable_taint_record_refuses_load_with_exit_4_and_no_traceback(tmp_path, capsys):
    path, _doc = expect_file(tmp_path)
    env = make(tmp_path)
    rr.taint_path(env.prof.run).write_text("not json")
    assert go(env, "load", str(env.save), "--expect", str(path)) == 4 and env.r.requests == []
    assert "taint record is unreadable" in capsys.readouterr().err


def test_a_run_record_error_anywhere_in_a_command_is_exit_4_with_its_message_not_a_traceback(tmp_path, capsys):
    env = make(tmp_path)
    env.go_ahead = lambda run_dir: (_ for _ in ()).throw(rr.RunRecordError("run-game.json is not a readable game record (x)"))
    assert go(env, "menu") == 4 and "not a readable game record" in capsys.readouterr().err


def test_auto_load_opens_only_a_save_in_the_runs_prefix(tmp_path, monkeypatch):
    """Not the save-copy folder: the ledger check of this command knows the profile and the output root, and the game does not see the latter."""
    monkeypatch.setenv("CIV4_SAVE_COPY_DIR", str(tmp_path / "copies"))
    prefix = tmp_path / "compat" / "pfx"
    to_windows = auto.Env(types.SimpleNamespace(work_dir=None)).to_windows(types.SimpleNamespace(prefix=str(prefix)))
    assert to_windows(prefix / "drive_c" / "x" / "a.CivBeyondSwordSave") == "C:\\x\\a.CivBeyondSwordSave"
    assert to_windows(tmp_path / "copies" / "a.CivBeyondSwordSave") is None and to_windows(tmp_path / "a.CivBeyondSwordSave") is None

"""harness/console_load.py: the one fixed console request that loads a run's own save inside a game (AUT-002 Decision 2), and the tainted
process record (Decision 6). The template is run as Python over a fake game (``CyInterface``, ``gc``): each refusal is a request that
prints its word and calls nothing, and no request can send ``True``. Each guard has a mutation proof."""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import sys
import types

import pytest

import await_load as AW
import console_load as CL
from support import py24_file
import run_record as rr
from fake_proc import record_own_game
from test_quick_slot import Profile, sha

WIN = "Z:\\runs\\r1\\civml-spike.CivBeyondSwordSave"


class Game:
    """What the request sees: the interface (``exitingToMainMenu`` records its calls) and the global context's game and map."""

    def __init__(self, *, main_menu=False, width=232, network=False, hotseat=False, pbem=False):
        self.main_menu, self.width, self.network, self.hotseat, self.pbem = main_menu, width, network, hotseat, pbem
        self.calls: list[tuple] = []

    def run(self, request: str, monkeypatch, files=(WIN,)) -> str:
        game = self

        class Interface:
            def isInMainMenu(self):
                return game.main_menu

            def exitingToMainMenu(self, path, flag):
                game.calls.append((path, flag))

        class G:
            isNetworkMultiPlayer = lambda s: game.network  # noqa: E731
            isHotSeat = lambda s: game.hotseat  # noqa: E731
            isPbem = lambda s: game.pbem  # noqa: E731

        class M:
            getGridWidth = lambda s: game.width  # noqa: E731

        gc = types.SimpleNamespace(getGame=lambda: G(), getMap=lambda: M())
        module = types.ModuleType("CvPythonExtensions")
        module.CyInterface = Interface
        monkeypatch.setitem(sys.modules, "CvPythonExtensions", module)
        monkeypatch.setattr(os.path, "isfile", lambda p: p in files)
        monkeypatch.setattr(os.path, "isdir", lambda d: any(f.startswith(d + "\\") for f in files))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            exec(compile(request, "<console-load>", "exec"), {"gc": gc})
        self.out = out.getvalue()
        return self.out.strip().splitlines()[-1]


def request(win=WIN, ledger=None):
    return CL.build_request(win, [win] if ledger is None else ledger)


# ------------------------------------------------------------------------------------------------ the template

def test_a_single_player_game_with_a_ledgered_file_calls_once_with_false_and_prints_called(monkeypatch):
    game = Game()
    assert game.run(request(), monkeypatch) == "called"
    assert game.calls == [(WIN, False)]


@pytest.mark.parametrize("kwargs", [{"main_menu": True}, {"width": 0}])
def test_not_in_game_when_the_interface_is_at_the_main_menu_or_no_map_is_loaded(monkeypatch, kwargs):
    game = Game(**kwargs)
    assert game.run(request(), monkeypatch) == CL.NOT_IN_GAME and game.calls == []


@pytest.mark.parametrize("kind", ["network", "hotseat", "pbem"])
def test_gate_kind_for_a_network_hotseat_or_pbem_game(monkeypatch, kind):
    game = Game(**{kind: True})
    assert game.run(request(), monkeypatch) == CL.GATE_KIND and game.calls == []


def test_not_in_game_is_decided_before_the_kind(monkeypatch):
    game = Game(main_menu=True, network=True)
    assert game.run(request(), monkeypatch) == CL.NOT_IN_GAME


def test_not_run_save_when_the_file_is_not_a_regular_file_in_the_game(monkeypatch):
    game = Game()
    assert game.run(request(), monkeypatch, files=()) == CL.NOT_RUN_SAVE and game.calls == []


def test_not_run_save_when_the_path_is_not_in_the_ledger_list(monkeypatch):
    """An owner's save inside Saves is refused: only the ledgered path is ever allowed (the harness passes the one it verified)."""
    owner = "C:\\users\\o\\My Games\\Beyond the Sword\\Saves\\single\\Auto.CivBeyondSwordSave"
    game = Game()
    assert game.run(request(owner, ledger=[WIN]), monkeypatch, files=(owner,)) == CL.NOT_RUN_SAVE and game.calls == []


def test_the_ledger_comparison_is_case_insensitive_like_the_game_file_system(monkeypatch):
    game = Game()
    assert game.run(request(WIN, ledger=[WIN.upper()]), monkeypatch) == "called"


def test_not_run_save_for_the_extension_the_length_and_a_non_printable_character_inside_the_game(monkeypatch):
    """The harness refuses these before it builds a request; the template carries the same rules, so a request that was built by hand fails too."""
    game = Game()
    wrong_ext = WIN.replace(".CivBeyondSwordSave", ".txt")
    assert game.run(TEMPLATE_FOR(wrong_ext), monkeypatch, files=(wrong_ext,)) == CL.NOT_RUN_SAVE
    long_path = "Z:\\" + "a" * 250 + ".CivBeyondSwordSave"
    assert len(long_path) > 259 and game.run(TEMPLATE_FOR(long_path), monkeypatch, files=(long_path,)) == CL.NOT_RUN_SAVE
    nonascii = "Z:\\caf\u00e9.CivBeyondSwordSave"
    assert game.run(TEMPLATE_FOR(nonascii), monkeypatch, files=(nonascii,)) == CL.NOT_RUN_SAVE
    assert game.calls == []


@pytest.mark.parametrize("path,files,ledger,failed", [
    (WIN, (), WIN, {"folder", "file"}), (WIN, (WIN + "x",), WIN, {"file"}), (WIN, (WIN,), "Z:\\other", {"ledgered"}),
    ("Z:\\r\\a.txt", ("Z:\\r\\a.txt",), "Z:\\r\\a.txt", {"extension"}),
    ("Z:\\" + "a" * 250 + ".CivBeyondSwordSave", None, None, {"short"}), ("Z:\\caf\u00e9.CivBeyondSwordSave", None, None, {"printable"})])
def test_the_refusal_names_each_test_that_failed(monkeypatch, path, files, ledger, failed):
    game = Game()
    code = CL.TEMPLATE.format(path=repr(path), ledger=repr([(ledger or path).lower()]))
    assert game.run(code, monkeypatch, files=(path,) if files is None else files) == CL.NOT_RUN_SAVE and game.calls == []
    says = CL.refusal_text(CL.NOT_RUN_SAVE, game.out)
    assert {part.split(":")[0] for part in says.split("; ")} == failed and all(CL.TEST_TEXT[name] in says for name in failed)


def test_a_refusal_without_the_line_of_tests_keeps_the_general_text():
    assert CL.refusal_text(CL.NOT_RUN_SAVE, "not-run-save\n") == CL.REFUSAL_TEXT[CL.NOT_RUN_SAVE]
    assert CL.refusal_text(CL.GATE_KIND, "gate-kind\n") == CL.REFUSAL_TEXT[CL.GATE_KIND]


def TEMPLATE_FOR(path):
    """The template with a path put in without the harness's checks (a hand-built request); the ledger list names it."""
    return CL.TEMPLATE.format(path="'" + path.replace("\\", "\\\\") + "'", ledger="['" + path.lower().replace("\\", "\\\\") + "']")


# ------------------------------------------------------------------------------------------------ no True

def test_the_template_has_one_call_and_its_second_argument_is_the_literal_false():
    assert CL.TEMPLATE.count("exitingToMainMenu(") == 1
    assert re.search(r"exitingToMainMenu\(p, False\)$", [ln.strip() for ln in CL.TEMPLATE.splitlines() if "exitingToMainMenu" in ln][0])
    assert "True" not in CL.TEMPLATE and "bool(" not in CL.TEMPLATE


@pytest.mark.parametrize("win", [WIN, "C:\\users\\steamuser\\My Games\\Beyond the Sword\\Saves\\single\\wpg1 True.CivBeyondSwordSave",
                                 "Z:\\runs\\True\\x.CivBeyondSwordSave"])
def test_no_built_request_can_send_true(win, monkeypatch):
    """Whatever the path, the only second argument is False: a path that contains the word True is data, never the argument."""
    req = request(win)
    game = Game()
    assert game.run(req, monkeypatch, files=(win,)) == "called"
    assert game.calls == [(win, False)] and all(flag is False for _p, flag in game.calls)
    assert req.count("exitingToMainMenu(p, False)") == 1


def test_build_request_takes_only_a_path_and_a_ledger_list():
    import inspect

    assert list(inspect.signature(CL.build_request).parameters) == ["win_path", "ledgered"]
    assert "flag" not in CL.build_request.__code__.co_varnames


@pytest.mark.parametrize("bad", ["Z:\\it's.CivBeyondSwordSave", "Z:\\a\nb.CivBeyondSwordSave", "Z:\\caf\u00e9.CivBeyondSwordSave",
                                 "Z:\\x.txt", "Z:\\" + "a" * 260 + ".CivBeyondSwordSave"])
def test_the_harness_builds_no_request_for_a_path_the_template_would_refuse(bad):
    with pytest.raises(CL.LoadRefused) as exc:
        CL.build_request(bad, [bad])
    assert exc.value.word == CL.NOT_RUN_SAVE


def test_a_path_of_exactly_259_characters_is_built():
    path = "Z:\\" + "a" * (259 - len("Z:\\") - len(".CivBeyondSwordSave")) + ".CivBeyondSwordSave"
    assert len(path) == 259
    assert "exitingToMainMenu(p, False)" in CL.build_request(path, [path])


@pytest.mark.parametrize("out,word", [("called\n", "called"), ("gate-kind", "gate-kind"), ("noise\nnot-in-game\n", "not-in-game"),
                                      ("", CL.UNKNOWN_REPLY), ("loaded", CL.UNKNOWN_REPLY), ("called\ntrailing", CL.UNKNOWN_REPLY)])
def test_parse_reply_takes_only_the_template_words(out, word):
    assert CL.parse_reply(out) == word


# ------------------------------------------------------------------------------------------------ request_load: the order of the checks

class Repl:
    """AgentRepl's client: a scripted status, and one reply for the request. ``requests`` is every request sent."""

    def __init__(self, fields=None, reply=(0, "called\n", ""), after=None):
        self.fields = dict(GAME_STATUS if fields is None else fields)
        self.reply, self.after, self.requests, self.reads = reply, after, [], 0

    def status_fields(self):
        self.reads += 1
        if self.requests and self.after is not None:
            return 0, {**self.fields, **self.after}
        return (0, self.fields) if self.fields else (3, {})

    def request(self, code, write=False, timeout=None):
        self.requests.append((code, write))
        return self.reply


GAME_STATUS = {"ENABLE": "present", "ENABLE_WRITE": "present", "write_enabled": "true", "session": "s-1", "context": "game", "game_epoch": "3"}


@pytest.fixture
def world(tmp_path):
    prof = Profile(tmp_path)
    save = prof.run_save()
    prof.run.mkdir(parents=True, exist_ok=True)
    (prof.run / "run.json").write_text(json.dumps({"run_id": "r1"}))
    return types.SimpleNamespace(prof=prof, save=save, kw=dict(profile=prof.root, run_dir=prof.run, work=prof.work, to_windows=lambda p: WIN))


def load(world, repl, **over):
    return CL.request_load(repl, world.save, **{**world.kw, **over})


def test_a_ledgered_save_in_a_game_sends_one_write_request_and_reads_the_baseline_first(world):
    repl = Repl()
    a = load(world, repl)
    assert a.word == "called" and a.called and a.sent and a.baseline == 3 and a.win_path == WIN
    ((code, write),) = repl.requests
    assert write is True and "exitingToMainMenu(p, False)" in code and "'z:\\\\runs\\\\r1\\\\civml-spike.civbeyondswordsave'" in code
    assert "automationStage" not in code and "SAVES_DIR" not in code and "ALTROOT" not in code


def test_an_owner_save_with_no_record_is_refused_before_anything_is_sent(world):
    owner = world.prof.put("Saves/single/Auto2.CivBeyondSwordSave", b"owner")
    repl = Repl()
    a = CL.request_load(repl, owner, **world.kw)
    assert a.word == CL.NOT_RUN_SAVE and not a.sent and repl.requests == [] and repl.reads == 0


def test_a_save_whose_bytes_changed_since_the_record_is_refused(world):
    world.save.write_bytes(b"changed")
    repl = Repl()
    assert load(world, repl).word == CL.NOT_RUN_SAVE and repl.requests == []


def test_a_path_the_game_cannot_see_is_refused(world):
    repl = Repl()
    a = load(world, repl, to_windows=lambda p: None)
    assert a.word == CL.NOT_RUN_SAVE and "known to see" in a.detail and repl.requests == []


@pytest.mark.parametrize("fields", [{"ENABLE_WRITE": "absent"}, {"ENABLE": "absent"}, {"write_enabled": "false"}])
def test_write_mode_off_is_a_reason_word_and_nothing_is_sent_or_created(world, fields):
    repl = Repl({**GAME_STATUS, **fields})
    a = load(world, repl)
    assert a.word == CL.WRITE_OFF and not a.sent and repl.requests == [] and "civ4-test repl on --write" in a.detail
    assert not list(world.prof.run.glob("ENABLE*")) and not list(world.prof.root.rglob("ENABLE*"))


@pytest.mark.parametrize("context", ["menu", "worldbuilder", "None", ""])
def test_a_context_other_than_game_is_not_in_game_and_sends_nothing(world, context):
    repl = Repl({**GAME_STATUS, "context": context})
    a = load(world, repl)
    assert a.word == CL.NOT_IN_GAME and repl.requests == []


def test_a_stale_status_is_no_answer_and_never_the_main_menu(world):
    a = load(world, Repl(fields={}))
    assert a.word == CL.NO_ANSWER and not a.sent


def test_an_agentrepl_with_no_game_epoch_is_refused_not_guessed(world):
    fields = {k: v for k, v in GAME_STATUS.items() if k != "game_epoch"}
    a = load(world, Repl(fields))
    assert a.word == CL.OLD_AGENTREPL and "game_epoch" in a.detail


def test_every_template_refusal_reply_is_passed_on_as_that_word(world):
    for word in CL.TEMPLATE_REFUSALS:
        a = load(world, Repl(reply=(0, word + "\n", "")))
        assert a.word == word and a.sent and not a.called


def test_a_lost_reply_while_the_context_is_not_game_marks_the_process_tainted(world):
    repl = Repl(reply=(3, "", "civ4dbg exec did not return"), after={"context": "menu"})
    a = load(world, repl)
    assert a.word == CL.UNKNOWN_REPLY and a.sent
    record = rr.read_taint(world.prof.run, "s-1")
    assert record is not None and "reply was lost" in record["reason"] and record["session"] == "s-1"


def test_a_lost_reply_in_a_game_that_stays_a_game_is_not_a_taint(world):
    a = load(world, Repl(reply=(3, "", "x")))
    assert a.word == CL.UNKNOWN_REPLY and rr.read_taint(world.prof.run, "s-1") is None


def test_a_lost_reply_followed_by_an_unreadable_status_is_a_taint_never_assumed_to_be_a_game(world):
    """The status that follows a lost reply is the evidence of where the game is; stale or missing it is NO evidence, so it never defaults to
    'game' (the default the reply's own context would give) and the process is marked tainted."""
    class Stale(Repl):
        def status_fields(self):
            self.reads += 1
            return (3, {}) if self.requests else (0, dict(self.fields))

    a = load(world, Stale(reply=(3, "", "civ4dbg exec did not return")))
    assert a.word == CL.UNKNOWN_REPLY and a.sent
    record = rr.read_taint(world.prof.run, "s-1")
    assert record is not None and "None" in record["reason"]


def test_a_stale_status_with_old_fields_after_a_lost_reply_is_a_taint_too(world):
    class Stale(Repl):
        def status_fields(self):
            self.reads += 1
            return (1, dict(self.fields)) if self.requests else (0, dict(self.fields))   # a non-zero exit with the old fields still in the dict

    load(world, Stale(reply=(3, "", "x")))
    assert rr.read_taint(world.prof.run, "s-1") is not None


def test_template_refusals_carry_a_text_not_an_empty_detail(world):
    for word in CL.TEMPLATE_REFUSALS:
        assert load(world, Repl(reply=(0, word + "\n", ""))).detail


def test_an_unreadable_taint_record_is_a_tainted_refusal_with_nothing_sent(world):
    rr.taint_path(world.prof.run).write_text("{")
    repl = Repl()
    a = load(world, repl)
    assert a.word == CL.TAINTED and "unreadable" in a.detail and repl.requests == [] and not a.sent


# ------------------------------------------------------------------------------------------------ the template is Python 2.4 source

def lint(checker: str, text: str, tmp_path, name: str = "request.py") -> int:
    import subprocess

    f = tmp_path / name
    f.write_text(text)
    return subprocess.run([sys.executable, "-I", "-B", checker, str(f)], capture_output=True, text=True).returncode


REQUEST_VARIANTS = {
    "one ledgered path": (WIN, [WIN]),
    "no ledger entry": (WIN, []),
    "several ledger entries": (WIN, [WIN, "Z:\\runs\\r2\\b.CivBeyondSwordSave", "C:\\Users\\x\\Saves\\single\\c.CivBeyondSwordSave"]),
    "a path with a space, upper case and a True": ("C:\\users\\steamuser\\My Games\\Beyond the Sword\\Saves\\single\\Wpg1 True.CivBeyondSwordSave",
                                                  ["C:\\users\\steamuser\\My Games\\Beyond the Sword\\Saves\\single\\Wpg1 True.CivBeyondSwordSave"]),
}


def test_a_missing_checker_fails_never_skips(tmp_path, monkeypatch):
    monkeypatch.setenv("CIV4_PY24_CHECK", str(tmp_path / "nowhere" / "check_py24.py"))
    with pytest.raises(pytest.fail.Exception) as exc:
        py24_file()
    assert "civ4-debug-tools" in str(exc.value) and "CIV4_PY24_CHECK" in str(exc.value)


@pytest.mark.parametrize("variant", sorted(REQUEST_VARIANTS))
def test_every_built_request_passes_the_python_24_lint(variant, tmp_path):
    win, ledgered = REQUEST_VARIANTS[variant]
    assert lint(str(py24_file()), CL.build_request(win, ledgered), tmp_path) == 0


@pytest.mark.parametrize("plant", ["with open(p) as fh:\n    pass\n", "x = f'plain'\n", "ok = any(c for c in p)\n", "y = 1 if p else 2\n",
                                   "try:\n    pass\nexcept ValueError as e:\n    pass\n"])
def test_a_planted_python_3_only_construct_in_the_template_is_caught_by_the_lint(plant, tmp_path, monkeypatch):
    """The positive control: the same lint over a template with a Python 3 construct planted in it must fail, so a green above means something."""
    monkeypatch.setattr(CL, "TEMPLATE", CL.TEMPLATE.replace("i = CyInterface()\n", "i = CyInterface()\n" + plant, 1))
    assert "CyInterface()\n" + plant in CL.TEMPLATE
    assert lint(str(py24_file()), CL.build_request(WIN, [WIN]), tmp_path) != 0


# ------------------------------------------------------------------------------------------------ the taint rule

def test_a_tainted_process_refuses_the_next_load_and_names_the_relaunch_in_an_agent_run(world):
    record_own_game(world.prof.run)
    CL.mark_tainted(world.prof.run, "s-1", world.save, "the S6b call")
    repl = Repl()
    a = load(world, repl)
    assert a.word == CL.TAINTED and repl.requests == [] and "relaunch" in a.detail and "verdict against the save" in a.detail


def test_a_tainted_attached_game_says_stop_and_tell_the_developer(world):
    CL.mark_tainted(world.prof.run, "s-1", None, "the S6b call")
    a = load(world, Repl())
    assert a.word == CL.TAINTED and "STOP and tell the developer" in a.detail


def test_a_new_process_is_not_tainted_by_the_old_ones_record(world):
    CL.mark_tainted(world.prof.run, "s-1", None, "x")
    assert CL.taint_stop(world.prof.run, "s-2") is None
    assert load(world, Repl({**GAME_STATUS, "session": "s-2"})).called


def test_an_unknown_session_never_drops_a_taint(world):
    CL.mark_tainted(world.prof.run, None, None, "x")
    assert rr.read_taint(world.prof.run, "s-9") is not None
    CL.mark_tainted(world.prof.run, "s-1", None, "y")
    assert rr.read_taint(world.prof.run, None) is not None


def test_a_damaged_taint_record_raises(world):
    rr.taint_path(world.prof.run).write_text("{")
    with pytest.raises(rr.RunRecordError):
        rr.read_taint(world.prof.run, "s-1")


def test_the_taint_record_is_replaced_not_appended(world):
    CL.mark_tainted(world.prof.run, "s-1", "a", "first")
    CL.mark_tainted(world.prof.run, "s-1", "b", "second")
    assert rr.read_taint(world.prof.run, "s-1")["reason"] == "second"


# ------------------------------------------------------------------------------------------------ the verdict, never the reply

def test_called_is_not_a_result_the_verdict_decides(world):
    """A reply of `called` and the epoch never rising is not-loaded, and the verdict is the one `spike await-load` gives."""
    from test_await_load import Clock, StatusRepl
    from test_map_tools import World, dump_of

    expect = dump_of(World(6, 5), label="expect")
    clock = Clock()

    class R(StatusRepl):
        def request(self, code, write=False, timeout=None):
            self.requests = getattr(self, "requests", []) + [code]
            return 0, "called\n", ""

    repl = R(World(6, 5), [(0, GAME_STATUS)])
    attempt, verdict = CL.load_and_verify(repl, world.save, expect, **world.kw, dump=lambda: expect, timeout=10.0, poll=2.0, clock=clock,
                                          sleep=clock.sleep, say=lambda m: None)
    assert attempt.called and verdict.word == "not-loaded" and verdict.baseline == 3 and not verdict.code == 0


def test_a_refusal_runs_no_verdict(world):
    repl = Repl(reply=(0, "gate-kind\n", ""))
    attempt, verdict = CL.load_and_verify(repl, world.save, {}, **world.kw, dump=lambda: {})
    assert attempt.word == "gate-kind" and verdict is None


def test_an_epoch_rise_with_an_equal_map_is_loaded_and_the_baseline_was_read_before_the_call(world):
    from test_await_load import Clock, StatusRepl
    from test_map_tools import World, dump_of

    expect = dump_of(World(6, 5), label="expect")
    clock = Clock()
    rise = {**GAME_STATUS, "game_epoch": "5"}

    class R(StatusRepl):
        def request(self, code, write=False, timeout=None):
            return 0, "called\n", ""

    repl = R(World(6, 5), [(0, GAME_STATUS), (0, GAME_STATUS), (0, rise), (0, rise)])
    attempt, verdict = CL.load_and_verify(repl, world.save, expect, **world.kw, dump=lambda: expect, timeout=30.0, poll=2.0, clock=clock,
                                          sleep=clock.sleep, say=lambda m: None)
    assert attempt.baseline == 3 and verdict.word == "loaded" and verdict.epoch == 5 and verdict.code == 0
    assert AW.VERDICT_CODES["loaded"] == 0


def test_a_load_that_finishes_before_the_first_verdict_read_is_still_seen_because_the_baseline_was_read_before_the_call(world):
    """The epoch is read BEFORE the call (3); the very next status already shows the load (5). A baseline taken after the call would be 5."""
    from test_await_load import Clock, StatusRepl
    from test_map_tools import World, dump_of

    expect = dump_of(World(6, 5), label="expect")
    clock = Clock()
    rise = {**GAME_STATUS, "game_epoch": "5"}

    class R(StatusRepl):
        def request(self, code, write=False, timeout=None):
            return 0, "called\n", ""

    repl = R(World(6, 5), [(0, GAME_STATUS), (0, rise)])
    attempt, verdict = CL.load_and_verify(repl, world.save, expect, **world.kw, dump=lambda: expect, timeout=10.0, poll=2.0, clock=clock,
                                          sleep=clock.sleep, say=lambda m: None)
    assert attempt.baseline == 3 and verdict.word == "loaded" and verdict.baseline == 3

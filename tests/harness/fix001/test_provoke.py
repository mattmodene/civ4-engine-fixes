"""fix001/provoke.py (``civ4-test fix001 provoke``) over a fake console and a fake loader log: the gates (no go-ahead 4, write mode off 12,
not in a game 4), the one write request, the module's answer read from the log and each result word mapped to its exit code, the wait
for the next ``in-create=0`` fill (none: 3), the checks on a snapshot (pass 0, a shade fail 1), no answer (6). Nothing reaches a game."""

from __future__ import annotations

import json
import pathlib

import pytest

import automation_log as AL
import provoke as pv
from common import HarnessError

M = "seq=0000000001 10:00:00 tid=1 INFO core mod: level=info module=automation automation: "
T = "seq=0000000002 10:00:00 tid=1 INFO core mod: level=info module=minimap CIV4CEF-TEST-TRACE "
LOG = "civ4ml-game-20261214T100000Z-0000000001.log"


class Repl:
    def __init__(self, env, fields, reply):
        self.env, self.fields, self.reply, self.sent = env, fields, reply, []

    def status_fields(self):
        return 0, self.fields

    def request(self, code, write=False, timeout=None):
        self.sent.append((code, write))
        self.env.log(self.reply)
        return 0, "staged=11\n", ""


class Env:
    def __init__(self, tmp: pathlib.Path, reply: str, fields=None, ident_error: HarnessError | None = None):
        self.tmp = tmp
        (tmp / "game" / "civ4ml").mkdir(parents=True)
        self.log_path = tmp / "game" / "civ4ml" / LOG
        self.log_path.write_text(T + "fill n=1 k=1 caller-rva=0x1 label=create in-create=1 shade=0x00000000\n")   # before the stage
        self.r = Repl(self, fields or {"ENABLE": "present", "ENABLE_WRITE": "present", "write_enabled": "true", "context": "game"}, reply)
        self.ident_error = ident_error
        self.t = 0.0

    def log(self, text):
        with open(self.log_path, "a") as fh:
            fh.write(text)

    def go_ahead(self, run_dir):
        if self.ident_error:
            raise self.ident_error
        return {"pid": 4242, "pid_start": "1"}

    def game_dir(self, run_dir):
        return self.tmp / "game"

    def repl(self):
        return self.r

    def tail(self, game_dir):
        return AL.LogTail(game_dir)

    def sleep(self, s):
        self.t += s

    def clock(self):
        return self.t


def go(tmp_path, env, what="light") -> int:
    return pv.main(["--run-dir", str(tmp_path / "run"), "--what", what, "--timeout", "2", "--fill-timeout", "2", "--poll", "0.5"], env)


def verdict(tmp_path) -> dict:
    (path,) = sorted((tmp_path / "run" / "provoke").glob("*.json"))
    return json.loads(path.read_text())


ACCEPTED = M + "accepted command=fill-light seq=1\n"
RESULT = M + "command=fill-light seq=1 result=called\n"
CALLED = ACCEPTED + RESULT
DIRECT = T + "fill n=2 k=2 caller-rva=0x45f0 label=light in-create=0 shade=0x00000000 x0=0 x1=1 y0=0 y1=1 A=1 B=1\n"


def test_a_called_fill_with_a_direct_fill_after_the_result_line_passes_both_checks(tmp_path):
    env = Env(tmp_path, CALLED + DIRECT)
    assert go(tmp_path, env) == pv.EXIT_OK
    assert env.r.sent == [("print('staged=%d' % automationStage('fill-light'))\n", True)]
    v = verdict(tmp_path)
    assert v["outcome"] == "pass" and v["module"]["word"] == "called" and v["fill"]["caller-rva"] == "0x45f0"
    assert pathlib.Path(v["snapshot"]).read_text() == env.log_path.read_text()


def test_rebuild_stages_its_own_command(tmp_path):
    reply = M + "accepted command=fill-rebuild seq=1\n" + DIRECT + M + "command=fill-rebuild seq=1 result=called\n"
    env = Env(tmp_path, reply)
    assert go(tmp_path, env, "rebuild") == pv.EXIT_OK and "fill-rebuild" in env.r.sent[0][0]


def test_the_live_order_accepted_then_fill_then_result_passes(tmp_path):
    """Seen live (row 15, run 3): the module calls the routine synchronously, so the fill trace line is logged between `accepted` and
    `result=called`. Real line shapes, no exe bytes."""
    live = (M + "accepted command=fill-light seq=1\n"
            + T + "fill n=1 k=1 caller-rva=0x000459f5 label=none in-create=0 shade=0x00000000 x0=0 x1=3729 y0=0 y1=3601 A=3729 B=3601\n"
            + T + "tex at=fill n=1 why=first dev-w=2048 dev-h=2048 flag=0x00000000\n"
            + "seq=0000000003 10:00:00 tid=1 INFO core mod: level=info module=minimap fill drawn path=partial image=1856x1792\n"
            + RESULT)
    env = Env(tmp_path, live)
    assert go(tmp_path, env) == pv.EXIT_OK
    assert verdict(tmp_path)["outcome"] == "pass" and verdict(tmp_path)["fill"]["caller-rva"] == "0x000459f5"


def test_a_fill_of_an_earlier_command_is_not_credited(tmp_path):
    """A direct fill logged by an earlier command (another name and seq, before this command's accepted line) is not this command's."""
    earlier = M + "accepted command=fill-rebuild seq=0\n" + DIRECT + M + "command=fill-rebuild seq=0 result=called\n"
    env = Env(tmp_path, earlier + ACCEPTED + RESULT)
    assert go(tmp_path, env) == pv.EXIT_NOT_EXERCISED and verdict(tmp_path)["outcome"] == "no-direct-fill"


def test_a_fill_after_the_next_commands_accepted_line_is_not_credited(tmp_path):
    env = Env(tmp_path, CALLED + M + "accepted command=fill-rebuild seq=2\n" + DIRECT)
    assert go(tmp_path, env) == pv.EXIT_NOT_EXERCISED


def test_a_shade_word_that_is_not_zero_fails(tmp_path):
    env = Env(tmp_path, ACCEPTED + DIRECT.replace("shade=0x00000000", "shade=0x00000004") + RESULT)
    assert go(tmp_path, env) == pv.EXIT_FAILED and verdict(tmp_path)["outcome"] == "fail"


def test_a_shade_word_that_is_not_zero_after_the_result_line_fails(tmp_path):
    env = Env(tmp_path, CALLED + DIRECT.replace("shade=0x00000000", "shade=0x00000004"))
    assert go(tmp_path, env) == pv.EXIT_FAILED and verdict(tmp_path)["outcome"] == "fail"


def test_called_with_no_direct_fill_logged_is_not_exercised(tmp_path):
    assert go(tmp_path, Env(tmp_path, CALLED)) == pv.EXIT_NOT_EXERCISED and verdict(tmp_path)["outcome"] == "no-direct-fill"


@pytest.mark.parametrize("word,code", [("gate-kind kind=hotseat", pv.EXIT_REFUSED), ("not-in-game", pv.EXIT_REFUSED),
                                       ("no-create-fill", pv.EXIT_REFUSED), ("window-missing", pv.EXIT_NOT_LOCATED),
                                       ("entry-outside-text", pv.EXIT_NOT_LOCATED), ("interface-null", pv.EXIT_NOT_LOCATED),
                                       ("something-new", pv.EXIT_FAILED)])
def test_each_refusal_word_maps_to_its_exit_code(tmp_path, word, code):
    env = Env(tmp_path, M + f"command=fill-light seq=1 result={word}\n" + DIRECT)
    assert go(tmp_path, env) == code
    assert verdict(tmp_path)["module"]["accepted"] is False


def test_no_answer_from_the_module_is_exit_6(tmp_path):
    assert go(tmp_path, Env(tmp_path, "")) == pv.EXIT_TIMEOUT and verdict(tmp_path)["outcome"] == "no-answer"


@pytest.mark.parametrize("fields,code", [({"ENABLE": "present", "ENABLE_WRITE": "absent", "context": "game"}, pv.EXIT_REPL),
                                         ({"ENABLE": "absent"}, pv.EXIT_REPL),
                                         ({"ENABLE": "present", "ENABLE_WRITE": "present", "context": "menu"}, pv.EXIT_REFUSED)])
def test_the_gates_send_nothing(tmp_path, fields, code):
    env = Env(tmp_path, CALLED, fields=fields)
    assert go(tmp_path, env) == code and env.r.sent == []


def test_no_go_ahead_sends_nothing(tmp_path):
    env = Env(tmp_path, CALLED, ident_error=HarnessError("NO GO-AHEAD: not the run's game", 4))
    assert go(tmp_path, env) == pv.EXIT_REFUSED and env.r.sent == []


@pytest.mark.parametrize("name", ["menu", "load-quick", "quit"])
def test_a_menu_load_or_quit_command_with_no_result_yet_stops_the_fill_before_staging(tmp_path, name, capsys):
    """S-2 (C++ review): a fill goes only to a confirmed loaded game, never behind a state change still under way."""
    env = Env(tmp_path, CALLED)
    env.log(M + f"accepted command={name} seq=7\n")
    assert go(tmp_path, env) == pv.EXIT_REFUSED and env.r.sent == []
    assert name in capsys.readouterr().err


def test_a_finished_load_does_not_stop_the_fill(tmp_path):
    env = Env(tmp_path, CALLED + DIRECT)
    env.log(M + "accepted command=load-quick seq=7\n" + M + "command=load-quick seq=7 result=called\n")
    assert go(tmp_path, env) == pv.EXIT_OK and len(env.r.sent) == 1


def test_pending_transition_reads_the_last_open_state_change():
    assert AL.pending_transition("") is None
    assert AL.pending_transition(M + "accepted command=fill-light seq=1\n") is None      # a fill is not a state change
    assert AL.pending_transition(M + "accepted command=menu seq=2\n" + M + "command=menu seq=2 result=called\n") is None
    assert AL.pending_transition(M + "command=menu seq=2 result=called\n" + M + "accepted command=quit seq=3\n") == "quit"

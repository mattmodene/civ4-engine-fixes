"""automation_log.py: the one parser of the automation module's command lines, the log tail, and the stage request. The line shapes are the
module's (modules/automation/core/command.h); the test lines below are written in that format, so a change on either side fails here."""

from __future__ import annotations

import pytest

import automation_log as AL

P = "seq=0000000042 10:00:00 tid=7 INFO core mod: level=info module=automation automation: "


def test_both_line_shapes_parse_and_a_refusal_carries_its_extra_fields():
    a = AL.parse_command_line(P + "accepted command=fill-light seq=3")
    r = AL.parse_command_line(P + "command=quit seq=4 result=gate-kind kind=hotseat")
    assert (a.name, a.seq, a.accepted, a.word) == ("fill-light", 3, True, None)
    assert (r.name, r.seq, r.accepted, r.word) == ("quit", 4, False, "gate-kind")
    assert AL.parse_command_line("module=minimap automation: accepted command=quit seq=1") is None
    assert AL.parse_command_line(P + "menu pump on") is None


def test_the_answer_is_the_first_line_of_the_command_and_its_seq():
    text = "\n".join([P + "accepted command=quit seq=1", P + "command=quit seq=1 result=called",          # another command: ignored
                      P + "accepted command=fill-rebuild seq=2", P + "command=fill-light seq=9 result=called",
                      P + "command=fill-rebuild seq=2 result=window-missing", P + "command=fill-rebuild seq=3 result=called"])
    out = AL.answer_in(text, "fill-rebuild")
    assert (out.seq, out.accepted, out.word, out.category, len(out.lines)) == (2, True, "window-missing", "location", 2)


def test_an_answer_can_arrive_in_pieces():
    out = AL.answer_in(P + "accepted command=fill-light seq=5\n", "fill-light")
    assert not out.done
    AL.answer_in(P + "command=fill-light seq=5 result=called\n", "fill-light", out)
    assert out.done and out.word == "called"


@pytest.mark.parametrize("word,cat", [("called", "called"), ("gate-kind", "state"), ("no-create-fill", "state"), ("nested", "state"),
                                      ("window-ambiguous", "location"), ("text-unknown", "location"), ("vtable-outside-text", "interface"),
                                      ("route-removed", "code"), ("unknown-code", "code"), ("python-error", "python"),
                                      ("console-not-found", "python"), ("console-raised", "python"), ("brand-new", "unknown"),
                                      (None, "unknown")])
def test_every_word_of_the_module_has_its_category(word, cat):
    assert AL.word_category(word) == cat


def test_the_dismiss_popups_fields_are_read_from_its_result_line_and_unknown_is_not_a_number():
    line = P + "command=dismiss-popups seq=1 result=called closed=2 cleared=1 left=3\n"
    out = AL.answer_in(P + "accepted command=dismiss-popups seq=1\n" + line, "dismiss-popups")
    assert out.fields == {"closed": "2", "cleared": "1", "left": "3"}
    assert (out.number("closed"), out.number("cleared"), out.number("left"), out.number("count")) == (2, 1, 3, None)
    unknown = AL.answer_in(P + "command=dismiss-popups seq=2 result=called closed=0 cleared=0 left=unknown native=interface-not-captured\n",
                           "dismiss-popups")
    assert unknown.number("left") is None and unknown.fields["left"] == "unknown" and unknown.fields["native"] == "interface-not-captured"
    assert unknown.number("cleared") == 0
    refused = AL.answer_in(P + "command=dismiss-popups seq=3 result=python-error\n", "dismiss-popups")
    assert refused.fields == {} and refused.category == "python"


def test_the_python_commands_are_stageable_and_their_count_is_read_from_the_result_line():
    for name in ("dismiss-popups", "reveal-map"):
        assert name in AL.COMMANDS and name in AL.PYTHON_COMMANDS
        assert AL.stage_code(name) == f"print('staged=%d' % automationStage('{name}'))\n"
    out = AL.answer_in(P + "accepted command=reveal-map seq=1\n" + P + "command=reveal-map seq=1 result=called count=52416\n", "reveal-map")
    assert (out.done, out.word, out.count) == (True, "called", 52416)
    refused = AL.answer_in(P + "accepted command=dismiss-popups seq=2\n" + P + "command=dismiss-popups seq=2 result=python-error\n", "dismiss-popups")
    assert (refused.category, refused.count) == ("python", None)
    assert AL.answer_in(P + "command=fill-light seq=1 result=called\n", "fill-light").count is None


def test_the_tail_reads_only_new_complete_lines_and_follows_a_new_session_log(tmp_path):
    logs = tmp_path / "civ4ml"
    logs.mkdir()
    first = logs / "civ4ml-game-20261214T100000Z-0000000001.log"
    first.write_text("old line\n")
    tail = AL.LogTail(tmp_path)
    assert tail.mark() == first and tail.read() == ""
    with open(first, "a") as fh:
        fh.write("new line\npartial")
    assert tail.read() == "new line\n"
    with open(first, "a") as fh:
        fh.write(" done\n")
    assert tail.read() == "partial done\n" and tail.since_mark() == "new line\npartial done\n"
    second = logs / "civ4ml-game-20261214T110000Z-0000000002.log"
    second.write_text("a new session\n")
    assert tail.read() == "a new session\n" and tail.path == second


def test_with_no_log_at_the_mark_the_first_log_is_adopted_from_its_start(tmp_path):
    tail = AL.LogTail(tmp_path)
    assert tail.mark() is None and tail.adopt() is None
    (tmp_path / "civ4ml").mkdir()
    (tmp_path / "civ4ml" / "civ4ml-game-20261214T100000Z-0000000001.log").write_text("first\n")
    assert tail.adopt() is not None and tail.read() == "first\n"


class Repl:
    def __init__(self, rc, out, err=""):
        self.rc, self.out, self.err, self.sent = rc, out, err, []

    def request(self, code, write=False, timeout=None):
        self.sent.append((code, write))
        return self.rc, self.out, self.err


def test_a_stage_is_one_write_request_and_a_refusal_is_exit_12():
    ok = Repl(0, "staged=7\n")
    assert AL.stage(ok, "fill-light") == 7
    assert ok.sent == [("print('staged=%d' % automationStage('fill-light'))\n", True)]
    for rc, word in ((5, "write mode is off"), (4, "switched off"), (3, "did not answer"), (1, "")):
        with pytest.raises(AL.AutomationError) as e:
            AL.stage(Repl(rc, "", "AutomationRefused"), "quit")
        assert e.value.code == 12 and word in str(e.value)
    with pytest.raises(ValueError):
        AL.stage_code("load")                                          # the retired code is never staged


def test_wait_answer_stops_at_the_timeout_or_when_the_game_is_gone(tmp_path):
    (tmp_path / "civ4ml").mkdir()
    log = tmp_path / "civ4ml" / "civ4ml-game-20261214T100000Z-0000000001.log"
    log.write_text("")
    tail = AL.LogTail(tmp_path)
    tail.mark()
    t = [0.0]
    out = AL.wait_answer(tail, "quit", 1.0, poll=0.4, sleep=lambda s: t.__setitem__(0, t[0] + s), clock=lambda: t[0])
    assert not out.done and t[0] >= 1.0
    out = AL.wait_answer(tail, "quit", 100.0, sleep=lambda s: None, alive=lambda: False)
    assert not out.done


# ---- dismiss-popups asked again (run 5: the Dawn of Man screen needed three asks)

def _asks(lefts, **extra):
    seq = iter(lefts)
    calls = []

    def ask():
        calls.append(1)
        left = next(seq)
        return {"done": True, "word": "called", "left": left, **extra}

    return ask, calls


def test_repeat_dismiss_stops_at_left_zero_and_waits_between_asks():
    import automation_log as AL

    sleeps = []
    ask, calls = _asks([1, 1, 0, 0])
    recs = AL.repeat_dismiss(ask, 4, 2.5, sleeps.append)
    assert [r["left"] for r in recs] == [1, 1, 0] and len(calls) == 3 and sleeps == [2.5, 2.5]


def test_repeat_dismiss_is_bounded_and_asks_at_least_once():
    import automation_log as AL

    ask, calls = _asks([1] * 10)
    assert len(AL.repeat_dismiss(ask, 3, 0, lambda s: None)) == 3 and len(calls) == 3
    ask, calls = _asks([1] * 10)
    assert len(AL.repeat_dismiss(ask, 0, 0, lambda s: None)) == 1


def test_repeat_dismiss_does_not_ask_again_when_another_ask_would_say_nothing_more():
    import automation_log as AL

    for rec in ({"done": False, "word": None, "left": None}, {"done": True, "word": "gate-kind", "left": None},
                {"done": True, "word": "called", "left": None}, {"error": "not staged"}):
        calls = []

        def ask(rec=rec, calls=calls):
            calls.append(1)
            return dict(rec)

        AL.repeat_dismiss(ask, 4, 0, lambda s: None)
        assert len(calls) == 1, rec

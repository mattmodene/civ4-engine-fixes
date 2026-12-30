"""api_survey.py (``civ4-test spike api-survey``): one read-only request, the JSON written outside every repository and never overwritten, a
class the build lacks recorded, the flags for the two questions, and no write ever sent."""

from __future__ import annotations

import json

import pytest

import api_survey as s
from common import HarnessError


class Repl:
    def __init__(self, rc=0, fields=None, answer="", request_rc=0):
        self.rc, self.fields, self.answer, self.sent = rc, fields or {"ENABLE": "present", "context": "game", "session": "t"}, answer, []
        self.request_rc = request_rc

    def status_fields(self):
        return self.rc, self.fields

    def request(self, code, write=False, timeout=None):
        self.sent.append((code, write))
        return self.request_rc, self.answer, ""


ANSWER = ("name CyEngine __init__\nname CyEngine setDirty\nname CyEngine rebuildAllPlots\nname CyUserProfile getResolution\n"
          "name CyUserProfile setAntiAliasing\nname CyGame getGameTurn\nmissing CyCamera\n")


def test_the_survey_is_one_read_only_request_written_as_json(tmp_path, capsys):
    repl = Repl(answer=ANSWER)
    out = tmp_path / "survey.json"
    assert s.main(["--out", str(out), "--class", "CyMap"], repl) == 0
    ((code, write),) = repl.sent
    assert write is False and "#@" not in code and "dir(CyMap)" in code
    doc = json.loads(out.read_text())
    assert doc["missing"] == ["CyCamera"] and "__init__" not in doc["classes"]["CyEngine"]
    assert doc["flags"]["console_exec"] == ["CyEngine.rebuildAllPlots"]
    assert doc["flags"]["resolution"] == ["CyUserProfile.getResolution", "CyUserProfile.setAntiAliasing"]
    assert s.main(["--out", str(out)], Repl(answer=ANSWER)) == s.EXIT_REFUSED       # never overwritten


def test_a_console_that_is_off_or_stale_is_exit_12_and_nothing_is_asked(tmp_path):
    for repl in (Repl(rc=3), Repl(fields={"ENABLE": "absent"})):
        assert s.main(["--out", str(tmp_path / "x.json")], repl) == s.EXIT_REPL and repl.sent == []


def test_it_refuses_to_send_a_write_and_a_class_name_that_is_not_one(tmp_path):
    with pytest.raises(HarnessError):
        s.send(Repl(), "#@ write\nprint(1)\n", 5)
    assert s.main(["--out", str(tmp_path / "x.json"), "--class", "os.system"], Repl()) == s.EXIT_USAGE


def test_the_output_must_be_outside_every_repository(capsys):
    from support import ROOT

    assert s.main(["--out", str(ROOT / "harness" / "survey.json")], Repl()) == s.EXIT_REFUSED
    assert not (ROOT / "harness" / "survey.json").exists()


def test_a_refused_class_is_explained_not_surveyed_and_never_retried_as_a_write(tmp_path, capsys):
    """H3: the console's refuse list covers the whole read-only request, so a class such as CyMessageControl ends the survey (exit 12) with
    the reason; the tool does not fall back to a write request, which is the route that does send mod messages."""
    repl = Repl(request_rc=5, answer="error: refused by the game: contains 'CyMessageControl'")
    out = tmp_path / "x.json"
    assert s.main(["--out", str(out), "--class", "CyMessageControl"], repl) == s.EXIT_REPL
    err = capsys.readouterr().err
    assert "CyMessageControl" in err and "cannot be surveyed read-only" in err
    assert [w for _, w in repl.sent] == [False] and not out.exists()

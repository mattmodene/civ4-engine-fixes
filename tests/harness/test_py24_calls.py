"""The runtime half of the Python 2.4 check is on for this suite (py24_calls.py)."""

from __future__ import annotations

from py24_calls import RECORDER
from support import ROOT


def test_a_request_that_calls_what_2_4_lacks_is_recorded():
    exec(compile("(1, 2).index(1)\n", "<request>", "exec"), {})
    assert RECORDER.take() == ["<request>:1: tuple.index is newer than Python 2.4"]


def test_the_game_run_harness_files_are_watched():
    assert str(ROOT / "harness" / "probe" / "SizeProbe.py") in RECORDER.files
    assert str(ROOT / "harness" / "popup_policy_ingame.py") in RECORDER.files

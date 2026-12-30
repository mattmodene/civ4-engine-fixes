"""A run that finds AgentRepl write mode (ENABLE_WRITE) off stops at its start and says so, before anything is launched (CEF-005 item
12). Starting a run does not turn write mode on: that stays the owner's manual step, and no script creates ENABLE or ENABLE_WRITE. Covered here:
the shared wording, `session latitude`, `pack-spikes`, the FIX-001 phases and `spike make-save`. `spike probe-load` only reads the console and
needs no write mode (test_spike.py: test_fp3_probe_load_needs_no_write_mode). All over fakes: no game."""
from __future__ import annotations

import pytest

import latitude_session as ls
import profile_run as pr
import launch  # noqa: E402
import markers  # noqa: E402
import spike as s
from guided import report
from guided import status as gstatus


@pytest.mark.parametrize("value", [None, "", "False", "unknown", "true"])
def test_anything_but_true_is_off_and_the_text_names_the_switch(value):
    text = gstatus.write_mode_off_text(value)
    assert text and "ENABLE_WRITE" in text and "civ4-test repl on --write" in text and "start" in text
    assert "never creates ENABLE or ENABLE_WRITE" in text


def test_true_is_on():
    assert gstatus.write_mode_off_text("True") is None


# ------------------------------------------------------------------------------------------------ parse_status: an empty field value

PREFIX = "game running:    False\nrun lock: none\nmod-DLL swap:    none outstanding\n"


def test_parse_status_control_normal_values():
    st = gstatus.parse_status(PREFIX + "ENABLE:          True\nENABLE_WRITE:    False\n")
    assert (st.enable, st.enable_write) == ("True", "False")


@pytest.mark.parametrize("blank", ["ENABLE:", "ENABLE:          ", "ENABLE: "])
def test_parse_status_empty_enable_does_not_swallow_the_next_line(blank):
    st = gstatus.parse_status(PREFIX + blank + "\nENABLE_WRITE:    True\n")
    assert st.enable == ""                     # an empty value reads as empty, never as the next line's field name
    assert st.enable_write == "True"           # and the next field is still read


@pytest.mark.parametrize("blank", ["ENABLE_WRITE:", "ENABLE_WRITE:    ", "ENABLE_WRITE: "])
def test_parse_status_empty_enable_write_does_not_swallow_the_next_line(blank):
    st = gstatus.parse_status(PREFIX + "ENABLE:          True\n" + blank + "\nheartbeat:       True\n")
    assert st.enable == "True"
    assert st.enable_write == ""               # not "heartbeat"
    assert gstatus.write_mode_off_text(st.enable_write) is not None


def test_parse_status_empty_enable_write_followed_by_true_valued_line_is_still_off():
    st = gstatus.parse_status(PREFIX + "ENABLE:          True\nENABLE_WRITE:\nTrue\n")
    assert st.enable_write == ""


@pytest.mark.parametrize("blank", ["game running:", "game running:    "])
def test_parse_status_empty_game_running_does_not_swallow_the_next_line(blank):
    st = gstatus.parse_status(blank + "\nrun lock: none\nmod-DLL swap:    none outstanding\n")
    assert st.game_running is None and st.game_state == "" and not st.ok


@pytest.mark.parametrize("blank", ["mod-DLL swap:", "mod-DLL swap:    "])
def test_parse_status_empty_swap_does_not_swallow_the_next_line(blank):
    st = gstatus.parse_status("game running:    False\nrun lock: none\n" + blank + "\nnone outstanding\n")
    assert st.swap_outstanding is None and not st.ok


@pytest.mark.parametrize("enable", [None, "", "False", "yes", "TRUE"])
def test_read_mode_off_text_off_unless_exactly_true(enable):
    text = gstatus.read_mode_off_text(enable)
    assert text is not None and "AgentRepl is off" in text
    assert f"ENABLE={enable or 'not reported'}" in text


def test_read_mode_off_text_none_when_true():
    assert gstatus.read_mode_off_text("True") is None


# ------------------------------------------------------------------------------------------------ session latitude

def latitude_main(world, monkeypatch, enable_write, enable="True"):
    from test_latitude_session import restore_world
    plan_file, env, t = restore_world(world, swapped=False, installed=False)
    env.en, env.enw = enable, enable_write
    reached = []

    class StubRunner:
        def __init__(self, *a, **k):
            pass

        def run(self):
            reached.append(True)
            return 0
    monkeypatch.setattr(ls, "Runner", StubRunner)
    rc = ls.main(["latitude", "--plan", str(plan_file), "--sitting", "1", "--run-dir", str(t / "rr"), "--poll", "1"],
                 env=env, sleep=env.sleep)
    return rc, reached, env, t


@pytest.mark.parametrize("enable,enable_write", [("True", "False"), ("False", "False"), ("", "")])
def test_latitude_stops_at_its_start_with_write_mode_off_and_starts_no_run(world, monkeypatch, enable, enable_write):
    rc, reached, env, t = latitude_main(world, monkeypatch, enable_write, enable)
    assert rc == report.EXIT_STOP and reached == []
    assert not (t / "rr" / pr.RUN_FILE).exists()                  # no profile run was started: the stop is before any apply
    assert any("ENABLE_WRITE" in m and "civ4-test repl on --write" in m for m in env.said)
    assert all(c[-1:] == ["status"] for c in env.calls)          # only the read-only status: nothing installed, swapped or launched


def test_latitude_runs_with_write_mode_on(world, monkeypatch):
    rc, reached, _env, t = latitude_main(world, monkeypatch, "True")
    assert reached == [True]


# ------------------------------------------------------------------------------------------------ pack-spikes

def test_pack_spikes_stops_before_anything_is_applied_placed_or_launched(tmp_path):
    from test_pack_spikes import STATUS, Layouts, World, run_main
    lay = Layouts(tmp_path)
    world = World(lay, tmp_path / "run")
    world.run = lambda argv: (0, STATUS.format(run=False, lock="none").replace("ENABLE_WRITE: True", "ENABLE_WRITE: False"))
    assert run_main(world, lay, tmp_path, "--only", "C") == report.EXIT_STOP
    assert not (tmp_path / "run" / pr.RUN_FILE).exists() and lay.files() == [] and world.popen_calls == []
    assert any("ENABLE_WRITE" in m and "stops at its start" in m for m in world.said)


def test_pack_spikes_stops_when_the_status_cannot_be_read(tmp_path):
    from test_pack_spikes import Layouts, World, run_main
    lay = Layouts(tmp_path)
    world = World(lay, tmp_path / "run")
    world.run = lambda argv: (1, "no status for you\n")
    assert run_main(world, lay, tmp_path, "--only", "C") == report.EXIT_STOP
    assert not (tmp_path / "run" / pr.RUN_FILE).exists() and world.popen_calls == []


# spike make-save: test_save_runs.py (write mode off stops it at its start, launches nothing and records nothing)

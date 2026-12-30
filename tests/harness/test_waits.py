"""The retuned waits are wired where the harness uses them, and each stands on its recorded data.

``MEASURED`` is the largest duration measured for each wait in the recorded runs (``waits.py`` holds the data basis in words); a bound must
stay above ``MARGIN`` times that, so a later edit that lowers a value under its own evidence fails here. These are our own run timings."""

from __future__ import annotations

import inspect

import pytest

import auto
import await_load as al
import console_load as cl
import hung_quit as hq
import launch
import new_game
import waits
from guided import lifecycle
from guided.loading import LoadContext

# wait name -> (largest measured seconds, smallest margin the value must keep over it)
MEASURED = {
    "CONSOLE_LOAD_VERDICT": (1.0, 10.0),      # load seen 0.87 s after the call (n=2)
    "LAUNCH_LOAD_VERDICT": (30.0, 2.0),       # load at launch 27 to 30 s (n=3)
    "DUMP_REQUEST_TIMEOUT": (8.0, 1.5),       # the in-game budget, not a measured time (slowest request 0.30 s, header 0.50 s)
    "MODULE_ACCEPT_TIMEOUT": (1.0, 10.0),     # accepted within 1 s of the staging (n=19)
    "MODULE_EXIT_BOUND": (0.2, 50.0),         # called to the exit hook 0.13 to 0.20 s (n=18)
    "GAME_WATCH": (7.0, 4.0),                 # launcher to the recorded game process 4 to 7 s warm (n=28); kept at 120 s: it only costs time on a failed launch
    "MENU_TO_GAME": (10.0, 3.0),              # menu seen to the new game 6 to 10 s (n=5)
    "LAUNCH_TO_GAME": (31.0, 2.5),            # launch to a started new game 16 to 31 s
}


@pytest.mark.parametrize("name", sorted(MEASURED))
def test_each_wait_keeps_its_margin_over_the_largest_measurement(name):
    largest, margin = MEASURED[name]
    assert getattr(waits, name) >= largest * margin, f"waits.{name} is below {margin}x its measured maximum {largest} s"


@pytest.mark.parametrize("name", sorted(MEASURED))
def test_no_wait_is_longer_than_the_owners_ceiling_without_a_measurement_over_it(name):
    if name == "GAME_WATCH":   # the one deliberate exception (orchestrator decision 2026-12-18): it only costs time when a launch fails, and a false timeout loses the run's pid
        assert getattr(waits, name) == 120.0
        return
    assert getattr(waits, name) <= 90.0      # nothing measured needs more; a longer one must come with a longer measurement (owner, 2026-12-18)


def test_watch_game_logs_the_launcher_to_pid_duration_so_cold_samples_accumulate(tmp_path, monkeypatch):
    import types
    import run_lock
    import run_record
    now = [100.0]
    monkeypatch.setattr(run_lock, "pid_start", lambda pid: 7)
    monkeypatch.setattr(run_lock, "pid_start_epoch", lambda pid: 1000.0)
    monkeypatch.setattr(run_record, "record_game", lambda *a, **k: None)

    def state():
        return types.SimpleNamespace(state="running" if now[0] >= 105.0 else "down", pids=(4242,))
    logs = []
    assert launch.watch_game(tmp_path, 1, 999.0, state_fn=state, timeout=waits.GAME_WATCH, poll=1.0,
                             sleep=lambda s: now.__setitem__(0, now[0] + s), clock=lambda: now[0], log=logs.append) is True
    assert "launcher to pid 5 s (bound 120 s)" in logs[-1]


def test_waits_are_wired_into_the_commands_defaults():
    ap = auto.build_parser()
    d = {a.dest: a.default for a in ap._actions}
    assert d["load_timeout"] == waits.CONSOLE_LOAD_VERDICT == 30.0
    assert d["verdict_poll"] == waits.VERDICT_POLL == 0.5
    assert d["dump_timeout"] == waits.DUMP_REQUEST_TIMEOUT
    assert d["quit_accept_timeout"] == waits.MODULE_ACCEPT_TIMEOUT
    d = {a.dest: a.default for a in al.build_parser()._actions}
    assert (d["timeout"], d["poll"], d["repl_timeout"]) == (waits.LAUNCH_LOAD_VERDICT, waits.VERDICT_POLL, waits.DUMP_REQUEST_TIMEOUT)
    d = {a.dest: a.default for a in new_game.build_parser()._actions}
    assert d["menu_timeout"] == waits.MENU_TO_GAME and d["load_timeout"] == waits.LAUNCH_TO_GAME
    assert d["quit_accept_timeout"] == waits.MODULE_ACCEPT_TIMEOUT


def test_waits_are_wired_into_the_library_defaults():
    assert hq.MODULE_EXIT_BOUND == waits.MODULE_EXIT_BOUND
    assert inspect.signature(hq.quit_game).parameters["accept_timeout"].default == waits.MODULE_ACCEPT_TIMEOUT
    assert inspect.signature(lifecycle.quit_and_relaunch).parameters["accept_timeout"].default == waits.MODULE_ACCEPT_TIMEOUT
    assert launch.GAME_WATCH_SECONDS == waits.GAME_WATCH
    for fn in (cl.verify, cl.load_and_verify):
        p = inspect.signature(fn).parameters
        assert (p["timeout"].default, p["poll"].default) == (waits.CONSOLE_LOAD_VERDICT, waits.VERDICT_POLL)
    assert LoadContext.__dataclass_fields__["timeout"].default == waits.LAUNCH_LOAD_VERDICT
    assert LoadContext.__dataclass_fields__["poll"].default == waits.VERDICT_POLL


def test_make_save_keeps_the_operator_wait_of_600_s():
    import spike
    ap = spike.build_parser()
    sub = next(a for a in ap._actions if hasattr(a, "choices") and a.choices)
    assert {a.dest: a.default for a in sub.choices["make-save"]._actions}["load_timeout"] == 600.0


def test_the_pack_driver_waits_are_the_measured_ones():
    import pack_phase5 as p5
    assert (p5.LOAD_AT_LAUNCH_WAIT, p5.CONSOLE_LOAD_WAIT) == (waits.LOAD_AT_LAUNCH, waits.PACK_CONSOLE_LOAD) == (60.0, 60.0)
    src = open(p5.__file__, encoding="utf-8").read()   # the parser is built inside main(): read its two defaults from the source
    assert '"--quickstart-timeout", type=float, default=waits.LAUNCH_TO_GAME' in src and '"--menu-timeout", type=float, default=waits.MENU_TO_GAME' in src


def test_every_wait_is_documented_with_its_data_basis():
    src = open(waits.__file__, encoding="utf-8").read()
    for name in dir(waits):
        if name.isupper() and isinstance(getattr(waits, name), float):
            at = src.index(f"\n{name} = ")
            assert "#" in src[max(0, at - 700):at], f"{name} has no data-basis comment above it"

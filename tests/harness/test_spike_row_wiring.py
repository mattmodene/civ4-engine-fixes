"""The row-census commands of the driver (`civ4-test spike row-census|row-compare|row-probe-log`) and the public
`Repl.request` that harness/row_census.py asks the game through (the row census hand-over)."""

from __future__ import annotations

import pathlib
import subprocess

import pytest

import row_census
import capture  # noqa: E402
import repl_client  # noqa: E402
import spike as s  # noqa: E402
from support import ROOT


# ---- the wiring: the driver hands the rest of the command line to row_census.main(argv) and returns its code

@pytest.mark.parametrize("command, sub", [("row-census", "census"), ("row-compare", "compare"), ("row-probe-log", "probe-log")])
def test_the_driver_hands_over_the_command_line_and_passes_the_exit_code_through(monkeypatch, command, sub):
    seen = []
    monkeypatch.setattr(row_census, "main", lambda argv: seen.append(argv) or 7)
    assert s.main([command, "--out", "x.json", "A", "--latitude-only"]) == 7
    assert seen == [[sub, "--out", "x.json", "A", "--latitude-only"]]


def test_the_commands_are_listed_in_the_drivers_own_help(capsys):
    with pytest.raises(SystemExit) as stop:
        s.main(["--help"])
    assert stop.value.code == 0
    out = capsys.readouterr().out
    for word in ("row-census", "row-compare", "row-probe-log", "swap-dll", "swap-dll-back"):
        assert word in out


def test_the_real_entry_point_is_reached_through_the_dispatcher(tmp_path):
    dispatcher = str(ROOT / "harness" / "civ4-test")
    # compare of two files that are not there: row_census's own answer (unreadable, 2), not the dispatcher's "unknown command"
    done = subprocess.run([dispatcher, "spike", "row-compare", str(tmp_path / "a.json"), str(tmp_path / "b.json")],
                          capture_output=True, text=True)
    assert done.returncode == 2 and "unknown spike command" not in done.stderr
    done = subprocess.run([dispatcher, "spike", "row-census", "--help"], capture_output=True, text=True)
    assert done.returncode == 0 and "--rows-per-request" in done.stdout
    done = subprocess.run([dispatcher, "spike", "row-probe-log", "--help"], capture_output=True, text=True)
    assert done.returncode == 0 and "--out" in done.stdout


def test_the_dispatcher_help_lists_the_new_commands():
    done = subprocess.run([str(ROOT / "harness" / "civ4-test"), "help"], capture_output=True, text=True)
    for word in ("swap-dll", "swap-dll-back", "row-census", "row-compare", "row-probe-log", "profile apply", "--run-dir",
                 "--map-script"):
        assert word in done.stdout
    for gone in ("--pdb-map", "--module-ini", "install-session", "verify-session"):
        assert gone not in done.stdout


# ---- Repl.request: the public way to ask a read with another timeout or an in-game budget

class Seen:
    def __init__(self):
        self.argv = None
        self.kw = None

    def __call__(self, argv, **kw):
        self.argv, self.kw = argv, kw
        return subprocess.CompletedProcess(argv, 0, "out", "err")


def test_request_passes_timeout_and_budget_and_never_asks_for_write_mode(monkeypatch):
    seen = Seen()
    monkeypatch.setattr(capture.subprocess, "run", seen)
    repl = repl_client.Repl(pathlib.Path("/x/civ4dbg.py"), pathlib.Path("/x/exchange"), timeout=30.0)
    assert repl.request("print(1)", timeout=60.0, budget=8.0) == (0, "out", "err")
    argv = seen.argv
    assert "--write" not in argv and argv[-2:] == ["-c", "print(1)"]
    assert argv[argv.index("--timeout") + 1] == "60.0" and argv[argv.index("--budget") + 1] == "8.0"
    assert seen.kw["timeout"] == 90.0  # the outer limit follows the request's own timeout, not the client's shorter default


def test_request_no_budget_passes_the_flag_with_write_and_needs_both_an_explicit_timeout_and_write(monkeypatch):
    seen = Seen()
    monkeypatch.setattr(capture.subprocess, "run", seen)
    repl = repl_client.Repl(pathlib.Path("/x/civ4dbg.py"), pathlib.Path("/x/exchange"), timeout=30.0)
    repl.request("print(1)", write=True, timeout=900.0, no_budget=True)
    assert "--no-budget" in seen.argv and "--write" in seen.argv and "--budget" not in seen.argv
    assert seen.argv[seen.argv.index("--timeout") + 1] == "900.0" and seen.kw["timeout"] == 930.0
    for kw in ({"timeout": 900.0}, {"write": True}, {"write": True, "timeout": 9.0, "budget": 2.0}):
        with pytest.raises(ValueError):
            repl.request("print(1)", no_budget=True, **kw)
    repl.request("print(3)", write=True, timeout=5.0)
    assert "--no-budget" not in seen.argv   # off unless asked


def test_request_defaults_to_the_clients_timeout_and_civ4dbgs_own_budget(monkeypatch):
    seen = Seen()
    monkeypatch.setattr(capture.subprocess, "run", seen)
    repl = repl_client.Repl(pathlib.Path("/x/civ4dbg.py"), pathlib.Path("/x/exchange"), timeout=30.0)
    repl.request("print(2)")
    assert "--budget" not in seen.argv and seen.argv[seen.argv.index("--timeout") + 1] == "30.0"
    assert seen.kw["timeout"] == 60.0
    repl.status()  # the other requests keep their limit
    assert seen.kw["timeout"] == 60.0


def test_request_passes_write_only_when_asked_and_keeps_the_timeout(monkeypatch):
    seen = Seen()
    monkeypatch.setattr(capture.subprocess, "run", seen)
    repl = repl_client.Repl(pathlib.Path("/x/civ4dbg.py"), pathlib.Path("/x/exchange"), timeout=30.0)
    repl.request("print(5)", write=True)
    assert seen.argv.count("--write") == 1 and seen.argv[-2:] == ["-c", "print(5)"]
    assert seen.argv[seen.argv.index("--timeout") + 1] == "30.0"
    repl.request("print(6)")
    assert "--write" not in seen.argv


def test_a_request_that_does_not_return_is_reported_as_exit_3(monkeypatch):
    def hang(argv, **kw):
        raise subprocess.TimeoutExpired(argv, kw["timeout"])

    monkeypatch.setattr(capture.subprocess, "run", hang)
    repl = repl_client.Repl(pathlib.Path("/x/civ4dbg.py"), pathlib.Path("/x/exchange"))
    assert repl.request("print(3)", budget=2.0) == (3, "", "civ4dbg exec did not return")


def test_the_census_asks_through_the_public_method_only():
    calls = []

    class OnlyRequest:
        def request(self, code, *, timeout=None, budget=None):
            calls.append((code, timeout, budget))
            return 0, "", ""

    assert row_census._ask(OnlyRequest(), "print(4)", 12.0, 5.0) == (0, "", "")
    assert calls == [("print(4)", 12.0, 5.0)]
    assert "._run(" not in pathlib.Path(row_census.__file__).read_text()  # no call of the private name is left

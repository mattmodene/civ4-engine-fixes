"""harness/civ4-test: the bash dispatcher passes the tool's exit code through and refuses what it does not know."""

from __future__ import annotations

import os
import re
import subprocess

import pytest

import spike as s
from support import ROOT

DISPATCHER = ROOT / "harness" / "civ4-test"


def run(*args, env_extra=None):
    env = dict(os.environ)
    env.update(env_extra or {})
    return subprocess.run([str(DISPATCHER), *args], capture_output=True, text=True, env=env)


def test_help_lists_every_command_and_exits_zero():
    for argv in ((), ("help",), ("--help",)):
        done = run(*argv)
        assert done.returncode == 0
        for word in ("status", "profile apply", "profile status", "profile restore", "repl install", "spike make-save", "repl status",
                     "new-game", "fix001 provoke", "auto status|menu|quit", "auto load", "spike api-survey", "spike device-reset", "CIV4_TEST_WORK", "CIV4ML_MANAGER_BIN"):
            assert word in done.stdout
        for gone in ("install-session", "verify-session", "recover", "--no-shim"):
            assert gone not in done.stdout


def test_unknown_commands_and_missing_subcommands_are_usage_errors():
    # the bash dispatcher refuses these before any Python runs, so no game check is reached
    assert run("nope").returncode == 2
    assert run("spike").returncode == 2
    assert run("spike", "nope").returncode == 2
    assert run("repl").returncode == 2
    assert run("repl", "nope").returncode == 2
    assert run("session").returncode == 2
    assert run("profile").returncode == 2
    assert run("profile", "nope").returncode == 2
    assert run("recover").returncode == 2                 # the run marker went with the installer (CEF-007)
    assert run("spike", "install-session").returncode == 2
    assert run("fix001").returncode == 2
    assert run("fix001", "nope").returncode == 2
    assert run("auto").returncode == 2
    assert run("auto", "nope").returncode == 2
    assert run("map-census").returncode == 2
    assert run("map-census", "nope").returncode == 2
    assert run("replay").returncode == 2
    assert run("replay", "nope").returncode == 2


@pytest.mark.parametrize("argv", [("new-game", "--help"), ("fix001", "provoke", "--help"), ("auto", "status", "--help"), ("auto", "load", "--help"),
                                  ("spike", "api-survey", "--help"),
                                  ("spike", "device-reset", "--help"), ("spike", "make-save", "--help")])
def test_the_new_commands_reach_their_tools(argv):
    done = run(*argv)
    assert done.returncode == 0 and "usage:" in done.stdout, done.stderr


# One command per tool the dispatcher starts, by the tool's file. `--help` only: argparse answers and exits before any tool acts.
TOOL_COMMANDS = {
    "spike.py": ("status",),
    "profile_run.py": ("profile", "status"),
    "latitude_session.py": ("session", "latitude"),
    "new_game.py": ("new-game",),
    "map_census.py": ("map-census", "seed-check"),
    "auto.py": ("auto", "status"),
    "fix001/provoke.py": ("fix001", "provoke"),
    "launch_hold.py": ("launch-hold",),
    "pack_spikes.py": ("pack-spikes",),
    "watch_prompts.py": ("watch-prompts",),
    "pack_phase5.py": ("pack-phase5",),
    "replay.py": ("replay", "compare"),
}


def test_every_tool_the_dispatcher_starts_has_a_start_up_case():
    text = DISPATCHER.read_text(encoding="utf-8")
    started = set(re.findall(r'"\$here/([\w/]+\.py)"', text))
    assert started == set(TOOL_COMMANDS)   # spike.py is named once, as spike_tool


@pytest.mark.parametrize("argv", list(TOOL_COMMANDS.values()), ids=list(TOOL_COMMANDS))
def test_every_tool_starts_through_the_real_dispatcher(argv):
    # a fresh `python3 -I`, which does not add the script folder: an in-process import here would hide a tool that fails to add it
    done = run(*argv, "--help")
    assert done.returncode == 0 and "usage:" in done.stdout, done.stderr


def test_an_extra_word_after_status_is_a_usage_error_in_the_tool(capsys):
    with pytest.raises(SystemExit) as exc:      # in-process, on the fake table: the real command would read the host's
        s.main(["status", "extra"])
    assert exc.value.code == 2


def test_the_exit_code_of_the_tool_passes_through(tmp_path):
    # an offline verb (no game check anywhere on its way): the tool's own answers, here 2 for files that are not there, and 0 for --help
    bad = run("spike", "mapdiff", str(tmp_path / "a.json"), str(tmp_path / "b.json"))
    assert bad.returncode == 2 and "unreadable" in bad.stderr
    assert run("spike", "mapdump", "--help").returncode == 0
    assert run("spike", "run").returncode == 2   # the spike steps were deleted with the loader's spike target (2026-12-02)


def test_uninstall_dry_run_with_no_ledger_file_says_so(tmp_path, capsys):
    # in-process on the fake table: the same command through the dispatcher would run the tool's game check against the host's table
    assert s.main(["uninstall", "--dry-run", "--work-dir", str(tmp_path / "work"), "--ledger", str(tmp_path / "absent.json")]) == s.EXIT_OK
    assert "nothing to uninstall" in capsys.readouterr().out


def test_a_missing_checkout_is_named_in_the_error(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("CIV4ML_REPO", "")
    monkeypatch.setenv("CIV4DBG_REPO", "")                   # no civ4-debug-tools checkout: `repl install` names what is missing
    monkeypatch.setenv("CIV4_HARNESS_INI", str(tmp_path / "absent.ini"))
    try:
        rc = s.main(["repl", "install", "--dry-run", "--work-dir", str(tmp_path / "work"), "--mod-root", str(tmp_path / "mod")])
    except SystemExit as exc:
        rc = exc.code
    out = capsys.readouterr()
    assert rc not in (0, None) and out.out + out.err    # it stops, and says why

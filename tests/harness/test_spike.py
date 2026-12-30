"""`civ4-test spike`, the dispatcher of the harness's own commands (`harness/spike.py`): `uninstall --ledger` over a run's own placement
ledger, `status`, and the usage. The install of the loader and the modules is civ4ml-manager's (CEF-007), so no command here installs
anything; what the commands do lives in their own modules and is tested beside them (test_placement.py, test_repl_client.py,
test_capture.py, test_markers.py, test_saves.py, test_probe_size.py, test_save_runs.py, test_swap_dll.py).

Standard library + pytest. Nothing launches the game, signals a process, or touches a real game folder, prefix or mod.
"""

from __future__ import annotations

import hashlib
import pathlib
import subprocess

import placement
import spike as s  # noqa: E402
from support import ROOT  # noqa: E402

DISPATCHER = ROOT / "harness" / "civ4-test"
REPL_OK = ("mod dir:         /m\ninstalled:       yes (init.xml hook line: True; AgentRepl.py present: True)\n"
           "exchange dir:    /m/UserSettings/AgentRepl\nexchange safe:   yes\nENABLE:          True\n"
           "ENABLE_WRITE:    True\ngame running:    False\nheartbeat:       none\n")


def placed(tmp_path: pathlib.Path) -> tuple[pathlib.Path, pathlib.Path]:
    """A mod folder holding a probe map script a run placed, and the run's placement ledger (written by `placement.install`)."""
    maps = tmp_path / "mod" / "PrivateMaps"
    maps.mkdir(parents=True)
    src = tmp_path / "src" / "Probe.py"
    src.parent.mkdir()
    src.write_bytes(b"# probe")
    ledger = tmp_path / "work" / "probe-ledger.json"
    placement.install([(hashlib.sha256(b"# probe").hexdigest(), src, "Probe.py")], maps, ledger, "test", lambda _m: None)
    return maps, ledger


def test_uninstall_removes_what_a_placement_ledger_lists(tmp_path, monkeypatch, capsys):
    maps, ledger = placed(tmp_path)
    work = ["--work-dir", str(tmp_path / "work"), "--ledger", str(ledger)]
    monkeypatch.setattr(s, "game_running", lambda: False)
    assert s.main(["uninstall", *work, "--dry-run"]) == s.EXIT_OK
    assert "Probe.py" in capsys.readouterr().out and (maps / "Probe.py").exists() and ledger.exists()
    monkeypatch.setattr(s, "game_running", lambda: True)
    assert s.main(["uninstall", *work]) == s.EXIT_RUNNING and (maps / "Probe.py").exists()
    monkeypatch.setattr(s, "game_running", lambda: False)
    assert s.main(["uninstall", *work]) == s.EXIT_OK
    assert not (maps / "Probe.py").exists() and not ledger.exists()


def test_uninstall_leaves_a_file_that_changed_since_and_keeps_the_ledger(tmp_path, monkeypatch):
    maps, ledger = placed(tmp_path)
    (maps / "Probe.py").write_bytes(b"replaced by someone")
    monkeypatch.setattr(s, "game_running", lambda: False)
    assert s.main(["uninstall", "--work-dir", str(tmp_path / "work"), "--ledger", str(ledger)]) != s.EXIT_OK
    assert (maps / "Probe.py").read_bytes() == b"replaced by someone" and ledger.exists()


def test_uninstall_with_no_ledger_file_does_nothing(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(s, "game_running", lambda: pytest_fail("no game check is needed when there is nothing to remove"))
    assert s.main(["uninstall", "--work-dir", str(tmp_path / "work"), "--ledger", str(tmp_path / "absent.json")]) == s.EXIT_OK
    assert "nothing to uninstall" in capsys.readouterr().out


def pytest_fail(why):
    def boom():
        raise AssertionError(why)
    return boom


def test_uninstall_needs_a_ledger_named_and_reads_no_default_one(tmp_path, capsys):
    """There is no install ledger of the harness any more: the command takes the run's own ledger and nothing else."""
    try:
        s.main(["uninstall", "--work-dir", str(tmp_path / "work")])
    except SystemExit as exc:
        assert exc.code == 2
    else:
        raise AssertionError("uninstall without --ledger must be a usage error")
    capsys.readouterr()


def test_status_reports_the_run_lock_and_reads_no_install_ledger(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(s.repl_client, "repl_status_text", lambda a: REPL_OK)
    assert s.main(["status", "--work-dir", str(tmp_path / "work")]) == s.EXIT_OK
    out = capsys.readouterr().out
    assert "run lock: none" in out and "ledger" not in out.split("run lock:")[0]


def test_the_removed_install_commands_are_gone():
    parser = s.build_parser()
    for gone in ("install-session", "verify-session", "recover", "run"):
        assert gone not in parser._subparsers._group_actions[0].choices    # noqa: SLF001 - argparse has no public listing


def test_dispatcher_spike_usage():
    assert subprocess.run([str(DISPATCHER), "spike"], capture_output=True, text=True).returncode == 2
    assert subprocess.run([str(DISPATCHER), "spike", "bogus"], capture_output=True, text=True).returncode == 2

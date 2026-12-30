"""A FIX-001 phase that finds AgentRepl write mode (ENABLE_WRITE) off stops at its start, before anything is applied, installed or
launched (CEF-005 item 13; the other commands are in ../test_write_mode_stop.py). Over fakes: no game."""
import session_driver as d

from test_session_driver import STATUS_CLEAN, fake_run

STATUS_OFF = STATUS_CLEAN.replace("ENABLE_WRITE:    True", "ENABLE_WRITE:    False")


def test_preflight_names_write_mode_and_a_real_run_starts_nothing(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(d, "RUN", tmp_path / "runs")
    calls = []
    assert d.main(["C0", "--dry-run"], run=fake_run(STATUS_OFF)) == 4
    assert "ENABLE_WRITE" in capsys.readouterr().out
    assert d.main(["C0"], run=fake_run(STATUS_OFF, calls=calls)) == 4
    assert "ENABLE_WRITE" in capsys.readouterr().err
    assert not (tmp_path / "runs").exists()          # no run folder was made
    assert not any("profile" in c for c in calls)    # and no profile apply was reached


def test_preflight_is_clean_with_write_mode_on():
    assert d.preflight_live({"install": []}, fake_run(STATUS_CLEAN)) == []

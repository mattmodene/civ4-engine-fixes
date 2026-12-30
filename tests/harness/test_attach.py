"""`civ4-test attach` (CEF-005 item 19): the go-ahead of a game a developer launched with the automation module enabled.

The game here is a real separate process that merely sleeps (the detector is pointed at its pid), the game folder a throwaway fake Steam
tree. The command decides from four observed facts (the game's pid, the loader's session header, the module's init line, `enabled=true` in
civ4ml.ini), records them with `started-by=user`, and touches nothing else: it starts, stops, signals and debugs nothing, and the tests fail
if it tries (the process-control calls are replaced by ones that raise, and the source is scanned). Nothing touches a real game folder.
"""

from __future__ import annotations

import json
import os
import pathlib
import re
import subprocess
import sys
import time
import types

import pytest
from fake_proc import BOOT_EPOCH

import attach as at  # noqa: E402
import launch as L  # noqa: E402
import run_lock as rl  # noqa: E402
import spike as s  # noqa: E402
from fake_steam import layout  # noqa: E402
from test_run_lock import DISPATCHER  # noqa: F401

LOG = "civ4ml-version-20261208T010101Z-0000000007.log"
HEADER = ("seq=0000000003 2026-12-08T01:01:01.015Z tid=340 INFO version header: loader version=0.1.0 sdk_abi=1 sdk_abi_minor=0 "
          "core_abi=1\n")
INIT = "seq=0000000041 2026-12-08T01:01:02.215Z tid=340 INFO core mod: level=info module=automation automation: menu pump on (AgentRepl.onMenuTick, at most four calls a second)\n"
INI = "[automation]\nenabled=true\n"


class Game:
    """A real separate process standing in for the running game."""

    def __init__(self) -> None:
        self.proc = subprocess.Popen([sys.executable, "-I", "-c", "import sys; sys.stdin.read()"], stdin=subprocess.PIPE)
        self.start = str(int((time.time() - BOOT_EPOCH) * os.sysconf("SC_CLK_TCK")))   # in ticks since the fake machine's boot

    def alive(self) -> bool:
        return self.proc.poll() is None

    def stop(self) -> None:
        self.proc.stdin.close()
        self.proc.wait(timeout=10)


def show(fake_proc, *games: Game) -> None:
    """The table lists each game with the start time it has on the fake machine's clock."""
    for game in games:
        fake_proc.running(game.proc.pid, start=game.start)


@pytest.fixture
def world(tmp_path, fake_proc):
    """The fake Steam tree, a civ4ml/ folder with a session log, a module init line and an enabled ini, and a 'game' that the detector reports."""
    exe, _proton, _compat, _ini, _mod = layout(tmp_path)
    g = exe.parent
    (g / "civ4ml").mkdir(exist_ok=True)
    game = Game()
    show(fake_proc, game)
    (g / "civ4ml" / LOG).write_text(HEADER + INIT)    # written after the game process started
    (g / "civ4ml" / "civ4ml.ini").write_text(INI)
    argv = ["attach", "--exe", str(exe), "--steam-root", str(tmp_path), "--work-dir", str(tmp_path / "run")]   # no Proton option: attach takes none
    yield types.SimpleNamespace(g=g, game=game, argv=argv, run=tmp_path / "run", tmp=tmp_path)
    if game.alive():
        game.stop()


def tree(g: pathlib.Path) -> dict[str, bytes]:
    return {p.relative_to(g).as_posix(): p.read_bytes() for p in sorted(g.rglob("*")) if p.is_file()}


def test_a_developer_launched_game_with_all_four_facts_is_attached_and_recorded(world, capsys):
    before = tree(world.g)
    assert s.main(world.argv) == s.EXIT_OK
    out = capsys.readouterr().out
    assert "started-by=user" in out and "go-ahead=user-launch" in out
    rec = json.loads((world.run / at.RECORD_NAME).read_text())
    assert rec["started-by"] == "user" and rec["go-ahead"] == "user-launch" and rec["game_dir"] == str(world.g)
    ev = rec["evidence"]
    assert ev["game"]["pid"] == world.game.proc.pid and ev["game"]["pid_start"] == rl.pid_start(world.game.proc.pid)
    assert ev["session_header"]["line"] == HEADER.rstrip("\n") and ev["session_header"]["sdk_abi"] == "1.0" and ev["session_header"]["log"] == LOG
    assert ev["module_init"]["line"] == INIT.rstrip("\n")
    assert ev["civ4ml_ini"]["enabled"] == "true" and ev["civ4ml_ini"]["path"] == "civ4ml/civ4ml.ini"
    assert tree(world.g) == before                                   # the game folder is exactly as the developer left it
    assert world.game.alive()                                        # and the game is untouched
    assert not (world.g / "civ4ml" / "ENABLE").exists() and not (world.g / "civ4ml" / "ENABLE_WRITE").exists()


def test_a_dry_run_records_nothing(world, capsys):
    assert s.main([*world.argv, "--dry-run"]) == s.EXIT_OK
    assert "DRY RUN" in capsys.readouterr().out and not world.run.exists()


def test_status_shows_the_attach_record(world, capsys):
    assert s.main(world.argv) == s.EXIT_OK
    capsys.readouterr()
    assert s.main(["status", "--work-dir", str(world.run)]) == s.EXIT_OK
    assert "attach record:" in capsys.readouterr().out


def test_a_second_attach_in_the_same_run_folder_is_refused_and_keeps_the_first(world, capsys):
    assert s.main(world.argv) == s.EXIT_OK
    first = (world.run / at.RECORD_NAME).read_bytes()
    capsys.readouterr()
    assert s.main(world.argv) == s.EXIT_REFUSED and "running game of pid" in capsys.readouterr().err
    assert (world.run / at.RECORD_NAME).read_bytes() == first
    assert not (world.run / at.ROLLOVER_DIR).exists()               # the same game never opens a second record


# ------------------------------------------------------------------------------------------------ every missing fact is no go-ahead

def refused(world, capsys, *words: str) -> str:
    capsys.readouterr()
    assert s.main(world.argv) == s.EXIT_REFUSED
    err = capsys.readouterr().err
    assert "NO GO-AHEAD" in err and "Nothing was recorded" in err and all(w in err for w in words), err
    assert not (world.run / at.RECORD_NAME).exists()
    return err


@pytest.mark.parametrize("state", ["absent", "lingering", "unreadable", "two"])
def test_no_single_running_game_is_no_go_ahead(world, capsys, fake_proc, state):
    fake_proc.absent()                                  # the world's one game is gone from the table
    if state == "lingering":
        fake_proc.lingering()                           # only a launcher names the exe
    elif state == "unreadable":
        fake_proc.unreadable()                          # the detector fails closed: running, with no pid to name
    elif state == "two":
        fake_proc.running(101, 102)
    refused(world, capsys, "game process")


def test_a_running_game_reads_as_running_on_the_fake_table_whatever_the_host_is_doing(world, capsys):
    """The four states of the table, on the one command: running is the only one that is a go-ahead (and only with the other three facts)."""
    assert s.main(world.argv) == s.EXIT_OK and "started-by=user" in capsys.readouterr().out


def test_a_pid_whose_start_time_cannot_be_read_is_no_go_ahead(world, capsys, fake_proc):
    (fake_proc.root / str(world.game.proc.pid) / "stat").write_text("")
    refused(world, capsys, "game process", "start time")


def test_no_session_log_is_no_go_ahead(world, capsys):
    (world.g / "civ4ml" / LOG).unlink()
    refused(world, capsys, "session header", "no session log")


def test_a_log_without_the_loader_header_is_no_go_ahead(world, capsys):
    (world.g / "civ4ml" / LOG).write_text(INIT)
    refused(world, capsys, "session header", "header: loader")


def test_a_log_older_than_the_running_game_is_an_earlier_games_and_no_go_ahead(world, capsys):
    started = rl.pid_start_epoch(world.game.proc.pid)
    os.utime(world.g / "civ4ml" / LOG, (started - 600, started - 600))
    refused(world, capsys, "earlier game")


def test_a_log_with_no_module_init_line_is_no_go_ahead(world, capsys):
    (world.g / "civ4ml" / LOG).write_text(HEADER + "seq=0000000041 2026-12-08T01:01:02.215Z tid=340 INFO core mod: level=info module=minimap x\n")
    refused(world, capsys, "module init line")


def test_an_init_line_of_another_module_does_not_count(world, capsys):
    (world.g / "civ4ml" / LOG).write_text(HEADER + INIT.replace("module=automation", "module=automations"))
    refused(world, capsys, "module init line")


@pytest.mark.parametrize("ini", [None, "", "[automation]\nenabled=false\n", "[automation]\nsome_key=true\n", "[minimap]\nenabled=true\n",
                                 "[automation]\nenabled=true\nenabled=false\n", "enabled=true\n", "[automation]\nenabled=yes\n"])
def test_a_module_that_civ4ml_ini_does_not_enable_is_no_go_ahead(world, capsys, ini):
    path = world.g / "civ4ml" / "civ4ml.ini"
    path.unlink()
    if ini is not None:
        path.write_text(ini)
    refused(world, capsys, "civ4ml.ini")


def test_every_missing_fact_is_named_together(world, capsys, fake_proc):
    fake_proc.absent()
    (world.g / "civ4ml" / LOG).unlink()
    (world.g / "civ4ml" / "civ4ml.ini").unlink()
    refused(world, capsys, "game process", "session header", "civ4ml.ini")


def test_an_enabled_module_in_a_game_that_is_not_running_is_no_go_ahead(world, capsys, fake_proc):
    world.game.stop()
    fake_proc.absent()                                  # the game has exited: nothing names the exe
    refused(world, capsys, "game process")


# ------------------------------------------------------------------------------------------------ it never touches the game

def test_attach_starts_stops_signals_and_debugs_nothing(world, monkeypatch):
    def boom(*_a, **_k):
        raise AssertionError("attach tried to start, stop or signal a process")

    for owner, names in ((os, ("kill", "killpg", "system", "execv", "execve", "fork", "forkpty", "posix_spawn", "spawnv")),
                         (subprocess, ("Popen", "run", "call", "check_call", "check_output"))):
        for name in names:
            if hasattr(owner, name):
                monkeypatch.setattr(owner, name, boom)
    before = tree(world.g)
    assert s.main(world.argv) == s.EXIT_OK and world.game.alive() and tree(world.g) == before


def test_the_attach_module_names_no_way_to_start_stop_signal_or_debug_a_process():
    source = pathlib.Path(at.__file__).read_text()
    code = "\n".join(ln for ln in source.splitlines() if not ln.lstrip().startswith("#"))
    code = re.sub(r'""".*?"""', "", code, flags=re.S)
    assert not re.search(r"\b(subprocess|signal|ptrace|winedbg|gdb|os\.kill|os\.killpg|Popen|os\.system|os\.exec|os\.spawn|pexpect)\b", code)


def test_the_dispatcher_routes_attach_to_the_tool(tmp_path):
    # The real command would read the host's process table, which no subprocess may (conftest refuses it): the routing is shown through
    # the tool's own --help, and the command's refusals and go-ahead are the in-process tests above, on the fake table.
    done = subprocess.run([str(DISPATCHER), "attach", "--help"], capture_output=True, text=True)
    assert done.returncode == 0 and "--dry-run" in done.stdout and "--steam-root" in done.stdout


def test_the_record_itself_is_an_exclusive_create_that_never_replaces(world):
    evidence = at.collect_evidence(world.g)
    path = at.record(world.g, world.run, evidence)
    first = path.read_bytes()
    with pytest.raises(FileExistsError):
        at.record(world.g, world.run, evidence)
    assert path.read_bytes() == first


# ------------------------------------------------------------------------------------------------ a harness run owns the folder

def put_lock(world, run_dir="/someone/elses/run"):
    """A profile run's lock in the harness run root (the conftest points the work folder at a throwaway one)."""
    import profile_run as pr
    root = pr.run_root()
    rl.acquire(root, "20261213-120000-abcd", pathlib.Path(run_dir))
    return rl.lock_path(root)


def test_attach_refuses_while_a_harness_run_holds_the_run_lock(world, capsys):
    lock = put_lock(world)
    before = tree(world.g)
    capsys.readouterr()
    assert s.main(world.argv) == s.EXIT_REFUSED
    err = capsys.readouterr().err
    assert "harness-run-active" in err and "/someone/elses/run" in err and "developer" in err
    assert not (world.run / at.RECORD_NAME).exists() and tree(world.g) == before and lock.exists()


def test_a_dry_run_attach_refuses_during_a_harness_run_too(world, capsys):
    put_lock(world)
    capsys.readouterr()
    assert s.main([*world.argv, "--dry-run"]) == s.EXIT_REFUSED and "harness-run-active" in capsys.readouterr().err


def test_a_lock_that_is_not_in_our_form_still_blocks_attach(world, capsys):
    import profile_run as pr
    root = pr.run_root()
    root.mkdir(parents=True, exist_ok=True)
    rl.lock_path(root).write_text("anything\n")
    capsys.readouterr()
    assert s.main(world.argv) == s.EXIT_REFUSED and "harness-run-active" in capsys.readouterr().err


def test_a_marker_in_the_game_folder_is_not_read_any_more(world):
    (world.g / "civ4ml" / "harness-run.lock").write_text("left by an old build\n")   # the manager's business now, not attach's
    assert s.main(world.argv) == s.EXIT_OK


# ------------------------------------------------------------------------------------------------ no launch resolution

def test_attach_resolves_no_launch_and_needs_no_proton(world, monkeypatch):
    def boom(*_a, **_k):
        raise AssertionError("attach resolved a launch (Proton, runtime, compatdata)")

    monkeypatch.setattr(L, "resolve_launch", boom)
    monkeypatch.setattr(L, "resolve_proton", boom)
    assert "--proton" not in world.argv and "--compatdata" not in world.argv
    assert s.main(world.argv) == s.EXIT_OK


def test_attach_still_refuses_an_exe_that_is_not_the_games(world, capsys, tmp_path):
    other = tmp_path / "elsewhere" / "Civ4BeyondSword.exe"
    other.parent.mkdir()
    other.write_bytes(b"")
    argv = [*world.argv[:2], str(other), *world.argv[3:]]
    capsys.readouterr()
    assert s.main(argv) != s.EXIT_OK and not (world.run / at.RECORD_NAME).exists()


# ------------------------------------------------------------------------------------------------ civ4ml.ini as the loader reads it

@pytest.mark.parametrize("ini", [
    "[automation]\nenabled=true\nenabled=true\n",                       # the same value again is one setting (configparser: duplicate)
    "[Automation]\nEnabled = true\n",                                    # names without regard to case (configparser: other section)
    "\xef\xbb\xbf[automation]\nenabled=true\n",                           # a UTF-8 BOM is skipped (configparser: bad first section)
    "[automation]\r\n  enabled = true  \r\n",                              # CRLF and blanks around the key and value
    "# a comment\n[automation]\nenabled=true\n[automation]\nsome_key=true\n",   # a section named twice is one section
    "[automation]\nenabled=true\n# " + "x" * 1100 + "\n",                  # no line limit (HOST-004 item 3)
    "[automation]\nenabled=true\n" + "#" * 17000,                          # no size limit (the 16 KiB `too-big` is withdrawn)
])
def test_civ4ml_ini_forms_the_loader_accepts_are_accepted(world, ini):
    (world.g / "civ4ml" / "civ4ml.ini").write_bytes(ini.encode("latin-1"))
    assert s.main(world.argv) == s.EXIT_OK


@pytest.mark.parametrize("ini, word", [
    ("[automation]\nenabled: true\n", "syntax-error"),                    # `:` is no separator (configparser accepts it)
    ("; note\n[automation]\nenabled=true\n", "syntax-error"),            # `;` is no comment (configparser accepts it)
    ("[automation]\nenabled=true ; x\n", "bad-module-enabled"),           # no inline comment: the value is `true ; x`
    ("[automation]\nenabled=true\n continued\n", "syntax-error"),        # no continuation line
    ("[automation]\nenabled=TRUE\n", "bad-module-enabled"),               # the value is exactly `true`
    ("[automation]\nenabled=true\n[Automation]\nenabled=false\n", "conflicting-module-enabled"),
    ("\x00[automation]\nenabled=true\n", "unsupported-encoding"),
])
def test_civ4ml_ini_forms_the_loader_rejects_are_refused(world, capsys, ini, word):
    (world.g / "civ4ml" / "civ4ml.ini").write_bytes(ini.encode("latin-1"))
    refused(world, capsys, "civ4ml.ini", word)


# ------------------------------------------------------------------------------------------------ one record per game (owner, 2026-12-08)

def next_game(world, fake_proc):
    """The first game exits and the developer launches another: a new process (new pid), a session log written after it started."""
    first_pid = world.game.proc.pid
    world.game.stop()
    world.game = Game()
    fake_proc.absent()
    show(fake_proc, world.game)
    (world.g / "civ4ml" / LOG).write_text(HEADER + INIT)
    os.utime(world.g / "civ4ml" / LOG)
    return first_pid


def records_of(world) -> list[pathlib.Path]:
    return at.record_files(world.run)


def test_the_next_game_after_the_first_ended_gets_its_own_record_and_the_history_is_kept(world, capsys, fake_proc):
    assert s.main(world.argv) == s.EXIT_OK
    first = (world.run / at.RECORD_NAME).read_bytes()
    first_pid = next_game(world, fake_proc)
    capsys.readouterr()
    assert s.main(world.argv) == s.EXIT_OK
    out = capsys.readouterr().out
    files = records_of(world)
    assert len(files) == 2 and files[0] == world.run / at.RECORD_NAME and (world.run / at.RECORD_NAME).read_bytes() == first   # history untouched
    new = files[1]
    pid, start = world.game.proc.pid, rl.pid_start(world.game.proc.pid)
    assert new.parent.parent == world.run / at.ROLLOVER_DIR and new.parent.name == f"{time.strftime('%Y%m%d')}-pid{pid}-{start}"
    assert str(new) in out and "1 earlier record(s) kept" in out                      # the new record's path is printed
    body = json.loads(new.read_text())
    assert body["evidence"]["game"]["pid"] == pid != first_pid and body["go-ahead"] == "user-launch"
    assert at.live_record(world.run) == new and at.latest_record(world.run) == new


def test_a_third_game_rolls_over_again_and_status_names_the_latest(world, capsys, fake_proc):
    for _ in range(2):
        assert s.main(world.argv) == s.EXIT_OK
        next_game(world, fake_proc)
    assert s.main(world.argv) == s.EXIT_OK
    assert len(records_of(world)) == 3
    capsys.readouterr()
    assert s.main(["status", "--work-dir", str(world.run)]) == s.EXIT_OK
    out = capsys.readouterr().out
    assert "attach record:" in out and "that game is running" in out and "3 record(s)" in out and str(at.latest_record(world.run)) in out


def test_a_dry_run_after_a_game_ended_records_nothing(world, capsys, fake_proc):
    assert s.main(world.argv) == s.EXIT_OK
    next_game(world, fake_proc)
    capsys.readouterr()
    assert s.main([*world.argv, "--dry-run"]) == s.EXIT_OK and "DRY RUN" in capsys.readouterr().out
    assert len(records_of(world)) == 1


def test_while_the_recorded_game_still_runs_a_new_attach_is_refused_and_nothing_is_added(world, capsys):
    assert s.main(world.argv) == s.EXIT_OK
    capsys.readouterr()
    assert s.main(world.argv) == s.EXIT_REFUSED
    err = capsys.readouterr().err
    assert "already records an attach for the running game" in err and "Nothing was recorded" in err
    assert len(records_of(world)) == 1 and world.game.alive()


def test_a_second_game_running_alongside_the_recorded_one_is_refused(world, capsys, fake_proc):
    assert s.main(world.argv) == s.EXIT_OK
    other = Game()
    try:
        show(fake_proc, world.game, other)
        capsys.readouterr()
        assert s.main(world.argv) == s.EXIT_REFUSED
        assert len(records_of(world)) == 1
    finally:
        other.stop()


def test_two_games_after_the_first_ended_is_no_go_ahead_and_opens_no_folder(world, capsys, fake_proc):
    assert s.main(world.argv) == s.EXIT_OK
    world.game.stop()
    a, b = Game(), Game()
    try:
        fake_proc.absent()
        show(fake_proc, a, b)
        capsys.readouterr()
        assert s.main(world.argv) == s.EXIT_REFUSED and "game process" in capsys.readouterr().err
        assert len(records_of(world)) == 1 and not (world.run / at.ROLLOVER_DIR).exists()
    finally:
        a.stop()
        b.stop()


@pytest.mark.parametrize("what", ["no-log", "no-init", "ini-off"])
def test_missing_evidence_for_the_next_game_is_no_go_ahead_and_opens_no_folder(world, capsys, fake_proc, what):
    assert s.main(world.argv) == s.EXIT_OK
    next_game(world, fake_proc)
    if what == "no-log":
        (world.g / "civ4ml" / LOG).rename(world.g / "civ4ml" / "not-a-log.txt")
    elif what == "no-init":
        (world.g / "civ4ml" / LOG).write_text(HEADER)
    else:
        (world.g / "civ4ml" / "civ4ml.ini").write_text("[automation]\nenabled=false\n")
    capsys.readouterr()
    assert s.main(world.argv) == s.EXIT_REFUSED
    err = capsys.readouterr().err
    assert "NO GO-AHEAD" in err and "Nothing was recorded" in err
    assert len(records_of(world)) == 1 and not (world.run / at.ROLLOVER_DIR).exists()


def test_the_old_games_log_is_not_evidence_for_the_next_game(world, capsys, fake_proc):
    assert s.main(world.argv) == s.EXIT_OK
    world.game.stop()
    old = time.time() - 3600
    os.utime(world.g / "civ4ml" / LOG, (old, old))
    world.game = Game()
    fake_proc.absent()
    show(fake_proc, world.game)
    capsys.readouterr()
    assert s.main(world.argv) == s.EXIT_REFUSED and "earlier game" in capsys.readouterr().err
    assert len(records_of(world)) == 1


def test_a_reused_pid_with_another_start_time_is_a_new_game(world, capsys):
    """The record names this very pid, but with a start time the process does not have: that game ended and the pid was reused."""
    assert s.main(world.argv) == s.EXIT_OK
    path = world.run / at.RECORD_NAME
    body = json.loads(path.read_text())
    body["evidence"]["game"]["pid_start"] = str(int(body["evidence"]["game"]["pid_start"]) + 12345)
    path.write_text(json.dumps(body))
    assert at.game_liveness(at.read_record(world.run)) == "ended"
    capsys.readouterr()
    assert s.main(world.argv) == s.EXIT_OK
    files = records_of(world)
    assert len(files) == 2 and json.loads(files[1].read_text())["evidence"]["game"]["pid"] == body["evidence"]["game"]["pid"]
    assert json.loads(path.read_text()) == body                                         # the old record is exactly as it was


def test_the_same_pid_and_start_time_is_the_same_game(world):
    assert s.main(world.argv) == s.EXIT_OK
    assert at.game_liveness(at.read_record(world.run)) == "alive"


@pytest.mark.parametrize("bad", ["{", "[]", '{"go-ahead": "owner", "started-by": "agent"}'])
def test_a_root_record_that_is_not_ours_blocks_a_new_attach(world, capsys, bad):
    world.run.mkdir()
    (world.run / at.RECORD_NAME).write_text(bad)
    assert s.main(world.argv) == s.EXIT_REFUSED and "cannot be told" in capsys.readouterr().err
    assert records_of(world) == [world.run / at.RECORD_NAME] and (world.run / at.RECORD_NAME).read_text() == bad


@pytest.mark.parametrize("evidence", [None, {}, {"game": {}}, {"game": {"pid": "7", "pid_start": "1"}}, {"game": {"pid": 7, "pid_start": "x"}},
                                      {"game": {"pid": True, "pid_start": "1"}}])
def test_a_record_with_no_usable_pid_cannot_be_shown_to_have_ended(evidence):
    assert at.game_liveness({"evidence": evidence}) == "unknown"


def test_a_pid_that_exists_but_cannot_be_read_is_unknown_never_ended(world, monkeypatch):
    monkeypatch.setattr(rl, "pid_start", lambda pid: None)
    rec = {"evidence": {"game": {"pid": world.game.proc.pid, "pid_start": "1"}}}
    assert at.game_liveness(rec) == "unknown"                                          # /proc/<pid> is there, its stat is not readable
    rec["evidence"]["game"]["pid"] = 2 ** 22 + 99
    assert at.game_liveness(rec) == "ended"                                            # no such pid at all


def test_the_rollover_does_nothing_but_read_proc_and_write_the_record(world, monkeypatch, fake_proc):
    assert s.main(world.argv) == s.EXIT_OK
    next_game(world, fake_proc)

    def boom(*_a, **_k):
        raise AssertionError("a process-control call")
    for name in ("kill", "killpg"):
        monkeypatch.setattr(os, name, boom)
    monkeypatch.setattr(subprocess, "Popen", boom)
    before = tree(world.g)
    assert s.main(world.argv) == s.EXIT_OK and tree(world.g) == before

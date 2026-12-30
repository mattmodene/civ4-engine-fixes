"""Safety properties of the two-run replay over the fake manager and the synthetic engine (the rig of ``test_replay.py``): no write request
after a game stops being single-player, whatever was about to be written; the recovery command as it is printed, taken and run; a hung quit;
no EQUAL after a game that did not end cleanly; the player's files; and the version-1 digest file built a second time from the engine's
own state, following the record and not the harness."""

from __future__ import annotations

import hashlib
import json
import pathlib
import re
import shlex

import pytest
from fake_manager import answer
from test_map_tools import World
from test_profile_run import owner_status, world  # noqa: F401
from test_replay import INI, RUN_IDS, Saved, argv, exits_at_the_prompt, launches, recording, rig, script  # noqa: F401
from test_signal_hold import restores

import common
import hung_quit as HQ
import profile_run as pr
import replay
import run_lock
import signal_hold

PUSH = "print('pushed')\n"
SCRIPTS = {"turns": "turns 2\n", "exec-first": "exec push.py\nturns 2\n", "exec-between": "turns 1\nexec push.py\nexec push.py\nturns 1\n"}


def writes(rig) -> list[str]:
    return [code for code, write in rig.console.sent if write]


def flip_after(rig, monkeypatch, count: int, kind: str = "network") -> list[int]:
    """The game stops being single-player once ``count`` write requests have reached it; returns how many had when it did."""
    real, seen = rig.console._send, [0]

    def send(*extra, **k):
        out = real(*extra, **k)
        if "--write" in extra:
            seen[0] += 1
        if seen[0] >= count:
            rig.engine.kind[kind] = 1
        return out

    monkeypatch.setattr(rig.console, "_send", send)
    return seen


@pytest.mark.parametrize("control", [[], ["--control", "planted"], ["--control", "reload"]], ids=["plain", "planted", "reload"])
@pytest.mark.parametrize("name", sorted(SCRIPTS))
@pytest.mark.parametrize("kind", ["hotseat", "pbem", "network"])
def test_a_game_of_several_players_gets_no_write_from_any_script_or_control(rig, monkeypatch, kind, name, control):
    rig.engine.kind[kind] = 1
    (rig.tmp / "push.py").write_text(PUSH)
    rig.commands.write_text(SCRIPTS[name])
    exits_at_the_prompt(rig, monkeypatch)
    monkeypatch.setattr(HQ, "escalate", lambda *a, **k: pytest.fail("a quit that was never sent must not reach the signals"))
    script(rig, 1)
    assert replay.main(argv(rig, *control)) == 2
    assert writes(rig) == [] and len(launches(rig)) == 1 and not (rig.out / replay.VERDICT).exists()


# every write of the first pass or passes of one launch: autoplay, exec, the planted change (second launch), the reload, the quit
@pytest.mark.parametrize("name, control, count", [("exec-between", [], n) for n in range(1, 5)]
                         + [("exec-first", ["--control", "reload"], n) for n in range(1, 7)])
def test_nothing_is_written_after_the_game_stops_being_single_player(rig, monkeypatch, name, control, count):
    (rig.tmp / "push.py").write_text(PUSH)
    rig.commands.write_text(SCRIPTS[name])
    seen = flip_after(rig, monkeypatch, count)
    exits_at_the_prompt(rig, monkeypatch)
    script(rig, 2)   # held back at the last write of a pass, only the quit: the operator exits, and the next run's game is refused
    assert replay.main(argv(rig, *control)) == 2
    assert seen[0] == count and len(writes(rig)) == count and not (rig.out / replay.VERDICT).exists()


def test_a_heartbeat_that_is_not_fresh_does_not_open_the_menu(rig, monkeypatch):
    """The one write the main menu may get is the quit, and only on a status the game is writing now."""
    console = rig.console
    console.single_player_only, console.menu_write = True, "QUIT"
    monkeypatch.setattr(console, "status_fields", lambda: (3, {"context": "menu"}))
    monkeypatch.setattr(console, "kind", lambda: "unknown")
    assert "kind unknown" in console.write_refusal("QUIT")
    monkeypatch.setattr(console, "status_fields", lambda: (0, {"context": "menu"}))
    assert console.write_refusal("QUIT") is None and "main menu" in console.write_refusal("other")


# ------------------------------------------------------------------------------------------------ the recovery command

def printed_command(text: str) -> list[str]:
    line = next(ln for ln in reversed(text.splitlines()) if "civ4-test profile restore" in ln)
    return shlex.split(line[line.index("civ4-test profile restore"):].split("`")[0])


def test_the_printed_recovery_commands_restore_everything(rig, monkeypatch, capsys):
    """A game that stays up leaves the ini, the ``Saves`` backup and the profile as they are; the commands that are printed, run once the
    game has ended, take all three back."""
    rig.engine.drift = lambda engine: (rig.proc.running(999), signal_hold.active().note(2))
    script(rig, 1)
    assert replay.main(argv(rig)) == 3
    got = capsys.readouterr()
    words = printed_command(got.err)
    run = rig.out / "a"
    assert words == ["civ4-test", "profile", "restore", "--run-dir", str(run)] and run_lock.read_lock(rig.root)[0]
    holds = [f"civ4-test launch-hold --run-dir {run} --restore-saves", f"civ4-test launch-hold --run-dir {run} --restore-ini --yes"]
    assert all(command in got.out + got.err for command in holds) and rig.ini.read_bytes() != INI.encode()
    rig.proc.reset()
    rig.fake._write({**rig.fake._read(), "answers": []})
    rig.fake.add(owner_status())   # the ini's recovery asks where the ini is
    restores(rig)
    assert replay.LH.main(["--run-dir", str(run), "--restore-saves", "--yes"]) == 0
    assert replay.LH.main(shlex.split(holds[1])[2:]) == 0 and rig.ini.read_bytes() == INI.encode()
    assert pr.main(words[2:]) == 0
    assert (run / pr.RESTORED_FILE).is_file() and not run_lock.read_lock(rig.root)[0]
    assert [c[2] for c in rig.fake.calls if c[:2] == ["profile", "apply"] and "--yes" in c][-1] == "play"


def test_the_recovery_command_quotes_its_folder():
    folder = "/games/Civ 4 runs/replay/a"
    assert shlex.split(run_lock.restore_cmd(folder))[-1] == folder


def game_stays_up(rig, monkeypatch, case: str) -> str:
    """Arranges one way a replay ends with a game still up; returns the run whose recovery is then printed."""
    if case == "hung-quit":
        hung(monkeypatch, rig, exits=False)
    elif case == "up-after-the-run":
        real = replay.loader_logs.session_end

        def session_end(*a, **k):
            out = real(*a, **k)
            rig.proc.running(999)
            return out

        monkeypatch.setattr(replay.loader_logs, "session_end", session_end)
    else:   # a stop asked while a turn is played, the game not ending; "second-run" in the second launch
        def drift(engine):
            if case == "stop" or engine.launch == 2:
                rig.proc.running(999)
                signal_hold.active().note(2)

        rig.engine.drift = drift
    return "b" if case == "second-run" else "a"


@pytest.mark.parametrize("case", ["hung-quit", "up-after-the-run", "stop", "second-run"])
def test_the_last_printed_recovery_followed_word_for_word_ends_clean(rig, monkeypatch, capsys, case):
    """Every command of the message, in its order, each exit 0; then the ini is the player's, nothing is left open and the check is ok."""
    name = game_stays_up(rig, monkeypatch, case)
    before = rig.ini.read_bytes()
    script(rig, 2 if case == "second-run" else 1)
    assert replay.main(argv(rig)) == 3
    got = capsys.readouterr()
    said = [ln for ln in got.err.splitlines() if "profile restore" in ln][-1]
    steps = [shlex.split(c)[1:] for c in re.findall(r"`(civ4-test [^`]*)`", said)]
    run = rig.out / name
    assert [w[0] for w in steps] == ["launch-hold", "launch-hold", "profile"] and all(str(run) in w for w in steps)
    rig.proc.reset()
    rig.fake._write({**rig.fake._read(), "answers": []})
    applied = "test-" + RUN_IDS["ab".index(name)]
    rig.fake.add(answer("status-reported", patch={"stdout:installs.0.applied.name": applied}))   # the ini's recovery asks where the ini is
    restores(rig, applied)
    assert [{"launch-hold": replay.LH.main, "profile": pr.main}[w[0]](w[1:]) for w in steps] == [0, 0, 0]
    assert rig.ini.read_bytes() == before and json.loads((run / pr.RESTORE_CHECK_FILE).read_text())["ok"] is True
    assert (run / pr.RESTORED_FILE).is_file() and not run_lock.read_lock(rig.root)[0]


def test_a_later_replay_refused_for_the_lock_names_a_recovery_that_ends_clean(rig, monkeypatch, capsys):
    """Its one command, run while the ini and ``Saves`` are still open, refuses and names the whole list; that list ends the run."""
    game_stays_up(rig, monkeypatch, "stop")
    before = rig.ini.read_bytes()
    script(rig, 1)
    assert replay.main(argv(rig)) == 3
    rig.proc.reset()
    rig.engine.drift = None
    capsys.readouterr()
    rig.fake._write({**rig.fake._read(), "answers": []})
    rig.fake.add(owner_status())
    assert replay.main(argv(rig, "--out-dir", str(rig.out.parent / "later"))) != 0 and len(launches(rig)) == 1
    refusal = capsys.readouterr()
    command = printed_command(refusal.out + refusal.err)
    run = rig.out / "a"
    assert command[-1] == str(run)
    applied = answer("status-reported", patch={"stdout:installs.0.applied.name": "test-" + RUN_IDS[0]})
    rig.fake._write({**rig.fake._read(), "answers": []})
    rig.fake.add(applied, applied, applied)
    restores(rig)
    nexts = []
    while (code := pr.main(command[2:])) != 0:   # each refusal names the next command; after it, the same restore again
        said = capsys.readouterr().out
        assert code == pr.EXIT_REFUSED and not (run / pr.RESTORED_FILE).exists() and len(nexts) < 2
        nexts.append(shlex.split(re.search(r"NEXT: `(civ4-test [^`]*)`", said).group(1))[1:])
        assert replay.LH.main(nexts[-1][1:]) == 0
        capsys.readouterr()
    assert [w[-2] for w in nexts] == ["--restore-ini", "--restore-saves"]
    assert rig.ini.read_bytes() == before and not run_lock.read_lock(rig.root)[0]


# ------------------------------------------------------------------------------------------------ a hung quit

def hung(monkeypatch, rig, exits: bool):
    """A quit that hung and that the ladder refused: the operator is asked, and leaves the game up or exits it."""
    result = HQ.Result(outcome="refused", accepted=True, waited=120.0, refused="a winedbg is alive")
    monkeypatch.setattr(HQ, "quit_game", lambda *a, **k: HQ.QuitOutcome("operator", "the quit hung (a winedbg is alive)", result))

    def operator(*_a, **_k):
        if not exits:
            raise replay.L.RunError("the game is still running after the Exit Game block", common.EXIT_RUNNING)
        rig.log("seq=0000000009 10:09:00 tid=1 INFO core ledger: clean-exit marked=1\n")
        rig.proc.reset()

    monkeypatch.setattr(replay.ng.sr, "await_operator_exit", operator)


def test_a_hung_quit_the_operator_ends_is_a_fail_with_no_relaunch(rig, monkeypatch, capsys):
    script(rig, 1)
    hung(monkeypatch, rig, exits=True)
    assert replay.main(argv(rig)) == 2
    assert "FAIL hung-quit" in capsys.readouterr().err and len(launches(rig)) == 1 and not (rig.out / replay.VERDICT).exists()


def test_a_hung_quit_whose_game_stays_up_leaves_it_and_names_the_command(rig, monkeypatch, capsys):
    script(rig, 1)
    hung(monkeypatch, rig, exits=False)
    assert replay.main(argv(rig)) == 3
    assert len(launches(rig)) == 1 and not (rig.out / "a" / pr.RESTORED_FILE).exists() and not (rig.out / replay.VERDICT).exists()
    assert printed_command(capsys.readouterr().err)[-1] == str(rig.out / "a")


def test_a_hung_quit_whose_game_stays_up_is_still_called_a_fail(rig, monkeypatch, capsys):
    script(rig, 1)
    hung(monkeypatch, rig, exits=False)
    replay.main(argv(rig))
    got = capsys.readouterr()
    assert "FAIL hung-quit" in got.out + got.err


# ------------------------------------------------------------------------------------------------ no EQUAL after an unclean end

def second_game_crashes_while_quitting(rig, monkeypatch) -> None:
    real = rig.console._send

    def send(*extra, **k):
        rig.console.clean_exit = rig.engine.launch != 2
        return real(*extra, **k)

    monkeypatch.setattr(rig.console, "_send", send)
    script(rig, 2)


def test_a_second_game_that_ends_uncleanly_gives_no_verdict(rig, monkeypatch, capsys):
    second_game_crashes_while_quitting(rig, monkeypatch)
    assert replay.main(argv(rig)) == 2
    got = capsys.readouterr()
    assert "EQUAL" not in got.out and "unclean" in got.err and not (rig.out / replay.VERDICT).exists()
    assert len(launches(rig)) == 2 and all((rig.out / n / pr.RESTORED_FILE).is_file() for n in "ab")


def test_compare_gives_no_equal_for_a_game_that_did_not_end_cleanly(rig, monkeypatch, capsys):
    second_game_crashes_while_quitting(rig, monkeypatch)
    assert replay.main(argv(rig)) == 2
    capsys.readouterr()
    assert replay.main(["compare", str(rig.out / "a"), str(rig.out / "b")]) != 0
    assert "EQUAL" not in capsys.readouterr().out


# ------------------------------------------------------------------------------------------------ the player's files

def test_a_file_that_is_already_at_the_copys_place_is_not_overwritten(rig):
    there = rig.tmp / "copies" / "civml saves" / rig.save.name
    there.parent.mkdir(parents=True)
    there.write_bytes(b"a save the player put there")
    rig.fake.add(owner_status(), answer("profile-new-replaced"), answer("profile-apply-dry-run"),
                 answer("profile-apply-performed", when=["--yes"]),
                 *[answer("status-reported", patch={"stdout:installs.0.applied.name": "test-" + RUN_IDS[0]}) for _ in range(2)])
    restores(rig)
    assert replay.main(argv(rig)) == 4
    assert there.read_bytes() == b"a save the player put there" and launches(rig) == []
    assert (rig.out / "a" / pr.RESTORED_FILE).is_file()


# ------------------------------------------------------------------------------------------------ the digest forms, built a second time

def by_the_record(world) -> dict[str, str]:
    """The canonical texts of the save's state as the record's digest-format subsections word them, from the engine's own objects."""
    width, height = world.map.w, world.map.h
    plots = ""
    for row in range(height):
        for column in range(width):
            p = world.map.plots[(column, row)]
            plots += (f"{p.getPlotType()} {p.getTerrainType()} {p.getFeatureType()} {p.getImprovementType()} {p.getOwner()}\n")
    units = "".join(f"{u.getUnitType()} {u.getOwner()} {u.getY() * width + u.getX()} {u.getMoves()} {u.getDamage()}\n"
                    for u in sorted((u for us in world.units.values() for u in us), key=lambda u: (u.getOwner(), u.getID())))
    cities = "".join(f"{c.getOwner()} {c.getY() * width + c.getX()} {c.getPopulation()} {c.getProductionProgress()}\n"
                     for c in sorted((c for cs in world.cities.values() for c in cs), key=lambda c: (c.getOwner(), c.getID())))
    return {"plots": plots, "units": units, "cities": cities, "projects": ""}


def test_the_digest_file_is_the_records_line_for_line(rig):
    """Six lines for the loaded save and each turn, then ``end``; SHA-256 of the canonical bytes; the last player slot (the
    barbarians') is read."""
    saved = Saved()
    saved.units[3] = [type(saved.units[0][0])(3, 5, 9, 7, 5)]
    rig.engine.saved = saved
    script(rig, 2)
    assert replay.main(argv(rig)) == 0
    want = by_the_record(saved)
    assert want["units"].splitlines()[-1] == "9 3 47 0 0" and "-1" in want["plots"]
    folder = rig.out / "a" / replay.PASS_DIR
    for kind, text in want.items():
        assert (folder / "turn-100" / f"{kind}.txt").read_bytes() == text.encode("ascii"), kind
    lines = (folder / "digests.txt").read_bytes().split(b"\n")
    block = [b"digest-format: 2", b"turn 100"] + [f"{kind} {text.count(chr(10))} {hashlib.sha256(text.encode()).hexdigest()}".encode()
                                                  for kind, text in want.items()]
    assert lines[:6] == block
    assert len(lines) == 6 * 3 + 2 and lines[-2:] == [b"end 3", b""]
    assert [lines[i] for i in (7, 13)] == [b"turn 101", b"turn 102"]
    assert pathlib.Path(folder / "digests.txt").read_bytes().count(b"projects 0 " + hashlib.sha256(b"").hexdigest().encode()) == 3


# ------------------------------------------------------------------------------------------------ a game that comes up after a run

def test_a_game_up_after_a_finished_run_leaves_the_profile_and_ends_the_replay(rig, monkeypatch, capsys):
    """The run itself went well; a game is up when its profile is to be restored: not restored, not exit 0, no second run, and the command
    is on the terminal and in the run folder's log."""
    real = replay.loader_logs.session_end

    def session_end(*a, **k):
        out = real(*a, **k)
        rig.proc.running(999)
        return out

    monkeypatch.setattr(replay.loader_logs, "session_end", session_end)
    script(rig, 1)
    assert replay.main(argv(rig)) == 3
    run = rig.out / "a"
    assert len(launches(rig)) == 1 and not (run / pr.RESTORED_FILE).exists()
    last = (run / pr.LOG_FILE).read_text().splitlines()[-1]
    for text in (last, capsys.readouterr().err):
        assert "a game is running; the run is not restored" in text and f"`{run_lock.restore_cmd(run)}`" in text


# ------------------------------------------------------------------------------------------------ the record's forms, piece by piece

def test_two_command_lists_are_never_compared(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(replay.rd, "comparison_problem", lambda root=None: None)
    a = recording(tmp_path / "a", [(1, World(4, 4))])
    b = recording(tmp_path / "b", [(1, World(4, 4))], commands="other")
    assert replay.main(["compare", str(a), str(b)]) == 2
    got = capsys.readouterr()
    assert "no verdict: the two recordings are not of the same inputs (commands_sha256" in got.out and "EQUAL" not in got.out


def test_cities_are_ordered_by_owner_and_then_the_engines_id():
    cities = [(1, 1, 5, 1, 0), (0, 9, 6, 2, 0), (0, 2, 7, 3, 0)]   # (owner, id, plot, population, production)
    assert replay.rd.cities_text(cities) == "0 7 3 0\n0 6 2 0\n1 5 1 0\n"


def test_the_latest_amendment_of_the_forms_decides(tmp_path):
    path = tmp_path / replay.rd.RECORD
    path.parent.mkdir(parents=True)
    entry = f"\n### 2026-12-23: the {replay.rd.AMENDMENT_MARK}\n\nStatus of this amendment: %s\n"
    path.write_text("# AUT-006\n" + entry % "Accepted 2026-12-23." + entry % "Proposed, pending owner review.")
    assert "not accepted" in replay.rd.comparison_problem(tmp_path)


# ------------------------------------------------------------------------------------------------ a game that ends early, a torn row

def test_a_game_that_ends_while_the_save_loads_is_not_reported_as_running(rig, monkeypatch, capsys):
    """Exit 3 says a game is running: one that ended before the save was loaded is an incomplete run."""
    monkeypatch.setattr(replay.repl_client, "in_loaded_game", lambda *a: rig.proc.reset())
    script(rig, 1)
    assert replay.main(argv(rig)) == 2
    assert (rig.out / "a" / pr.RESTORED_FILE).is_file() and not (rig.out / "b").exists()


@pytest.mark.parametrize("reply", ["units 0 1 2 3 4\nend units 1\n", "cities 0 1 2 3 4 5\nend cities 1\n"])
def test_a_row_of_another_width_is_never_digested(reply):
    class Torn:
        def request(self, _code, **_k):
            return 0, reply, ""

    with pytest.raises(replay.dp.ReadFailed, match="could not be read"):
        replay.dp._walk(Torn(), reply.split()[0], 0, 1, 1.0, 1.0)


def test_a_turn_is_never_ended_in_a_game_of_several_players():
    """``play_one_turn`` refuses by itself, whatever client it is given: it asks for no autoplay."""
    class Hotseat:
        def request(self, _code, **_k):
            return 0, "network=0\nhotseat=1\npbem=0\n", ""

        def autoplay(self, _turns):
            raise AssertionError("an autoplay was asked for")

    with pytest.raises(replay.repl_client.TurnNotPlayed, match="kind hotseat"):
        replay.repl_client.play_one_turn(Hotseat(), 1, 1.0, 0.01, lambda: 0.0, lambda _s: None, lambda: True)


def test_the_clean_line_of_an_earlier_launch_says_nothing_of_this_one(tmp_path):
    log = tmp_path / "civ4ml" / "civ4ml-game-20261214T100001Z-0000000001.log"
    log.parent.mkdir()
    log.write_text("seq=0000000009 10:09:00 tid=1 INFO core ledger: clean-exit marked=1\n")
    written = log.stat().st_mtime
    assert replay.loader_logs.session_end(tmp_path, written)[0] == "clean"
    assert replay.loader_logs.session_end(tmp_path, written + 60)[0] == "unknown"


def test_a_game_that_comes_up_after_the_dry_run_is_never_applied_under(rig, monkeypatch, capsys):
    """The check is made again immediately before the confirmation."""
    real = pr.mgr.Manager.apply

    def apply(self, name, *a, **k):
        out = real(self, name, *a, **k)
        if k.get("yes") is None:
            rig.proc.running(999)
        return out

    monkeypatch.setattr(pr.mgr.Manager, "apply", apply)
    rig.fake.add(owner_status(), answer("profile-new-replaced"), answer("profile-apply-dry-run"))
    assert replay.main(argv(rig)) == 3
    assert not [c for c in rig.fake.calls if "--yes" in c] and launches(rig) == []


# ------------------------------------------------------------------------------------------------ compare reads how each game ended

@pytest.mark.parametrize("record", [None, "{}", '{"end": "unclean"}', '{"end": "hung-quit"}', "[1]", "torn"],
                         ids=["absent", "empty", "unclean", "hung", "not-an-object", "torn"])
def test_compare_needs_the_record_of_a_clean_end_in_both(rig, capsys, record):
    script(rig, 2)
    assert replay.main(argv(rig)) == 0
    ended = rig.out / "b" / replay.PASS_DIR / replay.ENDED
    ended.unlink()
    if record is not None:
        ended.write_text(record)
    capsys.readouterr()
    for pair in (("a", "b"), ("b", "a")):
        assert replay.main(["compare", *(str(rig.out / name / replay.PASS_DIR) for name in pair)]) == 2
    assert "EQUAL" not in capsys.readouterr().out

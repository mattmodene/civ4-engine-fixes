"""The recovery of a run that did not finish (``recovery.py``): one text, in the order the ini, the ``Saves`` folder, the profile. Taken from
what a replay prints and run as printed, over the fake manager and the synthetic engine; and ``profile restore`` refusing, with nothing
changed, while one of the first two is still open."""

from __future__ import annotations

import ast
import json
import pathlib
import re
import shlex

import pytest
from fake_manager import answer, refusal
from test_profile_run import apply_args, owner_status, world  # noqa: F401
from test_replay import RUN_IDS, argv, launches, rig, script  # noqa: F401
from test_signal_hold import restores

import launch_hold as LH
import profile_run as pr
import recovery
import replay
import run_lock
import saves_guard as SG

HARNESS = pathlib.Path(recovery.__file__).parent
SAVE = "single/mine.CivBeyondSwordSave"


def commands(text: str) -> list[list[str]]:
    """The ``civ4-test`` commands of ``text``, as a shell would split them."""
    return [shlex.split(c)[1:] for c in re.findall(r"`(civ4-test [^`]*)`", text)]


def run_command(words: list[str]) -> int:
    return {"launch-hold": LH.main, "profile": pr.main}[words[0]](words[1:])


@pytest.fixture
def left_up(rig, capsys):
    """A replay whose game refused the quit and stayed up, exited by the player since; returns the rig with what was printed."""
    (rig.docs / "Saves" / SAVE).write_bytes(b"a save of the player")
    rig.before = rig.ini.read_bytes()
    rig.engine.kind["hotseat"] = 1
    script(rig, 1)
    assert replay.main(argv(rig)) == 3 and len(launches(rig)) == 1
    got = capsys.readouterr()
    rig.run, rig.said = rig.out / "a", [ln for ln in got.err.splitlines() if "profile restore" in ln][-1]
    assert rig.ini.read_bytes() != rig.before and LH.backups(rig.ini) and SG.open_backup(rig.run)
    rig.fake._write({**rig.fake._read(), "answers": []})
    return rig


def statuses(rig, count: int) -> None:
    rig.fake.add(*[answer("status-reported", patch={"stdout:installs.0.applied.name": "test-" + RUN_IDS[0]}) for _ in range(count)])


def all_back(rig) -> bool:
    check = json.loads((rig.run / pr.RESTORE_CHECK_FILE).read_text())
    return (check["ok"] is True and rig.ini.read_bytes() == rig.before and not LH.backups(rig.ini) and SG.open_backup(rig.run) is None
            and SG.leftover(rig.docs / "Saves") is None and not run_lock.read_lock(rig.root)[0])


# ------------------------------------------------------------------------------------------------ as printed

def test_the_printed_recovery_run_as_printed_ends_the_run_clean(left_up):
    rig = left_up
    steps = commands(rig.said)
    assert [w[-2:] for w in steps] == [["--restore-ini", "--yes"], ["--restore-saves", "--yes"], ["--run-dir", str(rig.run)]]
    assert "once no game is running" in rig.said
    statuses(rig, 1)
    assert [run_command(w) for w in steps] == [3, 3, 3] and rig.ini.read_bytes() != rig.before   # the game is still up: each of them refuses
    rig.proc.reset()
    statuses(rig, 1)
    restores(rig)
    assert [run_command(w) for w in steps] == [0, 0, 0] and all_back(rig)


def test_a_profile_restore_run_first_changes_nothing_and_leads_to_the_same_end(left_up, capsys):
    rig = left_up
    rig.proc.reset()
    statuses(rig, 3)
    restores(rig)
    nexts, first = [], ["profile", "restore", "--run-dir", str(rig.run)]
    while (code := run_command(first)) != 0:
        said = capsys.readouterr().out
        assert code == pr.EXIT_REFUSED and "Nothing was changed" in said and len(nexts) < 2
        assert [c[:1] for c in rig.fake.calls[-1:]] == [["status"]] and not (rig.run / pr.RESTORED_FILE).exists()
        assert run_lock.read_lock(rig.root)[0] and not (rig.run / pr.RESTORE_CHECK_FILE).exists()
        nexts.append(commands(said[said.index("NEXT: "):])[0])
        assert run_command(nexts[-1]) == 0
        capsys.readouterr()
    assert [w[-2] for w in nexts] == ["--restore-ini", "--restore-saves"] and all_back(rig)


def test_a_changed_save_keeps_the_restore_refused_until_the_player_decides(left_up, capsys):
    rig = left_up
    rig.proc.reset()
    (rig.docs / "Saves" / SAVE).write_bytes(b"saved again since")
    statuses(rig, 2)
    restores(rig)
    ini, saves, profile = commands(rig.said)
    assert run_command(ini) == 0 and run_command(saves) == 3
    assert run_command(profile) == pr.EXIT_REFUSED and str(SG.open_backup(rig.run).folder) in capsys.readouterr().out
    assert run_command([*saves, "--keep-current"]) == 0 and run_command(profile) == 0
    assert (rig.docs / "Saves" / SAVE).read_bytes() == b"saved again since" and all_back(rig)


def test_a_launch_that_a_command_still_holds_is_waited_for(left_up, capsys):
    """Its holder puts both back itself: the recovery commands are not what is needed."""
    rig = left_up
    rig.proc.reset()
    statuses(rig, 1)
    with SG._lock(SG.open_backup(rig.run).folder):
        assert run_command(["profile", "restore", "--run-dir", str(rig.run)]) == pr.EXIT_REFUSED
    said = capsys.readouterr().out
    assert "still running holds the launch" in said and "wait for it" in said and not (rig.run / pr.RESTORED_FILE).exists()


# ------------------------------------------------------------------------------------------------ one text

@pytest.mark.parametrize("folder", ["/games/Civ 4 runs/replay/a", "/runs/it's/a", "/runs/a"])
def test_every_command_names_its_folder_as_one_word(folder):
    found = commands(recovery.steps(folder))
    assert len(found) == 3 and all(folder in words for words in found)


def test_a_placeholder_stays_readable():
    assert "--run-dir <its run folder>`" in recovery.steps("<its run folder>")


def test_no_other_module_words_a_recovery_command():
    """A text of its own would drift from the order: the commands are made in recovery.py only (docstrings may describe them)."""
    own = re.compile(r"(?:launch-hold|launch_hold\.py)\b.*--restore-(?:ini|saves)|profile restore --run-dir|--restore-ini` ")
    found = []
    for path in sorted(HARNESS.rglob("*.py")):
        if path.name == "recovery.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        docs = {id(n.body[0].value) for n in ast.walk(tree)
                if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef)) and n.body and isinstance(n.body[0], ast.Expr)}
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs and own.search(node.value):
                found.append(f"{path.relative_to(HARNESS)}:{node.lineno}: {node.value[:80]}")
    assert found == []


# ------------------------------------------------------------------------------------------------ another run's ini backup

STALE = b"[CONFIG]\r\nthe ini of weeks ago\r\n"


def stale_backup(rig) -> pathlib.Path:
    """What a launch helper that was killed long ago leaves beside the ini."""
    path = rig.docs / "CivilizationIV.ini.bak-20261101-000000-pre-saves-hold"
    path.write_bytes(STALE)
    return path


def test_a_stale_backup_from_before_the_run_never_reaches_the_ini(rig, capsys):
    before, old = rig.ini.read_bytes(), stale_backup(rig)
    script(rig, 1)
    code = replay.main(argv(rig))
    got = capsys.readouterr()
    lists = [ln for ln in (got.out + got.err).splitlines() if "profile restore" in ln]
    applied = any(c[:2] == ["profile", "new"] for c in rig.fake.calls)
    if lists:   # the player does what was printed
        rig.fake._write({**rig.fake._read(), "answers": []})
        statuses(rig, 1)
        restores(rig)
        for words in commands(lists[-1]):
            run_command(words)
    assert rig.ini.read_bytes() == before and old.read_bytes() == STALE
    assert code != 0 and not applied and not run_lock.read_lock(rig.root)[0]
    assert old.name in got.out + got.err and "by hand" in got.out + got.err


def test_the_list_followed_twice_beside_an_older_backup_leaves_the_ini_of_before_the_run(left_up):
    rig = left_up
    rig.proc.reset()
    old = stale_backup(rig)
    statuses(rig, 1)
    restores(rig)
    first = [run_command(w) for w in commands(rig.said)]
    statuses(rig, 2)
    second = [run_command(w) for w in commands(rig.said)]
    assert rig.ini.read_bytes() == rig.before and old.read_bytes() == STALE
    assert first == second == [0, 0, 0]


def test_an_apply_cut_short_puts_loader_recover_before_the_profile_restore(world, capsys):
    world.fake.add(owner_status(), answer("profile-new-replaced"), answer("profile-apply-dry-run"),
                   {**refusal("profile apply", "recover-needed"), "when": ["--yes"]})
    assert pr.main(apply_args(world)) != 0
    said = capsys.readouterr()
    text = said.out + said.err
    line = next(ln for ln in text.splitlines() if "still holds its lock" in ln)
    recover = line.index("loader recover --store ")
    assert "--game-dir" in line and "--prefix" in line and "--yes DIGEST" in line and recover < line.index("profile restore")
    assert line.index("--restore-saves") < recover


def test_a_run_whose_apply_finished_is_not_told_to_recover_the_loader(left_up):
    assert "loader recover" not in left_up.said

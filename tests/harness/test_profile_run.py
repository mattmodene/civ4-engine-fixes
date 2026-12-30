"""harness/profile_run.py: a run as a client of the manager's profiles (CEF-007 items 5, 6 and 9), over the fake manager.

The run lock in the run root (``run-active``, a stale lock still refused and naming the restore), the saved profile (``restore.json``),
the refusals at the start (a test profile applied, a test build installed, status that cannot say), ``--launch-anyway`` recorded in run.json,
the test profile written with ``--purpose test --replace`` and applied in two steps, and the restore with each of its refusals. Every
manager reply is a frozen fixture of the contract (``fake_manager.py``); nothing is written in the game folder.
"""

from __future__ import annotations

import json
import os
import pathlib

import types

import pytest

import install_record
import manager as mgr
import profile_run as pr
import run_lock
from fake_manager import FakeManager, answer, refusal

GAME_REL = "home/.local/share/Steam/steamapps/common/Synthetic Civ IV BtS/Beyond the Sword"
OWNER = {"stdout:installs.0.applied.name": "play", "stdout:installs.0.applied.profile.name": "play",
         "stdout:installs.0.applied.profile.purpose": "play"}


def owner_status(**more) -> dict:
    return answer("status-reported", patch={**OWNER, **more})


@pytest.fixture
def world(tmp_path, monkeypatch):
    sandbox = tmp_path / "sb"
    game = sandbox / GAME_REL
    game.mkdir(parents=True)
    (game / pr.SYNTHETIC_MARKER).write_text("synthetic\n")
    (game / "Civ4BeyondSword.exe").write_text("placeholder\n")
    monkeypatch.setattr(pr, "real_game_dirs", lambda: [])
    fake = FakeManager(tmp_path / "fake", sandbox)
    fake.install(monkeypatch)

    class W:
        pass

    w = W()
    w.sandbox, w.game, w.fake, w.tmp = sandbox, game, fake, tmp_path
    w.root = pr.run_root()
    w.run_dir = tmp_path / "runs" / "r1"
    w.before = sorted(p.relative_to(game).as_posix() for p in game.rglob("*"))
    return w


def apply_args(w, *more) -> list[str]:
    return ["apply", "--run-dir", str(w.run_dir), "--game-dir", str(w.game), "--stage", "/s/loader", "--stage", "/s/fixes", "--loader",
            "--module", "minimap@/s/fixes:order=5", *more]


def happy(w) -> None:
    w.fake.add(owner_status(), answer("profile-new-replaced"), answer("profile-apply-dry-run"),
               answer("profile-apply-performed", when=["--yes"]))


def test_a_run_starts_saves_the_applied_profile_and_applies_its_test_profile(world):
    happy(world)
    assert pr.main(apply_args(world)) == 0
    calls = world.fake.calls
    assert [c[:2] for c in calls] == [["status", "--store"], ["profile", "new"], ["profile", "apply"], ["profile", "apply"]]
    run = pr.Run.load(world.run_dir)
    assert run.profile.startswith("test-") and run.target.store == "steam" and not run.target.real
    new = calls[1]
    assert new[2] == run.profile and new[3:6] == ["--purpose", "test", "--replace"] and "--json" in new
    assert new[new.index("--module") + 1] == "minimap@/s/fixes:order=5"
    assert calls[3][-2:] == ["--yes", "plan:" + "a" * 64]
    rec = json.loads((world.run_dir / pr.RESTORE_FILE).read_text())
    assert rec["name"] == "play" and rec["digest"] == "profile:" + "a" * 64 and rec["applied"]["state"] == "profile"
    assert rec["applied"]["profile"]["purpose"] == "play"
    present, fields = run_lock.read_lock(world.root)
    assert present and fields["run_id"] == run.run_id and fields["run_dir"] == str(world.run_dir)
    for name in ("plan-dry-run.json", "plan-performed.json", "profile.json"):
        assert (world.run_dir / name).is_file()
    # nothing written in the game folder BY THE HARNESS (the fake manager writes nothing either, so this cannot catch the manager's own writes)
    assert sorted(p.relative_to(world.game).as_posix() for p in world.game.rglob("*")) == world.before


def test_every_profile_the_harness_writes_is_a_test_profile_named_test_runid(world):
    happy(world)
    world.fake.add(answer("profile-new-replaced"), answer("profile-apply-nothing"))
    assert pr.main(apply_args(world)) == 0
    assert pr.main(apply_args(world)) == 0           # a second phase on the same run replaces the profile and applies again
    news = [c for c in world.fake.calls if c[:2] == ["profile", "new"]]
    assert len(news) == 2 and all(c[2].startswith("test-") and c[3:6] == ["--purpose", "test", "--replace"] for c in news)
    assert len({c[2] for c in news}) == 1


@pytest.mark.parametrize("patch,word", [
    ({"stdout:installs.0.applied.profile.purpose": "test"}, "test profile"),
    ({**OWNER, "stdout:installs.0.test_build_installed": True}, "test build installed"),
    ({"stdout:installs.0.applied.state": "unknown", "stdout:installs.0.applied.reason": "ledger-corrupt"}, "cannot say what is applied"),
    # an adopt-only ledger (or any ledger without an `applied` line): the owner applies a profile first (CEF-007 item 5 step 3, item 6)
    ({"stdout:installs.0.applied.state": "unknown", "stdout:installs.0.applied.reason": "ledger-without-applied"},
     "The owner applies a profile first"),
    ({**OWNER, "stdout:installs.0.ledger.open_run": True}, "`civ4ml-manager loader recover --store S --game-dir G --prefix P`"),
])
def test_a_run_refuses_to_start_and_leaves_no_lock(world, patch, word):
    world.fake.add(answer("status-reported", patch=patch))
    assert pr.main(apply_args(world)) == pr.EXIT_REFUSED
    assert word in (world.run_dir / pr.LOG_FILE).read_text()
    assert run_lock.read_lock(world.root) == (False, None)
    assert not (world.run_dir / pr.RESTORE_FILE).exists()
    assert [c[0] for c in world.fake.calls] == ["status"]      # nothing was written or applied


def test_a_refusal_for_an_open_run_names_the_verb_the_manager_has():
    """`loader recover` with all three roots: there is no `civ4ml-manager recover`."""
    said = str(pr.refused(types.SimpleNamespace(reason="recover-needed", refusal_text=lambda: "doc", usage=""), "apply"))
    assert "`civ4ml-manager loader recover --store S --game-dir G --prefix P`" in said and "`--yes DIGEST`" in said
    assert "civ4ml-manager recover " not in said


def test_a_run_refuses_while_another_run_holds_the_lock_alive_or_stale(world):
    other = world.tmp / "runs" / "other"
    run_lock.acquire(world.root, "20261213-000000-aaaa", other)          # alive: this test process holds it
    assert pr.main(apply_args(world)) == pr.EXIT_REFUSED
    log = (world.run_dir / pr.LOG_FILE).read_text()
    assert "run-active" in log and str(other) in log and "wait for it" in log
    lock = run_lock.lock_path(world.root)
    d = json.loads(lock.read_text())
    d["boot_id"] = "00000000-0000-0000-0000-000000000000"                 # another boot: its process is gone
    lock.write_text(json.dumps(d))
    assert pr.main(apply_args(world)) == pr.EXIT_REFUSED
    log = (world.run_dir / pr.LOG_FILE).read_text()
    assert f"civ4-test profile restore --run-dir {other}" in log and "stale lock is not free" in log
    assert lock.exists()                                                  # never taken over or removed
    lock.write_text("not a lock")
    assert pr.main(apply_args(world)) == pr.EXIT_REFUSED and "not a readable run lock" in (world.run_dir / pr.LOG_FILE).read_text()
    assert world.fake.calls == []


def test_the_harness_asks_for_and_records_no_go_ahead_for_the_real_folder(world, monkeypatch):
    """The harness asks for no approval (2026-12-14): it applies to the real folder with no words, and
    writes no ledger of one."""
    monkeypatch.setattr(pr, "real_game_dirs", lambda: [world.game])        # the folder is this machine's real game folder
    happy(world)
    assert pr.main(apply_args(world)) == 0
    assert pr.Run.load(world.run_dir).target.real
    assert sorted(p.name for p in world.run_dir.iterdir() if p.is_file() and "approval" in p.name.lower()) == []


def test_launch_anyway_is_recorded_in_run_json_at_the_runs_start(world):
    happy(world)
    assert pr.main(apply_args(world, "--launch-anyway")) == 0
    assert pr.Run.load(world.run_dir).launch_anyway is True
    assert json.loads((world.run_dir / pr.RUN_FILE).read_text())["launch_anyway"] is True


def test_a_run_started_without_launch_anyway_records_false_and_refuses_to_gain_it_later(world, capsys):
    happy(world)
    assert pr.main(apply_args(world)) == 0
    assert pr.Run.load(world.run_dir).launch_anyway is False
    world.fake.add(answer("profile-new-replaced"), answer("profile-apply-nothing"))
    before = len(world.fake.calls)
    assert pr.main(apply_args(world, "--launch-anyway")) == pr.EXIT_REFUSED
    assert "was started without it" in (world.run_dir / pr.LOG_FILE).read_text()
    assert len(world.fake.calls) == before                                  # refused before the manager was asked anything
    assert pr.Run.load(world.run_dir).launch_anyway is False


def test_a_later_apply_may_repeat_launch_anyway_or_leave_it_out(world):
    happy(world)
    world.fake.add(answer("profile-new-replaced"), answer("profile-apply-nothing"), answer("profile-new-replaced"), answer("profile-apply-nothing"))
    assert pr.main(apply_args(world, "--launch-anyway")) == 0
    assert pr.main(apply_args(world, "--launch-anyway")) == 0               # repeated: the same value, not a change
    assert pr.main(apply_args(world)) == 0                                  # left out: the run keeps what it recorded
    assert pr.Run.load(world.run_dir).launch_anyway is True


def test_a_restore_of_a_real_folder_asks_for_no_go_ahead(world, monkeypatch):
    monkeypatch.setattr(pr, "real_game_dirs", lambda: [world.game])
    run = started(world)
    assert run.target.real
    world.fake.add(in_place(run), answer("profile-apply-dry-run", patch={"stdout:profile.name": "play"}),
                   answer("profile-apply-performed", when=["--yes"], patch={"stdout:profile.name": "play"}),
                   answer("profile-delete-deleted", patch={"stdout:name": run.profile}),
                   owner_status())   # the independent restore check reads status once more (H7)
    assert pr.main(["restore", "--run-dir", str(world.run_dir)]) == 0
    assert (world.run_dir / pr.RESTORED_FILE).is_file()


def test_a_folder_without_the_synthetic_marker_is_real_whatever_else_holds(world):
    (world.game / pr.SYNTHETIC_MARKER).unlink()
    assert pr.resolve_target("steam", world.game).real                     # real_game_dirs() is empty here: only the marker decides


def test_a_running_game_stops_the_run_before_status_and_releases_the_lock(world, fake_proc):
    fake_proc.running(4242)
    assert pr.main(apply_args(world)) == pr.EXIT_RUNNING
    assert run_lock.read_lock(world.root) == (False, None) and world.fake.calls == []


def test_a_plan_that_changes_before_the_confirmation_is_saved_and_nothing_is_confirmed(world):
    world.fake.add(owner_status(), answer("profile-new-replaced"), answer("profile-apply-dry-run"),
                   answer("profile-apply-plan-changed", when=["--yes"]))
    assert pr.main(apply_args(world)) == pr.EXIT_REFUSED
    assert (world.run_dir / "plan-changed.json").is_file() and not (world.run_dir / "plan-performed.json").exists()


def test_a_manager_refusal_stops_and_is_reported_verbatim(world):
    world.fake.add(owner_status(), answer("profile-new-replaced"), refusal("profile apply", "unmanaged-module",
                                                                            extra={"detail": [{"label": "file", "value": "civ4ml/modules/x.dll"}]}))
    assert pr.main(apply_args(world)) == pr.EXIT_REFUSED
    log = (world.run_dir / pr.LOG_FILE).read_text()
    assert "unmanaged-module" in log and "civ4ml/modules/x.dll" in log and "owner's decision" in log


def started(w) -> pr.Run:
    happy(w)
    assert pr.main(apply_args(w)) == 0
    return pr.Run.load(w.run_dir)


def test_restore_re_applies_the_saved_profile_deletes_the_test_profile_and_releases_the_lock(world):
    run = started(world)
    world.fake.add(in_place(run), answer("profile-apply-dry-run", patch={"stdout:profile.name": "play"}),
                   answer("profile-apply-performed", when=["--yes"], patch={"stdout:profile.name": "play"}),
                   answer("profile-delete-deleted", patch={"stdout:name": run.profile}),
                   owner_status())   # the independent restore check reads status once more (H7)
    assert pr.main(["restore", "--run-dir", str(world.run_dir)]) == 0
    calls = world.fake.calls[4:]
    assert calls[0][0] == "status"
    assert calls[1][:3] == ["profile", "apply", "play"] and "--yes" not in calls[1]
    assert calls[2][:3] == ["profile", "apply", "play"] and calls[2][-2:] == ["--yes", "plan:" + "a" * 64]
    assert calls[3] == ["profile", "delete", run.profile, "--json"]
    assert run_lock.read_lock(world.root) == (False, None) and (world.run_dir / pr.RESTORED_FILE).is_file()
    # idempotent: a second restore of a finished run touches nothing (the manager is not even asked: the folder may hold another run's profile)
    before = len(world.fake.calls)
    assert pr.main(["restore", "--run-dir", str(world.run_dir)]) == 0
    assert len(world.fake.calls) == before and "already restored" in (world.run_dir / pr.LOG_FILE).read_text()


def in_place(run) -> dict:
    """A ``status`` answer: the run's test profile is the applied one."""
    return answer("status-reported", patch={"stdout:installs.0.applied.name": run.profile})


def test_restore_of_a_finished_run_never_re_applies_over_the_profile_of_the_run_that_holds_the_lock_now(world):
    run_a = started(world)
    world.fake.add(in_place(run_a), answer("profile-apply-nothing"), answer("profile-delete-deleted"), owner_status())
    assert pr.main(["restore", "--run-dir", str(world.run_dir)]) == 0          # run A ends; its lock is released
    other = world.tmp / "runs" / "b"
    run_lock.acquire(world.root, "20261213-000000-bbbb", other)                # run B starts and holds the lock
    n = len(world.fake.calls)
    assert pr.main(["restore", "--run-dir", str(world.run_dir)]) == 0          # the old run restored again: nothing happens
    assert len(world.fake.calls) == n
    assert run_lock.read_lock(world.root)[1]["run_id"] == "20261213-000000-bbbb"


def test_restore_of_an_unfinished_run_refuses_while_another_run_holds_the_lock(world):
    run = started(world)
    lock = run_lock.lock_path(world.root)
    d = json.loads(lock.read_text())
    d.update(run_id="20261213-000000-bbbb", run_dir=str(world.tmp / "runs" / "b"))   # run A's lock was lost; run B took it
    lock.write_text(json.dumps(d))
    n = len(world.fake.calls)
    assert pr.main(["restore", "--run-dir", str(world.run_dir)]) == pr.EXIT_REFUSED
    log = (world.run_dir / pr.LOG_FILE).read_text()
    assert "20261213-000000-bbbb" in log and run.run_id in log and "would replace that run's profile" in log
    assert len(world.fake.calls) == n                                          # not even a status: nothing was asked, nothing applied
    assert json.loads(lock.read_text())["run_id"] == "20261213-000000-bbbb"


def test_restore_refuses_when_the_applied_profile_is_neither_the_runs_nor_the_saved_one(world):
    run = started(world)
    world.fake.add(answer("status-reported", patch={"stdout:installs.0.applied.name": "owners-other-profile"}))
    assert pr.main(["restore", "--run-dir", str(world.run_dir)]) == pr.EXIT_REFUSED
    log = (world.run_dir / pr.LOG_FILE).read_text()
    assert "owners-other-profile" in log and run.profile in log and "neither" in log
    assert [c[:2] for c in world.fake.calls[4:]] == [["status", "--store"]]   # no apply, no delete
    assert run_lock.read_lock(world.root)[0]


def test_restore_refuses_a_deleted_or_changed_profile_naming_both(world):
    run = started(world)
    world.fake.add(in_place(run), refusal("profile apply", "profile-not-found"))
    assert pr.main(["restore", "--run-dir", str(world.run_dir)]) == pr.EXIT_REFUSED
    log = (world.run_dir / pr.LOG_FILE).read_text()
    assert "the profile play that was applied before run" in log and run.profile in log and "deleted" in log
    world.fake.add(in_place(run), answer("profile-apply-dry-run", hexd="d" * 64))
    assert pr.main(["restore", "--run-dir", str(world.run_dir)]) == pr.EXIT_REFUSED
    log = (world.run_dir / pr.LOG_FILE).read_text()
    assert f"saved digest profile:{'a' * 64}, now profile:{'d' * 64}" in log and run.profile in log
    assert not any("--yes" in c for c in world.fake.calls[4:]) and not any(c[:2] == ["profile", "delete"] for c in world.fake.calls)
    assert run_lock.read_lock(world.root)[0]                                 # the lock stays until a restore succeeds


def nothing_before(w) -> pr.Run:
    w.fake.add(answer("status-reported", patch={"stdout:installs.0.applied": {"state": "nothing", "name": None, "digest": None, "at": None,
                                                                               "profile": None, "reason": None}}),
               answer("profile-new-replaced"), answer("profile-apply-dry-run"), answer("profile-apply-performed", when=["--yes"]))
    assert pr.main(apply_args(w)) == 0
    return pr.Run.load(w.run_dir)


def test_restore_applies_the_empty_profile_only_when_the_ledger_has_an_applied_line(world):
    run = nothing_before(world)
    assert json.loads((world.run_dir / pr.RESTORE_FILE).read_text())["applied"]["state"] == "nothing"
    world.fake.add(answer("status-reported", patch={"stdout:installs.0.applied.state": "unknown",
                                                   "stdout:installs.0.applied.reason": "ledger-without-applied"}))
    assert pr.main(["restore", "--run-dir", str(world.run_dir)]) == pr.EXIT_REFUSED
    assert "ledger-without-applied" in (world.run_dir / pr.LOG_FILE).read_text()
    assert not any(c[:3] == ["profile", "apply", "none"] for c in world.fake.calls)
    world.fake.add(in_place(run), answer("profile-apply-dry-run", patch={"stdout:profile.name": "none"}),
                   answer("profile-apply-performed", when=["--yes"]), answer("profile-delete-deleted"),
                   answer("status-reported", patch={"stdout:installs.0.applied.name": "none"}))   # the empty profile is what the check finds
    assert pr.main(["restore", "--run-dir", str(world.run_dir)]) == 0
    nones = [c for c in world.fake.calls if c[:3] == ["profile", "apply", "none"]]
    assert len(nones) == 2 and nones[1][-2] == "--yes"
    assert run_lock.read_lock(world.root) == (False, None) and run.profile


NO_APPLIED_LINE = {"stdout:installs.0.applied.state": "unknown", "stdout:installs.0.applied.reason": "ledger-without-applied"}


def test_restore_after_an_interrupted_apply_re_applies_the_saved_profile_though_the_ledger_has_no_applied_line(world):
    """CMM-011 item 5: the manager clears the ledger's `applied` line on the first write of an apply, so a run whose own
    apply was interrupted leaves none. The run folder shows it (applied.json holds a null digest); the restore applies restore.json's profile."""
    run = started(world)
    pr._record_applied(run, None)                          # the run's own apply began and did not finish
    world.fake.add(answer("status-reported", patch=NO_APPLIED_LINE),
                   answer("profile-apply-dry-run", patch={"stdout:profile.name": "play"}),
                   answer("profile-apply-performed", when=["--yes"], patch={"stdout:profile.name": "play"}),
                   answer("profile-delete-deleted", patch={"stdout:name": run.profile}),
                   owner_status())
    assert pr.main(["restore", "--run-dir", str(world.run_dir)]) == 0
    applies = [c for c in world.fake.calls[4:] if c[:2] == ["profile", "apply"]]
    assert [c[2] for c in applies] == ["play", "play"] and applies[1][-2] == "--yes"
    assert run_lock.read_lock(world.root) == (False, None) and (world.run_dir / pr.RESTORED_FILE).is_file()


def test_restore_after_an_interrupted_apply_applies_none_when_the_run_saved_nothing(world):
    run = nothing_before(world)
    pr._record_applied(run, None)
    world.fake.add(answer("status-reported", patch=NO_APPLIED_LINE),
                   answer("profile-apply-dry-run", patch={"stdout:profile.name": "none"}),
                   answer("profile-apply-performed", when=["--yes"]), answer("profile-delete-deleted"),
                   answer("status-reported", patch={"stdout:installs.0.applied.name": "none"}))
    assert pr.main(["restore", "--run-dir", str(world.run_dir)]) == 0
    nones = [c for c in world.fake.calls if c[:3] == ["profile", "apply", "none"]]
    assert len(nones) == 2 and nones[1][-2] == "--yes"


def test_restore_still_refuses_a_missing_applied_line_when_the_runs_apply_was_not_interrupted(world):
    run = started(world)                                   # applied.json holds the digest: the apply finished
    world.fake.add(answer("status-reported", patch=NO_APPLIED_LINE))
    assert pr.main(["restore", "--run-dir", str(world.run_dir)]) == pr.EXIT_REFUSED
    assert "ledger-without-applied" in (world.run_dir / pr.LOG_FILE).read_text()
    assert not any(c[:2] == ["profile", "apply"] and c[2] == "play" for c in world.fake.calls[4:])
    assert run_lock.read_lock(world.root)[0]


def test_status_with_a_run_says_whether_its_profile_is_in_place(world, capsys):
    run = started(world)
    world.fake.add(answer("status-reported", patch={"stdout:installs.0.applied.name": run.profile}),
                   answer("status-reported", patch={"stdout:installs.0.applied.name": run.profile}))
    assert pr.main(["status", "--run-dir", str(world.run_dir), "--expect-run"]) == 0
    assert "its profile" in capsys.readouterr().out
    world.fake.add(answer("status-reported", patch={"stdout:installs.0.applied.name": run.profile,
                                                   "stdout:installs.0.drift": [{"reason": "file-modified", "subject": "civ4ml/civ4ml.ini",
                                                                                "sentence": "x"}]}),
                   answer("status-reported", patch={"stdout:installs.0.applied.name": run.profile,
                                                   "stdout:installs.0.drift": [{"reason": "file-modified", "subject": "civ4ml/civ4ml.ini",
                                                                                "sentence": "x"}]}))
    assert pr.main(["status", "--run-dir", str(world.run_dir), "--expect-run"]) == pr.EXIT_REFUSED
    assert "file-modified civ4ml/civ4ml.ini" in capsys.readouterr().out


def test_a_pack_argument_carries_load_only_and_a_target_filter():
    """`--pack ID:target=mod:Caveman2Cosmos` is passed on as the manager's `--pack-target` (wpf run 5, issue 1)."""
    assert pr.parse_pack("rapid_rotator") == pr.mgr.PackSpec("rapid_rotator")
    assert pr.parse_pack("rapid_rotator:target=mod:Caveman2Cosmos") == pr.mgr.PackSpec("rapid_rotator", False, ("mod:Caveman2Cosmos",))
    assert pr.parse_pack("p:load-only:target=bts:target=mod:C2C") == pr.mgr.PackSpec("p", True, ("bts", "mod:C2C"))
    for bad in ("", ":load-only", "p:target=", "p:target=mod:", "p:target=steam", "p:load", "p:target=mod:A:B", "p:target=mod:A,B"):
        with pytest.raises(ValueError):
            pr.parse_pack(bad)
    with pytest.raises(ValueError):   # the same target twice: the manager would say profile-invalid
        pr.build_spec([], False, [], [], ["p:target=bts:target=BTS"], {})
    spec = pr.build_spec([], False, [], [], ["flexible_space", "rapid_rotator:target=mod:Caveman2Cosmos"], {})
    assert spec.arguments() == ["--pack", "flexible_space", "--pack", "rapid_rotator", "--pack-target", "rapid_rotator=mod:Caveman2Cosmos"]


def test_stage_words_resolve_to_the_canonical_stages(tmp_path):
    words = pr.stage_words(tmp_path / "loader")
    spec = pr.build_spec(["loader", "play", "test"], True, ["crash_loop_limit=3"], ["minimap@test:trace=on"], ["flexible_space:load-only"], words)
    assert spec.stages == (str(tmp_path / "loader" / "stage" / "play-version"), str(words["play"][0]), str(words["test"][0]))
    assert spec.modules[0].stage == str(words["test"][0]) and spec.modules[0].keys == (("trace", "on"),)
    with pytest.raises(ValueError):
        pr.build_spec(["relative"], False, [], [], [], words)


def test_restage_runs_the_producer_targets_of_the_named_stages_only(tmp_path):
    words = pr.stage_words(tmp_path / "loader")
    spec = pr.build_spec(["loader", "test", "/elsewhere"], True, [], [], [], words)
    ran, said = [], []

    class CP:
        returncode = 0

    pr.restage(spec, words, said.append, run=lambda argv, check: ran.append(argv) or CP())
    assert ran == [["make", "-C", str(tmp_path / "loader"), "stage-play"], ["make", "-C", str(words["test"][1]), "stage-test"]]
    assert any("/elsewhere" in s and "not rebuilt" in s for s in said)


def test_a_confirmation_that_answers_dry_run_is_a_contract_error_not_an_applied_profile(world):
    world.fake.add(owner_status(), answer("profile-new-replaced"), answer("profile-apply-dry-run"),
                   answer("profile-apply-dry-run", when=["--yes"]))             # a manager that ignored --yes
    assert pr.main(apply_args(world)) == pr.EXIT_CONTRACT
    log = (world.run_dir / pr.LOG_FILE).read_text()
    assert "'dry-run'" in log and "performed or nothing" in log
    assert not (world.run_dir / "plan-performed.json").exists()
    assert json.loads((world.run_dir / pr.APPLIED_FILE).read_text())["digest"] is None     # no digest was taken as applied


def test_a_dry_run_that_answers_performed_is_a_contract_error(world):
    world.fake.add(owner_status(), answer("profile-new-replaced"), answer("profile-apply-performed"))
    assert pr.main(apply_args(world)) == pr.EXIT_CONTRACT
    assert "'performed'" in (world.run_dir / pr.LOG_FILE).read_text() and [c[:2] for c in world.fake.calls].count(["profile", "apply"]) == 1


def test_a_restore_confirmation_with_a_wrong_outcome_is_a_contract_error_and_the_run_stays_open(world):
    run = started(world)
    world.fake.add(in_place(run), answer("profile-apply-dry-run", patch={"stdout:profile.name": "play"}),
                   answer("profile-apply-dry-run", when=["--yes"], patch={"stdout:profile.name": "play"}))
    assert pr.main(["restore", "--run-dir", str(world.run_dir)]) == pr.EXIT_CONTRACT
    assert run_lock.read_lock(world.root)[0] and not (world.run_dir / pr.RESTORED_FILE).exists()
    assert not any(c[:2] == ["profile", "delete"] for c in world.fake.calls)


def test_a_stale_digest_is_refused_by_the_manager_and_nothing_is_confirmed(world, monkeypatch):
    """The fake holds ``--yes`` to the served plan's digest: a harness that sent another one would meet plan-changed."""
    monkeypatch.setattr(pr.mgr, "plan_digest", lambda reply: "plan:" + "0" * 64)
    world.fake.add(owner_status(), answer("profile-new-replaced"), answer("profile-apply-dry-run"),
                   answer("profile-apply-performed", when=["--yes"]))
    assert pr.main(apply_args(world)) == pr.EXIT_REFUSED
    assert (world.run_dir / "plan-changed.json").is_file() and not (world.run_dir / "plan-performed.json").exists()
    assert len(world.fake.left) == 1                                            # the scripted `performed` was never served


def applied_status(run, **more) -> dict:
    return answer("status-reported", patch={"stdout:installs.0.applied.name": run.profile,
                                            "stdout:installs.0.applied.digest": "profile:" + "a" * 64, **more})


def test_check_run_applied_compares_the_digest_the_run_recorded(world):
    run = started(world)
    assert json.loads((world.run_dir / pr.APPLIED_FILE).read_text())["digest"] == "profile:" + "a" * 64
    world.fake.add(applied_status(run), applied_status(run, **{"stdout:installs.0.applied.digest": "profile:" + "b" * 64}))
    client = pr.manager_client(None)
    assert pr.check_run_applied(run, client) == []
    why = pr.check_run_applied(run, client)
    assert len(why) == 1 and "profile:" + "b" * 64 in why[0] and "not the one the run applied" in why[0]


@pytest.mark.parametrize("damage", ["missing", "unreadable", "wrong-schema"])
def test_check_run_applied_does_not_pass_on_an_unreadable_record(world, damage):
    run = started(world)
    path = world.run_dir / pr.APPLIED_FILE
    if damage == "missing":
        path.rename(path.with_name("applied.moved"))
    else:
        path.write_text("not json" if damage == "unreadable" else json.dumps({"schema": "x", "version": 1}))
    world.fake.add(applied_status(run))
    why = pr.check_run_applied(run, pr.manager_client(None))
    assert len(why) == 1 and "cannot compare the applied digest" in why[0] and pr.APPLIED_FILE in why[0]


def test_a_later_phase_that_stops_after_the_profile_was_replaced_leaves_no_stale_digest(world):
    run = started(world)                                                         # phase 1 applied profile:aaaa
    world.fake.add(answer("profile-new-replaced"), refusal("profile apply", "unmanaged-module"))
    assert pr.main(apply_args(world)) == pr.EXIT_REFUSED                         # phase 2 replaced the profile, then was refused
    assert json.loads((world.run_dir / pr.APPLIED_FILE).read_text())["digest"] is None
    world.fake.add(applied_status(run))                                          # the folder still holds phase 1's digest
    why = pr.check_run_applied(run, pr.manager_client(None))
    assert len(why) == 1 and "did not finish" in why[0]


def test_a_failed_phase_says_how_to_end_the_run_and_a_second_start_in_a_left_over_folder_is_a_refusal(world):
    world.fake.add(owner_status(), answer("profile-new-replaced"), refusal("profile apply", "unmanaged-module"))
    assert pr.main(apply_args(world)) == pr.EXIT_REFUSED
    assert f"civ4-test profile restore --run-dir {world.run_dir}" in (world.run_dir / pr.LOG_FILE).read_text()
    # an aborted start: run.json is gone, restore.json is left; the next start is a refusal naming the file, not a traceback
    run_lock.release(world.root, pr.Run.load(world.run_dir).run_id)
    (world.run_dir / pr.RUN_FILE).write_text("x")
    other = world.run_dir.parent / "r2"
    other.mkdir()
    (other / pr.RESTORE_FILE).write_text("x")
    world.fake.add(owner_status())
    assert pr.main(apply_args(world, "--run-dir", str(other))) == pr.EXIT_REFUSED
    assert pr.RESTORE_FILE in (other / pr.LOG_FILE).read_text() and run_lock.read_lock(world.root) == (False, None)


def test_a_run_folder_is_not_moved_by_a_different_target_or_game_dir(world, tmp_path):
    started(world)
    assert pr.main(apply_args(world, "--target", "gog")) == pr.EXIT_USAGE
    assert "do not move it" in (world.run_dir / pr.LOG_FILE).read_text()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    assert pr.main(["apply", "--run-dir", str(world.run_dir), "--game-dir", str(elsewhere), "--stage", "/s/loader", "--loader"]) == pr.EXIT_USAGE


def test_restage_reports_a_make_that_cannot_run_instead_of_a_traceback(tmp_path):
    words = pr.stage_words(tmp_path / "loader")
    spec = pr.build_spec(["test"], False, [], [], [], words)

    def no_make(argv, check):
        raise FileNotFoundError(2, "No such file or directory")

    with pytest.raises(pr.RunError, match="could not be run"):
        pr.restage(spec, words, lambda s: None, run=no_make)


def prefix_of(call: list[str]) -> str | None:
    return call[call.index("--prefix") + 1] if "--prefix" in call else None


def apply_calls(calls: list[list[str]]) -> list[list[str]]:
    return [c for c in calls if c[:2] == ["profile", "apply"]]


def test_the_prefix_status_reports_is_passed_on_every_apply_and_on_both_restore_calls(world):
    run = started(world)
    want = str(world.sandbox / "home/.local/share/Steam/steamapps/compatdata/8800/pfx")
    assert pr.Run.load(world.run_dir).prefix == want
    world.fake.add(answer("profile-new-replaced"), answer("profile-apply-dry-run"), answer("profile-apply-performed", when=["--yes"]))
    assert pr.main(apply_args(world)) == 0                    # a second phase of the same run
    world.fake.add(in_place(run), answer("profile-apply-dry-run", patch={"stdout:profile.name": "play"}),
                   answer("profile-apply-performed", when=["--yes"], patch={"stdout:profile.name": "play"}),
                   answer("profile-delete-deleted", patch={"stdout:name": run.profile}),
                   owner_status())   # the independent restore check reads status once more (H7)
    assert pr.main(["restore", "--run-dir", str(world.run_dir)]) == 0
    applies = apply_calls(world.fake.calls)
    assert len(applies) == 6                                  # first phase (2), second phase (2), restore (2)
    assert [prefix_of(c) for c in applies] == [want] * 6
    assert all(c.index("--prefix") < c.index("--json") for c in applies)


def test_no_prefix_is_passed_when_status_reports_none(world):
    world.fake.add(owner_status(**{"stdout:installs.0.install.prefix": None}), answer("profile-new-replaced"),
                   answer("profile-apply-dry-run"), answer("profile-apply-performed", when=["--yes"]))
    assert pr.main(apply_args(world)) == 0
    run = pr.Run.load(world.run_dir)
    assert run.prefix is None
    world.fake.add(in_place(run), answer("profile-apply-dry-run", patch={"stdout:profile.name": "play"}),
                   answer("profile-apply-performed", when=["--yes"], patch={"stdout:profile.name": "play"}),
                   answer("profile-delete-deleted", patch={"stdout:name": run.profile}),
                   owner_status())   # the independent restore check reads status once more (H7)
    assert pr.main(["restore", "--run-dir", str(world.run_dir)]) == 0
    # the restore's status (the in_place answer) is the stock fixture, which does report one: only what the run recorded is judged here
    first = apply_calls(world.fake.calls)[:2]
    assert [prefix_of(c) for c in first] == [None, None]


def test_the_fake_refuses_a_pack_touching_apply_without_a_prefix_as_the_real_manager_does(tmp_path):
    fake = FakeManager(tmp_path / "f", tmp_path / "sb", pack_profiles=["play"])
    fake.add(answer("profile-apply-dry-run"))
    base = ["profile", "apply", "play", "--store", "steam", "--game-dir", str(tmp_path / "g")]
    import subprocess
    import sys
    env = fake.env()
    run = lambda *more: subprocess.run([str(fake.binary), *base, *more, "--json"], capture_output=True, text=True, env=env)   # noqa: E731
    refused = run()
    assert refused.returncode == 1 and json.loads(refused.stderr)["reason"] == "root-unset" and "prefix" in refused.stderr
    assert fake.left                                           # the refusal took no scripted answer
    ok = run("--prefix", str(tmp_path / "pfx"))
    assert ok.returncode == 0, (ok.stderr, sys.executable)
    assert fake.calls[-1][-3:-1] == ["--prefix", str(tmp_path / "pfx")]


def test_a_pack_touching_apply_of_the_harness_reaches_the_manager_with_the_prefix(world):
    world.fake.add(owner_status(), answer("profile-new-replaced"), answer("profile-apply-dry-run"),
                   answer("profile-apply-performed", when=["--yes"]))
    assert pr.main(apply_args(world, "--pack", "rapid_rotator")) == 0     # the fake refuses root-unset without --prefix for a profile with a pack
    assert all(prefix_of(c) for c in apply_calls(world.fake.calls))


def test_no_harness_source_writes_a_play_profile():
    root = pathlib.Path(__file__).resolve().parents[2] / "harness"
    for path in root.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert '"--purpose", "play"' not in text and "purpose play" not in text.replace("purpose play`", ""), path.name
    assert os.path.basename(pr.__file__) == "profile_run.py"


def test_a_pack_stage_word_resolves_to_the_map_scripts_build_stage(monkeypatch, tmp_path):
    monkeypatch.setenv("CIV4_MAP_SCRIPTS_REPO", str(tmp_path / "ms"))
    spec = pr.build_spec(["pack:flexible_space"], False, [], [], [], {})
    assert spec.stages == (str(tmp_path / "ms" / "build" / "stage" / "flexible_space"),)
    monkeypatch.delenv("CIV4_MAP_SCRIPTS_REPO")
    monkeypatch.setenv("CIV4_HARNESS_INI", str(tmp_path / "none.ini"))
    with pytest.raises(ValueError, match="CIV4_MAP_SCRIPTS_REPO"):
        pr.build_spec(["pack:flexible_space"], False, [], [], [], {})


# ---- the manager binary a run applied with is the one it restores with (run 7 issue 3)


def test_apply_records_the_resolved_manager_binary_and_its_sha256_in_run_json(world, capsys):
    import hashlib

    happy(world)
    assert pr.main(apply_args(world)) == 0
    rec = json.loads((world.run_dir / pr.RUN_FILE).read_text())
    assert rec["manager_bin"] == str(world.fake.binary)
    assert rec["manager_sha256"] == hashlib.sha256(world.fake.binary.read_bytes()).hexdigest()
    out = capsys.readouterr().out
    assert str(world.fake.binary) in out and rec["manager_sha256"] in out and "CIV4ML_MANAGER_BIN" in out


def test_apply_without_the_variable_says_it_chose_the_installed_binary(world, monkeypatch, capsys):
    import shutil

    link = world.fake.binary                                                      # the guard refuses a file literally named civ4ml-manager
    monkeypatch.delenv("CIV4ML_MANAGER_BIN")
    monkeypatch.setattr(shutil, "which", lambda name, *a, **k: str(link) if name == "civ4ml-manager" else None)
    happy(world)
    assert pr.main(apply_args(world)) == 0
    out = capsys.readouterr().out
    assert str(link) in out and "from PATH" in out and "installed binary" in out
    assert json.loads((world.run_dir / pr.RUN_FILE).read_text())["manager_bin"] == str(link)


def restore_answers(world, run) -> None:
    world.fake.add(in_place(run), answer("profile-apply-dry-run", patch={"stdout:profile.name": "play"}),
                   answer("profile-apply-performed", when=["--yes"], patch={"stdout:profile.name": "play"}),
                   answer("profile-delete-deleted", patch={"stdout:name": run.profile}),
                   owner_status())   # the independent restore check reads status once more (H7)


def test_restore_reuses_the_recorded_binary_when_the_variable_is_unset(world, monkeypatch):
    run = started(world)
    restore_answers(world, run)
    monkeypatch.delenv("CIV4ML_MANAGER_BIN")
    monkeypatch.setenv("PATH", str(world.tmp / "nowhere"))                       # no installed binary to fall back on either
    assert pr.main(["restore", "--run-dir", str(world.run_dir)]) == 0
    assert "recorded by the run" in (world.run_dir / pr.LOG_FILE).read_text()


def test_restore_refuses_a_missing_recorded_binary_and_changes_nothing(world, monkeypatch):
    run = started(world)
    restore_answers(world, run)
    before = len(world.fake.calls)
    world.fake.binary.rename(world.fake.binary.with_name("moved"))
    monkeypatch.delenv("CIV4ML_MANAGER_BIN")
    assert pr.main(["restore", "--run-dir", str(world.run_dir)]) == pr.EXIT_REFUSED
    assert "is missing" in (world.run_dir / pr.LOG_FILE).read_text()
    assert len(world.fake.calls) == before and not (world.run_dir / pr.RESTORED_FILE).exists()
    assert run_lock.read_lock(world.root)[0]


def test_restore_refuses_a_recorded_binary_whose_hash_differs(world):
    run = started(world)
    restore_answers(world, run)
    before = len(world.fake.calls)
    with open(world.fake.binary, "a", encoding="utf-8") as fh:
        fh.write("# changed\n")
    assert pr.main(["restore", "--run-dir", str(world.run_dir)]) == pr.EXIT_REFUSED
    text = (world.run_dir / pr.LOG_FILE).read_text()
    assert "now hashes to" in text and "different civ4ml-manager" in text
    assert len(world.fake.calls) == before and not (world.run_dir / pr.RESTORED_FILE).exists()


def test_a_manager_named_by_the_variable_that_differs_from_the_recorded_one_is_refused(world, monkeypatch):
    run = started(world)
    restore_answers(world, run)
    other = world.tmp / "other-manager"
    other.write_text("#!/bin/sh\nexit 99\n")
    other.chmod(0o755)
    monkeypatch.setenv("CIV4ML_MANAGER_BIN", str(other))
    assert pr.main(["restore", "--run-dir", str(world.run_dir)]) == pr.EXIT_REFUSED
    assert "A run keeps the binary it started with" in (world.run_dir / pr.LOG_FILE).read_text()


def test_status_json_prints_what_is_applied_and_the_packs_and_nothing_else(world, capsys):
    """A guided script reads the packs (each script's availability and unmet requirements) from `profile status --json`."""
    import json
    run = started(world)
    packs = {"packs": [{"id": "rapid_rotator", "version": "0.1.0", "title": "t", "presence": "installed", "state": "enabled", "problems": [], "offers": [],
                        "scripts": [{"id": "earth_c2c", "name": "C2C_RapidRotatorEarth", "display": "d", "target": "mod:Caveman2Cosmos", "availability": "unavailable",
                                     "reasons": ["latitude is required"], "requirements": [{"module": "latitude", "level": "required", "met": False}]}]}], "notices": []}
    patch = {"stdout:installs.0.applied.name": run.profile, "stdout:installs.0.packs": packs}
    world.fake.add(answer("status-reported", patch=patch), answer("status-reported", patch=patch))
    capsys.readouterr()
    assert pr.main(["status", "--run-dir", str(world.run_dir), "--json"]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert set(doc) == {"applied", "packs"} and doc["applied"]["name"] == run.profile
    pack = doc["packs"][0]
    assert (pack["id"], pack["version"], pack["state"]) == ("rapid_rotator", "0.1.0", "enabled")
    script = pack["scripts"][0]
    assert script["name"] == "C2C_RapidRotatorEarth" and script["availability"] == "unavailable" and script["reasons"] == ["latitude is required"]


def test_pack_views_read_the_documented_shape_and_skip_what_is_not_it():
    entry = {"packs": {"packs": [{"id": "a", "version": "1.0.0", "state": "load-only", "presence": "installed",
                                  "scripts": [{"id": "s", "name": "A_Script", "target": "bts", "availability": "available", "reasons": [],
                                               "requirements": [{"module": "minimap", "level": "conditional", "met": False}, {"module": "x", "met": True}]}, "junk"]},
                                 "junk", {"no": "id"}]}}
    views = mgr.pack_views(entry)
    assert [v.id for v in views] == ["a"] and views[0].state == "load-only" and views[0].script("A_Script").unmet() == ["minimap (conditional)"]
    assert mgr.pack_views({}) == [] and mgr.pack_views({"packs": "x"}) == []


# ------------------------------------------------------------------------------------------------ `profile plan`: the plan of a profile, never applied

def plan_args(w, *more) -> list[str]:
    return ["plan", "--game-dir", str(w.game), "--out", str(w.tmp / "out"), "--stage", "/s/pack", "--pack", "rapid_rotator", *more]


def test_plan_writes_a_test_profile_saves_its_dry_run_plan_deletes_the_profile_and_takes_no_run_lock(world):
    """`pack-phase5 --plan-only` (the GOG install target with no launch): the manager's plan for a pack-only test profile, read and never
    confirmed. No run is started: no lock, no run.json, nothing applied, and the test profile is deleted again."""
    world.fake.add(owner_status(), answer("profile-new-created"), answer("profile-apply-dry-run"), answer("profile-delete-deleted"), owner_status())
    assert pr.main(plan_args(world)) == 0
    calls = world.fake.calls
    assert [c[:2] for c in calls] == [["status", "--store"], ["profile", "new"], ["profile", "apply"], ["profile", "delete"]]
    name = calls[1][2]
    assert name.startswith("test-plan-") and calls[1][3:5] == ["--purpose", "test"] and "--replace" not in calls[1]
    assert calls[2][2] == name and "--yes" not in calls[2] and calls[3][2] == name
    plan = json.loads((world.tmp / "out" / pr.PLAN_ONLY_FILE).read_text())
    assert plan["outcome"] == "dry-run" and plan["plan"]["actions"]
    assert not run_lock.read_lock(world.root)[0] and not (world.tmp / "out" / pr.RUN_FILE).exists()
    assert sorted(p.relative_to(world.game).as_posix() for p in world.game.rglob("*")) == world.before


def test_plan_deletes_the_test_profile_when_the_dry_run_is_refused(world):
    world.fake.add(owner_status(), answer("profile-new-created"), refusal("profile apply", "unledgered-file"), answer("profile-delete-deleted"), owner_status())
    assert pr.main(plan_args(world)) == pr.EXIT_REFUSED
    calls = world.fake.calls
    assert calls[-1][:2] == ["profile", "delete"] and calls[-1][2] == calls[1][2]
    assert not (world.tmp / "out" / pr.PLAN_ONLY_FILE).exists()


def test_plan_takes_no_performed_reply_for_a_plan_and_still_deletes_the_profile(world):
    world.fake.add(owner_status(), answer("profile-new-created"), answer("profile-apply-performed"), answer("profile-delete-deleted"), owner_status())
    assert pr.main(plan_args(world)) == pr.EXIT_CONTRACT
    assert world.fake.calls[-1][:2] == ["profile", "delete"]


# ------------------------------------------------------------------------------------------------------------------ H7: independent restore check

DOCS_REL = "home/.local/share/Steam/steamapps/compatdata/8800/pfx/drive_c/users/steamuser/Documents/My Games/Beyond the Sword"


def restore_then_status(run, world):
    world.fake.add(in_place(run), answer("profile-apply-dry-run", patch={"stdout:profile.name": "play"}),
                   answer("profile-apply-performed", when=["--yes"], patch={"stdout:profile.name": "play"}),
                   answer("profile-delete-deleted", patch={"stdout:name": run.profile}),
                   owner_status())   # the independent check's own status read: the saved profile is back


def start_with_ini(world, text=b"[CONFIG]\nHidePythonExceptions = 0\n"):
    ini = world.sandbox / DOCS_REL / pr.INI_NAME
    ini.parent.mkdir(parents=True)
    ini.write_bytes(text)
    return started(world), ini


def test_the_start_records_the_ini_hash_and_the_applied_state_as_a_baseline(world):
    run, ini = start_with_ini(world)
    base = json.loads((world.run_dir / pr.RESTORE_FILE).read_text())["baseline"]
    assert base["ini"] == {"path": str(ini), "resolved": os.path.realpath(ini), "sha256": pr.file_sha256(ini)}
    assert base["residue"] == {"unmanaged": [], "drift": []}
    assert base["applied"] == {"state": "profile", "name": "play", "digest": "profile:" + "a" * 64}


def test_an_unchanged_ini_and_profile_pass_the_independent_check_on_lines_of_its_own(world, capsys):
    run, ini = start_with_ini(world)
    restore_then_status(run, world)
    assert pr.main(["restore", "--run-dir", str(world.run_dir)]) == 0
    out = capsys.readouterr().out
    assert "independent restore check: CivilizationIV.ini sha256" in out and "MISMATCH" not in out
    doc = json.loads((world.run_dir / pr.RESTORE_CHECK_FILE).read_text())
    assert doc["ok"] is True and doc["differences"] == [] and doc["before"] == doc["after"]


def test_a_changed_ini_fails_the_independent_check_even_though_the_restore_itself_finished(world, capsys):
    run, ini = start_with_ini(world)
    restore_then_status(run, world)
    ini.write_bytes(b"[CONFIG]\nHidePythonExceptions = 1\n")   # the guard's edit that was never put back
    assert pr.main(["restore", "--run-dir", str(world.run_dir)]) == pr.EXIT_IO
    out = capsys.readouterr().out
    assert "independent restore check: MISMATCH: CivilizationIV.ini changed" in out and "1 difference(s)" in out
    doc = json.loads((world.run_dir / pr.RESTORE_CHECK_FILE).read_text())
    assert doc["ok"] is False and len(doc["differences"]) == 1
    assert (world.run_dir / pr.RESTORED_FILE).is_file() and run_lock.read_lock(world.root) == (False, None)


def test_a_different_applied_profile_after_the_restore_fails_the_independent_check(world):
    run, ini = start_with_ini(world)
    world.fake.add(in_place(run), answer("profile-apply-dry-run", patch={"stdout:profile.name": "play"}),
                   answer("profile-apply-performed", when=["--yes"], patch={"stdout:profile.name": "play"}),
                   answer("profile-delete-deleted", patch={"stdout:name": run.profile}),
                   owner_status(**{"stdout:installs.0.applied.name": "other"}))
    assert pr.main(["restore", "--run-dir", str(world.run_dir)]) == pr.EXIT_IO
    doc = json.loads((world.run_dir / pr.RESTORE_CHECK_FILE).read_text())
    assert any("applied profile: play" in d for d in doc["differences"])


def test_an_ini_that_was_absent_and_stays_absent_passes_and_a_restore_json_without_a_baseline_says_so(world, capsys):
    run = started(world)   # the synthetic install has no documents folder on disk: no ini
    assert json.loads((world.run_dir / pr.RESTORE_FILE).read_text())["baseline"]["ini"]["sha256"] is None
    rec_path = world.run_dir / pr.RESTORE_FILE
    rec = json.loads(rec_path.read_text())
    del rec["baseline"]
    rec_path.write_text(json.dumps(rec))
    restore_then_status(run, world)
    assert pr.main(["restore", "--run-dir", str(world.run_dir)]) == 0
    assert "independent restore check: not made" in capsys.readouterr().out
    assert not (world.run_dir / pr.RESTORE_CHECK_FILE).exists()


def test_a_second_restore_of_a_run_whose_independent_check_failed_does_not_turn_the_mismatch_into_exit_0(world, capsys):
    run, ini = start_with_ini(world)
    restore_then_status(run, world)
    ini.write_bytes(b"[CONFIG]\nHidePythonExceptions = 1\n")
    assert pr.main(["restore", "--run-dir", str(world.run_dir)]) == pr.EXIT_IO
    capsys.readouterr()
    assert pr.main(["restore", "--run-dir", str(world.run_dir)]) == pr.EXIT_IO   # already restored, nothing touched, still the owner's decision
    assert "already restored" in capsys.readouterr().out


def test_a_symlinked_ini_is_hashed_through_the_link_and_a_change_of_its_target_is_a_mismatch(world, capsys):
    ini_dir = world.sandbox / DOCS_REL
    ini_dir.mkdir(parents=True)
    target = world.sandbox / "real.ini"
    target.write_bytes(b"[CONFIG]\nA = 1\n")
    (ini_dir / pr.INI_NAME).symlink_to(target)
    run = started(world)
    base = json.loads((world.run_dir / pr.RESTORE_FILE).read_text())["baseline"]
    assert base["ini"]["sha256"] == pr.file_sha256(target) and base["ini"]["resolved"] == os.path.realpath(target)
    restore_then_status(run, world)
    target.write_bytes(b"[CONFIG]\nA = 2\n")
    assert pr.main(["restore", "--run-dir", str(world.run_dir)]) == pr.EXIT_IO
    assert "MISMATCH: CivilizationIV.ini changed" in capsys.readouterr().out


def test_a_new_unmanaged_or_drifted_file_is_a_difference_and_equal_lists_are_not():
    before = {"ini": {"path": "p", "resolved": "p", "sha256": "a"}, "applied": {"state": "nothing", "name": None, "digest": None},
              "residue": {"unmanaged": [], "drift": []}}
    same = json.loads(json.dumps(before))
    assert pr.compare_baseline(before, same) == []
    left = json.loads(json.dumps(before))
    left["residue"]["unmanaged"] = ['{"path": "civ4ml/modules/x.dll", "reason": "no-record"}']
    assert any("unmanaged list differs" in d for d in pr.compare_baseline(before, left))
    old = {k: v for k, v in before.items() if k != "residue"}      # a baseline from before the residue was recorded
    assert pr.compare_baseline(old, left) == []


INSTALLED = ["civ4ml/core.dll", "civ4ml/modules/minimap.dll", "version.dll"]


def install_files(world, *more) -> None:
    """What the manager placed: the files in the game folder and its record of them."""
    for name in (*INSTALLED, *more):
        (world.game / name).parent.mkdir(parents=True, exist_ok=True)
        (world.game / name).write_bytes(b"old")
    world.fake.write_record([*INSTALLED, *more])


def check_doc(world) -> dict:
    return json.loads((world.run_dir / pr.RESTORE_CHECK_FILE).read_text())


def test_a_stage_changed_during_the_run_is_caught_by_the_installed_files(world, capsys):
    install_files(world)
    run = started(world)
    restore_then_status(run, world)                     # the same profile, name and digest after the restore
    (world.game / "version.dll").write_bytes(b"new")    # what the restore's apply installs from a stage that changed during the run
    (world.game / "civ4ml/core.dll").rename(world.tmp / "core.dll")
    (world.game / "civ4ml/extra.dll").write_bytes(b"new")
    world.fake.write_record([*INSTALLED, "civ4ml/extra.dll"])
    assert pr.main(["restore", "--run-dir", str(world.run_dir)]) == pr.EXIT_IO
    out = capsys.readouterr().out
    assert "MISMATCH: installed file changed: version.dll: sha256" in out
    assert "MISMATCH: installed file missing: civ4ml/core.dll" in out
    assert "MISMATCH: installed file added: civ4ml/extra.dll" in out and "3 difference(s)" in out
    assert check_doc(world)["ok"] is False and check_doc(world)["installed_files"] == "compared"


def test_unchanged_installed_files_pass_and_what_the_game_writes_is_left_out(world, capsys):
    written = ["civ4ml/content/x/a.pyc", "civ4ml/civ4ml-1.log", "civ4ml/crash-ledger.txt"]
    install_files(world, *written)
    run = started(world)
    held = json.loads((world.run_dir / pr.RESTORE_FILE).read_text())["baseline"]["installed"]
    assert sorted(held["sha256"]) == sorted([*INSTALLED, "civ4ml/civ4ml.ini"]) and held["sha256"]["civ4ml/civ4ml.ini"] is None
    assert held["sha256"]["version.dll"] == pr.file_sha256(world.game / "version.dll")
    restore_then_status(run, world)
    for name in written:
        (world.game / name).write_bytes(b"written during the run")
    assert pr.main(["restore", "--run-dir", str(world.run_dir)]) == 0
    assert "and 3 installed file(s), are as before the run" in capsys.readouterr().out
    assert check_doc(world)["ok"] is True and check_doc(world)["differences"] == []


def test_a_restore_json_without_the_installed_files_is_not_compared_and_not_ok(world, capsys):
    install_files(world)
    run = started(world)
    rec_path = world.run_dir / pr.RESTORE_FILE
    rec = json.loads(rec_path.read_text())
    del rec["baseline"]["installed"]
    rec_path.write_text(json.dumps(rec))
    restore_then_status(run, world)
    (world.game / "version.dll").write_bytes(b"new")
    assert pr.main(["restore", "--run-dir", str(world.run_dir)]) == 0
    out = capsys.readouterr().out
    assert "installed files not compared" in out and "MISMATCH" not in out and "installed file(s)" not in out
    assert check_doc(world)["ok"] is None and check_doc(world)["installed_files"].startswith("not compared: ")
    assert pr.main(["restore", "--run-dir", str(world.run_dir)]) == 0
    assert "did not compare the installed files" in capsys.readouterr().out


@pytest.mark.parametrize("first, why", [(None, "no install record"), ("civ4ml-manager ledger 3", "format this harness does not know")])
def test_an_install_record_that_is_missing_or_newer_is_not_compared(world, capsys, first, why):
    path = world.fake.write_record([], first=first or "civ4ml-manager ledger 2")
    if first is None:
        path.rename(world.tmp / "gone")
    run = started(world)
    restore_then_status(run, world)
    assert pr.main(["restore", "--run-dir", str(world.run_dir)]) == 0
    assert why in capsys.readouterr().out and check_doc(world)["ok"] is None


def restored(world, run, change=lambda: None) -> int:
    restore_then_status(run, world)
    change()
    return pr.main(["restore", "--run-dir", str(world.run_dir)])


def test_an_installed_file_that_cannot_be_read_is_not_compared_and_is_named(world, capsys):
    install_files(world)
    (world.game / "version.dll").rename(world.tmp / "version.dll")
    (world.game / "version.dll").mkdir()                       # something is there, at both reads, that cannot be read as a file
    assert restored(world, started(world)) == 0
    out = capsys.readouterr().out
    assert "installed files not compared" in out and "cannot be read: version.dll" in out and "installed file(s)" not in out
    assert check_doc(world)["ok"] is None


@pytest.mark.parametrize("spoil, why", [
    (lambda t: t + "placed 00 - 1\n", "a line this harness does not know"),
    (lambda t: t.replace("placed ", "installed ", 1), "a line this harness does not know"),
    (lambda t: t[:-1], "does not end with a newline"),
    (lambda t: t.replace("version.dll", "version\0.dll"), "a NUL byte"),
    (lambda t: t.replace("\nruns 1", "\0\nruns 1"), "cannot be read"),
    (lambda t: t.replace("runs 1", "runs 1\nrun 1 install 0 -"), "an open run"),
])
def test_an_install_record_the_reader_does_not_understand_is_not_compared(world, capsys, spoil, why):
    install_files(world)
    path = world.fake.write_record(INSTALLED)
    path.write_text(spoil(path.read_text()))
    assert restored(world, started(world)) == 0
    assert why in capsys.readouterr().out and check_doc(world)["ok"] is None


def share_a_mod_folder(world) -> pathlib.Path:
    """A mod folder that two copies of the game use, as CMM-016 records it: the install's ``shares`` line and the folder's own record."""
    mod = world.tmp / "shared mods" / "C2C"
    (mod / "PrivateMaps").mkdir(parents=True)
    (mod / "PrivateMaps/a map.py").write_bytes(b"old")
    record = world.fake.write_record(INSTALLED)
    record.write_text(record.read_text().replace("runs 1\n", f"runs 1\nshares pack:a_map {'1' * 64} {mod}\n"))
    folder = record.parent.parent / "folders" / "0.ledger"
    folder.parent.mkdir()
    folder.write_text(f"civ4ml-manager folder 1\nfolder {mod}\nruns 1\nmarker set {'2' * 64}\n"
                      f"placed {'0' * 64} - 1 - - pack:a_map PrivateMaps/a map.py\n"
                      f"listing\tAssets/Modules/x.xml\t{'3' * 64}\tlf:09\ta_map\t-\nend\n")
    return mod


def test_the_files_of_a_shared_mod_folder_are_compared(world, capsys):
    install_files(world)
    mod = share_a_mod_folder(world)
    assert restored(world, started(world)) == 0
    assert "and 4 installed file(s), are as before the run" in capsys.readouterr().out
    assert str(mod / "PrivateMaps/a map.py") in check_doc(world)["after"]["installed"]["sha256"]


def test_a_changed_file_of_a_shared_mod_folder_is_a_difference(world, capsys):
    install_files(world)
    mod = share_a_mod_folder(world)
    assert restored(world, started(world), lambda: (mod / "PrivateMaps/a map.py").write_bytes(b"new")) == pr.EXIT_IO
    assert f"MISMATCH: installed file changed: {mod}/PrivateMaps/a map.py" in capsys.readouterr().out


@pytest.mark.parametrize("which, spoil, why", [
    ("folders", lambda t: t.replace("folder 1", "folder 2", 1), "a format this harness does not know"),
    ("folders", lambda t: t.removesuffix("end\n"), "is cut short"),
    ("folders", lambda t: t.replace("runs 1", "runs 1\nrun 1 install 0 pack:a_map"), "an open run"),
    ("folders", lambda t: t.replace("marker set", "marker pending"), "a line this harness does not know"),
    ("folders", lambda t: t.replace("folder /", "folder /elsewhere/", 1), "no record of the mod folder"),
    ("ledgers", lambda t: t.replace("shares pack:a_map", "shares"), "a line this harness does not know"),
    ("ledgers", lambda t: t.replace("ledger 2", "ledger 1"), "a line this harness does not know"),
])
def test_a_mod_folder_record_the_reader_does_not_understand_is_not_compared(world, capsys, which, spoil, why):
    install_files(world)
    share_a_mod_folder(world)
    path = next(world.tmp.rglob(f"{which}/0.ledger"))
    path.write_text(spoil(path.read_text()))
    assert restored(world, started(world)) == 0
    assert why in capsys.readouterr().out and check_doc(world)["ok"] is None


def test_a_changed_civ4ml_ini_is_a_difference(world, capsys):
    install_files(world)
    ini = world.game / "civ4ml/civ4ml.ini"
    ini.write_bytes(b"# from the profile play\n")
    run = started(world)
    assert restored(world, run, lambda: ini.write_bytes(b"# from another\n")) == pr.EXIT_IO
    assert "MISMATCH: installed file changed: civ4ml/civ4ml.ini" in capsys.readouterr().out


def test_a_repeated_restore_after_a_check_that_crashed_says_it_was_not_made(world, capsys, monkeypatch):
    run = started(world)

    def crash(*_args):
        raise pr.RunError("the manager failed", pr.EXIT_IO)

    monkeypatch.setattr(pr, "compare_baseline", crash)
    assert restored(world, run) == pr.EXIT_IO and not (world.run_dir / pr.RESTORE_CHECK_FILE).exists()
    capsys.readouterr()
    assert pr.main(["restore", "--run-dir", str(world.run_dir)]) == 0
    assert "independent restore check: not made: no result of it is recorded" in capsys.readouterr().out


def test_a_file_the_record_dropped_is_named_as_no_longer_recorded_not_as_missing(world, capsys):
    install_files(world)
    path = world.fake.write_record(INSTALLED)
    path.write_text(path.read_text().replace("placed ", "adopted "))
    run = started(world)
    assert restored(world, run, lambda: world.fake.write_record(INSTALLED[:2])) == pr.EXIT_IO
    out = capsys.readouterr().out
    assert "MISMATCH: installed file no longer in the manager's record: version.dll" in out and "installed file missing" not in out


def test_with_no_record_and_nothing_applied_a_left_over_civ4ml_ini_is_still_compared(tmp_path):
    ini = tmp_path / "civ4ml" / "civ4ml.ini"
    ini.parent.mkdir()
    ini.write_bytes(b"left over\n")
    env = {"XDG_STATE_HOME": str(tmp_path / "state")}

    def held() -> dict:
        return {"installed": install_record.installed_files("steam", tmp_path, "nothing", env)}

    before = held()
    assert before["installed"]["record"] is None
    ini.rename(tmp_path / "gone")
    assert install_record.differences(before, held()) == ["installed file missing: civ4ml/civ4ml.ini"]


def test_a_content_argument_resolves_stage_words_and_is_passed_on_as_content():
    words = {"gp": (pathlib.Path("/s/gp"), None, "")}
    spec = pr.build_spec(["gp", "/s/other"], False, [], [], [], words, ["gp_core@gp", "canals:mod=Canals", "gp_canals@gp:mod=Canals"])
    assert spec.content == (pr.mgr.ContentSpec("gp_core", "/s/gp"), pr.mgr.ContentSpec("canals", None, "Canals"),
                            pr.mgr.ContentSpec("gp_canals", "/s/gp", "Canals"))
    assert spec.arguments()[-6:] == ["--content", "gp_core@/s/gp", "--content", "canals:mod=Canals", "--content", "gp_canals@/s/gp:mod=Canals"]
    for bad in (["a", "a"], ["a@/nowhere"], ["a:mod"]):   # listed twice, an unlisted stage, a malformed key: all before the manager
        with pytest.raises(ValueError):
            pr.build_spec(["gp"], False, [], [], [], words, bad)
    opts = pr.argparse.ArgumentParser()
    pr.add_spec_arguments(opts)
    assert pr.spec_from(opts.parse_args(["--stage", "/s/gp", "--content", "x@/s/gp"])).content == (pr.mgr.ContentSpec("x", "/s/gp"),)


def test_a_run_names_a_content_stage_by_id_in_its_test_profile_and_installs_nothing(world):
    happy(world)
    args = apply_args(world, "--stage", "/s/gp", "--content", "gp_core@/s/gp:mod=Canals", "--content", "canals")
    assert pr.main(args) == 0
    new = world.fake.calls[1]
    assert new[3:6] == ["--purpose", "test", "--replace"]
    assert [new[i + 1] for i, a in enumerate(new) if a == "--content"] == ["gp_core@/s/gp:mod=Canals", "canals"]
    rec = json.loads((world.run_dir / "profile.json").read_text())
    assert rec["spec"]["content"] == [{"id": "gp_core", "stage": "/s/gp", "mod": "Canals"}, {"id": "canals", "stage": None, "mod": None}]
    after = sorted(p.relative_to(world.game).as_posix() for p in world.game.rglob("*"))
    assert after == world.before   # the harness wrote nothing in the game folder (CEF-007 items A and D)


def test_the_run_lock_has_one_place_whatever_the_work_folder_of_the_run(world, fake_proc):
    """A tool that is given no run folder looks for the lock there (`own_game.drive_gate`), so a run with its own ``--work-dir`` is found too."""
    import own_game

    happy(world)
    assert pr.main(apply_args(world, "--work-dir", str(world.tmp / "elsewhere"))) == 0
    assert run_lock.read_lock(world.root)[1]["run_dir"] == str(world.run_dir) and pr.Run.load(world.run_dir).root == world.root
    fake_proc.running(4242)
    with pytest.raises(own_game.NotOwnGame):
        own_game.drive_gate()


def test_a_test_profile_with_modules_and_no_listed_loader_is_applied_the_manager_pulls_the_loader_in(world):
    """CMM-014 item 12: every module implies the loader, so the manager decides; the harness refuses nothing of its own."""
    happy(world)
    args = [a for a in apply_args(world) if a != "--loader"]
    assert pr.main([*args, "--loader-option", "multiplayer=on"]) == 0
    new = world.fake.calls[1]
    assert new[:2] == ["profile", "new"] and "--module" in new and "--loader" not in new
    assert new[new.index("--loader-option") + 1] == "multiplayer=on"   # the manager reads an option as a selected loader: never dropped


# A play profile that itself holds content with a `mod/` root (CMM-012 item 5): the run starts over it, the restore
# re-applies it, and the files it placed in the mod's folder are compared like any installed file.
MOD_CONTENT = "Mods/Caveman2Cosmos/Assets/Modules/civgp_c2c/civgp_c2c_CIV4FeatureInfos.xml"
PLAY_CONTENT = {"stdout:installs.0.applied.profile.content": [{"id": "civgp_c2c", "mod": "Caveman2Cosmos"}],
                "stdout:installs.0.mod_content_installed": True}


def play_with_content(**more) -> dict:
    return owner_status(**PLAY_CONTENT, **more)


def start_over_content(world) -> pr.Run:
    install_files(world)
    placed = world.game / MOD_CONTENT
    placed.parent.mkdir(parents=True)
    placed.write_bytes(b"<rows/>")
    world.fake.write_record([*INSTALLED, MOD_CONTENT])
    world.fake.add(play_with_content(), answer("profile-new-replaced"), answer("profile-apply-dry-run"),
                   answer("profile-apply-performed", when=["--yes"]))
    assert pr.main(apply_args(world)) == 0
    run = pr.Run.load(world.run_dir)
    world.fake.add(in_place(run), answer("profile-apply-dry-run", patch={"stdout:profile.name": "play"}),
                   answer("profile-apply-performed", when=["--yes"], patch={"stdout:profile.name": "play"}),
                   answer("profile-delete-deleted", patch={"stdout:name": run.profile}),
                   play_with_content())
    return run


def test_a_play_profile_that_holds_mod_content_is_saved_re_applied_and_compared(world, capsys):
    start_over_content(world)
    saved = json.loads((world.run_dir / pr.RESTORE_FILE).read_text())
    assert saved["name"] == "play" and saved["applied"]["profile"]["content"] == [{"id": "civgp_c2c", "mod": "Caveman2Cosmos"}]
    assert pr.main(["restore", "--run-dir", str(world.run_dir)]) == 0
    applies = [c for c in world.fake.calls if c[:3] == ["profile", "apply", "play"]]
    assert len(applies) == 2 and "--yes" in applies[1]
    assert check_doc(world)["ok"] is True and "TEST BUILD" not in capsys.readouterr().out


def test_a_mod_folder_file_the_restore_did_not_put_back_fails_the_independent_check(world, capsys):
    start_over_content(world)
    (world.game / MOD_CONTENT).write_bytes(b"<changed/>")
    assert pr.main(["restore", "--run-dir", str(world.run_dir)]) == pr.EXIT_IO
    assert f"MISMATCH: installed file changed: {MOD_CONTENT}" in capsys.readouterr().out

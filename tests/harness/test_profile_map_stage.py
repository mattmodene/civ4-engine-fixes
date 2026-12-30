"""The test profile of a run that exercises a release module which needs a PDB map (CEF-006 item 4; EXT-005 item 19): the module is named from
its for-play stage, the map comes from a map-only test stage, and a profile without that stage is written and flagged. Over the fake manager and
synthetic stage folders (text files with stand-in names; no DLL, map or game byte)."""

from __future__ import annotations

import json

import pytest
from fake_manager import answer
from test_profile_run import owner_status, world  # noqa: F401  (the fixture: a synthetic game folder and the fake manager)

import profile_run as pr


def stage(root, kind, modules=(), maps=(), needs="gamedll-ready,pdb-map"):
    (root / "civ4ml" / "modules").mkdir(parents=True)
    (root / "stage.ini").write_text(f"[stage]\nformat=1\nkind={kind}\nproducer=synthetic\n")
    for name in modules:
        (root / "civ4ml" / "modules" / f"{name}.dll").write_text("stand-in\n")
        (root / "civ4ml" / "modules" / f"{name}.module.ini").write_text(f"[module]\nname={name}\nneeds={needs}\n")
    for name in maps:
        (root / "civ4ml" / "pdbmaps").mkdir(exist_ok=True)
        (root / "civ4ml" / "pdbmaps" / name).write_text("stand-in\n")
    return root


@pytest.fixture
def stages(world):
    base = world.tmp / "stages"
    return {"loader": stage(base / "loader", "for-play"), "play": stage(base / "play", "for-play", ["ext-c2c"]),
            "automation": stage(base / "automation", "developer", ["automation"], needs="session-gate"),
            "map": stage(base / "map", "test", maps=["synthetic-1.map"])}


def apply(world, stages, names, module_stage="play"):
    args = ["apply", "--run-dir", str(world.run_dir), "--game-dir", str(world.game), "--loader", "--module", "automation",
            "--module", f"ext-c2c@{stages[module_stage]}"]
    for name in names:
        args += ["--stage", str(stages[name])]
    world.fake.add(owner_status(), answer("profile-new-replaced"), answer("profile-apply-dry-run"),
                   answer("profile-apply-performed", when=["--yes"]))
    return pr.main(args)


def written(world):
    new = next(c for c in world.fake.calls if c[:2] == ["profile", "new"])
    return new, json.loads((world.run_dir / "profile.json").read_text())


def pairs(argv, flag):
    return [argv[i + 1] for i, word in enumerate(argv) if word == flag]


def test_the_profile_lists_the_loader_set_the_automation_module_the_for_play_module_and_the_map_stage(world, stages):
    assert apply(world, stages, ["loader", "automation", "play", "map"]) == 0
    new, profile = written(world)
    assert new[2].startswith("test-") and new[new.index("--purpose") + 1] == "test"
    assert "--loader" in new and pairs(new, "--stage") == [str(stages[n]) for n in ("loader", "automation", "play", "map")]
    assert pairs(new, "--module") == ["automation", f"ext-c2c@{stages['play']}"]
    assert profile["flags"] == []


def test_the_control_without_the_map_stage_is_written_without_it_and_flagged(world, stages):
    assert apply(world, stages, ["loader", "automation", "play"]) == 0
    new, profile = written(world)
    assert str(stages["map"]) not in new
    assert len(profile["flags"]) == 1 and "ext-c2c needs a PDB map" in profile["flags"][0]
    assert "FLAG: module ext-c2c needs a PDB map" in (world.run_dir / pr.LOG_FILE).read_text()


def test_a_for_play_stage_the_profile_does_not_list_is_refused(world, stages, capsys):
    assert apply(world, stages, ["loader", "automation", "map"]) == pr.EXIT_USAGE
    assert "stage after @ is not one of the profile's stages" in capsys.readouterr().err
    assert world.fake.calls == []


@pytest.mark.parametrize("case", ["a test stage with a module", "another kind", "no map"])
def test_only_a_map_only_test_stage_counts_as_the_map(world, stages, case):
    other = {"a test stage with a module": ("test", ["reset-trace"], ["synthetic-1.map"]),
             "another kind": ("for-play", [], ["synthetic-1.map"]), "no map": ("test", [], [])}[case]
    stages["map"] = stage(world.tmp / "other", *other)
    assert apply(world, stages, ["loader", "automation", "play", "map"]) == 0
    assert len(written(world)[1]["flags"]) == 1


def test_a_module_that_needs_no_map_is_not_flagged(world, stages):
    stages["play"] = stage(world.tmp / "plain", "for-play", ["ext-c2c"], needs="gamedll-ready")
    assert apply(world, stages, ["loader", "automation", "play"]) == 0
    assert written(world)[1]["flags"] == []


def test_the_run_says_which_map_stage_a_module_relies_on(world, stages, capsys):
    assert apply(world, stages, ["loader", "automation", "play", "map"]) == 0
    assert f"PDB map: ext-c2c relies on the map-only test stage {stages['map']}" in capsys.readouterr().out


def test_a_module_named_without_its_stage_is_flagged_and_a_test_stages_module_is_not(world, stages):
    spec = pr.build_spec([str(stages["play"])], True, [], ["ext-c2c"], [])
    assert len(pr.spec_flags(spec)) == 1
    stages["tested"] = stage(world.tmp / "tested", "test", ["ext-c2c"])
    assert pr.spec_flags(pr.build_spec([str(stages["tested"])], True, [], ["ext-c2c"], [])) == []


def test_the_flags_are_read_again_after_a_restage(world, stages, monkeypatch):
    """The stage a run builds may not exist when the profile is written: the recorded flags are those of the stage that was built."""
    late = world.tmp / "late"
    monkeypatch.setattr(pr, "restage", lambda *_a: stage(late, "for-play", ["ext-c2c"]))
    world.fake.add(owner_status(), answer("profile-new-replaced"), answer("profile-apply-dry-run"),
                   answer("profile-apply-performed", when=["--yes"]))
    assert pr.main(["apply", "--run-dir", str(world.run_dir), "--game-dir", str(world.game), "--loader", "--restage",
                    "--stage", str(late), "--module", f"ext-c2c@{late}"]) == 0
    assert len(written(world)[1]["flags"]) == 1

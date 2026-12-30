"""harness/manager.py: the client of civ4ml-manager's format-1 contract (CMM-011 Appendix A), against the frozen fixtures.

Every fixture the manager froze is parsed as the harness parses it; each rule of A.2, A.3, A.5 and A.7 is shown refusing a reply that
breaks it; the profile spec writes the A.5 grammar; and the fake manager (``fake_manager.py``) plays the fixtures back over a subprocess
exactly as the real binary prints them (and holds each command line to the A.5 grammar and each ``--yes`` to the served plan's digest).
"""

from __future__ import annotations

import json
import pathlib

import pytest

import manager as mgr
from fake_manager import CONTRACT, FakeManager, answer, fixture, launch_document

FROZEN = sorted(p.stem for p in CONTRACT.glob("*.json"))
LAUNCH_CASES = ("launch-started", "launch-needs-confirmation", "refusal-launch-warnings", "refusal-launch-warnings-applied")


def _channels(case_doc: dict) -> tuple[str, str]:
    out = json.dumps(case_doc["stdout"]) + "\n" if case_doc.get("stdout") is not None else ""
    err = json.dumps(case_doc["stderr"]) + "\n" if case_doc.get("stderr") is not None else ""
    return out, err


@pytest.mark.parametrize("case", FROZEN)
def test_every_frozen_fixture_parses_under_the_contract(case):
    d = fixture(case)
    out, err = _channels(d)
    reply = mgr.parse(d["args"], d["exit"], out, err)
    assert reply.exit == d["exit"]
    if d["exit"] == 0:
        assert reply.out["format"] == 1 and reply.outcome in mgr.OUTCOMES[reply.command]
    if d["exit"] in (1, 3):
        assert reply.err["outcome"] == "refused" and isinstance(reply.reason, str)
    if d["exit"] == 1:
        assert reply.out is None


def test_the_fixture_set_is_the_one_the_harness_knows():
    expected = {"profile-new-created", "profile-new-replaced", "refusal-profile-protected", "profile-delete-deleted", "profile-apply-dry-run",
                "profile-apply-confirm-needs-digest", "profile-apply-plan-changed", "profile-apply-performed", "profile-apply-nothing",
                "status-reported"}
    assert expected <= set(FROZEN), set(FROZEN) ^ expected
    assert set(FROZEN) - expected <= set(LAUNCH_CASES), "a fixture the harness does not know: add it to the client and its tests"


@pytest.mark.parametrize("case", LAUNCH_CASES)
def test_launch_documents_parse_and_hold_the_members_the_harness_reads(case):
    doc = launch_document(case)
    out, err = _channels(doc)
    reply = mgr.parse(doc["args"], doc["exit"], out, err)
    assert reply.command == "launch"
    assert (CONTRACT / f"{case}.json").is_file()
    built = {"launch-started": {"format", "outcome", "profile", "applied", "observed", "notes"},
             "launch-needs-confirmation": {"format", "outcome", "profile", "covered", "notices", "plan"}}.get(case)
    if built is not None:
        assert built <= set(reply.out), f"the frozen {case} lacks members the harness reads"
    if case.startswith("refusal-launch-warnings"):
        assert reply.reason == "launch-warnings" and isinstance(reply.err.get("findings"), list)
        applied_rows = [r for r in reply.err.get("detail") or [] if r.get("label") == "applied"]
        assert bool(applied_rows) == case.endswith("-applied")    # the row launch_hold reads to say the folder changed


def test_a_document_of_another_format_stops_before_anything_else_is_read():
    d = fixture("profile-apply-dry-run")
    d["stdout"]["format"] = 2
    out, err = _channels(d)
    with pytest.raises(mgr.ContractError, match="format 2"):
        mgr.parse(d["args"], 0, out, err)
    d["stdout"]["format"] = True
    with pytest.raises(mgr.ContractError):
        mgr.parse(d["args"], 0, *_channels(d))


def test_each_channel_rule_of_a2_and_a3_is_held():
    dry = fixture("profile-apply-dry-run")
    args = dry["args"]
    out, _ = _channels(dry)
    refusal = json.dumps({"format": 1, "outcome": "refused", "reason": "game-running", "message": "game-running: x"}) + "\n"
    with pytest.raises(mgr.ContractError, match="outside the contract"):
        mgr.parse(args, 4, out, "")
    with pytest.raises(mgr.ContractError, match="no result document"):
        mgr.parse(args, 0, "", "")
    with pytest.raises(mgr.ContractError, match="exit 1 with something on standard output"):
        mgr.parse(args, 1, out, refusal)
    with pytest.raises(mgr.ContractError, match="without a refusal document"):
        mgr.parse(args, 1, "", "plain text\n")
    with pytest.raises(mgr.ContractError, match="more than one document"):
        mgr.parse(args, 0, out + out, "")
    with pytest.raises(mgr.ContractError, match="not JSON"):
        mgr.parse(args, 0, "{nope\n", "")
    with pytest.raises(mgr.ContractError, match="exit 3 without a confirmation"):
        mgr.parse(args, 3, out, refusal)
    # a `note:` line on standard error with exit 0 is not part of the contract and is ignored
    assert mgr.parse(args, 0, out, "note: something\n").outcome == "dry-run"
    usage = mgr.parse(args, 2, "", "error: unexpected argument\n")
    assert usage.exit == 2 and usage.usage.startswith("error") and usage.out is None


def test_an_outcome_outside_the_closed_list_is_refused():
    d = fixture("profile-apply-performed")
    d["stdout"]["outcome"] = "partly-performed"
    with pytest.raises(mgr.ContractError, match="not one of the command's exit-0 outcomes"):
        mgr.parse(d["args"], 0, *_channels(d))
    d = fixture("profile-apply-plan-changed")
    with pytest.raises(mgr.ContractError, match="not one of"):
        mgr.parse(d["args"], 0, *_channels(d))     # plan-changed is an exit-3 outcome only
    for odd in (["reported"], {"a": 1}, 7, None):     # an outcome that is not a word is outside the contract, never a TypeError
        d = fixture("profile-apply-performed")
        d["stdout"]["outcome"] = odd
        with pytest.raises(mgr.ContractError, match="not one of the command's exit-0 outcomes"):
            mgr.parse(d["args"], 0, *_channels(d))
    d = fixture("profile-apply-plan-changed")
    d["stdout"]["outcome"] = ["plan-changed"]
    with pytest.raises(mgr.ContractError, match="exit 3 without a confirmation outcome"):
        mgr.parse(d["args"], 3, *_channels(d))
    with pytest.raises(mgr.ContractError, match="not a command of the contract"):
        mgr.parse(["profile", "show", "x", "--json"], 0, "", "")


def test_status_selects_the_install_entry_of_the_game_folder_and_reads_the_contract_members(tmp_path):
    d = fixture("status-reported")
    doc = json.loads(json.dumps(d["stdout"]).replace("<SANDBOX>", str(tmp_path)).replace("<HEX>", "b" * 64).replace("<UTC>", "t"))
    game = doc["installs"][0]["install"]["game_dir"]
    st = mgr.install_entry(doc, game)
    assert st.applied_state == "profile" and st.applied["name"] == "test-r2" and st.applied_purpose == "test"
    assert st.drift == [] and st.unmanaged == [] and st.game_state == "not-running"
    assert not st.test_build_installed and not st.developer_module_active and st.ledger == {"state": "present", "open_run": False}
    assert st.docs_dir is not None and st.docs_dir.name == "Beyond the Sword"
    assert any(line.startswith("applied: profile test-r2") for line in st.summary_lines())
    with pytest.raises(mgr.ContractError, match="no install entry"):
        mgr.install_entry(doc, tmp_path / "another")
    del doc["installs"][0]["drift"]
    with pytest.raises(mgr.ContractError, match="`drift`"):
        mgr.install_entry(doc, game)


def test_the_profile_spec_writes_the_a5_grammar_and_reads_it_back():
    stages = ("/s/loader", "/s/fixes", "/s/fixes-test")
    spec = mgr.ProfileSpec(stages, True, (("crash_loop_limit", "3"),),
                           (mgr.ModuleSpec("minimap", "/s/fixes-test", (("order", "5"), ("trace", "on"))), mgr.ModuleSpec("c2c-latitude")),
                           (mgr.PackSpec("flexible_space", True), mgr.PackSpec("rapid_rotator", False, ("mod:Caveman2Cosmos", "bts"))))
    assert spec.arguments() == ["--stage", "/s/loader", "--stage", "/s/fixes", "--stage", "/s/fixes-test", "--loader", "--loader-option",
                                "crash_loop_limit=3", "--module", "minimap@/s/fixes-test:order=5,trace=on", "--module", "c2c-latitude",
                                "--pack", "flexible_space:load-only", "--pack", "rapid_rotator",
                                "--pack-target", "rapid_rotator=mod:Caveman2Cosmos", "--pack-target", "rapid_rotator=bts"]
    # the longest listed stage wins (`/s/fixes` is a prefix of `/s/fixes-test`)
    assert mgr.parse_module("minimap@/s/fixes-test:order=5,trace=on", stages) == spec.modules[0]
    assert mgr.parse_module("minimap@/s/fixes", stages).stage == "/s/fixes"
    assert mgr.parse_module("minimap:trace=on", stages) == mgr.ModuleSpec("minimap", None, (("trace", "on"),))
    with pytest.raises(ValueError):
        mgr.parse_module("minimap@/elsewhere", stages)
    with pytest.raises(ValueError):
        mgr.parse_module("minimap:trace", stages)
    assert mgr.ProfileSpec(("/s",), False, (), (mgr.ModuleSpec("minimap"),), ()).problems() == []   # the loader is implied (CMM-014 item 12)
    assert mgr.ProfileSpec(("rel",)).problems()
    assert mgr.ProfileSpec(("/s",), True, (), (mgr.ModuleSpec("m", None, (("k", "a,b"),)),), ()).problems()
    # a pack's target filter (CMM-011 item 2): bts and mod:FOLDER only, none twice
    assert mgr.ProfileSpec((), False, (), (), (mgr.PackSpec("p", False, ("bts", "mod:Caveman2Cosmos")),)).problems() == []
    assert mgr.ProfileSpec((), False, (), (), (mgr.PackSpec("p", False, ("steam",)),)).problems()
    assert mgr.ProfileSpec((), False, (), (), (mgr.PackSpec("p", False, ("mod:",)),)).problems()
    assert mgr.ProfileSpec((), False, (), (), (mgr.PackSpec("p", False, ("bts", "BTS")),)).problems()
    assert mgr.ProfileSpec((), False, (), (), (mgr.PackSpec("p", True, ("bts",)),)).to_json()["packs"] == [
        {"id": "p", "load_only": True, "targets": ["bts"]}]


def test_the_pre_check_mirrors_the_managers_content_id_and_mod_folder_grammars():
    def problems(*content):
        return mgr.ProfileSpec(("/s",), False, (), (), (), tuple(content)).problems()
    # content ids: [a-z][a-z0-9_]{0,250} (1 to 251 bytes), not a device name
    for good in ("a", "flexible_space", "a1_b2", "a" * 251, "console", "com0", "com10", "con_"):
        assert mgr.is_content_id(good) and problems(mgr.ContentSpec(good)) == [], good
    for bad in ("", "A", "1a", "_a", "a-b", "a b", "a:b", "a@b", "a.b", "a" * 252, "a\n", "con", "prn", "aux", "nul", "com1", "lpt9"):
        assert not mgr.is_content_id(bad), bad
        assert problems(mgr.ContentSpec(bad)), bad
    # the `a:b@stage` shape the manager splits at the first '@' or ':': refused early, naming the id
    only = problems(mgr.ContentSpec("a:b", "/s"))
    assert len(only) == 1 and "not a content id" in only[0] and "'a:b'" in only[0]
    # mod folders: 1 to 255 bytes of printable ASCII except < > : " / \\ | ? * and a comma, no leading space, no trailing space or dot,
    # no device name
    for good in ("Caveman2Cosmos", "My-Mod_1.2", "a" * 255, "-lead", "x.y", ".hidden", "a b", "Mod (1)", "x=y"):
        assert mgr.is_mod_folder(good) and problems(mgr.ContentSpec("c", None, good)) == [], good
    for bad in ("", ".", "..", "trail.", " lead", "trail ", "a/b", "a\\b", "a:b", "a,b", "a?b", "a" * 256, "caf\u00e9", "CON", "nul", "Com1", "lpt9.txt", "CON .txt"):
        assert not mgr.is_mod_folder(bad), bad
        assert problems(mgr.ContentSpec("c", None, bad)), bad
    assert mgr.is_mod_folder("COM0") and mgr.is_mod_folder("console")   # not devices
    # the stage rule stays: a stage that is not the profile's
    assert problems(mgr.ContentSpec("c", "/elsewhere"))


def test_the_fake_manager_plays_the_fixtures_back_through_a_real_subprocess(tmp_path):
    fake = FakeManager(tmp_path / "fake", tmp_path / "sandbox", [answer("profile-new-created"), answer("profile-apply-dry-run"),
                                                                answer("profile-apply-performed", when=["--yes"], hexd="c" * 64),
                                                                answer("status-reported")])
    client = mgr.Manager(fake.binary, env=fake.env())
    spec = mgr.ProfileSpec(("/s/loader",), True)
    assert client.profile_new("test-r1", "test", spec, replace=False).outcome == "created"
    dry = client.apply("test-r1", "steam", tmp_path / "game")
    assert dry.outcome == "dry-run" and mgr.plan_digest(dry) == "plan:" + "a" * 64
    done = client.apply("test-r1", "steam", tmp_path / "game", yes=mgr.plan_digest(dry))
    assert done.outcome == "performed" and done.out["performed"] >= 1 and mgr.profile_ref(done)["digest"] == "profile:" + "c" * 64
    game = tmp_path / "sandbox" / "home/.local/share/Steam/steamapps/common/Synthetic Civ IV BtS/Beyond the Sword"
    _, st = client.status("steam", game)
    assert st.applied_state == "profile"
    assert fake.calls[0][:5] == ["profile", "new", "test-r1", "--purpose", "test"] and fake.calls[0][-1] == "--json"
    assert fake.calls[2][-2:] == ["--yes", "plan:" + "a" * 64]
    assert not fake.left


@pytest.mark.parametrize("case", FROZEN)
def test_the_fake_grammar_accepts_the_command_line_of_every_frozen_fixture(case):
    from fake_manager import check_grammar
    args = [a.replace("<SANDBOX>", "/sb").replace("<HEX>", "a" * 64) for a in fixture(case)["args"]]
    assert check_grammar(args) is None, args


@pytest.mark.parametrize("args,word", [
    (["status", "--store", "steam", "--game-dir", "/g"], "--json"),
    (["status", "--store", "gog", "--game-dir", "/g", "--json"], "not one of"),
    (["status", "--game-dir", "/g", "--json"], "--store"),
    (["status", "--store", "steam", "--game-dir", "rel", "--json"], "absolute"),
    (["status", "--store", "steam", "--game-dir", "/g", "--json", "--nope"], "unknown flag"),
    (["profile", "apply", "--store", "steam", "--game-dir", "/g", "--json"], "name"),
    (["profile", "apply", "p", "--store", "steam", "--json"], "--game-dir"),
    (["profile", "apply", "p", "--store", "steam", "--game-dir", "/g", "--json", "--yes", "d", "--yes", "d"], "twice"),
    (["profile", "new", "p", "--json"], "--purpose"),
    (["profile", "new", "p", "--purpose", "mine", "--json"], "not one of"),
    (["profile", "delete", "p"], "--json"),
    (["launch", "--store", "steam", "--game-dir", "/g", "--json"], "--profile"),
    (["launch", "--profile", "p", "--store", "steam", "--game-dir", "/g", "--json", "--yes", "d"], "unknown flag"),
    (["profile", "frobnicate", "p"], "unknown command"),
])
def test_the_fake_holds_the_command_line_to_the_real_grammar_and_answers_exit_2(tmp_path, capsys, args, word):
    from fake_manager import check_grammar, play
    assert word in (check_grammar(args) or "")
    fake = FakeManager(tmp_path / "f", tmp_path / "sb", [answer("status-reported")])
    assert play(args, fake.state) == 2 and "Usage" in capsys.readouterr().err
    assert len(fake.left) == 1            # nothing scripted was used up by a malformed call


def test_the_fake_answers_plan_changed_for_a_digest_that_is_not_the_served_plan(tmp_path, capsys):
    from fake_manager import play
    fake = FakeManager(tmp_path / "f", tmp_path / "sb", [answer("profile-apply-dry-run"), answer("profile-apply-performed", when=["--yes"])])
    base = ["profile", "apply", "test-r2", "--store", "steam", "--game-dir", str(tmp_path / "g"), "--json"]
    assert play([*base, "--yes", "plan:" + "a" * 64], fake.state) == 3           # no dry run served yet: no plan to confirm
    assert "plan-changed" in capsys.readouterr().out
    assert play(base, fake.state) == 0                                           # the dry run: plan:aaaa...
    capsys.readouterr()
    assert play([*base, "--yes", "plan:" + "b" * 64], fake.state) == 3           # another digest
    assert "plan-changed" in capsys.readouterr().out
    assert len(fake.left) == 1                                                   # the scripted `performed` is still unused
    assert play([*base, "--yes", "plan:" + "a" * 64], fake.state) == 0           # the served plan's own digest
    assert '"performed"' in capsys.readouterr().out and not fake.left


def test_a_manager_that_cannot_be_run_is_a_manager_error(tmp_path):
    with pytest.raises(mgr.ManagerError) as exc:
        mgr.Manager(tmp_path / "absent").status("steam", tmp_path)
    assert exc.value.reason == "manager-not-runnable"


def test_the_contract_copy_matches_the_managers_own_fixtures_when_the_sibling_is_present():
    import os
    root = pathlib.Path(__file__).resolve().parents[2]
    sibling = pathlib.Path(os.environ.get("CIV4ML_MANAGER_REPO") or root.parent / "civ4ml-manager") / "tests" / "data" / "harness-contract"
    if not sibling.is_dir():
        pytest.skip("the civ4ml-manager checkout is not beside this one (CIV4ML_MANAGER_REPO); `make check-manager-contract` holds the copy")
    theirs = {p.name: p.read_bytes() for p in sibling.glob("*.json")}
    ours = {p.name: p.read_bytes() for p in CONTRACT.glob("*.json")}
    assert ours == theirs, "tests/harness/manager-contract differs from civ4ml-manager's tests/data/harness-contract: copy the fixtures and update the client"


def test_the_profile_spec_writes_and_reads_a_content_selection_by_id():
    """CMM-012 item 3, A.5: `--content ID[@STAGE][:mod=FOLDER]`, read as `--module`'s `@STAGE` is (the longest listed stage wins)."""
    stages = ("/s/gp", "/s/gp-more")
    spec = mgr.ProfileSpec(stages, False, (), (), (), (mgr.ContentSpec("gp_core", "/s/gp-more"), mgr.ContentSpec("canals", None, "Canals"),
                                                     mgr.ContentSpec("gp_canals", "/s/gp", "Canals")))
    assert spec.arguments() == ["--stage", "/s/gp", "--stage", "/s/gp-more", "--content", "gp_core@/s/gp-more", "--content", "canals:mod=Canals",
                                "--content", "gp_canals@/s/gp:mod=Canals"]
    assert spec.problems() == []
    assert mgr.parse_content("gp_core@/s/gp-more", stages) == spec.content[0]
    assert mgr.parse_content("gp_core@/s/gp", stages).stage == "/s/gp"
    assert mgr.parse_content("canals:mod=Canals", stages) == spec.content[1]
    assert mgr.parse_content("gp_canals@/s/gp:mod=Canals", stages) == spec.content[2]
    assert mgr.parse_content("x", stages) == mgr.ContentSpec("x")
    for bad in ("@/s/gp", "x@/elsewhere", "x:mod", "x:mod=", "x:order=5", "x@/s/gp:"):
        with pytest.raises(ValueError):
            mgr.parse_content(bad, stages)
    assert spec.to_json()["content"][1] == {"id": "canals", "stage": None, "mod": "Canals"}
    # what the manager would refuse that the harness sees first
    assert mgr.ProfileSpec(stages, content=(mgr.ContentSpec("a"), mgr.ContentSpec("a"))).problems() == ["content a: listed twice (profile-invalid)"]
    assert mgr.ProfileSpec(stages, content=(mgr.ContentSpec("a", "/s/other"),)).problems()
    assert mgr.ProfileSpec(stages, content=(mgr.ContentSpec("a", None, "A/B"),)).problems()


def test_the_content_member_of_the_profile_object_is_in_the_frozen_fixtures():
    """The harness's copy of the contract carries `content` on the `profile` object (CMM-012 item 3); the client ignores what it does not name."""
    created = fixture("profile-new-created")["stdout"]
    assert created["profile"]["content"] == []

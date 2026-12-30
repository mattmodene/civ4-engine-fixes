"""Phase D expects the build the manifest names (or the one --expect-sha pins); the one-step re-run of the terrain save."""
import subprocess

import session_driver as d
from test_session_driver_round15 import quiet_machine

SHA = "3c" * 32   # a made-up build digest: the driver keeps none of its own, it reads the build's manifest


def test_the_driver_keeps_no_build_digest_of_its_own():
    assert not hasattr(d, "T_BUILD_SHA")


def manifest_line(sha: str) -> str:
    return f"{sha}  ./civ4ml/modules/minimap.dll\n" + "cd" * 32 + "  ./stage.ini\n"


def test_preflight_d_checks_the_manifest_sha(tmp_path, monkeypatch):
    man = tmp_path / "MANIFEST.sha256"
    monkeypatch.setattr(d, "T_MANIFEST", man)
    man.write_text(manifest_line(SHA))
    assert d.preflight("D", tmp_path / "view.json") == []
    assert d.preflight("D", tmp_path / "view.json", SHA) == []
    assert d.t_build_sha(man) == (SHA, "")
    other = "5349006e" + "0" * 56
    man.write_text(manifest_line(other))
    assert d.preflight("D", tmp_path / "view.json") == []        # no pin: the manifest is the authority
    why = d.preflight("D", tmp_path / "view.json", SHA)           # --expect-sha: a manifest naming another build stops the phase
    assert len(why) == 1 and "5349006e" in why[0] and SHA[:8] in why[0] and d.t_build_sha(man)[0] == other
    man.write_text("garbage")
    assert "has no `<sha256>" in d.preflight("D", tmp_path / "view.json")[0]
    monkeypatch.setattr(d, "T_MANIFEST", tmp_path / "absent")
    assert "cannot read" in d.preflight("D", tmp_path / "view.json")[0]


def test_preflight_live_wants_the_sha_in_the_test_stage_the_profile_installs(tmp_path, monkeypatch):
    man = tmp_path / "MANIFEST.sha256"
    monkeypatch.setattr(d, "T_MANIFEST", man)
    plan = d.lifecycle_plan("D", "/r")

    def run(argv, **kw):
        return subprocess.CompletedProcess(argv, 0, "game running:    False\nrun lock: none\n"
                                                    "ENABLE_WRITE:    True\n", "")
    man.write_text(manifest_line(SHA))
    assert d.preflight_live(plan, run, SHA) == []
    man.write_text(manifest_line("5349006e" + "0" * 56))
    bad = d.preflight_live(plan, run, SHA)
    assert len(bad) == 1 and SHA[:8] in bad[0]       # the profile would not install the build named
    assert d.preflight_live(plan, run, None) == []


def test_main_dry_run_with_only_lists_just_the_terrain_save(capsys):
    rc = d.main(["D", "--only", "civml-spike-208x128-terrain", "--dry-run"], run=quiet_machine)
    out = capsys.readouterr().out
    assert rc in (0, 4)
    assert "step d-oracle: load civml-spike-208x128-terrain" in out and "step d-52k-1: not run" in out


def test_the_oracle_step_passes_only_on_stride_25_with_full_phases():
    st = [x for x in d.phase_steps("D") if x.id == "d-oracle"][0]
    assert "oracle" in st.checks and st.size == (208, 128)
    ok = ("seq=1 INFO module=minimap create takes over grid=208x128 scale=9 engine-scale=10 texture=2048x2048 route=direct n=1\n"
          "seq=2 INFO module=minimap CIV4CEF-TEST-ORACLE oracle: stride=25 rows=47/47 samples=3525 failed=0 normal-samples=3525 "
          "max-normal-diff-micro=0 normal-mismatch=0 max-byte-diff=0 worst-x=0 worst-y=0 nonflat=733 h-min=0 h-max=147 "
          "phase-x=16/16 phase-y=16/16\n")
    assert d.CHECKS["oracle"](d.Ctx(st, ok, ok))[0] == d.PASS
    assert d.CHECKS["oracle"](d.Ctx(st, ok.replace("phase-x=16/16", "phase-x=15/16"), ok.replace("phase-x=16/16", "phase-x=15/16")))[0] == d.FAIL
    assert d.CHECKS["oracle"]((lambda bad: d.Ctx(st, bad, bad))(ok.replace("phase-y=16/16", "phase-y=1/16")))[0] == d.FAIL

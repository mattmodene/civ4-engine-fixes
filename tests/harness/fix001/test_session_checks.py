"""session_checks: each check passes on the real line shapes and fails on the near misses it exists to catch."""
import hashlib
import json

import session_checks as c
from support import FIXTURES

DRAW = "seq=1 INFO core mod: level=info module=minimap fill drawn path=rendered image=1856x1632 rect=0,0-1856,1632"
CAP = "seq=9 INFO core mod: level=info module=minimap fill log: first 4 fills logged, the rest silent"
CREATE = ("seq=2 INFO core mod: level=info module=minimap create takes over grid=232x204 scale=8 engine-scale=10 "
          "texture=2048x2048 route=direct n=1")
CONFIG = "seq=8 INFO version config: found=1 enabled=1 errors=0 unknown_keys=0"
DISABLED = "seq=13 INFO core policy: level=info module=minimap not-loaded reason=enabled-false"
ORACLE = ("seq=5 INFO CIV4CEF-TEST-ORACLE oracle: stride=25 rows=6/6 samples=100 failed=0 normal-samples=100 "
          "max-normal-diff-micro=0 normal-mismatch=0 max-byte-diff=0 worst-x=0 worst-y=0 nonflat=2210 h-min=0 h-max=61 "
          "phase-x=16/16 phase-y=16/16")


def test_cap_passes_once_after_four_draws():
    assert c.cap_check("\n".join([DRAW] * 4 + [CAP]))[0] == c.PASS


def test_cap_fails_twice_late_draw_and_wrong_count():
    assert c.cap_check("\n".join([DRAW] * 4 + [CAP, CAP]))[0] == c.FAIL
    assert c.cap_check("\n".join([DRAW] * 4 + [CAP, DRAW]))[0] == c.FAIL
    assert c.cap_check("\n".join([DRAW] * 3 + [CAP]))[0] == c.FAIL
    assert c.cap_check("\n".join([DRAW] * 6))[0] == c.FAIL


def test_cap_not_exercised_with_four_or_fewer_fills():
    assert c.cap_check("\n".join([DRAW] * 4))[0] == c.NOT_EXERCISED


def test_disabled_needs_the_positive_line_the_loader_running_and_no_takeover():
    assert c.disabled_check("\n".join([CONFIG, DISABLED]))[0] == c.PASS
    assert c.disabled_check("\n".join([CONFIG]))[0] == c.PASS                       # module not listed: no line, loader on, no takeover
    assert c.disabled_check("\n".join([CONFIG, "seq=14 INFO core policy: level=info module=minimap enabled"]))[0] == c.FAIL
    assert c.disabled_check("\n".join([DISABLED]))[0] == c.FAIL                     # no config line
    assert c.disabled_check("seq INFO version config: found=1 enabled=0 reason=x\n" + DISABLED)[0] == c.FAIL
    assert c.disabled_check("\n".join([CONFIG, DISABLED, CREATE]))[0] == c.FAIL


def test_textures_within_and_over_the_ceiling():
    assert c.texture_check(CREATE)[0] == c.PASS
    assert c.texture_check(CREATE.replace("2048x2048", "4096x4096").replace("n=1", "n=1"))[0] == c.PASS  # exactly 64 MiB
    assert c.texture_check(CREATE.replace("2048x2048", "4096x8192"))[0] == c.FAIL
    assert c.texture_check("nothing")[0] == c.NOT_EXERCISED


def test_oracle_pass_and_each_way_to_fail():
    assert c.oracle_check(ORACLE)[0] == c.PASS
    for old, new in (("stride=25", "stride=16"), ("failed=0", "failed=2"), ("normal-mismatch=0", "normal-mismatch=1"),
                     ("max-byte-diff=0", "max-byte-diff=1"), ("rows=6/6", "rows=5/6"), ("nonflat=2210", "nonflat=0")):
        assert c.oracle_check(ORACLE.replace(old, new))[0] == c.FAIL or old == "stride=25", old   # no create line: stride unchecked
    assert c.oracle_check("CIV4CEF-TEST-ORACLE oracle: not run reason=too-large")[0] == c.FAIL
    assert c.oracle_check("nothing")[0] == c.NOT_EXERCISED


def test_timing_rows():
    t = "CIV4CEF-TEST-FILL n=1 path=rendered rect=2048x1632 us=274255\nCIV4CEF-TEST-FILL n=2 path=copied rect=2048x1632 us=900"
    assert c.timing_rows(t) == [{"n": 1, "path": "rendered", "rect": "2048x1632", "us": 274255},
                                {"n": 2, "path": "copied", "rect": "2048x1632", "us": 900}]


def test_saves_rows_check_the_hash_and_read_marker_plots_from_the_list(tmp_path):
    save = tmp_path / "civml-mk-132x88-markers.CivBeyondSwordSave"
    save.write_bytes(b"abc")
    rec = {"name": "civml-mk-132x88-markers", "path": str(save), "sha256": hashlib.sha256(b"abc").hexdigest(),
           "grid_w": 132, "grid_h": 88, "plots": 11616}
    (tmp_path / "civml-mk-132x88-markers.json").write_text(json.dumps(rec))
    (tmp_path / "civml-mk-132x88-markers.txt").write_text("grid 132 88\nmarker m1 2 2  # formula (2, 2)\nmarker m2 129 22\n")
    rows, problems = c.saves_rows([tmp_path], tmp_path)
    assert problems == [] and "11,616" in rows[0] and "m1 (2, 2); m2 (129, 22)" in rows[0]
    save.write_bytes(b"changed")
    assert "sha256 differs" in c.saves_rows([tmp_path], tmp_path)[1][0]
    save.unlink()
    assert "gone" in c.saves_rows([tmp_path], tmp_path)[1][0]


def test_cli_exit_codes(tmp_path):
    log = tmp_path / "l.log"
    log.write_text("\n".join([DRAW] * 4 + [CAP]))
    assert c.main(["cap", str(log)]) == 0
    assert c.main(["cap", str(tmp_path / "none")]) == 2


def test_oracle_stride_is_worked_out_from_the_create_line_and_the_real_line_passes():
    real = (FIXTURES / "oracle-208x128-test-build.log").read_text()
    # the first D run, on the build before the G1 correction: judged under that build's rule, and its stride 24 is the cap's
    assert c.oracle_check(real, legacy=True)[0] == c.PASS
    assert c.expected_oracle_stride_legacy(1872, 1152, 208, 128) == 24
    assert c.oracle_check(real.replace("stride=24", "stride=25"), legacy=True)[0] == c.FAIL
    assert c.oracle_check(real.replace("failed=0", "failed=3"), legacy=True)[0] == c.FAIL
    # under the corrected rule that same line fails: stride 24 and no phase fields (the vertical blend was not compared)
    rc, msg = c.oracle_check(real)
    assert rc == c.FAIL and "stride=24 (want 25)" in msg and "phase-x missing" in msg


CORRECTED = real_line = None


def corrected_log(stride=25, px="16/16", py="16/16", failed=0):
    return ("seq=1 INFO module=minimap create takes over grid=208x128 scale=9 engine-scale=10 texture=2048x2048 route=direct n=1\n"
            f"seq=3 INFO module=minimap CIV4CEF-TEST-ORACLE oracle: stride={stride} rows=47/47 samples=3525 failed={failed} "
            "normal-samples=3525 max-normal-diff-micro=0 normal-mismatch=0 max-byte-diff=0 worst-x=0 worst-y=0 nonflat=733 "
            f"h-min=0 h-max=147 phase-x={px} phase-y={py}\n")


def test_the_corrected_rule_expects_25_and_full_phase_coverage_on_the_terrain_save():
    assert c.expected_oracle_stride(1872, 1152, 208, 128) == 25            # q = 117 and 24: 24 shares factors with both
    assert c.oracle_check(corrected_log())[0] == c.PASS
    assert c.oracle_check(corrected_log(px="12/16", py="12/16"))[0] == c.FAIL     # the terrain save needs 16 of 16 on both axes
    assert c.oracle_check(corrected_log(px="15/16"))[0] == c.FAIL
    assert c.oracle_check(corrected_log(py="1/16"))[0] == c.FAIL            # the defect: every sampled row on a vertex row
    assert c.oracle_check(corrected_log(px="11/16"))[0] == c.FAIL
    assert c.oracle_check(corrected_log(stride=24))[0] == c.FAIL
    assert c.oracle_check(corrected_log(failed=2))[0] == c.FAIL
    assert "phase-y missing" in c.oracle_check(corrected_log().replace(" phase-y=16/16", ""))[1]


def test_the_corrected_stride_matches_the_developer_table_for_the_real_grids():
    # (grid, scale, new stride) from the G1 correction's table, 16 vertices a plot
    for (gw, gh, sc), want in {(208, 128, 9): 25, (132, 88, 10): 17, (256, 204, 8): 29, (232, 224, 8): 31,
                               (128, 400, 5): 19, (400, 128, 5): 19, (232, 208, 8): 31, (128, 300, 6): 19}.items():
        assert c.expected_oracle_stride(gw * sc, gh * sc, gw, gh) == want, (gw, gh)


def test_other_grids_need_only_the_floor_of_12_and_the_stride_of_their_own_rule():
    # 256x204 reaches 15 of 16 row phases (developer's table): fine; the floor is 12 of 16
    log = ("seq=1 INFO module=minimap create takes over grid=256x204 scale=8 engine-scale=10 texture=2048x2048 route=direct n=1\n"
           "seq=3 INFO module=minimap CIV4CEF-TEST-ORACLE oracle: stride=29 rows=57/57 samples=3990 failed=0 normal-samples=3990 "
           "max-normal-diff-micro=0 normal-mismatch=0 max-byte-diff=0 worst-x=0 worst-y=0 nonflat=9 h-min=0 h-max=9 "
           "phase-x=16/16 phase-y=15/16\n")
    assert c.oracle_check(log)[0] == c.PASS
    assert c.oracle_check(log.replace("phase-y=15/16", "phase-y=11/16"))[0] == c.FAIL
    # 232x224: the reviewer's case: 31, not the old rule's 29
    assert c.expected_oracle_stride(1856, 1792, 232, 224) == 31 and c.expected_oracle_stride_legacy(1856, 1792, 232, 224) == 29

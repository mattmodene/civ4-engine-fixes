"""Phase F (FIX-001 ledger rows 15 and 24): the trace checks on the real line shapes, the act steps, the ini-guard launch argument
and the terminal rule. Offline: a fake game, fake tool runs."""
import pathlib
import subprocess

import pytest

import session_checks as c
import session_driver as d
from fake_proc import standing_of
from test_session_driver import CREATE, Fake, drv, obs

CREATE_FILL = ("seq=3 INFO module=minimap CIV4CEF-TEST-TRACE fill n=1 k=1 caller-rva=0x0007a266 label=create in-create=1 "
               "shade=0x00000000 x0=0 x1=208 y0=0 y1=128 A=208 B=128")
DIRECT_FILL = ("seq=7 INFO module=minimap CIV4CEF-TEST-TRACE fill n=3 k=1 caller-rva=0x000435d6 label=rebuild-terrain in-create=0 "
               "shade=0x00000000 x0=0 x1=208 y0=0 y1=128 A=208 B=128")
OUTSIDE_FILL = ("seq=8 INFO module=minimap CIV4CEF-TEST-TRACE fill n=4 k=2 caller-va=0x12345678 label=outside-image in-create=0 "
                "shade=0x01010101 x0=0 x1=4294967295 y0=0 y1=128 A=unreadable B=n/a")
TEX = ("seq=9 INFO module=minimap CIV4CEF-TEST-TRACE tex at=fill n=3 why=first holder=0x00010000 tex=0x00020000 data=0x00030000 "
       "data-set=yes dev=0xdead0000 dev-w=2048 dev-h=1024 flag=0x00000000")
TEX_CHANGED = ("seq=9 INFO module=minimap CIV4CEF-TEST-TRACE tex at=fill n=3 why=device-changed holder=0x99990000 tex=0x00020000 "
               "data=0x00030000 data-set=yes dev=0xbeef0000 dev-w=2048 dev-h=1024 flag=0x00000000 changed=dev prev-dev=0xabcd0000 gap-ms=31000")
TEX_UNREADABLE = ("seq=9 INFO module=minimap CIV4CEF-TEST-TRACE tex at=fill n=3 why=device-changed holder=0x99990000 tex=unreadable "
                  "data=unreadable data-set=unreadable dev=unreadable dev-w=unreadable dev-h=unreadable flag=unreadable changed=dev,w")
CREATE_END = ("seq=4 INFO module=minimap CIV4CEF-TEST-TRACE tex at=create-end creates=2 why=create-end holder=0x00010000 tex=0x00020000 "
              "data=0x00000000 data-set=no dev=n/a dev-w=n/a dev-h=n/a flag=n/a took=1 fills-in-create=0")


# ------------------------------------------------------------------ the checks

def test_the_trace_readers_take_the_real_line_shapes():
    text = "\n".join([CREATE_FILL, DIRECT_FILL, OUTSIDE_FILL, TEX, CREATE_END, "unrelated line"])
    fills = c.trace_fills(text)
    assert [f["in-create"] for f in fills] == ["1", "0", "0"]
    assert fills[1]["caller-rva"] == "0x000435d6" and fills[1]["label"] == "rebuild-terrain" and fills[2]["label"] == "outside-image"
    assert "caller-va" in fills[2] and fills[2]["A"] == "unreadable"
    assert [t["at"] for t in c.trace_texes(text)] == ["fill", "create-end"]


def test_shade_passes_only_when_every_logged_fill_has_the_zero_word():
    assert c.trace_shade_check(CREATE_FILL + "\n" + DIRECT_FILL)[0] == c.PASS
    code, why = c.trace_shade_check(CREATE_FILL + "\n" + DIRECT_FILL.replace("shade=0x00000000", "shade=0x00000001"))
    assert code == c.FAIL and "shade=0x00000001" in why and "caller-rva=0x000435d6" in why
    assert c.trace_shade_check(CREATE_FILL.replace("shade=0x00000000", "shade=unreadable"))[0] == c.FAIL   # an unread word is no zero
    assert c.trace_shade_check(CREATE_FILL.replace("shade=0x00000000", "shade=0x01000000"))[0] == c.FAIL   # one byte of the word is enough
    assert c.trace_shade_check("nothing here")[0] == c.NOT_EXERCISED
    assert c.trace_shade_check(TEX)[0] == c.NOT_EXERCISED                                                   # a tex line is not a fill


def test_direct_needs_a_fill_outside_create_and_judges_its_shade():
    assert c.trace_direct_check(CREATE_FILL)[0] == c.NOT_EXERCISED          # a create's own fill is not the trigger
    code, why = c.trace_direct_check(CREATE_FILL + "\n" + DIRECT_FILL)
    assert code == c.PASS and "caller-rva=0x000435d6" in why and "shade=0x00000000" in why and "A=208 B=128" in why
    code, why = c.trace_direct_check(OUTSIDE_FILL)                          # a caller outside the image, with a set shade word
    assert code == c.FAIL and "caller-va=0x12345678" in why and "shade=0x01010101" in why
    assert c.trace_direct_check("")[0] == c.NOT_EXERCISED


def at(n, line):
    """The same line with another fill count, to build a second pair."""
    return line.replace(" n=3 ", f" n={n} ")


def test_tex_state_passes_with_a_device_texture_and_fails_without():
    code, why = c.trace_tex_check(DIRECT_FILL + "\n" + TEX)
    assert code == c.PASS and "dev=0xdead0000" in why and "size=2048x1024" in why and "fill n=3" in why
    code, why = c.trace_tex_check(DIRECT_FILL + "\n" + TEX_CHANGED)
    assert code == c.PASS and "changed=dev" in why and "prev-dev=0xabcd0000" in why     # a reset that re-made the texture still passes
    def judged(tex):
        return c.trace_tex_check(DIRECT_FILL + "\n" + tex)[0]
    assert judged(TEX.replace("dev=0xdead0000", "dev=0x00000000")) == c.FAIL
    assert judged(TEX.replace("data-set=yes", "data-set=no")) == c.FAIL
    assert judged(TEX.replace("flag=0x00000000", "flag=0x00000001")) == c.FAIL
    assert judged(TEX_UNREADABLE) == c.NOT_EXERCISED
    assert judged(CREATE_END) == c.NOT_EXERCISED                          # create-end lines are not the state at a fill
    assert c.trace_tex_check("")[0] == c.NOT_EXERCISED


def test_a_device_pointer_with_a_zero_device_size_fails():
    for old, new in (("dev-w=2048", "dev-w=0"), ("dev-h=1024", "dev-h=0")):
        code, why = c.trace_tex_check(DIRECT_FILL + "\n" + TEX.replace(old, new))
        assert code == c.FAIL and "device size is" in why, old
    assert c.trace_tex_check(DIRECT_FILL + "\n" + TEX.replace("dev-w=2048", "dev-w=unreadable"))[0] == c.NOT_EXERCISED
    assert c.trace_tex_check(DIRECT_FILL + "\n" + TEX.replace("dev-h=1024", "dev-h=n/a"))[0] == c.NOT_EXERCISED


def test_the_tex_line_judged_is_the_one_paired_with_the_direct_fill():
    # a create's own fill and its (failing) tex line come first: they are not the direct fill's
    create_pair = at(1, CREATE_FILL) + "\n" + at(1, TEX.replace("dev=0xdead0000", "dev=0x00000000"))
    assert c.trace_tex_check(create_pair + "\n" + DIRECT_FILL + "\n" + TEX)[0] == c.PASS
    # a tex line of ANOTHER fill (a later fill number, no fill line of its own) after the direct fill is not paired with it
    stray = at(4, TEX.replace("dev=0xdead0000", "dev=0x00000000"))
    code, why = c.trace_tex_check(DIRECT_FILL + "\n" + TEX + "\n" + stray)
    assert code == c.PASS and "fill n=3" in why
    # no tex line of its own: not exercised, even though an unrelated tex line is in the log
    code, why = c.trace_tex_check(DIRECT_FILL + "\n" + stray)
    assert code == c.NOT_EXERCISED and "no `tex at=fill` line of its own" in why
    # other log lines may lie between the two trace lines
    assert c.trace_tex_check(DIRECT_FILL + "\nseq=8 INFO core other line\n" + TEX)[0] == c.PASS
    # a tex line BEFORE the direct fill (the previous fill's) is not its tex line
    assert c.trace_tex_check(TEX + "\n" + DIRECT_FILL)[0] == c.NOT_EXERCISED
    # a label of none (a Steam line) pairs the same way
    steam = DIRECT_FILL.replace("label=rebuild-terrain", "label=none")
    assert c.trace_tex_check(steam + "\n" + TEX)[0] == c.PASS
    # no direct fill at all: not exercised
    assert c.trace_tex_check(CREATE_FILL + "\n" + TEX)[0] == c.NOT_EXERCISED


def test_with_several_direct_fills_the_last_is_judged_and_the_count_is_said():
    good = DIRECT_FILL + "\n" + TEX
    bad = at(4, DIRECT_FILL) + "\n" + at(4, TEX.replace("dev=0xdead0000", "dev=0x00000000"))
    code, why = c.trace_tex_check(good + "\n" + bad)
    assert code == c.FAIL and "2 direct fills, the last judged" in why and "fill n=4" in why
    assert c.trace_tex_check(bad + "\n" + good)[0] == c.PASS


def test_the_checks_cli_reads_a_log(tmp_path, capsys):
    log = tmp_path / "l.log"
    log.write_text(CREATE_FILL + "\n" + DIRECT_FILL + "\n" + TEX + "\n")
    for cmd in ("trace-shade", "trace-direct", "trace-tex"):
        assert c.main([cmd, str(log)]) == c.PASS, cmd
    log.write_text(CREATE_FILL + "\n")
    assert c.main(["trace-direct", str(log)]) == c.NOT_EXERCISED


# ------------------------------------------------------------------ the steps

def test_phase_f_needs_a_save_and_builds_the_steps_in_order():
    with pytest.raises(ValueError, match="--save"):
        d.phase_steps("F")
    steps = d.phase_steps("F", "my-save", (232, 224))
    assert [s.id for s in steps] == ["f-menu", "f-load", "f-r15-light", "f-r15-rebuild", "f-r24-antialiasing", "f-r24-antialiasing-read",
                                     "f-r24-resolution", "f-r24-resolution-read"]
    load = steps[1]
    assert load.save == "my-save" and load.size == (232, 224) and load.role == "plain"
    assert [s.role for s in steps[2:]] == ["auto"] * 6
    assert [s.actions for s in steps[2:]] == [("provoke:light",), ("provoke:rebuild",), ("reset:antialiasing",), ("provoke:light",),
                                              ("reset:resolution",), ("provoke:light",)]
    assert all("trace-tex" in s.checks for s in steps if s.id.endswith("-read"))
    assert not any(s.ack or s.operator_asks or s.detail or s.skip_if_passed for s in steps[2:])    # nothing is asked of the operator
    assert d.phase_steps("F", "x")[1].size is None


def test_the_other_phases_are_unchanged_by_the_new_arguments():
    assert [s.id for s in d.phase_steps("D")] == ["d-oracle", "d-52k-1", "d-52k-2", "d-52k-3"]
    assert d.lifecycle_plan("F", "/r")["install"] == d.lifecycle_plan("D", "/r")["install"]      # the test stage's minimap


# ------------------------------------------------------------------ the act steps

READY = "seq=1 INFO module=minimap code-ready verified optional=6/6\n"
LOAD_LOG = "policy: level=info x\n" + CREATE.format(w=232, h=224, n=1) + "\n" + CREATE_FILL + "\n"


RUN = "/runs/fix001-F-test"


class ToolFake(Fake):
    """The fake game plus the `civ4-test` tools the auto steps call: ``tools`` maps ``"provoke"`` and ``"reset"`` to ``(exit, output, log text
    the tool leaves in the loader log)``, or to a callable of the argv returning that triple."""

    def __init__(self, timeline, tools):
        super().__init__(timeline)
        self.tools = tools

    def run(self, argv):
        self.ran.append(argv)
        which = "provoke" if "provoke" in argv else "reset"
        spec = self.tools[which]
        rc, out, logged = spec(argv) if callable(spec) else spec
        self.log += logged
        return rc, out


def tools(light=DIRECT_FILL + "\n", read=TEX + "\n", provoke_rc=0, reset_rc=0, reset_out="device-reset: pass -> /x/reset-verdict.json"):
    """What each tool does to the log: a provoke that follows a reset also leaves the texture line (the step's own read)."""
    calls = {"light": 0}

    def provoke(argv):
        what = argv[argv.index("--what") + 1]
        if what == "light":
            calls["light"] += 1
            body = light + (read if calls["light"] > 1 else "")
        else:
            body = light
        return provoke_rc, f"fix001 provoke {what}: exit {provoke_rc}", body

    return {"provoke": provoke, "reset": (reset_rc, reset_out, "")}


def run_f(tool_spec, run_dir=RUN):
    o = obs(232, 224)
    env = ToolFake([(None, READY), (o, LOAD_LOG)], tool_spec)
    dr = drv(env, d.phase_steps("F", "my-save", (232, 224)), run_dir=run_dir)
    return dr, env, dr.run()


def test_the_whole_phase_passes_with_no_operator_action_after_the_load():
    dr, env, rc = run_f(tools())
    status = {r.step: r.status for r in dr.rows}
    assert rc == 0 and set(status.values()) == {"PASS"}, status
    assert list(status) == ["f-menu", "f-load", "f-r15-light", "f-r15-rebuild", "f-r24-antialiasing", "f-r24-antialiasing-read",
                            "f-r24-resolution", "f-r24-resolution-read"]
    assert not any(s.startswith(">>> OPERATOR (step f-r") and "step f-r" in s for s in env.said if "f-load" not in s)     # only the load is asked
    assert env.asked == []
    cmds = [" ".join(a[1:]) for a in env.ran]
    assert cmds == [f"fix001 provoke --run-dir {RUN} --what light", f"fix001 provoke --run-dir {RUN} --what rebuild",
                    f"spike device-reset --run-dir {RUN} --via antialiasing --out-dir {RUN}/device-reset-antialiasing",
                    f"fix001 provoke --run-dir {RUN} --what light",
                    f"spike device-reset --run-dir {RUN} --via resolution --out-dir {RUN}/device-reset-resolution",
                    f"fix001 provoke --run-dir {RUN} --what light"]
    assert any("device texture present" in line for line in dr.rows[5].detail)
    assert any("dismiss-popups, reveal-map" in s for s in env.said)        # the popup is the module's to close, no operator


def test_a_provoke_that_fails_fails_the_step_and_its_log_checks_are_not_run():
    dr, _env, rc = run_f(tools(provoke_rc=1))
    row = dr.rows[2]
    assert row.step == "f-r15-light" and row.status == "FAIL" and rc == 1
    assert any("exit 1" in line and "fix001 provoke light" in line for line in row.detail)
    read_row = [r for r in dr.rows if r.step == "f-r24-resolution-read"][0]
    assert read_row.status == "FAIL" and not any("trace-tex" in line for line in read_row.detail)     # no checks over a refused action


def test_a_refused_provoke_is_not_exercised():
    dr, _env, rc = run_f(tools(provoke_rc=4))
    assert dr.rows[2].status == "NOT-EXERCISED" and rc == 3


def test_a_device_reset_that_fails_is_a_fail_and_a_refusal_is_not_exercised():
    dr, _env, rc = run_f(tools(reset_rc=1, reset_out="device-reset: window-not-restored -> /x/reset-verdict.json"))
    row = [r for r in dr.rows if r.step == "f-r24-resolution"][0]
    assert row.status == "FAIL" and rc == 1 and any("window-not-restored" in line for line in row.detail)
    dr, _env, rc = run_f(tools(reset_rc=4, reset_out="device-reset: screen-not-ready -> /x/reset-verdict.json"))
    row = [r for r in dr.rows if r.step == "f-r24-resolution"][0]
    assert row.status == "NOT-EXERCISED" and any("screen-not-ready" in line for line in row.detail)
    assert dr.rows[0].status == "PASS"


def test_a_lost_device_texture_after_the_reset_fails_row_24():
    dr, _env, rc = run_f(tools(read=TEX.replace("dev=0xdead0000", "dev=0x00000000") + "\n"))
    row = [r for r in dr.rows if r.step == "f-r24-resolution-read"][0]
    assert row.status == "FAIL" and rc == 1 and any("no device texture" in line for line in row.detail)


def test_an_auto_step_with_no_run_folder_fails_instead_of_guessing():
    dr, _env, rc = run_f(tools(), run_dir=None)
    assert dr.rows[2].status == "FAIL" and any("no run folder" in line for line in dr.rows[2].detail) and rc == 1


def test_an_auto_step_after_the_game_exited_is_missed_not_passed():
    env = ToolFake([(None, ""), (obs(232, 224), LOAD_LOG)], tools())
    dr = drv(env, d.phase_steps("F", "my-save", (232, 224))[1:3], run_dir=RUN)
    env.game_running = lambda: not dr.rows          # the game ends as soon as the load step has its row
    dr.run()
    assert [r.status for r in dr.rows][0] == "PASS" and dr.rows[1].step == "f-r15-light" and dr.rows[1].status == "NOT-EXERCISED"
    assert env.ran == []                            # no tool ran against a game that was gone


# ------------------------------------------------------------------ the launch

def fake_run(argv, **kw):
    if "status" in argv:
        return subprocess.CompletedProcess(argv, 0, "game running:    False\nrun lock: none\nENABLE_WRITE:    True\n", "")
    return subprocess.CompletedProcess(argv, 0, "", "")


@pytest.fixture
def manifest(tmp_path, monkeypatch):
    man = tmp_path / "MANIFEST.sha256"                     # the test stage's own manifest (`make stage-test`)
    man.write_text("ab" * 32 + "  ./civ4ml/modules/minimap.dll\n" + "cd" * 32 + "  ./stage.ini\n")
    monkeypatch.setattr(d, "T_MANIFEST", man)
    return man


def test_the_dry_run_shows_the_plain_launch_and_the_automatic_steps(manifest, capsys):
    rc = d.main(["F", "--save", "my-save", "--size", "232x224", "--dry-run"], run=fake_run)
    out = capsys.readouterr().out
    assert rc == 0 and "preflight ok" in out
    assert "install: " in out and "profile apply --run-dir <run folder> --stage automation --stage loader --stage test --stage play --stage pack:flexible_space --stage pack:rapid_rotator --loader --module c2c-latitude@play --pack flexible_space --pack rapid_rotator:target=mod:Caveman2Cosmos --module minimap@test --module reset-trace@test --module automation@automation" in out
    assert "--ini-set" not in out and "CheatCode" not in out               # no debug menu, so no cheat code
    assert "step f-r24-resolution: runs the tools, no operator action" in out
    assert "step f-load: load my-save" in out and "step f-r24-resolution: " in out and "actions ['reset:resolution']" in out
    assert "actions ['provoke:light']" in out and "actions ['reset:antialiasing']" in out


def test_phase_f_without_a_save_or_with_a_bad_size_stops_before_anything(manifest, capsys):
    assert d.main(["F", "--dry-run"], run=fake_run) == 4
    assert "--save" in capsys.readouterr().err
    assert d.main(["F", "--save", "x", "--size", "big", "--dry-run"], run=fake_run) == 4
    assert "--size wants WxH" in capsys.readouterr().err


def test_phase_f_needs_no_terminal_because_it_asks_nothing(manifest, monkeypatch, tmp_path):
    assert not hasattr(d, "stdin_is_tty")
    seen = {}
    monkeypatch.setattr(d, "new_run_dir", lambda phase: tmp_path)

    def fake_session(label, plan, steps, view_file, run_dir, only=None, **kw):
        seen["run_dir"] = run_dir
        return 0
    monkeypatch.setattr(d, "run_session", fake_session)
    assert d.main(["F", "--save", "x"], run=fake_run) == 0 and seen["run_dir"] == tmp_path


def test_the_session_hands_its_run_folder_to_the_driver(monkeypatch, tmp_path):
    made = {}

    class Stop(Exception):
        pass

    class FakeDriver:
        def __init__(self, env, label, steps, **kw):
            made.update(kw)
            raise Stop

    class Env:
        launch_epoch = 0

        def game_running(self): return True
        def game_standing(self, run_dir): return standing_of(True)
        def now(self): return 0
        def sleep(self, s): pass

    monkeypatch.setattr(d, "Driver", FakeDriver)
    monkeypatch.setattr(d, "RUN", tmp_path)
    plan = {"install": [], "verify": [], "launch": ["x"], "uninstall": []}
    with pytest.raises(Stop):
        d.run_session("F", plan, [], tmp_path / "v.json", tmp_path / "run", env=Env(), run=fake_run,
                      popen=lambda argv, **kw: type("P", (), {"poll": lambda s: 0, "returncode": 0})(),
                      signals=d.DriverSignals(), say=lambda m: None)
    assert made["run_dir"] == tmp_path / "run"


def test_the_launch_carries_nothing_extra_in_any_phase_but_the_save_it_loads(manifest, monkeypatch, tmp_path):
    seen = {}
    monkeypatch.setattr(d, "new_run_dir", lambda phase: tmp_path)

    def fake_session(label, plan, steps, view_file, run_dir, only=None, **kw):
        seen[label] = kw.get("launch_extra")
        return 0
    monkeypatch.setattr(d, "run_session", fake_session)
    assert d.main(["F", "--save", "x"], run=fake_run) == 0
    assert seen["F"] == []
    assert d.main(["D"], run=fake_run) == 0
    assert seen["D"] is None


def test_restage_reaches_the_apply_only():
    plan = d.lifecycle_plan("F", "/r", restage=True)
    assert "--restage" in plan["install"][0] and "--restage" not in plan["verify"][0] and "--restage" not in plan["launch"]
    assert "--restage" not in d.lifecycle_plan("F", "/r")["install"][0]
    for phase in ("B", "C", "D"):
        assert "--restage" in d.lifecycle_plan(phase, "/r", restage=True)["install"][0], phase


def test_main_passes_restage_to_the_apply_in_the_dry_run(manifest, capsys):
    assert d.main(["F", "--save", "x", "--restage", "--dry-run"], run=fake_run) == 0
    assert "profile apply --run-dir <run folder> --restage --stage automation --stage loader" in capsys.readouterr().out


def test_with_load_save_the_launch_loads_the_save_and_the_operator_clicks_no_load(manifest, capsys):
    steps = d.phase_steps("F", "s3-B", (132, 160), autoload=True)
    assert steps[0].id == "f-load" and "by itself" in steps[0].ask and "f-menu" not in [s.id for s in steps]
    assert [s.id for s in steps[1:3]] == ["f-r15-light", "f-r15-rebuild"]
    rc = d.main(["F", "--load-save", "/saves/some dir/s3-B.CivBeyondSwordSave", "--save-copy-dir", "/copies/with space", "--size", "132x160",
                 "--dry-run"], run=fake_run)
    out = capsys.readouterr().out
    assert rc == 0
    assert ("launch_hold.py --run-dir <run folder> --load-save /saves/some dir/s3-B.CivBeyondSwordSave "
            "--save-copy-dir /copies/with space") in out
    assert "step f-load: the game loads s3-B by itself" in out and "step f-menu" not in out


def test_load_save_is_refused_outside_phase_f_and_a_copy_dir_alone(manifest, capsys):
    assert d.main(["D", "--load-save", "/x/y.CivBeyondSwordSave", "--dry-run"], run=fake_run) == 4
    assert "phase F's" in capsys.readouterr().err
    assert d.main(["F", "--save", "x", "--save-copy-dir", "/a b", "--dry-run"], run=fake_run) == 4
    assert "goes with --load-save" in capsys.readouterr().err


def test_every_phases_launch_command_names_a_script_that_exists():
    for phase in ("C0", "C", "B", "D", "F"):
        script = pathlib.Path(d.lifecycle_plan(phase, "/r")["launch"][2])
        assert script.name == "launch_hold.py" and script.is_file(), (phase, script)


def test_a_takeover_size_save_must_be_taken_over_and_a_small_one_is_only_reported():
    big = d.phase_steps("F", "x", (232, 224))[1]
    assert big.checks == ("route-direct", "textures", "no-warn", "trace-shade")      # row 24 needs the module's own texture
    stock = CREATE.format(w=232, h=224, n=1).replace("route=direct", "route=scale")
    assert d.CHECKS["route-direct"](d.Ctx(big, stock, stock))[0] == d.FAIL
    assert d.phase_steps("F", "x", (132, 160))[1].checks == ("route-report", "textures?", "no-warn", "trace-shade")
    assert d.phase_steps("F", "x")[1].checks == ("route-report", "trace-shade")

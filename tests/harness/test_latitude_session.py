"""The guided latitude session over fakes: no game, no command, no console. Phase walk (dry run), prompts and acks, detection,
resume at each kind of step (mid-swap above all), the STOP halt, the AgentRepl switch, verdicts from canned logs."""

from __future__ import annotations

import dataclasses
import hashlib
import json
import pathlib
import re

import latitude_checks as chk
import latitude_phases as ph
import latitude_session as ls
import own_game
import pytest
from fake_proc import standing_of
from support import original_env, py24_file
from guided import report
from guided import settings as gset
from guided.flow import Fingerprint, Flow, parse_kind
from guided import game as gmod
from guided.game import Obs
from guided.prompts import AGENT_MARK, AckChannel, Ask, LiveOperator, OperatorConflict, ack_main, is_not_offered, operator_block
from guided.runner import Act, Runner, State, Step, Stop

CT = "CT"


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


STATUS = ("game running: {run}\nrun lock: {lock}\nmod-DLL swap: {swap}\nENABLE: {en}\nENABLE_WRITE: {enw}\n")


class FakeEnv:
    """Everything a session touches: `civ4-test status`, driver commands (scripted), the console, the clock."""

    def __init__(self, tmp: pathlib.Path):
        self.tmp = tmp
        self.run_state = "False"
        self.profile = []                     # the run's test profile in place: the SPEC of the last `profile apply` (None: none in place)
        self.lock = "none"                    # the run lock: "none" or "held"
        self.drift = False
        self.swap = "none outstanding"
        self.en, self.enw = "True", "True"
        self.calls: list[list[str]] = []
        self.rc: dict[str, int] = {}          # a substring of the command -> its exit code
        self.out: dict[str, str] = {}
        self.clock = 0.0
        self.grid, self.turn, self.digest = (8, 6), 0, 7
        self.obs_on = True
        self.console_silent = False
        self.saved: list[str] = []
        self.on_sleep = None
        self.said: list[str] = []
        self.kind = "single"
        self.standing = None                  # an `own_game.Standing` that says otherwise than "the run's own while it runs"
        self.can_regen = True
        self.requests: list[dict] = []        # every console request: code, write, timeout, no_budget
        self.pyerr = ""                       # the live PythonErr.log (None: cannot be read)
        self.regen_new_map = True             # regenerateMap gives a new map digest
        self.regen_error = ""                 # text the generation appends to PythonErr.log
        self.helper_exit_at = None   # clock value from which the launch_hold helper has exited (None: when the game is gone)
        # what the game's settings read as (the console's answer to guided/settings.py's request); `settings_ok` False: unreadable
        self.settings = {"script": "C2C_SpaceStrip", "world": "WORLDSIZE_SMALL", "climate": "CLIMATE_TEMPERATE",
                         "sealevel": "SEALEVEL_MEDIUM", "humans": 1, "ai": 3, "options": "[1, 0]"}
        self.settings_ok = True
        self.settings_reads = 0
        self.loader_log = ""                  # the live loader log of this launch (what `log_text` returns)
        self.pydbg = ""                       # the live PythonDbg.log of this launch (what `pydbg_text` returns)
        self.ini = "[CONFIG]\r\nLoggingEnabled = 1\r\nHidePythonExceptions = 0\r\n"   # CivilizationIV.ini (None: unreadable)
        self.docs_logs = tmp / "docs-logs"    # the game's Logs folder
        self.autoplay_reply = 1               # what the setAIAutoPlay request prints back as `autoplay=`
        self.no_console = False               # stock BTS: any console request or observation is a test failure

    # ---- Env
    def log_text(self): return self.loader_log
    def say(self, t): self.said.append(t)
    def sleep(self, s):
        self.clock += s
        if self.on_sleep:
            self.on_sleep()
    def now(self): return self.clock
    def game_running(self): return self.run_state != "False"
    def game_standing(self, run_dir): return self.standing or standing_of(self.game_running())
    def status_text(self):
        lock = "none (r)" if self.lock == "none" else "held by run r (pid 1, run folder x)"
        return STATUS.format(run=self.run_state, lock=lock, swap=self.swap, en=self.en, enw=self.enw)

    def run(self, argv):
        self.calls.append(argv)
        joined = " ".join(argv)
        if len(argv) == 2 and argv[1] == "status":      # the dispatcher is the fake "CT" or, through main(), the real path
            return 0, self.status_text()
        for k, v in self.rc.items():
            if k in joined:
                return v, self.out.get(k, f"STOP: {k}")
        if len(argv) > 2 and argv[1] == "profile":       # the profile run: the manager's side, as the harness reports it
            spec = argv[argv.index("--run-dir") + 2:] if "--run-dir" in argv else []
            if argv[2] == "apply":
                self.profile, self.lock, self.drift = spec, "held", False
                (pathlib.Path(argv[argv.index("--run-dir") + 1]) / "run.json").parent.mkdir(parents=True, exist_ok=True)
                (pathlib.Path(argv[argv.index("--run-dir") + 1]) / "run.json").write_text("{}")
                return 0, "applied\n"
            if argv[2] == "status":
                ok = self.profile is not None and not self.drift
                return (0 if ok else 4), ("profile in place\n" if ok else "not in place\n")
            if argv[2] == "restore":
                self.profile, self.lock = None, "none"
                return 0, "restored\n"
        return 0, self.out.get("default", "")

    def observe(self, plots=None):
        assert not self.no_console, "stock BTS has no console: nothing may observe through it"
        if not self.obs_on:
            return None
        w, h = self.grid
        return Obs(w, h, 0, self.turn, 3, 0, "SpaceStrip")

    def look(self, plots=None):
        assert not self.no_console, "stock BTS has no console: nothing may observe through it"
        if self.console_silent:
            return gmod.Look(gmod.Sight.NO_ANSWER)
        return gmod.look_of(self.observe(plots))

    def console_status(self):
        assert not self.no_console, "stock BTS has no console: nothing may probe it"
        return ("ok", "") if self.obs_on else ("waiting", "")
    def popen(self, argv):
        self.calls.append(argv)
        env = self

        class P:
            def poll(self_):
                if env.helper_exit_at is not None:
                    return 0 if env.clock >= env.helper_exit_at else None
                return 0 if env.run_state == "False" else None
        return P()

    def pyerr_text(self):
        return self.pyerr

    def pydbg_text(self): return self.pydbg
    def ini_text(self): return self.ini
    def docs_logs_dir(self): return self.docs_logs

    def request(self, code, write=False, timeout=30.0, no_budget=False):
        assert not self.no_console, "stock BTS has no console: nothing may ask it"
        self.requests.append({"code": code, "write": write, "timeout": timeout, "no_budget": no_budget})
        if "C2C_CENSUS_RNG_SEED" in code:   # the census variables, set in the game through the console (the manager passes no env)
            assert write
            seed, out = re.findall(r"= '((?:[^'\\]|\\.)*)'", code)[:2]
            return 0, f"census_env={seed}|{out.encode().decode('unicode_escape')}\n", ""
        if "fp=" in code:
            return 0, f"fp={self.digest}\n", ""
        if "getMapScriptName" in code:
            self.settings_reads += 1
            if not self.settings_ok:
                return 1, "", "no answer"
            return 0, "".join(f"{k}={v}\n" for k, v in self.settings.items()), ""
        if "isNetworkMultiPlayer" in code:
            if self.kind == "unknown":   # the console could not answer
                return 1, "", "no answer"
            return 0, {"single": "network=0\nhotseat=0\npbem=0\n", "network": "network=1\nhotseat=0\npbem=0\n"}[self.kind], ""
        if "saveGame" in code:
            assert write, "a save must be a write-mode request"
            name = code.split("p = '")[1].split("'")[0].replace("\\\\", "\\").split("\\")[-1]
            (self.tmp / name).write_bytes(b"save" * 10)
            self.saved.append(name)
            return 0, "saved\n", ""
        if "setAIAutoPlay" in code:
            assert write
            self.turn += 1
            return 0, f"autoplay={self.autoplay_reply}\n", ""
        if "regenerateMap" in code:
            assert write and no_budget, "regenerateMap must run in write mode with no in-game budget"
            if self.can_regen:
                self.digest += 1 if self.regen_new_map else 0   # the game shows a new map afterwards
                if self.regen_error:
                    self.pyerr += self.regen_error
            return 0, ("result=True\n" if self.can_regen else "not-offered\n"), ""
        return 0, "", ""

    def save_target(self, name, folder="single"):
        return self.tmp / (name + ".CivBeyondSwordSave"), "Z:\\x\\" + name + ".CivBeyondSwordSave"

    def mark_launch(self): pass


@pytest.fixture
def world(tmp_path):
    dll_dir = tmp_path / "Assets"
    dll_dir.mkdir()
    fork_dll, fork_pdb, ship_dll, ship_pdb = b"fd", b"fp", b"sd", b"sp"
    (dll_dir / "CvGameCoreDLL.dll").write_bytes(fork_dll)
    (dll_dir / "CvGameCoreDLL.pdb").write_bytes(fork_pdb)
    (tmp_path / "ship.dll").write_bytes(ship_dll)
    (tmp_path / "ship.pdb").write_bytes(ship_pdb)
    plan = {"game_dir": str(tmp_path / "game"), "mod_dir": str(tmp_path / "mod"), "dll_dir": str(dll_dir), "work": str(tmp_path / "work"),
            "census_dir": str(tmp_path / "cen"), "census_out_host_dir": str(tmp_path / "cout"), "census_out_win_dir": "Z:\\cout",
            "stage_loader": "SL", "stage_module": "SM", "pdb_map": "map", "stage_hashes": {}, "seed": 1,
            "fork": {"dll_sha": sha(fork_dll), "pdb_sha": sha(fork_pdb)},
            "ship": {"dll": str(tmp_path / "ship.dll"), "dll_sha": sha(ship_dll), "pdb": str(tmp_path / "ship.pdb"), "pdb_sha": sha(ship_pdb)},
            "collect_script": "collect.sh", "c2c_tool": "c2c", "install_py": "install.py", "spacestrip_dir": str(tmp_path / "ss"),
            "spacestrip_backup": str(tmp_path / "ssb"), "pylog_root": str(tmp_path / "py"), "module_ini_mp2": "mp2", "module_ini_mp10": "mp10",
            "probe_map_script": "probe.py", "stage_loader_maptrace": "SLL", "grader": "grader.py"}
    (tmp_path / "cout").mkdir()
    env = FakeEnv(tmp_path)
    state = State(tmp_path / "state.json")
    store = report.VerdictStore(tmp_path / "v.json", tmp_path / "v.md")
    ack = AckChannel(tmp_path / "run")
    s = ls.Session(plan, env, state, store, ack, tmp_path / "run", env.say, poll=1.0, dispatcher=CT)
    s.fresh_process = True   # as after a launch: the first game of the process (the transition guard has its own tests)
    return s, env, plan, tmp_path


# ------------------------------------------------------------------------------------------------ prompts and acks

def test_ack_channel_reads_each_line_once_and_ignores_a_half_line(tmp_path):
    ch = AckChannel(tmp_path)
    assert ch.poll() is None
    ch.post("go")
    ch.path.write_bytes(ch.path.read_bytes() + b"half")
    assert ch.poll() == "go" and ch.poll() is None
    ch.path.write_bytes(ch.path.read_bytes() + b"\n")
    assert ch.poll() == "half"
    assert ack_main(["not", "offered", "--run-dir", str(tmp_path)], tmp_path) == 0
    assert is_not_offered(ch.poll())


def test_a_resumed_channel_skips_old_answers(tmp_path):
    ch = AckChannel(tmp_path)
    ch.post("old")
    fresh = AckChannel(tmp_path, offset=ch.path.stat().st_size)
    assert fresh.poll() is None


# ------------------------------------------------------------------------------------------------ the runner

def mk(log, sid, risky=False, reconcile=None, boom=None):
    def fn(_c):
        log.append(sid)
        if boom:
            raise boom
    return Step(sid, "A", sid, [Act("AGENT", sid, fn)], risky=risky, reconcile=reconcile)


def test_runner_walks_in_order_and_prints_pass_with_next(tmp_path):
    log, said = [], []
    Runner([mk(log, "a"), mk(log, "b")], State(tmp_path / "s.json"), None, said.append).run()
    assert log == ["a", "b"]
    assert any(m.startswith("PASS a") and "NEXT: b" in m for m in said)


def test_resume_skips_done_steps(tmp_path):
    st = State(tmp_path / "s.json")
    log = []
    with pytest.raises(Stop):
        Runner([mk(log, "a"), mk(log, "b", boom=Stop("STOP: x", "NEXT: y"))], st, None, lambda m: None).run()
    log2 = []
    Runner([mk(log2, "a"), mk(log2, "b")], State(tmp_path / "s.json"), None, lambda m: None).run()
    assert log2 == ["b"]


def test_risky_step_in_flight_is_reconciled_not_repeated(tmp_path):
    st = State(tmp_path / "s.json")
    st.mark_pending("a")
    log = []
    Runner([mk(log, "a", risky=True, reconcile=lambda c: "done"), mk(log, "b")], State(tmp_path / "s.json"), None, lambda m: None).run()
    assert log == ["b"]


def test_risky_step_that_never_started_is_redone(tmp_path):
    st = State(tmp_path / "s.json")
    st.mark_pending("a")
    log = []
    Runner([mk(log, "a", risky=True, reconcile=lambda c: "redo")], State(tmp_path / "s.json"), None, lambda m: None).run()
    assert log == ["a"]


def test_pending_without_reconcile_halts(tmp_path):
    st = State(tmp_path / "s.json")
    st.mark_pending("a")
    with pytest.raises(Stop) as e:
        Runner([mk([], "a", risky=True)], State(tmp_path / "s.json"), None, lambda m: None).run()
    assert "nothing is repeated" in e.value.message


# ------------------------------------------------------------------------------------------------ dry run

def test_dry_run_walks_every_phase_and_touches_nothing(tmp_path, capsys):
    plan = tmp_path / "p.json"
    plan.write_text(json.dumps({k: "x" for k in ls.REQUIRED_PLAN + ls.REQUIRED_S2} | {"stage_hashes": {}, "seed": 1,
                                                                    "fork": {"dll_sha": "1", "pdb_sha": "2"},
                                                                    "ship": {"dll": "d", "dll_sha": "3", "pdb": "p", "pdb_sha": "4"}}))
    for n, last in ((1, "S1-J.42"), (2, "S2-G.42")):
        run = tmp_path / f"run{n}"
        assert ls.main(["latitude", "--plan", str(plan), "--sitting", str(n), "--dry-run", "--run-dir", str(run)]) == 0
        out = capsys.readouterr().out
        assert last in out and "OPERATOR" in out and "swap-dll" in out and "swap-dll-back" in out
        assert not run.exists()


def test_every_runbook_phase_and_step_is_present(world):
    s = world[0]
    ids = [x.id for x in ph.sitting1(s)]
    assert {i.split(".")[0] for i in ids} == {f"S1-{c}" for c in "ABCDEFGHIJ"}
    assert len(ids) == len(set(ids))
    swaps = [a.label for x in ph.sitting1(s) for a in x.acts if " swap-dll " in " " + a.label + " " and "--dry-run" not in a.label]
    assert swaps and all("approval" not in l for l in swaps)


# ------------------------------------------------------------------------------------------------ STOP halt

def test_a_driver_refusal_halts_verbatim_with_next_and_is_not_retried(world):
    s, env, _p, _t = world
    env.rc["profile apply"] = 4
    env.out["profile apply"] = "STOP: run-active: another run holds run.lock"
    step = ph.apply_profile_step(s, "X", "A", "apply the shipped profile")
    said = []
    with pytest.raises(Stop) as e:
        Runner([step], s.state, s, said.append).run()
    assert "run-active: another run holds run.lock" in e.value.message and e.value.next_line.startswith("NEXT:")
    assert sum(c[1:3] == ["profile", "apply"] for c in env.calls) == 1          # never retried
    assert s.state.get("profile_config") is None


# ------------------------------------------------------------------------------------------------ resume mid-swap

def swap_step(s):
    return Step("swap", "F", "swap", [Act("AGENT", "swap", lambda c: s.cmd(s.swap_argv(False), what="swap-dll") and None)], risky=True,
                reconcile=s.reconcile_swap)


def test_resume_mid_swap_after_the_swap_happened_does_not_swap_again(world):
    s, env, p, t = world
    s.state.mark_pending("swap")
    (t / "Assets" / "CvGameCoreDLL.dll").write_bytes(b"sd")
    (t / "Assets" / "CvGameCoreDLL.pdb").write_bytes(b"sp")
    env.swap = "OUTSTANDING (state swapped)"
    Runner([swap_step(s)], State(t / "state.json"), s, lambda m: None).run()
    assert not any("swap-dll" in " ".join(c) for c in env.calls)


def test_resume_mid_swap_before_any_write_swaps_once(world):
    s, env, p, t = world
    s.state.mark_pending("swap")
    Runner([swap_step(s)], State(t / "state.json"), s, lambda m: None).run()
    assert sum("swap-dll" in " ".join(c) for c in env.calls) == 1
    cmd = next(c for c in env.calls if "swap-dll" in " ".join(c))
    assert not any("approval" in word for word in cmd) and "--expect-current-dll" in cmd


def test_resume_mid_swap_with_a_half_state_halts(world):
    s, env, p, t = world
    s.state.mark_pending("swap")
    (t / "Assets" / "CvGameCoreDLL.dll").write_bytes(b"sd")   # the dll swapped, the pdb not, no ledger
    with pytest.raises(Stop) as e:
        Runner([swap_step(s)], State(t / "state.json"), s, lambda m: None).run()
    assert "neither done nor not started" in e.value.message
    assert not any("swap-dll" in " ".join(c) for c in env.calls)


def test_swap_back_reconcile(world):
    s, env, p, t = world
    env.swap = "OUTSTANDING (state swapped)"
    assert s.reconcile_swap_back() == "redo"
    env.swap = "none outstanding"
    assert s.reconcile_swap_back() == "done"


def test_resume_mid_apply_verifies_instead_of_applying(world):
    s, env, p, t = world
    assert s.reconcile_apply_profile() == "redo"                 # in place, but no configuration recorded: applied again
    s.state.put("profile_config", s.profile_key("shipped"))
    assert s.reconcile_apply_profile() == "done"
    env.drift = True                                              # `profile status --expect-run` refuses: applied again, never trusted
    assert s.reconcile_apply_profile() == "redo"
    env.drift = False
    s.state.put("profile_config", s.profile_key("shipped", ["c2c-latitude"]))
    assert s.reconcile_apply_profile() == "redo"                 # another configuration is in place


@pytest.mark.parametrize("old", ["M", "L", "M off=c2c-latitude", "M ini=/x/mp2.ini"])
def test_a_state_file_with_the_retired_profile_names_is_refused_whole_with_a_clear_message(world, old):
    """The persisted `profile_config` was `M` / `L` before the profile terms were renamed (`shipped` / `maptrace`). No shim: every reader of
    it refuses by name rather than comparing it, finding it different and applying another profile over the run's."""
    s, env, *_ = world
    s.state.put("profile_config", old)
    for call in (s.recorded_profile_key, s.reconcile_apply_profile, s.reconcile_apply_maptrace, lambda: s.keep_profile_current(dry=True),
                 lambda: s.launch("L1")):
        with pytest.raises(Stop) as e:
            call()
        assert repr(old) in e.value.message and "retired names" in e.value.message and "--restore" in e.value.next_line
    assert not any(c[1:3] == ["profile", "apply"] for c in env.calls)     # nothing was applied over the run's profile


def test_resume_mid_launch(world):
    s, env, *_ = world
    assert s.reconcile_launch() == "redo"
    env.run_state = "True"
    assert s.reconcile_launch() == "done"
    # a game this run launched (the launch ledger holds its epoch) is not launched again
    s.state.put("launch_epoch_L1", 100.0)
    assert "not launched again" in s.launch("L1")
    assert not any("launch_hold" in " ".join(c) for c in env.calls)


def test_a_resumed_launch_step_stops_on_a_game_this_run_did_not_launch(world):
    """The owner's own game is up and the run folder records no launch of this step: the launch checks must not run on it."""
    s, env, *_ = world
    env.run_state = "True"
    with pytest.raises(Stop) as e:
        s.launch("L1")
    assert "has not launched it" in e.value.message and "L1" in e.value.message
    assert not any("launch_hold" in " ".join(c) for c in env.calls) and s.state.get("launch_epoch_L1") is None
    s.state.put("launch_epoch_L2", 100.0)       # a launch of ANOTHER step does not vouch for this one
    with pytest.raises(Stop):
        s.launch("L1")


def test_census_copy_never_overwrites_an_earlier_generations_file(world):
    s, _env, _p, t = world
    f, _ = s.census_out("L1")
    f.write_text('{"gen": 1}')
    assert "copied" in s.gen_copy("L1", "gen1")
    first = t / "work" / "L1" / "spacestrip-gen1.json"
    first.write_text('{"gen": 1}')
    f.write_text('{"gen": 2, "more": true}')        # the game generated again: a new census under the same name
    s.state.put("census_sig_L1", [0, 0])             # the recorded signature is the old generation's
    got = s.gen_copy("L1", "gen1")
    assert "spacestrip-gen1-r2.json" in got and first.read_text() == '{"gen": 1}'
    assert (first.parent / "spacestrip-gen1-r2.json").read_text() == '{"gen": 2, "more": true}'
    s.state.put("census_sig_L1", [0, 0])             # a resume after an interrupted copy: the same census is not copied again
    assert "spacestrip-gen1-r2.json already copied" in s.gen_copy("L1", "gen1")
    assert not (first.parent / "spacestrip-gen1-r3.json").exists()


def test_resume_mid_run_end(world):
    s, env, *_ = world
    assert s.reconcile_end_run() == "done"
    env.lock = "held"
    assert s.reconcile_end_run() == "redo"


# ------------------------------------------------------------------------------------------------ the AgentRepl switch

def test_off_switch_asks_the_operator_and_rechecks_after_the_ack(world):
    s, env, _p, t = world
    env.enw = "False"

    def operator_acts():
        if len([m for m in env.said if m.startswith(">>> OPERATOR:")]) == 1 and env.enw == "False":
            env.enw = "True"   # the operator ran the switch ...
            s.ack.post("done")  # ... and acked
    env.on_sleep = operator_acts
    assert "on" in s.ensure_switch()
    said = [m for m in env.said if m.startswith(">>> OPERATOR:")]
    assert len(said) == 1 and "civ4-test repl on --write" in said[0]
    assert not any("ENABLE" in " ".join(c) and "repl" in c for c in env.calls)   # the script never runs the switch


def test_ack_that_leaves_the_switch_off_asks_again(world):
    s, env, *_ = world
    env.enw = "False"
    n = {"i": 0}

    def acks():
        n["i"] += 1
        s.ack.post("done")
        if n["i"] == 2:
            env.enw = "True"
    env.on_sleep = acks
    s.ensure_switch()
    assert len([m for m in env.said if m.startswith(">>> OPERATOR:")]) == 2


# ------------------------------------------------------------------------------------------------ detection and the console flow

def test_new_game_detected_at_turn_zero_only_when_the_map_is_new(world):
    s, env, *_ = world
    s.flow = Flow(env, s.ack, env.say, poll=1.0)
    env.turn = 3
    det = s.new_game_detector("L1")     # a game at turn 3 is up when the operator is asked
    assert det() is None
    env.turn = 0
    assert "new map at turn 0" in det()
    assert det() is None                      # the same map again is not a new game
    env.digest = 9
    env.grid = (9, 6)
    assert det() is not None


def test_new_game_of_the_wrong_kind_is_told_and_not_taken(world):
    s, env, *_ = world
    s.flow = Flow(env, s.ack, env.say, poll=1.0)
    det = s.new_game_detector("L3", "network")
    assert det() is None and any("not a network game" in m for m in env.said)
    env.kind, env.grid = "network", (9, 9)
    assert det() is not None


def test_create_save_goes_through_the_console_in_write_mode_and_records_the_fingerprint(world):
    s, env, _p, t = world
    env.run_state = "True"          # the game that saves is running (a dead one is a STOP in every wait)
    s.flow = Flow(env, s.ack, env.say, poll=1.0)
    msg = s.make_save("wpg1-x", "x")
    assert "saved wpg1-x" in msg and env.saved == ["wpg1-x.CivBeyondSwordSave"]
    assert Fingerprint.from_dict(s.state.get("fp_x")).turn == 0
    assert "already saved" in s.make_save("wpg1-x", "x")   # a resume does not save again
    assert env.saved == ["wpg1-x.CivBeyondSwordSave"]


def test_a_save_is_never_overwritten(world):
    s, env, _p, t = world
    s.flow = Flow(env, s.ack, env.say, poll=1.0)
    env.request = lambda code, write=False, timeout=30.0, no_budget=False: ((0, "exists\n", "") if "saveGame" in code
                                                                           else FakeEnv.request(env, code, write, timeout, no_budget))
    with pytest.raises(Stop) as e:
        s.make_save("wpg1-y", "y")
    assert "never overwritten" in e.value.message


def test_load_is_verified_through_the_console_and_a_wrong_save_is_told(world):
    s, env, _p, t = world
    s.flow = Flow(env, s.ack, env.say, poll=1.0)
    env.run_state = "True"
    fp = Fingerprint(8, 6, 1, "SpaceStrip", Flow(env, s.ack, env.say).fingerprint().digest)
    s.state.put("fp_t1", fp.as_dict())
    env.turn = 5   # a different game is up first, the right one appears later
    ticks = {"n": 0}

    def later():
        ticks["n"] += 1
        if ticks["n"] == 3:
            env.turn = 1
    env.on_sleep = later
    out = s.load_save("wpg1-adapter-t1", "t1", "Main Menu -> Load Game -> wpg1-adapter-t1")
    assert "loaded game is the saved one" in out
    assert any("WRONG GAME" in m for m in env.said)
    assert any(m.startswith(">>> OPERATOR: Main Menu -> Load Game -> wpg1-adapter-t1") for m in env.said)


def test_same_grid_and_turn_but_another_map_is_not_taken_for_the_save(world):
    s, env, *_ = world
    s.flow = Flow(env, s.ack, env.say, poll=1.0)
    fp = Fingerprint(8, 6, 0, "SpaceStrip", "abc")   # the env's digest differs
    seen = []
    env.on_sleep = lambda: seen.append(1)
    # a load has no `not offered` path: the wait ends only by interruption here
    s.flow.interrupted = lambda: len(seen) > 8
    with pytest.raises(Stop):
        s.flow.await_load("load it", fp)
    assert any("map is not the saved one" in m for m in env.said)


def test_play_turns_and_regenerate(world):
    s, env, *_ = world
    env.run_state = "True"          # a game that answers on the console is running (a dead one is a STOP in every wait)
    s.flow = Flow(env, s.ack, env.say, poll=1.0)
    assert "played to turn 1" in s.play_one()
    assert "already at turn" in s.play_one()
    assert "NOT REACHED" in s.regen()          # turn 1: the script itself asks for turn 0 before it requests anything
    env.turn = 0
    assert "regenerated" in s.regen() and s.state.get("reached_regen") is True
    env.can_regen = False
    assert "NOT REACHED" in s.regen() and s.state.get("reached_regen") is False


def test_turns_and_regeneration_are_refused_outside_a_single_player_game(world):
    s, env, *_ = world
    s.flow = Flow(env, s.ack, env.say, poll=1.0)
    for kind in ("network", "unknown"):
        env.kind = kind
        env.turn = 0
        before = [c for c in env.saved]
        with pytest.raises(Stop) as e:
            s.flow.play_turns(1)
        assert "not a single-player game" in e.value.message and env.turn == 0   # no autoplay was requested
        assert s.flow.regenerate() == "not-offered"
    env.kind = "single"
    env.obs_on = False
    with pytest.raises(Stop):
        s.flow.play_turns(1)
    assert s.flow.regenerate() == "not-offered" and before == env.saved


def test_not_offered_records_the_path_as_not_reached(world):
    s, env, *_ = world
    s.flow = Flow(env, s.ack, env.say, poll=1.0)
    env.obs_on = False
    env.run_state = "True"
    env.on_sleep = lambda: s.ack.post("not offered")
    assert "NOT REACHED" in s.ask("Main Menu -> Multiplayer -> Hotseat", lambda: None, "hotseat")
    assert s.state.get("reached_hotseat") is False


def test_census_copy_after_a_generation(world):
    s, env, _p, t = world
    f, _ = s.census_out("L1")
    f.write_text("{}")
    assert "copied" in s.gen_copy("L1", "gen1")
    assert (t / "work" / "L1" / "spacestrip-gen1.json").is_file()
    assert "no new SpaceStrip census" in s.gen_copy("L1", "gen2")   # the same file again is not a new generation


def test_parse_kind():
    assert parse_kind("network=0\nhotseat=1\npbem=0\n") == "hotseat" and parse_kind("") == "unknown"


def test_first_launch_waits_for_the_console(world):
    s, env, *_ = world
    env.obs_on = False
    env.on_sleep = lambda: setattr(env, "obs_on", env.clock > 5)
    assert ls.first_launch(["--poll", "1"], env) == 0


# ------------------------------------------------------------------------------------------------ verdicts from canned logs

# the loader's lines as written (taken from the collected L2 log of the real run, 2026-12-03; the GUIDs below are synthetic)
P = "seq=0000000048 2026-12-03T11:26:27.130Z tid=340"
READ = P + " INFO core mod: level=info module=c2c-latitude latitude-rows read origin={o} outcome=band rows=0..63 grid=96x136 wrap=00 lat=-90..90 kind=signed-minutes pending-lookups=0\n"
GATE = P + " INFO core session: module=c2c-latitude gate verdict={v} kind={k} multiplayer={m}\n"
SESS = P + " INFO core session: kind={k}\n"
ASK = P + " DEBUG core module: level=debug module=c2c-latitude session-kind result=ok\n"
INFO_CALLS = (P + " DEBUG core module: level=debug module=c2c-latitude map-info result=ok\n"
              + P + " DEBUG core module: level=debug module=c2c-latitude mapscript-call fn=getLatitudeBottomRow result=ok\n"
              + P + " DEBUG core module: level=debug module=c2c-latitude mapscript-call fn=getLatitudeTopRow result=ok\n")
CHECK = P + " DEBUG core module: level=debug module=c2c-latitude map-info result=ok\n"   # the check read of a new map
MINI = "seq=3 t tid=1 INFO module=minimap code-ready detour\n"
REAL_L2_READ = ("seq=0000000048 2026-12-03T11:26:27.130Z tid=340 INFO core mod: level=info module=c2c-latitude latitude-rows read origin=new-map "
                "outcome=band rows=0..55 grid=84x128 wrap=00 lat=-90..90 kind=signed-minutes pending-lookups=0\n")

# the wording of the loader as built (core/modhost.cpp): an adapter is held at start, matched at gamedll-ready; a mismatch is one line
G = "FDE2EFEB-0000-4000-8000-000000000001"
HELD = lambda m, n: f"seq=1 t tid=1 INFO core policy: level=info module={m} held reason=mod-scope identities={n}\n"
MISM = lambda m, n: f"seq=2 t tid=1 WARN core policy: level=warn module={m} not-loaded reason=identity-mismatch guid={G} age=1 identities={n}\n"
# The fork DLL as the PDB-located c2c-latitude behaves (FIX-002 items 2 and 3, `mod-adapter`, `mod_scope=any`): held with
# no identity set, attempting its PDB-located site, applied; bts-latitude (identity set) is still held and then not matched.
HELD_ANY = lambda m: f"seq=1 t tid=1 INFO core policy: level=info module={m} held reason=mod-adapter\n"
LOCATED = "seq=2 t tid=1 INFO core mod: level=info module=c2c-latitude attempting PDB-located site, coverage=unread\n"
APPLIED = "seq=3 t tid=1 INFO core module: level=info module=c2c-latitude applied plan=mod-dll items=3\n"
L1_REAL = HELD_ANY("c2c-latitude") + HELD("bts-latitude", 2) + LOCATED + APPLIED + MINI + MISM("bts-latitude", 2)


def game(first: bool = True, kind: str = "single", o: str = "new-map", change: bool = True) -> str:
    """One game's loader lines as the real log has them: the ask, the session and gate lines only when the kind changes, the
    read's map-info and two row calls, the read, then the check read's map-info and two row calls (a new map only)."""
    calls = INFO_CALLS
    return (ASK + ((SESS.format(k=kind) + GATE.format(v="active", k=kind, m="off")) if change else "") + calls
            + READ.format(o=o) + (calls if o == "new-map" else ""))


def test_lat_read_matches_the_verbatim_real_line():
    m = chk.LAT_READ.search(REAL_L2_READ)
    assert m and (m["origin"], m["outcome"], m["bottom"], m["top"], m["w"], m["h"], m["wrap"], m["kind"], m["pending"]) == \
        ("new-map", "band", "0", "55", "84", "128", "00", "signed-minutes", "0")
    assert chk.reads(REAL_L2_READ, "c2c-latitude") == [("new-map", "band", 0, 55, 84, 128, "0")] and chk.reads(REAL_L2_READ, "bts-latitude") == []
    for outcome in ("no-functions", "declared-whole", "partial", "invalid-pair", "read-failed", "wrap-y"):
        assert chk.reads(REAL_L2_READ.replace("outcome=band", f"outcome={outcome}"))[0][1] == outcome
    assert chk.reads(REAL_L2_READ.replace("origin=new-map", "origin=gen")) == []     # a word the library never writes


PY_CLIMATE = "climate zones and polar water set on 56 Earth rows before features (2187 water plots converted)\n"
FULL_HDR = "row-compare A=a (label 'oracle-t0') B=b (label 'adapter-t0')\ntolerance: none (exact)\nnot compared (a file does not carry it): bonus\n"
DRIFT = (FULL_HDR + "DIVERGED terrain: 1 row(s), first y=12\nDIVERGED feature: 2 row(s), first y=8\nDIVERGED plot: 2 row(s), first y=12\n"
         "  row 8 feature: FEATURE_PLATY_EVEREST 1 != 0\n"
         "  row 12 terrain: TERRAIN_GRASSLAND 5 != 4; TERRAIN_PLAINS 1 != 2\n"
         "  row 12 feature: FEATURE_PLATY_FUJI 0 != 1; FEATURE_FOREST_BURNT 2 != 1\n"
         "  row 12 plot: hills 1 != 0; land 2 != 3\n"
         "  row 13 plot: hills 0 != 1; land 3 != 2\n")
# run 4's rows as the compare printed them: row 44 holds the wonder change, row 43 beside it holds the mirror of its terrain edits
RUN4 = (FULL_HDR + "DIVERGED terrain: 1 row(s), first y=43\nDIVERGED feature: 2 row(s), first y=43\nDIVERGED plot: 2 row(s), first y=43\n"
        "  row 43 terrain: TERRAIN_LUSH 1 != 2; TERRAIN_PLAINS 4 != 3\n"
        "  row 43 feature: FEATURE_FLOOD_PLAINS 3 != 2; FEATURE_FOREST 0 != 1\n"
        "  row 43 plot: hills 5 != 6; land 24 != 23\n"
        "  row 44 feature: FEATURE_PLATY_PAMUKKALE 0 != 1\n"
        "  row 44 plot: hills 6 != 5; land 16 != 17\n")
BANDS_OK = {"lo": 0, "hi": 0, "space": 0}


def test_parity_pass_fail_and_gap():
    py = "climate zones and polar water set on 90 Earth rows (12 water plots converted)\n"
    l1, l2 = chk.Logs("x", py), chk.Logs(game(), py)
    assert chk.eval_parity_logs(l1, l2, 0, 0).status == report.V_PASS
    assert chk.eval_parity_logs(l1, l2, 1, 0).status == report.V_FAIL
    assert chk.eval_parity_logs(l1, chk.Logs(None, py), 0, 0).status == report.V_GAP
    bad = chk.Logs(l2.loader, py.replace("90", "80"))
    r = chk.eval_parity_logs(l1, bad, 0, 0)
    assert r.status == report.V_FAIL and "N differs" in r.evidence
    r = chk.eval_parity_logs(l1, chk.Logs(l2.loader, py.replace("(12", "(13")), 0, 0)
    assert r.status == report.V_FAIL and "M differs" in r.evidence


def test_g1_01_is_pass_with_the_drift_recorded_when_only_wonders_drift():
    l1, l2 = chk.Logs("x", PY_CLIMATE), chk.Logs(game(), PY_CLIMATE)
    r = chk.eval_parity_logs(l1, l2, 0, 1, DRIFT, BANDS_OK)
    assert r.status == report.V_PASS and "FEATURE_PLATY" in r.evidence and "56/2187" in r.evidence and "drift" in r.evidence
    # the restricted compares are a subset of the full one: exit 1 there is the same wonder drift (run 4: Everest on band-end row 6)
    one = chk.eval_parity_logs(l1, l2, 0, 1, DRIFT, {**BANDS_OK, "lo": 1})
    assert one.status == report.V_PASS and "lo wonder drift only" in one.evidence
    assert chk.eval_parity_logs(l1, l2, 0, 1, DRIFT, {**BANDS_OK, "hi": 2}).status == report.V_FAIL    # unreadable
    assert chk.eval_parity_logs(l1, l2, 0, 1, DRIFT, {"lo": 0, "hi": 0, "space": None}).status == report.V_PASS
    assert chk.eval_parity_logs(l1, l2, 0, 1, None, BANDS_OK).status == report.V_GAP     # the output was not recorded
    assert chk.eval_parity_logs(l1, l2, 0, 2, DRIFT, BANDS_OK).status == report.V_FAIL    # unreadable


def test_g1_01_run4_drift_beside_a_wonder_row_passes_and_is_recorded():
    l1, l2 = chk.Logs("x", PY_CLIMATE), chk.Logs(game(), PY_CLIMATE)
    r = chk.eval_parity_logs(l1, l2, 0, 1, RUN4, BANDS_OK)
    assert r.status == report.V_PASS
    assert "wonder rows [44]" in r.evidence and "[43]" in r.evidence and "56/2187" in r.evidence and "plot-type totals equal" in r.evidence
    # two rows away is not beside the wonder row; neither is a row with the wonder gone
    far = RUN4.replace("row 43 ", "row 42 ")
    assert chk.eval_parity_logs(l1, l2, 0, 1, far, BANDS_OK).status == report.V_FAIL
    assert "rows [42]" in chk.eval_parity_logs(l1, l2, 0, 1, far, BANDS_OK).evidence
    no_wonder = RUN4.replace("FEATURE_PLATY_PAMUKKALE", "FEATURE_FOREST")
    assert chk.eval_parity_logs(l1, l2, 0, 1, no_wonder, BANDS_OK).status == report.V_FAIL
    # the map-wide plot-type totals must be equal
    unequal = RUN4.replace("hills 6 != 5; land 16 != 17", "hills 6 != 5; land 16 != 16")
    r = chk.eval_parity_logs(l1, l2, 0, 1, unequal, BANDS_OK)
    assert r.status == report.V_FAIL and "plot-type totals differ" in r.evidence


def test_g1_01_fails_on_any_other_divergence():
    l1, l2 = chk.Logs("x", PY_CLIMATE), chk.Logs(game(), PY_CLIMATE)
    def judge(out: str) -> chk.Res:
        return chk.eval_parity_logs(l1, l2, 0, 1, out, BANDS_OK)
    tundra = DRIFT.replace("TERRAIN_PLAINS 1 != 2", "TERRAIN_TUNDRA 1 != 2")
    assert judge(tundra).status == report.V_FAIL and "TERRAIN_TUNDRA" in judge(tundra).evidence
    ice = DRIFT.replace("FEATURE_FOREST_BURNT 2 != 1", "FEATURE_ICE 2 != 1")
    assert judge(ice).status == report.V_FAIL
    off_row = FULL_HDR + "DIVERGED terrain: 1 row(s), first y=20\nDIVERGED feature: 1 row(s), first y=8\n  row 8 feature: FEATURE_PLATY_EVEREST 1 != 0\n  row 20 terrain: TERRAIN_GRASSLAND 5 != 4\n"
    assert judge(off_row).status == report.V_FAIL and "off a natural-wonder row" in judge(off_row).evidence
    plain_feature = FULL_HDR + "DIVERGED feature: 1 row(s), first y=8\n  row 8 feature: FEATURE_FOREST 3 != 2\n"
    assert judge(plain_feature).status == report.V_FAIL
    zone = FULL_HDR + "DIVERGED zone: 1 row(s), first y=3\n  row 3 zone: polar != temperate\n"
    assert judge(zone).status == report.V_FAIL and "zone" in judge(zone).evidence
    assert judge(DRIFT.replace("  row 12 plot: hills 1 != 0; land 2 != 3\n", "")).status == report.V_GAP   # headers and rows disagree


def test_the_session_keeps_the_full_compare_output_and_compares_the_band_ends_and_space_rows(world):
    s, env, _p, t = world
    (t / "work" / "L1").mkdir(parents=True)
    (t / "work" / "L1" / "spacestrip-oracle.json").write_text('{"grid": {"earth_rows": 56, "height_total": 128}}')
    env.out["--max-diff-rows"] = "DIVERGED feature: 1 row(s), first y=8\n"
    env.rc["--max-diff-rows"] = 1
    s.compare("a.json", "b.json", "rc_parity_full", latitude_only=False, keep_output=True)
    assert s.state.get("rc_parity_full") == 1 and "DIVERGED feature" in s.state.get("rc_parity_full_out")
    assert "--latitude-only" not in env.calls[-1] and env.calls[-1][-2:] == ["--max-diff-rows", "0"]
    s.compare_bands("a.json", "b.json", "rc_parity_band")
    spans = [c[c.index("--rows") + 1] for c in env.calls if "--rows" in c]
    assert spans == ["0..6", "49..55", "56..127"]
    assert [s.state.get(f"rc_parity_band_{n}") for n in ("lo", "hi", "space")] == [0, 0, 0]
    (t / "work" / "L1" / "spacestrip-oracle.json").write_text("{}")
    assert "[gap]" in s.compare_bands("a.json", "b.json", "rc_parity_band")


def test_a_second_generation_is_read_from_its_own_copy_not_the_base_name(world):
    """gen_copy keeps the second generation as spacestrip-oracle-r2.json; the band compare and START read THAT copy (the recorded
    path), and a run with no recorded path falls back to the base name and says so."""
    s, env, _p, t = world
    f, _ = s.census_out("L1")
    f.write_text('{"grid": {"earth_rows": 56, "height_total": 128}}')
    assert "copied" in s.gen_copy("L1", "oracle")
    f.write_text('{"grid": {"earth_rows": 40, "height_total": 100}}')
    s.state.put("census_sig_L1", [0, 0])
    assert "spacestrip-oracle-r2.json" in s.gen_copy("L1", "oracle")
    assert s.state.get("census_copy_L1_oracle") == "spacestrip-oracle-r2.json"
    s.compare_bands("a.json", "b.json", "rc_parity_band")
    assert [c[c.index("--rows") + 1] for c in env.calls if "--rows" in c] == ["0..6", "33..39", "40..99"]   # the r2 grid, not the base file's
    # the regen/playnow censuses of L2 are read from their recorded copies too
    seen = {}
    real = ls.chk.eval_l2
    ls.chk.eval_l2 = lambda l2, reached, census=None: (seen.update(census or {}), [])[1]
    try:
        (t / "work" / "L2").mkdir(parents=True, exist_ok=True)
        (t / "work" / "L2" / "spacestrip-regen.json").write_text('{"which": "base"}')
        (t / "work" / "L2" / "spacestrip-regen-r2.json").write_text('{"which": "r2"}')
        s.state.put("census_copy_L2_regen", "spacestrip-regen-r2.json")
        s.eval_l2_all()
        assert seen["regen"] == {"which": "r2"} and seen["playnow"] is None
    finally:
        ls.chk.eval_l2 = real
    path, note = s.census_copy_path("L2", "playnow")          # nothing recorded: the base name, with the statement
    assert path.name == "spacestrip-playnow.json" and "base name" in note


def test_bts_probe_invalid_pair_is_the_failing_outcome():
    ok = chk.Logs(READ.format(o="new-map").replace("c2c-latitude", "bts-latitude") + "module=bts-latitude x\n", "[LatitudeRowsProbe] beforeInit has=1\n")
    load = chk.Logs(READ.format(o="load").replace("c2c-latitude", "bts-latitude"))
    assert {r.check: r.status for r in chk.eval_bts_probe(ok, load)}["G1-06"] == report.V_PASS
    bad = chk.Logs(ok.loader.replace("outcome=band", "outcome=invalid-pair"), ok.pydbg)
    r = {x.check: x for x in chk.eval_bts_probe(bad, load)}["G1-06"]
    assert r.status == report.V_FAIL and "invalid-pair" in r.evidence


def test_l1_fork_oracle():
    ld = L1_REAL
    ok = chk.eval_l1(chk.Logs(ld, "latitude rows in the DLL after generation: bottom 0, top 89 (declared 0 and 89)\n"), True)
    assert {r.check: r.status for r in ok} == {"G1-07b": report.V_PASS, "WPM1": report.V_PASS}
    assert chk.eval_l1(chk.Logs(MINI, None), True)[0].status == report.V_FAIL
    assert chk.eval_l1(chk.Logs(None), True)[0].status == report.V_GAP


def test_l2_checks():
    ld = (game(kind="single") + game(kind="hotseat") + MINI + "python-bridge published module=civ4ml\n")
    res = {r.check: r for r in chk.eval_l2(chk.Logs(ld, "delivered by the loader", ""), {"new": True, "hotseat": True})}
    assert res["MP-4"].status == report.V_PASS and res["MP-5"].status == report.V_PASS and res["WPM1"].status == report.V_PASS
    assert res["MP-8"].status == report.V_PASS        # an ask and an active verdict come before each generation read
    assert res["START"].status == report.V_PASS and "2 generation read(s)" in res["START"].evidence
    early = chk.Logs(READ.format(o="new-map") + ld, None, "")
    assert {r.check: r for r in chk.eval_l2(early, {"new": True})}["MP-8"].status == report.V_FAIL
    bad =chk.Logs(ld + "kind=unknown reason=not-ready\n", None, "LookupError: encodings\n")
    r2 = {r.check: r for r in chk.eval_l2(bad, {"new": True})}
    assert r2["MP-8"].status == report.V_FAIL and r2["MP-6"].status == report.V_FAIL and r2["WPM1"].status == report.V_GAP


def mp8(ld: str) -> chk.Res:
    return chk.eval_mp8(ld)


def test_mp8_two_single_games_log_the_gate_once_and_ask_twice():
    two = game() + game(change=False)         # one session line, one gate line, two asks, two reads
    assert two.count("gate verdict=") == 1 and two.count("session-kind") == 2
    r = mp8(two)
    assert r.status == report.V_PASS and "each of 2 generation reads" in r.evidence
    no_ask_for_2nd = game() + INFO_CALLS + READ.format(o="new-map") + INFO_CALLS
    f = mp8(no_ask_for_2nd)
    assert f.status == report.V_FAIL and "no session-kind ask since the previous read" in f.evidence
    assert mp8(two.replace("session-kind result=ok", "session-kind result=failed", 2)).status == report.V_FAIL
    assert mp8(two.replace("verdict=active", "verdict=inert")).status == report.V_FAIL
    assert mp8(game().replace(SESS.format(k="single"), SESS.format(k="unknown"))).status == report.V_FAIL
    no_debug = game().replace(ASK, "")
    assert mp8(no_debug).status == report.V_GAP and "DEBUG" in mp8(no_debug).evidence
    assert mp8(game(o="load")).status == report.V_GAP   # no generation read at all


def test_start_counts_asks_and_calls_and_judges_a_regeneration_from_the_census():
    def census(lat=90, ice=(84, 78, 61, 52, 34, 33, 8) + (0,) * 43 + (12, 35, 39, 46, 65, 68)) -> dict:
        return {"latitude": {"min_plot_latitude": lat, "max_plot_latitude": lat, "earth_bottom_latitude": -90},
                "grid": {"earth_rows": 56, "height_total": 128}, "regions": {"earth": {"ice_by_row": list(ice)}}}
    three = game() + game(kind="hotseat") + game(change=True)
    reached = {"new": True, "hotseat": True, "playnow": True, "regen": True}
    cen = {"regen": census(), "playnow": census()}
    r = chk.eval_start(three, reached, cen)
    assert r.status == report.V_PASS and "3 generation read(s)" in r.evidence and "regen: no trigger" in r.evidence and "ice at both band ends" in r.evidence
    # the regeneration adds no line: an extra ask or map-info call after it is an unexpected trigger
    assert chk.eval_start(three + ASK, reached, cen).status == report.V_FAIL
    assert chk.eval_start(three + INFO_CALLS, reached, cen).status == report.V_FAIL
    assert chk.eval_start(three + P + " WARN core mod: level=warn module=c2c-latitude latitude-rows check-mismatch rows=0..55\n", reached, cen).status == report.V_FAIL
    assert chk.eval_start(game() + game(), reached, cen).status == report.V_FAIL     # 2 reads for 3 paths
    # the census half
    assert chk.eval_start(three, reached, {"regen": census(lat=12), "playnow": census()}).status == report.V_FAIL
    no_ice = census(ice=(0,) * 56)
    assert chk.eval_start(three, reached, {"regen": no_ice, "playnow": census()}).status == report.V_FAIL
    assert chk.eval_start(three, reached, {"regen": None, "playnow": census()}).status == report.V_GAP
    assert chk.eval_start(three, {**reached, "regen": False}, None).status == report.V_PASS


def test_class_is_judged_from_the_in_game_lines_and_names_the_static_half():
    described = P + " INFO core module: module=c2c-latitude described version=0.1.0 file=c2c-latitude.dll\n"
    held = P + " INFO core policy: level=info module=c2c-latitude held reason=mod-scope identities=1\n"
    ok = chk.eval_class(described + held + game())
    assert ok.status == report.V_PASS and "test_module.cpp" in ok.evidence and "derived" in ok.evidence
    adapter = P + " INFO core policy: level=info module=c2c-latitude held reason=mod-adapter\n"   # `mod-adapter`: no identity set
    assert chk.eval_class(described + adapter + game()).status == report.V_PASS
    assert chk.eval_class(held + game()).status == report.V_GAP                       # not described
    assert chk.eval_class(described + game()).status == report.V_GAP                  # not held
    assert chk.eval_class(described + held).status == report.V_GAP                    # no ask: not a gamestate module in the log
    refused = P + " WARN core module: module=c2c-latitude refused reason=abi\n"
    assert chk.eval_class(described + held + game() + refused).status == report.V_FAIL
    nogate = P + " WARN core module: module=c2c-latitude gamestate without session-gate: runs in network games too\n"
    assert chk.eval_class(described + held + game() + nogate).status == report.V_FAIL


# the core's inert line (same prefix as the read line), and the map script's row-hook lines a load read triggers
INERT_LINE = P + " INFO core mod: level=info module=c2c-latitude latitude-rows inert origin={o}\n"
HOOKS = "latitude bottom row 0 (Earth row 0)\nlatitude top row 55 (last of 56 Earth rows)\n"


def l3_log(netload: bool = True) -> str:
    """The L3 sequence: cold load (ask, read origin=load), LAN new game and its inert decision, the network load (ask, inert
    origin=load), a PBEM new game and its inert decision."""
    return (ASK + READ.format(o="load")
            + ASK + SESS.format(k="network") + GATE.format(v="inert", k="network", m="off") + INERT_LINE.format(o="new-map")
            + (ASK + INERT_LINE.format(o="load") if netload else "")
            + ASK + SESS.format(k="pbem") + GATE.format(v="inert", k="pbem", m="off") + INERT_LINE.format(o="new-map"))


def test_l3_checks_and_unreached_paths():
    ld = l3_log()
    res = {r.check: r for r in chk.eval_l3(chk.Logs(ld, HOOKS), 0, {"lan": True, "pbem": True}, True)}
    assert {c: res[c].status for c in ("G1-02", "MP-1", "MP-3", "MP-7")} == {c: report.V_PASS for c in ("G1-02", "MP-1", "MP-3", "MP-7")}
    none = {r.check: r.status for r in chk.eval_l3(chk.Logs(ld, HOOKS), 0, {}, True)}
    assert none["MP-1"] == "NOT-REACHED" and none["MP-7"] == "NOT-REACHED"
    pend = chk.eval_l3(chk.Logs(ld.replace("pending-lookups=0", "pending-lookups=2"), HOOKS), 0, {}, True)
    assert pend[0].status == report.V_GAP and "pending-lookups=2" in pend[0].evidence and "not a FAIL" in pend[0].evidence
    assert chk.plan_expects_gap(pend[0])                                                  # an accepted gap: it does not halt
    assert chk.eval_l3(chk.Logs(ld, HOOKS), 1, {}, True)[0].status == report.V_FAIL


def test_g1_02_uses_the_row_hooks_lines_not_the_generation_only_supported_line():
    ld = l3_log()
    g = lambda py: chk.eval_l3(chk.Logs(ld, py), 0, {}, True)[0]
    assert g(HOOKS).status == report.V_PASS and "row hooks answered" in g(HOOKS).evidence
    # the line that only a generation logs is no longer asked for, and does not stand in for the hooks
    assert g("latitude rows supported (via civ4ml latitude-rows/1)").status == report.V_FAIL
    assert g("latitude bottom row 0 (Earth row 0)\n").status == report.V_FAIL           # the top hook is missing too
    assert chk.eval_l3(chk.Logs(ld, None), 0, {}, True)[0].status == report.V_GAP
    # the cold load that was not read (the L3 failure of run 5): no `read origin=load` line at all
    no_read = ld.replace(READ.format(o="load"), "")
    assert chk.eval_l3(chk.Logs(no_read, HOOKS), 0, {}, True)[0].status == report.V_FAIL


def test_l4_l5_checks():
    l4 = chk.Logs(MINI, None)
    r = {x.check: x.status for x in chk.eval_l4_l5(l4, chk.Logs(None), 0, 0, True, False)}
    assert r == {"G1-03": report.V_PASS, "G1-04": report.V_PASS, "G1-07c": report.V_PASS}
    r2 = {x.check: x.status for x in chk.eval_l4_l5(l4, chk.Logs(None), 1, 0, True, False)}
    assert r2["G1-03"] == report.V_FAIL
    r3 = {x.check: x.status for x in chk.eval_l4_l5(chk.Logs(MINI + "module=c2c-latitude start\n"), chk.Logs(None), 0, 0, True, False)}
    assert r3["G1-04"] == report.V_FAIL


def test_sitting2_checks():
    gen = chk.Logs(READ.format(o="new-map").replace("0..63", "0..63") + "module=bts-latitude x\n", "[LatitudeRowsProbe] beforeInit has=1\n")
    gen.loader = gen.loader.replace("c2c-latitude", "bts-latitude")
    load = chk.Logs(READ.format(o="load").replace("c2c-latitude", "bts-latitude"))
    res = {r.check: r.status for r in chk.eval_bts_probe(gen, load)}
    assert res == {"G1-06": report.V_PASS, "MP-8b": report.V_PASS}
    assert chk.eval_mp2(chk.Logs("module=c2c-latitude gate verdict=active kind=network multiplayer=on\nseq=1 t t WARN multiplayer consent\n")).status == report.V_PASS
    assert chk.eval_mp2(chk.Logs("module=c2c-latitude disabled target=x\n")).status == report.V_GAP
    two = SESS.format(k="single") + GATE.format(v="active", k="single", m="off") + GATE.format(v="inert", k="network", m="off")
    assert chk.eval_mp10(chk.Logs(two), True).status == report.V_PASS


# ------------------------------------------------------------------------------------------------ the map-trace profile

def test_the_maptrace_profile_is_in_sitting_two_and_the_script_launches_it_through_launch_hold(world):
    s, env, *_ = world
    steps = ph.sitting2(s)
    ids = [x.id for x in steps]
    assert [i for i in ids if i.startswith("S2-F.")] == [f"S2-F.{n}" for n in range(18, 28)]
    labels = " ".join(a.label for x in steps if x.id.startswith("S2-F.") for a in x.acts)
    assert "profile apply (the map-trace profile)" in labels and "grade-spike-logs" in labels
    assert "profile status --expect-run, then python3 -I launch_hold.py" in labels and "OPERATOR: start the game from Steam" not in labels
    assert ids.index("S2-F.27") < ids.index("S2-G.38")           # the swap-back and the end of the run come after the map-trace profile


def test_the_maptrace_profile_replaces_the_shipped_one_in_the_same_run_after_the_swap_back_and_the_swap_again(world):
    """The runbook's order stays: swap back, hash check, (nothing to remove), swap to the shipped DLL again, apply the map-trace profile, launch MT;
    G.38 swaps back at the end. The run is never ended while a swap is outstanding."""
    s, env, *_ = world
    steps = {x.id: x for x in ph.sitting2(s)}
    ids = list(steps)
    kinds = {i: " ".join(a.label for a in steps[i].acts) for i in ids if i.startswith("S2-F.")}
    back, check, none, swap, inst, launch = (f"S2-F.{n}" for n in range(18, 24))
    assert "swap-dll-back" in kinds[back] and "sha256 of the installed pair equals the fork pair" in kinds[check]
    assert "profile restore" not in kinds[none] and "swap" not in kinds[none]
    assert "swap-dll" in kinds[swap] and "--source-dll" in kinds[swap]
    assert "profile apply (the map-trace profile)" in kinds[inst] and "launch_hold" in kinds[launch]
    pos = [ids.index(x) for x in (back, check, none, swap, inst, launch)]
    assert pos == sorted(pos)
    outstanding, bad = False, []
    for i in ids:
        lab = " ".join(a.label for a in steps[i].acts)
        if "swap-dll-back" in lab:
            outstanding = False
        elif "--source-dll" in lab:
            outstanding = True
        if outstanding and "profile restore" in lab:
            bad.append(i)
    assert bad == []
    assert steps[swap].reconcile(None) in ("redo", "done")


def test_the_maptrace_launch_verifies_the_profile_then_starts_launch_hold_with_the_shim(world):
    s, env, *_ = world
    env.on_sleep = lambda: setattr(env, "run_state", "True")
    env.obs_on = True
    assert "the game is up" in s.launch("MT", profile="maptrace")
    verify = [c for c in env.calls if c[1:3] == ["profile", "status"]]
    assert verify and verify[0][-1] == "--expect-run"
    hold = next(c for c in env.calls if any("launch_hold.py" in a for a in c))
    assert hold[hold.index("--run-dir") + 1] == str(s.run_dir) and "--no-mod" not in hold and "--no-shim" not in hold
    assert s.state.get("launch_epoch_MT") is not None


def test_launch_returns_when_the_console_answers_so_the_operator_can_be_asked_for_the_game(world):
    """The prompt to start a game comes in the NEXT step: the launch must not wait for a loaded map, only for an ANSWER of the console."""
    s, env, *_ = world
    env.obs_on = False
    env.on_sleep = lambda: setattr(env, "run_state", "True")   # the game process appears while the helper runs
    env.console_status = lambda: ("ok", "")          # the console answers, no map is loaded
    assert "the game is up" in s.launch("L1")


def test_a_silent_console_is_waited_for_and_never_taken_for_the_main_menu_until_its_bound_then_a_stop_leaves_the_block_live(world):
    """Silence is not an answer (`Flow.first_block`): the launch neither returns nor retires the block; at the bound (30 minutes) it stops, and the
    operator's block is still the live instruction."""
    s, env, *_ = world
    env.obs_on = False
    env.on_sleep = lambda: setattr(env, "run_state", "True")
    env.console_status = lambda: ("waiting", "exit 3: no answer")
    ask = Ask("S1-H.27b", "Main Menu -> Load Game -> x", (), False)
    s.interrupted = lambda: env.clock > 2400   # a backstop PAST the bound on the same fake clock: a removed bound ends here as 130, never hangs
    with pytest.raises(Stop) as e:
        s.launch("L2", announce=ask)
    assert "has not answered" in e.value.message and e.value.code != 130
    assert s.live.key == "S1-H.27b" and 1800 < env.clock < 1900
    assert not [m for m in env.said if "prompt is retired" in m]


def test_the_silence_bound_is_1800_seconds_not_less_and_not_more(world):
    """The boundary pair: at 1790 s of silence the launch is still waiting (an interrupt there is 130 with the block live); it stops on its own
    only after 1800 s (a bound restored to 120 or 300 s stops it early, one removed never stops it)."""
    s, env, *_ = world
    env.obs_on = False
    env.on_sleep = lambda: setattr(env, "run_state", "True")
    env.console_status = lambda: ("waiting", "exit 3: no answer")
    ask = Ask("S1-H.27b", "Main Menu -> Load Game -> x", (), False)
    s.interrupted = lambda: env.clock > 1790
    with pytest.raises(Stop) as e:
        s.launch("L2", announce=ask)
    assert e.value.code == 130 and "has not answered" not in e.value.message and s.live.key == "S1-H.27b" and env.clock <= 1800


def test_a_console_that_answers_late_retires_the_carried_first_block_and_only_then(world):
    s, env, *_ = world
    env.obs_on = False
    env.on_sleep = lambda: setattr(env, "run_state", "True")
    env.console_status = lambda: ("ok", "") if env.clock > 400 else ("waiting", "")
    s.state.mark_done("S1-H.27b", "PASS", "earlier run")
    ask = Ask("S1-H.27b", "Main Menu -> Load Game -> x", (), False)
    assert "the game is up" in s.launch("L2", announce=ask) and env.clock > 400
    assert s.live.key is None and [m for m in env.said if "prompt is retired" in m]


def test_a_launch_that_ends_without_a_game_is_a_stop_not_a_wait(world):
    s, env, *_ = world
    env.run_state = "False"          # launch_hold exits 0 (the game ended or never started) and no game runs
    with pytest.raises(Stop) as e:
        s.launch("L1")
    assert "no game is running" in e.value.message and "NEXT" in e.value.next_line


def test_a_game_that_never_appears_is_a_stop(world):
    s, env, *_ = world
    env.helper_exit_at = 10 ** 9     # the helper lives on, the game never shows
    with pytest.raises(Stop) as e:
        s.launch("L1")
    assert "no game process appeared" in e.value.message


def test_maptrace_apply_argv_and_reconcile(world):
    s, env, *_ = world
    argv = s.apply_maptrace_argv()
    assert argv[1:3] == ["profile", "apply"] and argv[-3:] == ["--stage", "SLL", "--loader"] and "--module" not in argv
    assert s.verify_maptrace_argv()[1:3] == ["profile", "status"] and s.verify_maptrace_argv()[-1] == "--expect-run"
    assert s.reconcile_apply_maptrace() == "redo"
    s.state.put("profile_config", s.profile_key("maptrace"))
    assert s.reconcile_apply_maptrace() == "done"
    env.profile = None
    assert s.reconcile_apply_maptrace() == "redo"


def test_the_shipped_profile_is_a_test_profile_of_the_loader_and_the_play_modules(world):
    """The shipped profile as SPEC (CEF-007): the loader's play stage and the loader, this repository's play stage and its three modules; the
    automation module only when the plan names its stage. A plan's `pdb_map` installs nothing (the manager writes the C2C adapter's PDB
    map at profile apply, FIX-002 item 2)."""
    s, *_ = world
    argv = s.apply_shipped_argv()
    assert argv[1:3] == ["profile", "apply"] and argv[3:5] == ["--run-dir", str(s.run_dir)]
    assert argv[5:] == ["--stage", "SL", "--stage", "SM", "--loader", "--module", "minimap@SM", "--module", "c2c-latitude@SM",
                        "--module", "bts-latitude@SM"]
    assert "--pdb-map" not in argv
    s.p["stage_automation"] = "SA"
    assert "automation@SA" in s.apply_shipped_argv() and s.apply_shipped_argv().count("--stage") == 3


def test_menu_detector_needs_two_polls_with_no_map(world):
    s, env, *_ = world
    env.run_state, env.obs_on = "True", False
    det = s.menu_detector()
    assert det() is None and det() is not None
    env.obs_on = True
    assert det() is None


@pytest.mark.parametrize("rc,py,want", [(0, "", report.V_PASS), (1, "", report.V_FAIL), (3, "", report.V_GAP), (0, "no codec search functions registered\n", report.V_FAIL)])
def test_grade_maptrace_maps_the_graders_exit_to_a_verdict(world, rc, py, want):
    s, env, p, t = world
    env.rc["grade-spike-logs"] = rc
    env.out["grade-spike-logs"] = "FAIL L.publish x\nMISSING L.order y\n"
    d = t / "py" / "wpg1s1-MT-x"
    d.mkdir(parents=True)
    (d / "PythonErr.log").write_text(py)
    s.p["grader"] = "grade-spike-logs.py"
    s.grade_maptrace()
    assert s.store.status_of("MAPTRACE") == want


def test_grader_failure_to_run_halts(world):
    s, env, *_ = world
    env.rc["grade-spike-logs"] = 2
    s.p["grader"] = "grade-spike-logs.py"
    with pytest.raises(Stop):
        s.grade_maptrace()


# ------------------------------------------------------------------------------------------------ the readiness check

def ready_plan(t):
    (t / "f.dll").write_bytes(b"x")
    ini = t / "a.ini"
    ini.write_text("[m]\n")
    for d in ("game", "mod", "cout", "ss", "S", "SM", "SL"):
        (t / d).mkdir(exist_ok=True)
    for f in ("collect.sh", "c2c", "install.py", "grader.py", "probe.py"):
        (t / f).write_text("x")
    guid = "ab" * 16
    (t / f"{guid}-1.map").write_text(f"civml-pdbmap 1\nguid {guid}\nage 1\n")
    fork, ship = b"fd", b"sd"
    (t / "Assets").mkdir(exist_ok=True)
    (t / "Assets" / "CvGameCoreDLL.dll").write_bytes(fork)
    (t / "Assets" / "CvGameCoreDLL.pdb").write_bytes(b"fp")
    (t / "sh.dll").write_bytes(ship)
    (t / "sh.pdb").write_bytes(b"sp")
    (t / "mod" / "Assets" / "Python" / "BUG").mkdir(parents=True, exist_ok=True)
    (t / "mod" / "Assets" / "Python" / "BUG" / "AgentRepl.py").write_text('VERSION = "4"\n')
    return {"game_dir": str(t / "game"), "mod_dir": str(t / "mod"), "dll_dir": str(t / "Assets"), "work": str(t / "w"), "census_dir": str(t / "c"),
            "census_out_host_dir": str(t / "cout"), "census_out_win_dir": "Z:\\c", "stage_loader": str(t / "S"), "stage_loader_maptrace": str(t / "SL"),
            "stage_module": str(t / "SM"), "pdb_map": str(t / f"{guid}-1.map"), "stage_hashes": {"f": [str(t / "f.dll"), sha(b"x")]},
            "seed": 1, "fork": {"dll_sha": sha(b"fd"), "pdb_sha": sha(b"fp")},
            "ship": {"dll": str(t / "sh.dll"), "dll_sha": sha(ship), "pdb": str(t / "sh.pdb"), "pdb_sha": sha(b"sp")},
            "collect_script": str(t / "collect.sh"), "c2c_tool": str(t / "c2c"), "install_py": str(t / "install.py"), "grader": str(t / "grader.py"),
            "spacestrip_dir": str(t / "ss"), "spacestrip_backup": str(t / "ssb"), "pylog_root": str(t / "py"), "module_ini_mp2": str(ini),
            "module_ini_mp10": str(ini), "probe_map_script": str(t / "probe.py"), "ini_check": str(t / "ini-check")}


def fake_ini_check(t, rc=0):
    f = t / "ini-check"
    f.write_text(f"#!/bin/sh\ncat >/dev/null\nexit {rc}\n")
    f.chmod(0o755)


def test_check_plan_passes_a_complete_plan(tmp_path):
    fake_ini_check(tmp_path)
    out = []
    assert ls.check_plan(ready_plan(tmp_path), 2, out.append) == 0, out
    assert any("passes the loader's ini-check" in m for m in out)


def test_check_plan_passes_with_or_without_a_pdb_map_which_a_test_profile_never_installs(tmp_path):
    fake_ini_check(tmp_path)
    plan = ready_plan(tmp_path)
    out = []
    assert ls.check_plan(plan, 2, out.append) == 0, out
    assert any("pdb_map" in m and "is not installed" in m for m in out)
    del plan["pdb_map"]
    assert ls.check_plan(plan, 2, lambda m: None) == 0 and "pdb_map" not in ls.REQUIRED_PLAN


def test_check_plan_fails_on_each_kind_of_fault(tmp_path):
    fake_ini_check(tmp_path)
    base = ready_plan(tmp_path)

    def bad(mut, sitting=2):
        p = json.loads(json.dumps(base))
        mut(p)
        out = []
        return ls.check_plan(p, sitting, out.append), out
    assert bad(lambda p: p["stage_hashes"]["f"].__setitem__(1, "0" * 64))[0] == 1             # a hash differs
    assert bad(lambda p: p.__setitem__("stage_loader", str(tmp_path / "none")))[0] == 1         # a folder is missing
    assert bad(lambda p: p.__setitem__("game_dir", "<the game folder>"))[0] == 1                # a placeholder
    (tmp_path / "Assets" / "CvGameCoreDLL.dll").write_bytes(b"other")
    assert bad(lambda p: None)[0] == 1                                                          # an unknown installed pair
    (tmp_path / "Assets" / "CvGameCoreDLL.dll").write_bytes(b"fd")
    fake_ini_check(tmp_path, rc=1)
    assert bad(lambda p: None)[0] == 1                                                          # the loader's parser refuses an ini
    assert bad(lambda p: None, sitting=1)[0] == 0                                               # sitting 1 does not need the inis


def test_check_plan_and_the_run_refuse_an_agentrepl_older_than_protocol_4(tmp_path, world):
    fake_ini_check(tmp_path)
    plan = ready_plan(tmp_path)
    repl_py = tmp_path / "mod" / "Assets" / "Python" / "BUG" / "AgentRepl.py"
    repl_py.write_text('VERSION = "3"\n')
    out = []
    assert ls.check_plan(plan, 1, out.append) == 1 and any("protocol 3" in m and m.startswith("FAIL") for m in out)
    repl_py.unlink()
    assert ls.installed_repl_version(tmp_path / "mod") is None and ls.check_plan(plan, 1, out.append) == 1   # unknown is not ready
    s, env, p, t = world   # the run itself stops before asking the operator anything when the installed module is old
    (t / "mod" / "Assets" / "Python" / "BUG").mkdir(parents=True, exist_ok=True)
    (t / "mod" / "Assets" / "Python" / "BUG" / "AgentRepl.py").write_text('VERSION = "3"\n')
    with pytest.raises(Stop) as e:
        s.ensure_switch()
    assert "protocol 3" in e.value.message and "reinstall AgentRepl" in e.value.next_line


def test_the_committed_template_is_not_ready_and_holds_no_machine_path():
    t = ls.HERE / "latitude_plan.example.json"
    plan = json.loads(t.read_text())
    out = []
    assert ls.check_plan(plan, 2, out.append) == 1
    text = t.read_text()
    assert "/home/" not in text and "/data/" not in text and not set(ls.REQUIRED_PLAN + ls.REQUIRED_S2) - set(plan)


def test_check_plan_through_main_touches_no_game(tmp_path, capsys):
    fake_ini_check(tmp_path)
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps(ready_plan(tmp_path)))
    assert ls.main(["latitude", "--plan", str(plan), "--sitting", "2", "--check-plan"]) == 0
    assert "READY" in capsys.readouterr().out


def test_a_fail_is_never_overwritten_by_a_pass(tmp_path):
    st = report.VerdictStore(tmp_path / "v.json", tmp_path / "v.md")
    st.record("G1-01", report.V_FAIL, "latitudes differ")
    assert st.record("G1-01", report.V_PASS, "later").status == report.V_FAIL


def test_final_verdicts_mark_unreached_checks_and_the_two_gaps(world):
    s, *_ = world
    s.final_sitting1()
    assert s.store.status_of("G1-05") == report.V_GAP and s.store.status_of("MP-9") == report.V_GAP
    assert s.store.status_of("G1-01") == report.V_NOT_REACHED
    assert s.store.exit_code(ls.S1_CHECKS) == 3


# ------------------------------------------------------------------------------------------------ review round: verdict strictness

def test_no_check_passes_on_logs_that_hold_nothing():
    """An empty loader log, an empty PythonDbg.log and an empty PythonErr.log are logs that were collected and say nothing:
    every log-based check must then FAIL or be a gap or not reached, never PASS. G1-03 is excluded: it is decided by the
    row-compare exit and the played turn, not by a log."""
    empty = chk.Logs("", "", "")
    rows = [*chk.eval_l1(empty, True), chk.eval_parity_logs(empty, empty, 0, 0),
            *chk.eval_l2(empty, {"new": True, "hotseat": True, "playnow": True, "regen": True}),
            *chk.eval_l3(empty, 0, {"lan": True, "pbem": True, "netload": True}, True),
            *[r for r in chk.eval_l4_l5(empty, empty, 0, 0, True, True) if r.check != "G1-03"],
            *chk.eval_bts_probe(empty, empty), chk.eval_mp2(empty), chk.eval_mp6(empty), chk.eval_mp10(empty, True)]
    assert len(rows) >= 20
    assert [r for r in rows if r.status == report.V_PASS] == []


def test_a_missing_none_log_is_a_gap_never_a_pass():
    none = chk.Logs(None, None, None)
    rows = [*chk.eval_l1(none, True), chk.eval_parity_logs(none, none, 0, 0), *chk.eval_l2(none, {"new": True}),
            *chk.eval_l3(none, 0, {}, True), *chk.eval_l4_l5(none, none, 0, 0, True, True), *chk.eval_bts_probe(none, none),
            chk.eval_mp2(none), chk.eval_mp6(none), chk.eval_mp10(none, True)]
    assert [r.check for r in rows if r.status == report.V_PASS] == ["G1-03"]


def test_g1_02_needs_pending_lookups_zero_on_the_line():
    py = HOOKS
    line = READ.format(o="load")
    assert chk.eval_l3(chk.Logs(line, py), 0, {}, True)[0].status == report.V_PASS
    bare = line.replace(" pending-lookups=0", "")
    r = chk.eval_l3(chk.Logs(bare, py), 0, {}, True)[0]
    assert r.status == report.V_GAP and "pending-lookups" in r.evidence


def test_class_in_eval_l2_needs_the_described_and_held_lines():
    base = game() + MINI + "python-bridge published module=civ4ml\npack scan packs=3\n"
    def cls(extra: str) -> str:
        return {r.check: r.status for r in chk.eval_l2(chk.Logs(extra + base, "delivered by the loader", ""), {"new": True})}["CLASS"]
    assert cls("module=other gamestate\nmodule=c2c-latitude started\nderived session-gate elsewhere\n") == report.V_GAP
    assert cls(P + " INFO core module: module=c2c-latitude described version=0.1.0 file=c2c-latitude.dll\n"
               + P + " INFO core policy: level=info module=c2c-latitude held reason=mod-scope identities=1\n") == report.V_PASS


def test_mp1_fails_on_a_generation_band_read_and_mp3_needs_the_load_trigger():
    py = HOOKS
    net = {"lan": True, "pbem": True, "netload": True}
    full = l3_log()
    r2 = {r.check: r for r in chk.eval_l3(chk.Logs(full, py), 0, net, True)}
    assert r2["MP-1"].status == report.V_PASS and r2["MP-3"].status == report.V_PASS and r2["MP-7"].status == report.V_PASS
    # no `inert origin=load` after the network load: FAIL, no "only one inert verdict" [gap] any more
    no_inert = l3_log(netload=False)
    r1 = {r.check: r for r in chk.eval_l3(chk.Logs(no_inert, py), 0, net, True)}
    assert r1["MP-1"].status == report.V_PASS and r1["MP-3"].status == report.V_FAIL
    assert "inert origin=load" in r1["MP-3"].evidence
    # a generation band read still fails MP-1; a read after the inert load fails MP-3 (an active network load)
    bad = {r.check: r for r in chk.eval_l3(chk.Logs(full + READ.format(o="new-map"), py), 0, net, True)}
    assert bad["MP-1"].status == report.V_FAIL
    active_load = full.replace(INERT_LINE.format(o="load"), INERT_LINE.format(o="load") + READ.format(o="load"))
    assert {r.check: r for r in chk.eval_l3(chk.Logs(active_load, py), 0, net, True)}["MP-3"].status == report.V_FAIL
    # no session-kind ask before the inert load decision
    no_ask = ASK + READ.format(o="load") + ASK + SESS.format(k="network") + GATE.format(v="inert", k="network", m="off") \
        + INERT_LINE.format(o="new-map") + INERT_LINE.format(o="load")
    assert {r.check: r for r in chk.eval_l3(chk.Logs(no_ask, py), 0, {"lan": True}, True)}["MP-3"].status == report.V_FAIL
    nl = {r.check: r for r in chk.eval_l3(chk.Logs(no_inert, py), 0, {**net, "netload": False}, True)}
    assert nl["MP-3"].status == "NOT-REACHED"


def test_mp1_and_mp7_need_the_inert_new_map_line():
    py = HOOKS
    net = {"lan": True, "pbem": True, "netload": True}
    plain = l3_log().replace(INERT_LINE.format(o="new-map"), "")
    r = {x.check: x for x in chk.eval_l3(chk.Logs(plain, py), 0, net, True)}
    assert r["MP-1"].status == report.V_FAIL and r["MP-7"].status == report.V_FAIL
    # only the PBEM decision missing: MP-1 and MP-3 hold, MP-7 fails (the order tells the two new-map lines apart)
    one = l3_log()
    cut = one.rindex(INERT_LINE.format(o="new-map"))
    r = {x.check: x for x in chk.eval_l3(chk.Logs(one[:cut] + one[cut + len(INERT_LINE.format(o="new-map")):], py), 0, net, True)}
    assert r["MP-1"].status == report.V_PASS and r["MP-7"].status == report.V_FAIL


def test_start_counts_an_inert_decision_as_an_ask():
    reached = {"new": True}
    one = ASK + READ.format(o="new-map") + CHECK + INFO_CALLS[:INFO_CALLS.index(P + " DEBUG core module: level=debug module=c2c-latitude mapscript-call")]
    base = chk.eval_start(one, reached, None)
    assert base.status == report.V_PASS, base.evidence
    # an ask that ends inert is a trigger (no map-info calls come with it)
    assert chk.eval_start(one + ASK + INERT_LINE.format(o="load"), reached, None).status == report.V_PASS
    assert chk.eval_start(one + ASK, reached, None).status == report.V_FAIL


def test_an_unagreed_gap_is_not_a_green_exit(tmp_path):
    st = report.VerdictStore(tmp_path / "v.json", tmp_path / "v.md")
    for c in ("A", "B"):
        st.record(c, report.V_PASS, "ok")
    assert st.exit_code(["A", "B"]) == 0
    st.record("B", report.V_GAP, "[gap] no match")
    assert st.exit_code(["A", "B"]) == 3 and st.exit_code(["A", "B"], ("B",)) == 0
    st.record("A", report.V_FAIL, "x")
    assert st.exit_code(["A", "B"], ("B",)) == 1


# ------------------------------------------------------------------------------------------------ review round: the launch, the logs, the helper

def test_a_log_older_than_this_launch_is_not_this_launchs_evidence(world):
    """collect-logs.sh takes the newest log in the game folder: after a launch that wrote none (L5, no shim) that is L4's."""
    s, env, _p, t = world
    d = t / "work" / "L5" / "loader"
    d.mkdir(parents=True)
    old = d / "civ4ml-version-20261203T010000Z-0000000001.log"
    old.write_text("module=c2c-latitude start\nmodule=minimap code-ready\n")
    assert s.read_logs("L5").loader is not None           # no launch recorded: nothing to compare with
    s.state.put("launch_epoch_L5", 1796259600.0 + 3600)    # 2026-12-03T02:00:00Z
    assert s.read_logs("L5").loader is None
    new = d / "civ4ml-version-20261203T021500Z-0000000002.log"
    new.write_text("module=minimap code-ready\n")
    assert s.read_logs("L5").loader == "module=minimap code-ready\n"


def test_quit_waits_for_the_launch_helper_before_the_next_step(world):
    s, env, *_ = world
    env.run_state = "False"
    env.helper_exit_at = 25.0
    s.procs.append(env.popen([CT]))
    start = env.clock
    assert "the game ended" in s.quit_wait("L1")
    assert "finished" in s.wait_launcher("L1")
    assert env.clock >= 25.0 > start and s.procs == []


def test_a_helper_that_never_exits_is_a_stop_not_a_hang(world):
    s, env, *_ = world
    env.helper_exit_at = 10 ** 9
    s.procs.append(env.popen([CT]))
    with pytest.raises(Stop) as e:
        s.wait_launcher("L1")
    assert "still running" in e.value.message and "ini" in e.value.message


# ------------------------------------------------------------------------------------------------ review round: --restore is safe in any state

def restore_world(world, *, swapped: bool, installed: bool):
    s, env, p, t = world
    plan_file = t / "plan.json"
    plan_file.write_text(json.dumps(p))
    dll = t / "Assets"
    if swapped:
        (dll / "CvGameCoreDLL.dll").write_bytes(b"sd")
        (dll / "CvGameCoreDLL.pdb").write_bytes(b"sp")
        env.swap = "OUTSTANDING (state swapped)"
    if installed:   # a profile run is open in the run folder: its records and the run lock
        (t / "rr").mkdir(exist_ok=True)
        (t / "rr" / "run.json").write_text("{}")
        env.lock = "held"
    base_run = env.run

    def run(argv):
        rc, out = base_run(argv)
        joined = " ".join(argv)
        if "swap-dll-back" in joined and "--dry-run" not in argv:
            (dll / "CvGameCoreDLL.dll").write_bytes(b"fd")
            (dll / "CvGameCoreDLL.pdb").write_bytes(b"fp")
            env.swap = "none outstanding"
        return rc, out
    env.run = run
    env.say = lambda text: env.said.append(text)
    return plan_file, env, t


def run_restore(plan_file, env, t, sitting=1):
    return ls.main(["latitude", "--plan", str(plan_file), "--sitting", str(sitting), "--restore", "--run-dir", str(t / "rr"), "--poll", "1"],
                   env=env, sleep=env.sleep)


def test_restore_with_nothing_swapped_still_uninstalls_and_never_calls_swap_back(world):
    """swap-dll-back STOPs when no swap is outstanding; the restore of a run that stopped before its swap must still uninstall."""
    plan_file, env, t = restore_world(world, swapped=False, installed=True)
    env.on_sleep = lambda: AckChannel(t / "rr").post("ok")   # the operator confirms: a session is still installed
    rc = run_restore(plan_file, env, t)
    assert rc in (0, 3), env.said[-5:]
    assert not any("swap-dll-back" in " ".join(c) for c in env.calls)
    assert env.lock == "none" and any(c[1:3] == ["profile", "restore"] for c in env.calls)


def test_restore_after_a_swap_swaps_back_first_then_uninstalls_after_the_operator_confirms(world):
    plan_file, env, t = restore_world(world, swapped=True, installed=True)
    env.on_sleep = lambda: AckChannel(t / "rr").post("ok")
    rc = run_restore(plan_file, env, t)
    assert rc in (0, 3), env.said[-5:]
    names = [" ".join(c) for c in env.calls if any(k in " ".join(c) for k in ("swap-dll-back", "profile restore"))]
    first_back = next(i for i, n in enumerate(names) if "swap-dll-back" in n and "--dry-run" not in n)
    first_restore = next(i for i, n in enumerate(names) if "profile restore" in n)
    assert first_back < first_restore
    assert any(m.startswith(">>> OPERATOR: confirm the restore") for m in env.said)
    assert (t / "Assets" / "CvGameCoreDLL.dll").read_bytes() == b"fd" and env.swap == "none outstanding" and env.lock == "none"


@pytest.mark.parametrize("junk", ["{not json", "[]", '{"schema": 1}', '{"schema": 99, "done": {}, "pending": null, "data": {}}'])
def test_an_unreadable_state_file_is_a_stop_not_a_fresh_start_and_restore_still_works(world, junk):
    plan_file, env, t = restore_world(world, swapped=False, installed=True)
    run = t / "rr"
    run.mkdir(exist_ok=True)
    (run / "state-s1.json").write_text(junk)
    env.calls.clear()
    rc = ls.main(["latitude", "--plan", str(plan_file), "--sitting", "1", "--resume", "--run-dir", str(run), "--poll", "1"], env=env, sleep=env.sleep)
    assert rc == report.EXIT_STOP and not any("profile restore" in " ".join(c) or "swap" in " ".join(c) for c in env.calls)
    env.on_sleep = lambda: AckChannel(run).post("ok")
    assert run_restore(plan_file, env, t) in (0, 3) and env.lock == "none"
    assert (run / "state-s1.json").read_text() == junk                      # the unreadable file is left as it is


def test_restore_never_runs_under_a_running_game(world):
    plan_file, env, t = restore_world(world, swapped=True, installed=True)
    env.run_state = "True"
    env.on_sleep = lambda: AckChannel(t / "rr").post("ok")
    assert run_restore(plan_file, env, t) == report.EXIT_STOP
    assert not any("swap-dll-back" in " ".join(c) for c in env.calls) and not any(c[-1:] == ["uninstall"] for c in env.calls)
    assert env.swap.startswith("OUTSTANDING")                  # nothing touched; the NEXT line says what to do


def test_a_run_never_signals_the_game_and_never_creates_the_switch_files():
    """Static guard over the session code: no kill, no signal, no ENABLE file written."""
    import re
    src = "\n".join((ls.HERE / n).read_text() for n in ("latitude_session.py", "latitude_phases.py", "latitude_checks.py"))
    src += "\n".join(f.read_text() for f in (ls.HERE / "guided").glob("*.py"))
    code = "\n".join(re.sub(r"#.*", "", ln) for ln in src.splitlines())
    assert not re.search(r"\.kill\(|\.terminate\(|os\.kill|send_signal|killpg|\bpkill\b|\bkill -", code)
    assert not re.search(r"(open|write_text|touch|write_bytes)\([^)]*ENABLE", code)
    assert "repl\", \"on\"" not in code and "'repl', 'on'" not in code


# ------------------------------------------------------------------------------------------------ review round: the SpaceStrip backup

def test_the_spacestrip_backup_appears_only_once_complete_and_is_never_overwritten(world):
    s, env, p, t = world
    src, dst = pathlib.Path(p["spacestrip_dir"]), pathlib.Path(p["spacestrip_backup"])
    (src / "sub").mkdir(parents=True)
    (src / "core.py").write_text("hand edited")
    (src / "sub" / "x.py").write_text("x")
    assert "verified" in s.backup_spacestrip() and ls.tree_digest(dst) == ls.tree_digest(src)
    (src / "core.py").write_text("edited again")
    assert "kept, never overwritten" in s.backup_spacestrip() and (dst / "core.py").read_text() == "hand edited"


def test_an_interrupted_backup_is_not_taken_for_one(world):
    """A half copy under the backup's own name would let `install --force` run over an unbacked, hand-edited script."""
    s, env, p, t = world
    src, dst = pathlib.Path(p["spacestrip_dir"]), pathlib.Path(p["spacestrip_backup"])
    src.mkdir()
    (src / "core.py").write_text("hand edited")
    part = dst.with_name(dst.name + ".partial")
    part.mkdir()
    with pytest.raises(Stop) as e:
        s.backup_spacestrip()
    assert "NOT run over an unbacked copy" in e.value.message and not dst.exists()


# ------------------------------------------------------------------------------------------------ review round: what the in-game save code does

def test_the_saved_code_refuses_an_existing_file_in_the_game_and_names_only_the_given_path(world, tmp_path):
    """The fake console never runs the code it is sent, so a lost guard would pass every other test. Run the very code
    `create_save` sends, with a fake `gc`, against a real folder."""
    import contextlib
    import io
    s, env, _p, t = world
    env.run_state = "True"          # the game that saves is running (a dead one is a STOP in every wait)
    calls = []

    class Game:
        def saveGame(self, path):
            calls.append(path)
            pathlib.Path(path).write_bytes(b"save" * 10)

    class GC:
        def getGame(self):
            return Game()

    target = tmp_path / "saves" / "wpg1-x.CivBeyondSwordSave"
    target.parent.mkdir()
    env.save_target = lambda name, folder="single": (target, str(target))
    base = FakeEnv.request

    def request(code, write=False, timeout=30.0, no_budget=False):
        if "saveGame" not in code:
            return base(env, code, write, timeout, no_budget)
        assert no_budget, "a save runs with no in-game budget"
        assert write
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            exec(compile(code, "<request>", "exec"), {"gc": GC()})
        return 0, out.getvalue(), ""
    env.request = request
    flow = Flow(env, s.ack, env.say, poll=1.0)
    target.write_bytes(b"the owner's own save")
    with pytest.raises(Stop) as e:
        flow.create_save("wpg1-x")
    assert "never overwritten" in e.value.message and calls == [] and target.read_bytes() == b"the owner's own save"
    target.unlink()
    host, fp = flow.create_save("wpg1-x")
    assert calls == [str(target)] and host == target and fp.w == 8


# ------------------------------------------------------------------------------------------------ session fix 1 (2026-12-03)
# The first live run printed its operator prompt only after the console answered, accepted whatever game the operator started, and
# swapped the DLL after a failed L1 check. Each test below fails when its fix is taken out (mutation-checked).

OPERATOR_TEXT = "Main Menu -> Custom Game (C2C) -> set exactly the settings below -> Start; do nothing after turn 0 shows"


def operator_heads(env, step="S1-E.13"):
    return [m for m in env.said if m.startswith(f">>> OPERATOR (step {step}):")]


def test_the_operator_block_is_one_marked_block_with_the_settings_and_the_agent_lines_are_set_apart(tmp_path):
    lines = operator_block(OPERATOR_TEXT, "S1-E.13", ["map script: C2C_SpaceStrip", "world size: Small"])
    assert lines[0] == lines[-1] == "=" * 72 and lines[1].startswith(">>> OPERATOR (step S1-E.13): Main Menu -> Custom Game")
    assert lines[2:-1] == ["    map script: C2C_SpaceStrip", "    world size: Small"]
    said: list[str] = []
    ran = Act("AGENT", "do the thing", lambda _c: "done")
    ask = Act("OPERATOR", "OPERATOR: say yes", lambda _c: "yes")
    Runner([Step("S1-X.01", "X", "t", [ran, ask])], State(None), type("C", (), {})(), said.append).run()
    assert f"{AGENT_MARK}AGENT do the thing" in said and AGENT_MARK == "    · "
    assert not any("OPERATOR: say yes" in m for m in said)          # an operator act prints its own block, not an agent line


def test_the_prompt_is_printed_at_launch_before_the_console_answers_and_again_every_60_s_and_when_it_answers(world):
    s, env, *_ = world
    env.obs_on = False
    env.console_status = lambda: ("waiting", "")          # no game loaded: the console is silent
    seen = {}

    def tick():
        env.run_state = "True"
        if env.clock >= 100 and "before" not in seen:
            env.obs_on = True
            seen["before"] = len(operator_heads(env))
    env.on_sleep = tick
    ask = Ask("S1-E.13", OPERATOR_TEXT, ("map script: C2C_SpaceStrip", "world size: Small"))
    s.launch("L1", header="(fork DLL): reference run", announce=ask)
    assert "== L1 (fork DLL): reference run ==" in env.said
    assert seen["before"] >= 2                      # printed at launch time and again after 60 s, while no console answered
    first = next(i for i, m in enumerate(env.said) if m.startswith(">>> OPERATOR (step S1-E.13)"))
    assert env.said[first - 1] == "=" * 72 and env.said[first + 1] == "    map script: C2C_SpaceStrip"
    assert first < next(i for i, m in enumerate(env.said) if "launch_hold started" in m) + 3   # right after the helper starts
    n = len(operator_heads(env))
    s.current_step = "S1-E.13"
    s.ask(OPERATOR_TEXT, lambda: "x")                  # the step runs once the console answers: the same instruction, again
    assert len(operator_heads(env)) == n + 1 and s.live.key is None


def test_a_carried_step_prompt_shown_by_the_launch_is_generic_and_retired_when_the_game_is_up(world):
    """The crash of 2026-12-03: the launch showed S1-H.27b's prompt, S1-H.27b was carried, and the next operator prompt raised OperatorConflict."""
    s, env, *_ = world
    env.obs_on = False
    env.on_sleep = lambda: (setattr(env, "run_state", "True"), setattr(env, "obs_on", True))
    s.state.mark_done("S1-H.27b", "PASS", "earlier run")
    s.launch("L3", announce=Ask("S1-H.27b", "Main Menu -> Load Game -> wpg1-adapter-t1-r3, then wait", (), False))
    assert not any("wpg1-adapter-t1-r3" in m for m in env.said)               # the carried step's own instruction is not asked again
    assert any("Load any game or start one" in m for m in env.said)
    assert any("S1-H.27b carried, its prompt is retired" in m for m in env.said)
    assert s.live.key is None
    s.live.show("S1-H.29", "LAN host")                                         # the next operator prompt no longer conflicts


def test_a_running_game_launched_for_a_rerun_is_accepted_by_the_resume(world):
    s, env, *_ = world
    s.state.put("attempts", {"L3": 3})
    s.state.put("launch_epoch_L3-r3", 1.0)
    env.run_state = "True"
    assert not s.game_is_ours()                    # not a re-run
    s.rerun_steps = {"S1-H.27"}
    assert s.game_is_ours()
    env.standing = own_game.Standing(own_game.FOREIGN, "pid 7: a game is running that no launch of this run recorded")
    assert not s.game_is_ours()                    # up, and not proven to be the run's
    env.standing = None
    s.state.put("attempts", {"L3": 4})             # a game of another attempt is not ours
    assert not s.game_is_ours()


def test_only_one_operator_instruction_is_live_and_the_next_waits_for_the_confirmation(world):
    s, env, *_ = world
    live = LiveOperator(env.say)
    live.show("a", "first")
    live.show("a", "first, again")
    with pytest.raises(OperatorConflict):
        live.show("b", "second")
    live.confirm()
    live.show("b", "second")                         # allowed once the first is confirmed
    # the switch prompt cannot jump in while the launch announcement is live
    s.live.show("S1-E.13", "x")
    env.enw = "False"
    with pytest.raises(OperatorConflict):
        s.ensure_switch()
    # and a console that turns off during the launch is a STOP, not a second prompt
    s.live.confirm()
    env.said.clear()
    env.obs_on = False
    env.on_sleep = lambda: setattr(env, "run_state", "True")
    env.console_status = lambda: ("off", "switched off")
    with pytest.raises(Stop) as e:
        s.launch("L1", announce=Ask("S1-E.13", OPERATOR_TEXT))
    assert "switched off" in e.value.message and len(operator_heads(env)) == 1


@pytest.mark.parametrize("key,value,frag", [
    ("world", "WORLDSIZE_GIANT", "world size is WORLDSIZE_GIANT, wanted WORLDSIZE_SMALL"),
    ("script", "C2C_Fractal", "map script is C2C_Fractal, wanted C2C_FlexibleSpace|C2C_SpaceStrip"),
    ("humans", 2, "human players is 2, wanted 1"),
    ("ai", 5, "AI players is 5, wanted 3"),
    ("climate", "CLIMATE_TROPICAL", "climate is CLIMATE_TROPICAL, wanted CLIMATE_TEMPERATE"),
    ("sealevel", "SEALEVEL_HIGH", "sea level is SEALEVEL_HIGH, wanted SEALEVEL_MEDIUM"),
])
def test_a_game_with_the_wrong_settings_is_told_and_not_taken(world, key, value, frag):
    s, env, *_ = world
    env.run_state = "True"
    env.settings[key] = value
    s.live.show("S1-E.13", "x")
    det = s.new_game_detector("L1", None, ph.want(s), OPERATOR_TEXT)
    assert det() is None
    wrong = [m for m in env.said if m.startswith(">>> OPERATOR: WRONG GAME (")]
    assert len(wrong) == 1 and frag in wrong[0] and "Quit to the main menu and start again with: " + OPERATOR_TEXT in wrong[0]
    assert s.state.get("last_digest") is None          # nothing of this game was taken
    assert not any("row-census" in " ".join(c) for c in env.calls) and env.saved == []
    assert env.settings_reads == 1


def goes(s, env, then=None, answer="go"):
    """The operator: answers a CONFIRM block with `answer`, and calls `then(env)` on every tick."""
    done = {"acked": False}
    env.run_state = "True"

    def tick():
        env.run_state = "True"
        if any("CONFIRM" in m for m in env.said) and not done["acked"]:
            done["acked"] = True
            s.ack.post(answer)
        if then:
            then(env)
    env.on_sleep = tick


def test_a_wrong_game_waits_until_the_operator_starts_the_right_one_and_the_block_is_repeated(world):
    s, env, *_ = world
    s.current_step = "S1-E.13"
    env.settings["world"] = "WORLDSIZE_GIANT"
    phase = {"n": 0, "digest_while_wrong": "unset"}

    def then(e):
        if e.clock >= 130 and phase["n"] == 0:
            phase["digest_while_wrong"] = s.state.get("last_digest")
            e.obs_on, phase["n"] = False, 1                      # the operator left to the main menu ...
        elif phase["n"] == 1:
            e.obs_on, e.digest, phase["n"] = True, 8, 2          # ... and started the planned game
            e.settings["world"] = "WORLDSIZE_SMALL"
    goes(s, env, then)
    out = s.ask_game("L1", OPERATOR_TEXT, ph.want(s))
    wrong = [m for m in env.said if "WRONG GAME (" in m]
    assert len(wrong) >= 3 and phase["digest_while_wrong"] is None      # told at once and again every 60 s; nothing kept meanwhile
    assert "new map at turn 0" in out and "settings read: script C2C_SpaceStrip, world WORLDSIZE_SMALL" in out
    assert s.state.get("last_digest") is not None and s.live.key is None
    assert not any("row-census" in " ".join(c) for c in env.calls) and env.saved == []


def test_a_matching_game_proceeds_after_the_operator_confirms_what_the_console_cannot_check(world):
    s, env, *_ = world
    s.current_step = "S1-E.13"
    goes(s, env)
    out = s.ask_game("L1", OPERATOR_TEXT, ph.want(s))
    assert "new map at turn 0" in out and "the operator confirmed: custom map options" in out
    assert s.state.get("options_ref") == [1, 0]
    assert not any("WRONG GAME" in m for m in env.said)
    # the later games are compared with the first one's options: no second ack, and a different profile is a wrong game
    env.said.clear()
    env.settings["options"] = "[1, 0]"
    s.current_step = "S1-G.20"
    ticks = iter([False, True])

    def next_game():   # the operator leaves to the menu, then starts the next game, while the script waits
        env.obs_on = next(ticks, True)
        env.digest = 11
    env.on_sleep = next_game
    out2 = s.ask_game("L2", OPERATOR_TEXT, ph.want(s))
    assert "new map at turn 0" in out2 and "confirmed" not in out2 and not any("CONFIRM" in m for m in env.said)
    env.on_sleep = None
    env.digest, env.settings["options"] = 12, "[2, 0]"
    s.fresh_process = True
    det = s.new_game_detector("L2", None, dataclasses.replace(ph.want(s), options=(1, 0)), OPERATOR_TEXT)
    s.live.show("S1-G.20", "x")
    env.grid = (9, 9)
    assert det() is None and any("custom map options are [2, 0], wanted [1, 0]" in m for m in env.said)


def test_a_setting_the_console_cannot_read_is_named_to_the_operator_for_an_ack(world):
    s, env, *_ = world
    s.current_step = "S1-E.13"
    env.settings_ok = False
    goes(s, env)
    out = s.ask_game("L1", OPERATOR_TEXT, ph.want(s))
    block = " ".join(m for m in env.said if "CONFIRM" in m)
    for name in ("map script", "world size", "climate", "sea level", "human players", "AI players", "custom map options"):
        assert name in block
    assert "the operator confirmed" in out
    # a "wrong" answer is a STOP: no census, no save
    env.said.clear()
    env.digest = 77                                   # another game, in a new launch
    s.fresh_process = True
    goes(s, env, answer="wrong")
    with pytest.raises(Stop) as e:
        s.ask_game("L1", OPERATOR_TEXT, ph.want(s))
    assert "not the planned game" in e.value.message and env.saved == []


def test_the_settings_request_reads_only_published_names_and_parses_what_it_prints(tmp_path):
    """Run the very request the script sends against a fake game (names as published in the mod's CyMap, CyGlobalContext and
    CyPlayer sources), and, with the sibling checkouts, through AgentRepl's own read-only check and the Python 2.4 lint."""
    import contextlib
    import importlib.util
    import io
    import subprocess
    import sys

    class Info:
        def __init__(self, t):
            self.t = t

        def getType(self):
            return self.t

    class Player:
        def __init__(self, alive, human, npc=False):
            self.v = (alive, human, npc)

        def isAlive(self): return self.v[0]
        def isHuman(self): return self.v[1]
        def isNPC(self): return self.v[2]
        def isMinorCiv(self): return False

    class Map:
        def getMapScriptName(self): return "C2C_SpaceStrip"
        def getWorldSize(self): return 2
        def getClimate(self): return 1
        def getSeaLevel(self): return 1
        def getNumCustomMapOptions(self): return 2
        def getCustomMapOption(self, i): return [3, 0][i]

    class GC:
        def getMap(self): return Map()
        def getWorldInfo(self, i): return Info(["WORLDSIZE_TINY", "WORLDSIZE_DUEL", "WORLDSIZE_SMALL"][i])
        def getClimateInfo(self, i): return Info(["CLIMATE_TROPICAL", "CLIMATE_TEMPERATE"][i])
        def getSeaLevelInfo(self, i): return Info(["SEALEVEL_LOW", "SEALEVEL_MEDIUM"][i])
        def getMAX_PLAYERS(self): return 6
        def getPlayer(self, i): return [Player(True, True), Player(True, False), Player(True, False), Player(True, False), Player(False, False), Player(True, False, True)][i]

    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        exec(compile(gset.SETTINGS_CODE, "<request>", "exec"), {"gc": GC()})
    seen = gset.parse_seen(out.getvalue())
    assert seen == gset.Seen("C2C_SpaceStrip", "WORLDSIZE_SMALL", "CLIMATE_TEMPERATE", "SEALEVEL_MEDIUM", 1, 3, (3, 0))
    assert gset.compare(seen, ph.MAIN) == ([], [])
    # the sibling checks (skipped without the checkouts)
    root = pathlib.Path(__file__).resolve().parents[2].parent
    agent = pathlib.Path(original_env("CIV4DBG_REPO") or root / "civ4-debug-tools") / "ingame" / "AgentRepl.py"
    checker = py24_file()
    if not agent.is_file():
        pytest.skip("needs the sibling civ4-debug-tools checkout")
    spec = importlib.util.spec_from_file_location("agentrepl_settings", agent)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    ok, why = mod.check_readonly(gset.SETTINGS_CODE)
    assert ok, why
    f = tmp_path / "settings-request.py"
    f.write_text(gset.SETTINGS_CODE, encoding="utf-8")
    done = subprocess.run([sys.executable, "-I", "-B", str(checker), str(f)], capture_output=True, text=True)
    assert done.returncode == 0, done.stdout + done.stderr


def test_the_plan_can_override_the_planned_game(world):
    s, env, *_ = world
    s.p["game_settings"] = {"world": "WORLDSIZE_TINY", "ai": 1}
    assert ph.want(s).world == "WORLDSIZE_TINY" and ph.want(s).ai == 1 and ph.want(s, humans=2).humans == 2
    assert "world size: WORLDSIZE_TINY" in ph.want(s).lines() and "world size: Small" in ph.MAIN.lines()


@pytest.mark.parametrize("name", ["C2C_FlexibleSpace", "C2C_SpaceStrip", "c2c_spacestrip.py"])
def test_the_spacestrip_stub_and_its_package_are_the_same_game(world, name):
    """The installed map is the stub C2C_FlexibleSpace.py over the C2C_SpaceStrip package; the first live run's game reported the stub."""
    s, env, *_ = world
    env.settings["script"] = name
    assert gset.compare(gset.parse_seen("script=%s\nworld=WORLDSIZE_SMALL\nclimate=CLIMATE_TEMPERATE\nsealevel=SEALEVEL_MEDIUM\nhumans=1\nai=3\n" % name), ph.MAIN)[0] == []


def l1_logs(t, loader: str | None, pydbg: str | None):
    if loader is not None:
        d = t / "work" / "L1" / "loader"
        d.mkdir(parents=True)
        (d / "civ4ml-version-20261203T101722Z-0000000336.log").write_text(loader)
    if pydbg is not None:   # the layout `c2c logs collect NAME` writes: <root>/<date>-<time>-NAME/Logs
        d = t / "py" / "2026-12-03-052039-wpg1s1-L1" / "Logs"
        d.mkdir(parents=True)
        (d / "PythonDbg.log").write_text(pydbg)
    (t / "cen").mkdir(exist_ok=True)
    (t / "cen" / "wpg1s1-oracle.json").write_text("{}")


L1_GOOD = L1_REAL
L1_PYDBG = "latitude rows in the DLL after generation: bottom 0, top 89 (declared 0 and 89)\n"


def run_e17(s):
    return Runner(ph.sitting1(s), s.state, s, s.say, phases={"E"}, start_at="S1-E.17").run()


def test_a_python_log_in_the_collected_folder_layout_is_found(world):
    s, env, _p, t = world
    l1_logs(t, L1_GOOD, L1_PYDBG)
    assert s.read_logs("L1").pydbg == L1_PYDBG        # the folder is <date>-<time>-wpg1s1-L1, not wpg1s1-L1-<date>


def test_a_passing_l1_goes_on(world):
    s, env, _p, t = world
    l1_logs(t, L1_GOOD, L1_PYDBG)
    assert run_e17(s) == 0 and s.store.status_of("G1-07b") == report.V_PASS and s.store.status_of("WPM1") == report.V_PASS


@pytest.mark.parametrize("loader,pydbg,why", [
    (MINI, L1_PYDBG, "G1-07b FAIL"),                  # the adapter did not disable itself: a failed check
    (L1_GOOD, None, "WPM1 [gap]"),                    # the Python log was not collected: a gap is not a pass either
    (None, None, "G1-07b [gap]"),                     # no loader log at all
])
def test_a_failed_or_gap_l1_check_halts_before_the_swap(world, loader, pydbg, why):
    s, env, _p, t = world
    l1_logs(t, loader, pydbg)
    with pytest.raises(Stop) as e:
        run_e17(s)
    assert why in e.value.message and "no swap" in e.value.message and e.value.next_line.startswith("NEXT:")
    assert s.state.is_done("S1-E.17") is False
    # the run goes no further: the swap step cannot be reached from here, and nothing was swapped or launched
    assert not any("swap-dll" in " ".join(c) or "launch_hold" in " ".join(c) for c in env.calls)
    assert s.store.status_of(why.split()[0]) in (report.V_FAIL, report.V_GAP)


def g107b(ld):
    return chk.eval_l1(chk.Logs(ld, L1_PYDBG), True)[0]


def test_g107b_passes_on_the_pdb_located_adapter():
    assert g107b(L1_REAL).status == report.V_PASS


@pytest.mark.parametrize("ld,quoted", [
    (L1_REAL + MISM("c2c-latitude", 1), "not-loaded reason=identity-mismatch"),                                          # the old outcome: c2c not matched
    (L1_REAL + "seq=9 t tid=1 WARN core policy: module=c2c-latitude not-loaded reason=enabled-false\n", "reason=enabled-false"),
    (L1_REAL + "seq=9 t tid=1 INFO module=c2c-latitude disabled target=mod-dll site=x reason=y\n", "disabled target=mod-dll"),
    (L1_REAL + "seq=9 t tid=1 WARN core module: module=c2c-latitude detour-refused notice=fix-not-applied\n", "notice=fix-not-applied"),
    (L1_REAL.replace(HELD_ANY("c2c-latitude"), ""), "held reason=mod-adapter"),                                         # never held
    (L1_REAL.replace(LOCATED, ""), "attempting PDB-located site"),                                                     # applied with no attempt
    (L1_REAL.replace(APPLIED, ""), "applied plan=mod-dll"),                                                            # attempted, never applied
    (L1_REAL + "seq=9 t tid=1 WARN core mod: level=warn module=c2c-latitude disabling reason=no-pdb-map detail=CvPlot::m_iY\n", "disabling reason=no-pdb-map"),
    (HELD_ANY("c2c-latitude") + APPLIED + LOCATED + MINI, "not in that order"),                                        # applied before the attempt
    (L1_REAL + "seq=9 t tid=1 INFO module=bts-latitude applied plan=mod-dll items=3\n", "module=bts-latitude applied"),
    (L1_REAL + "seq=9 t tid=1 WARN core policy: module=other not-loaded reason=enabled-false\n", "module=other"),
    (L1_REAL + "seq=9 t tid=1 INFO module=other disabled target=exe site=s reason=r\n", "module=other disabled"),
    (L1_REAL.replace(MINI, ""), "minimap"),                                                                            # minimap not running
])
def test_g107b_fails_and_says_why(ld, quoted):
    r = g107b(ld)
    assert r.status == report.V_FAIL and quoted in r.evidence


def test_g107b_accepts_an_adapter_with_an_identity_set():
    assert g107b(L1_REAL.replace(HELD_ANY("c2c-latitude"), HELD("c2c-latitude", 1))).status == report.V_PASS


def test_g107b_quotes_the_c2c_line_for_any_other_reason():
    r = g107b(HELD_ANY("c2c-latitude") + MINI + "seq=2 t tid=1 WARN core policy: level=warn module=c2c-latitude not-loaded reason=needs-x\n")
    assert r.status == report.V_FAIL and "module=c2c-latitude not-loaded reason=needs-x" in r.evidence


def l2(ld):
    return {r.check: r.status for r in chk.eval_l2(chk.Logs(ld, "delivered by the loader", ""), {"new": True})}["G1-07a"]


def test_g107a_uses_the_loader_wording():
    ok = HELD("c2c-latitude", 1) + MINI + "seq=4 t tid=1 INFO module=c2c-latitude applied plan=mod-dll items=3\n" + HELD("bts-latitude", 2) + MISM("bts-latitude", 2)
    assert l2(ok) == report.V_PASS
    assert l2(ok + MISM("c2c-latitude", 1)) == report.V_FAIL                       # c2c not matched on the shipped DLL
    assert l2(ok + "seq=9 t tid=1 WARN core policy: module=minimap not-loaded reason=enabled-false\n") == report.V_FAIL
    assert l2(ok + "seq=9 t tid=1 INFO module=minimap disabled target=exe site=s reason=r\n") == report.V_FAIL


def l4(ld):
    return {r.check: r.status for r in chk.eval_l4_l5(chk.Logs(ld), chk.Logs(None), 0, 0, True, True)}


def test_g107c_and_g104_use_the_loader_wording():
    off = MINI + "seq=2 t tid=1 INFO core policy: level=info module=c2c-latitude not-loaded reason=enabled-false\n"
    assert l4(off)["G1-07c"] == report.V_PASS and l4(off)["G1-04"] == report.V_PASS
    assert l4(off + "seq=3 t tid=1 WARN core policy: module=minimap not-loaded reason=identity-mismatch\n")["G1-04"] == report.V_FAIL
    assert l4(off + "seq=3 t tid=1 INFO module=minimap disabled target=exe site=s reason=r\n")["G1-04"] == report.V_FAIL
    assert l4(MINI + "module=c2c-latitude start\n")["G1-07c"] == report.V_FAIL


def test_the_dry_run_prints_each_operator_block_with_its_settings():
    said = []
    s = Step("S9", "Z", "t", [Act("OPERATOR", "OPERATOR: do it [settings checked through the console]", lambda c: None, ("world size: Small", "sea level: Medium"))])
    Runner([s], State(None), None, said.append, dry_run=True).run()
    body = "\n".join(said)
    assert ">>> OPERATOR (step S9): do it" in body and "    world size: Small" in body and "    sea level: Medium" in body and "=" * 72 in body
    assert "settings checked through the console" not in body


# ------------------------------------------------------------------------------------------------ session fix 2 (2026-12-03)
# 1. long console actions run with no in-game budget and are confirmed from the game; 2. a failed launch check halts;
# 3. phase I reconfigures in place; 4. the players each kind of game is expected to have come from the plan.

def _flow(world):
    s, env, *_ = world
    s.flow = Flow(env, s.ack, env.say, poll=1.0)
    return s, env


def test_regenerate_runs_in_write_mode_with_no_in_game_budget_and_the_game_confirms_it(world):
    s, env = _flow(world)
    assert "regenerated" in s.regen()
    req = [r for r in env.requests if "regenerateMap" in r["code"]]
    assert len(req) == 1 and req[0]["write"] and req[0]["no_budget"] and req[0]["timeout"] >= 600


def test_regenerate_is_not_a_pass_when_the_game_shows_the_same_map(world):
    s, env = _flow(world)
    env.regen_new_map = False
    with pytest.raises(Stop) as e:
        s.regen()
    assert "did not change" in e.value.message and s.state.get("reached_regen") is None


def test_regenerate_is_not_a_pass_when_a_python_exception_was_written_meanwhile(world):
    s, env = _flow(world)
    env.pyerr = "Traceback (most recent call last):\n  an exception of an earlier game, already there\n"
    env.regen_error = "Traceback (most recent call last):\n  File \"AgentRepl\", line 778, in _tracer\nTimeout\n"
    with pytest.raises(Stop) as e:
        s.regen()
    assert "Python exception since the regenerate began" in e.value.message and "Traceback" in e.value.message


def test_regenerate_ignores_what_was_in_pyerr_before_it_began(world):
    s, env = _flow(world)
    env.pyerr = "Traceback (most recent call last):\n  an exception of an earlier game\n"
    assert "regenerated" in s.regen()


def test_regenerate_is_not_started_when_pyerr_cannot_be_read(world):
    s, env = _flow(world)
    env.pyerr = None
    with pytest.raises(Stop) as e:
        s.regen()
    assert "PythonErr.log cannot be read" in e.value.message
    assert not [r for r in env.requests if "regenerateMap" in r["code"]]   # nothing was regenerated blind


def test_a_regeneration_with_no_census_is_a_stop_not_a_gap(world):
    s, env = _flow(world)
    s.state.put("reached_regen", True)
    with pytest.raises(Stop) as e:
        s.regen_census()
    assert "no new SpaceStrip census" in e.value.message
    s.state.put("reached_regen", False)
    assert "not offered" in s.regen_census()    # a regenerate that was not offered expects no census


def test_every_console_action_is_audited_for_the_budget(world):
    s, env = _flow(world)
    env.run_state = "True"
    s.make_save("wpg1-x", "x")
    s.play_one()
    env.turn = 0
    s.regen()
    by = lambda word: [r for r in env.requests if word in r["code"]]  # noqa: E731
    assert by("saveGame")[0]["write"] and by("saveGame")[0]["no_budget"]            # a save is a long C call: no budget
    assert by("regenerateMap")[0]["no_budget"]
    assert by("setAIAutoPlay")[0]["write"] and not by("setAIAutoPlay")[0]["no_budget"]   # sets a counter; the turns run outside the request
    longs = ("saveGame", "regenerateMap")
    assert all(not r["no_budget"] for r in env.requests if not any(w in r["code"] for w in longs))  # reads keep the budget


def test_the_regenerate_step_requires_its_census_and_the_unbounded_request(world):
    s, *_ = world
    acts = [a.label for x in ph.sitting1(s) if x.id == "S1-G.24b" for a in x.acts]
    assert any("NO in-game budget" in l for l in acts) and any("required" in l for l in acts)


def _rows(*pairs):
    return [chk.Res(c, st, ev) for c, st, ev in pairs]


@pytest.mark.parametrize("rows,halts", [
    ([("G1-07a", report.V_FAIL, "x"), ("MP-6", report.V_PASS, "y")], True),                     # any FAIL halts
    ([("G1-01", report.V_GAP, "[gap] no loader log was collected for L2")], True),            # a [gap] the plan does not expect
    ([("G1-05", report.V_GAP, "[gap] no steps")], False),                                      # an agreed gap
    ([("G1-02", report.V_GAP, "[gap] load read with pending-lookups=3: recorded as the FIX-002 `reads inside the DLL's save loading` gap, not a pass")], False),
    ([("MP-1", "NOT-REACHED", "the LAN path was not offered")], False),                        # a path the operator said is not offered
    ([("MP-6", report.V_PASS, "ok")], False),
])
def test_a_failed_launch_check_halts_before_the_next_launch(world, rows, halts):
    s, *_ = world
    if halts:
        with pytest.raises(Stop) as e:
            s.eval_one(lambda: _rows(*rows), "L2")
        assert "the L2 checks did not pass" in e.value.message and e.value.next_line.startswith("NEXT:")
        assert all(c in e.value.message for c, st, _ in rows if st != report.V_PASS)
    else:
        assert "none failed" in s.eval_one(lambda: _rows(*rows), "L2")
    assert all(s.store.status_of(c) is not None for c, _st, _ev in rows)   # the verdicts are written before the halt


def test_the_launch_checks_of_every_launch_go_through_the_halting_gate(world):
    s, *_ = world
    bad = lambda: _rows(("G1-07a", report.V_FAIL, "no"))  # noqa: E731
    for sid, attr in (("S1-G.26", "eval_l2_all"), ("S1-H.31", "eval_l3_all"), ("S1-I.36", "eval_l45_all")):
        setattr(s, attr, bad)
        step = next(x for x in ph.sitting1(s) if x.id == sid)
        with pytest.raises(Stop):
            step.acts[-1].fn(None)


def test_the_run_does_not_reach_l3_after_a_failed_l2(world):
    s, env, *_ = world
    s.eval_l2_all = lambda: _rows(("G1-07a", report.V_FAIL, "no"))
    steps = [x for x in ph.sitting1(s) if x.id in ("S1-G.26", "S1-H.27")]
    ran = []
    for x in steps:
        x.acts = [Act("AGENT", "mark", lambda c, i=x.id: ran.append(i))] if x.id == "S1-H.27" else x.acts
    with pytest.raises(Stop):
        Runner(steps, s.state, s, lambda m: None).run()
    assert ran == []


def test_phase_i_reconfigures_in_place_and_never_ends_the_run_under_the_swap(world):
    s, *_ = world
    steps = ph.sitting1(s)
    ids = [x.id for x in steps]
    swap, end = ids.index("S1-F.18"), ids.index("S1-J.38")
    labels = {x.id: [a.label for a in x.acts] for x in steps}
    between = [l for i in ids[swap + 1:end] for l in labels[i]]
    assert not any("profile restore" in l or " uninstall" in " " + l for l in between)   # the run does not end while the swap is outstanding
    recon = [l for l in labels["S1-I.32"]]
    assert any("profile apply (the shipped profile, rewritten)" in l for l in recon)
    assert ids.index("S1-I.32") > swap and ids.index("S1-I.32") < ids.index("S1-I.33a")
    assert ids.index("S1-I.34c") < ids.index("S1-I.35a")                                   # L5 runs on the empty profile


def test_the_rewrite_step_is_reconciled_from_the_profile_run(world):
    s, env, *_ = world
    recon = s.reconcile_rewrite_profile(["c2c-latitude"], None)
    s.state.put("profile_config", s.profile_key("shipped"))
    assert recon(None) == "redo"                                           # the shipped profile as staged is in place: rewrite it
    s.state.put("profile_config", s.profile_key("shipped", ["c2c-latitude"]))
    assert recon(None) == "done"
    env.drift = True
    assert recon(None) == "redo"


def test_the_rewrite_command_is_an_apply_of_the_module_off_and_never_names_restore_or_the_swap(world):
    s, *_ = world
    argv = s.rewrite_profile_argv(["c2c-latitude"])
    assert argv[1:3] == ["profile", "apply"] and "c2c-latitude@SM:enabled=false" in argv and "minimap@SM" in argv
    assert "restore" not in argv and not any("swap" in a for a in argv)


def test_an_overlay_ini_becomes_loader_options_and_module_keys(world, tmp_path):
    s, *_ = world
    ini = tmp_path / "mp2.ini"
    ini.write_text("; MP-2\n[loader]\nenabled=true\n[c2c-latitude]\nmultiplayer = on\n")
    argv = s.rewrite_profile_argv(None, str(ini))
    assert "--loader-option=enabled=true" in argv and "c2c-latitude@SM:multiplayer=on" in argv
    ini.write_text("[nobody]\nx=1\n")
    with pytest.raises(Stop):
        s.rewrite_profile_argv(None, str(ini))
    ini.write_text("not an ini line\n")
    with pytest.raises(Stop):
        s.rewrite_profile_argv(None, str(ini))


def test_the_expected_players_of_each_kind_of_game_come_from_the_plan(world):
    s, *_ = world
    got = {k: (w.humans, w.ai) for k in ph.KIND_PLAYERS if (w := ph.want_kind(s, k))}
    assert got == {"single": (1, 3), "hotseat": (2, None), "network": (1, 3), "network-alone": (1, None), "pbem": (None, None)}
    assert ph.KIND_PLAYERS == {"single": (1, 3), "hotseat": (2, None), "network": (1, 3), "network-alone": (1, None), "pbem": (None, None)}
    assert any("not checked" in l and "PBEM" in l for l in ph.want_kind(s, "pbem").lines())   # the operator is told, not left to assume
    assert not any(l.startswith("players: not checked") for l in ph.want_kind(s, "hotseat").lines())


def test_a_pbem_game_is_recorded_with_the_players_it_reported_and_a_hotseat_game_with_one_human_is_wrong(world):
    s, *_ = world
    seen = gset.Seen("C2C_SpaceStrip", "WORLDSIZE_SMALL", "CLIMATE_TEMPERATE", "SEALEVEL_MEDIUM", 3, 0, (1, 0))
    assert gset.compare(seen, ph.want_kind(s, "pbem"))[0] == []                      # the plan names no PBEM player count
    one = dataclasses.replace(seen, humans=1, ai=3)
    assert any("human players is 1, wanted 2" in d for d in gset.compare(one, ph.want_kind(s, "hotseat"))[0])
    assert any("human players is 3, wanted 1" in d for d in gset.compare(seen, ph.want_kind(s, "network"))[0])
    assert any("AI players is 0, wanted 3" in d for d in gset.compare(seen, ph.want_kind(s, "network"))[0])


def test_the_phases_use_the_plan_players_for_each_launch_kind(world):
    s, *_ = world
    import inspect
    src = inspect.getsource(ph.sitting1) + inspect.getsource(ph.sitting2)
    assert 'want_kind(s, "pbem")' in src and 'want_kind(s, "hotseat")' in src and 'want_kind(s, "network")' in src
    assert "humans=None, ai=None" not in src


# ------------------------------------------------------------------------------------------------ a load or a start needs a real transition
# Live defect 2026-12-03 08:16:00 (step S1-H.29): the operator was asked at 08:15:51 to exit to the menu and load the LAN save; nine
# seconds later the step passed on the LAN game that was still up (same grid, turn and map as the save).

# the loader's lines of that launch (L3-r2): the LAN new game, then what a real reload adds. The map-event lines are the loader's own wording
# (modhost.cpp `map_head`, as tests/native/test_mapwatch.cpp checks it); the latitude read/inert lines they replace play no part (owner 2026-12-15).
LAN_LOG = (
    "seq=0000000055 2026-12-03T13:15:27.564Z tid=336 DEBUG core module: level=debug module=c2c-latitude session-kind result=ok\n"
    "seq=0000000057 2026-12-03T13:15:27.564Z tid=336 INFO core session: module=c2c-latitude gate verdict=inert kind=network multiplayer=off\n"
    "seq=0000000058 2026-12-03T13:15:27.564Z tid=336 INFO core module: phase=map-event event=ready origin=new-map init_data=0 game=1 new_maps=1 loads=0 resets=1 missed=0 handlers=1\n")
RELOAD_LOG = ("seq=0000000070 2026-12-03T13:16:10.001Z tid=336 DEBUG core module: level=debug module=c2c-latitude session-kind result=ok\n"
              "seq=0000000071 2026-12-03T13:16:10.002Z tid=336 INFO core module: phase=map-event event=ready origin=load init_data=0 game=2 new_maps=1 loads=1 resets=1 missed=0 handlers=1\n")


def lan_game_saved(world):
    """The state at 08:15:51: the LAN game is up at turn 0 and the script has just saved it (fp_net); the operator is asked to reload it."""
    s, env, *_ = world
    s.fresh_process = False
    env.run_state, env.kind = "True", "network"
    env.loader_log = LAN_LOG
    fp = Flow(env, s.ack, env.say).fingerprint()
    s.state.put("fp_net", fp.as_dict())
    s.current_step = "S1-H.29"
    return s, env


def never_leaves(env, limit=40):
    """The operator does nothing for `limit` polls: the run is interrupted (a load has no `not offered` path)."""
    ticks = []
    env.on_sleep = lambda: ticks.append(1)
    return lambda: len(ticks) > limit


def test_the_game_that_never_left_is_not_the_reload_of_its_own_save(world):
    s, env = lan_game_saved(world)
    s.flow.interrupted = never_leaves(env)
    with pytest.raises(Stop) as e:
        s.load_save_soft("wpg1-net-t0", "net", "Exit to Main Menu -> Multiplayer -> LAN -> Load Game -> wpg1-net-t0")
    assert "interrupted" in e.value.message
    assert any("NOT LOADED YET" in m for m in env.said)


def test_a_reload_through_the_menu_is_taken_and_names_the_signal(world):
    s, env = lan_game_saved(world)
    ticks = iter([True, True, False, False, True])    # a few polls with the game up, then the menu, then the loaded game back

    def operator():
        env.obs_on = next(ticks, True)
    env.on_sleep = operator
    out = s.load_save_soft("wpg1-net-t0", "net", "Exit to Main Menu -> Multiplayer -> LAN -> Load Game -> wpg1-net-t0")
    assert "the loaded game is the saved one" in out and "the console left the map" in out


def test_a_new_loader_decision_after_the_prompt_is_a_second_signal(world):
    s, env = lan_game_saved(world)
    n = {"k": 0}

    def operator():
        n["k"] += 1
        if n["k"] == 6:
            env.loader_log = LAN_LOG + RELOAD_LOG     # the loader asked the session kind again for the loaded game
    env.on_sleep = operator
    out = s.load_save_soft("wpg1-net-t0", "net", "Exit to Main Menu -> Multiplayer -> LAN -> Load Game -> wpg1-net-t0")
    assert "the loader decided anew after the prompt (seq 71, was 58)" in out


def test_a_loader_line_from_before_the_prompt_is_not_a_signal(world):
    s, env = lan_game_saved(world)
    env.loader_log = LAN_LOG + RELOAD_LOG            # already in the log when the prompt was shown
    s.flow.interrupted = never_leaves(env)
    with pytest.raises(Stop):
        s.load_save_soft("wpg1-net-t0", "net", "Exit to Main Menu -> Multiplayer -> LAN -> Load Game -> wpg1-net-t0")


def test_a_cold_load_is_the_first_game_of_the_launched_process(world):
    s, env, *_ = world
    env.run_state = "True"
    s.state.put("fp_t1", Flow(env, s.ack, env.say).fingerprint().as_dict())
    s.fresh_process = True                           # the script launched the process; the operator loaded before the first poll
    out = s.load_save("wpg1-adapter-t1", "t1", "Main Menu -> Load Game -> wpg1-adapter-t1")
    assert "the first game of this launch" in out and s.fresh_process is False
    # the next load in the same process is not the first one
    s.flow.interrupted = never_leaves(env)
    with pytest.raises(Stop):
        s.load_save("wpg1-adapter-t1", "t1", "Exit to Main Menu -> Load Game -> wpg1-adapter-t1")


def test_a_resumed_run_with_a_game_already_up_does_not_take_it_for_a_load(world):
    s, env, *_ = world
    env.run_state = "True"
    s.state.put("fp_t1", Flow(env, s.ack, env.say).fingerprint().as_dict())
    s.fresh_process = False                          # no launch by this script (the game was running when the run began)
    s.flow.interrupted = never_leaves(env)
    with pytest.raises(Stop):
        s.load_save("wpg1-adapter-t1", "t1", "Main Menu -> Load Game -> wpg1-adapter-t1")


def test_launching_a_process_makes_its_first_game_exempt_and_a_running_game_does_not(world):
    s, env, *_ = world
    s.fresh_process = False
    env.run_state = "True"
    s.state.put("launch_epoch_L1", 100.0)   # this run launched it (an earlier invocation)
    assert "not launched again" in s.launch("L1") and s.fresh_process is False
    env.run_state = "False"
    env.obs_on = True
    s.fresh_process = False
    env.on_sleep = lambda: setattr(env, "run_state", "True")
    s.launch("L1")
    assert s.fresh_process is True


def test_a_new_game_equal_to_the_one_up_needs_the_menu_or_a_loader_decision(world):
    s, env, *_ = world
    s.fresh_process = False
    env.run_state = "True"
    det = s.new_game_detector("L3", "network")
    env.kind = "network"
    assert det() is None and det() is None           # the game up when asked (same map, turn 0) is not a new game
    env.loader_log = LAN_LOG                         # a decision of the loader after the prompt
    assert "the loader decided anew" in det()


def test_the_l1_gate_in_a_rerun_records_only_the_checks_whose_steps_all_ran(world, monkeypatch):
    """WPM1 is decided by S1-E.17 and by S1-G.20: a re-run of only the L1 steps must not record a new WPM1 attempt."""
    s, *_ = world
    s.set_steps(ph.sitting1(s))
    monkeypatch.setattr(chk, "eval_l1", lambda *_a, **_k: [chk.Res("G1-07b", report.V_PASS, "ok"), chk.Res("WPM1", report.V_PASS, "ok")])
    recorded: list[str] = []
    monkeypatch.setattr(s, "rec", lambda rows: recorded.extend(r.check for r in rows))
    s.rerun_steps = {"S1-E.17"}
    assert "1 check(s) written" in s.eval_l1_gate() and recorded == ["G1-07b"]
    recorded.clear()
    s.rerun_steps = None                                  # a full run records both
    assert "2 check(s) written" in s.eval_l1_gate() and recorded == ["G1-07b", "WPM1"]


def test_the_log_slack_lives_in_one_place():
    import re

    from guided import game as g
    assert g.in_launch(95.0, 100.0) and g.in_launch(100.0, 100.0) and not g.in_launch(100.0 - g.LAUNCH_LOG_SLACK_SECONDS - 1, 100.0)
    root = pathlib.Path(g.__file__).resolve().parent.parent
    for f in (root / "latitude_session.py", root / "guided" / "game.py"):
        assert not re.search(r"(since|launch_epoch)\s*-\s*5\b", f.read_text()), f.name


def test_a_new_game_after_the_menu_is_taken_even_with_the_same_map(world):
    s, env, *_ = world
    s.fresh_process = False
    env.run_state = "True"
    det = s.new_game_detector("L2")
    assert det() is None
    env.obs_on = False
    assert det() is None
    env.obs_on = True
    assert "the console left the map" in det()


def test_a_scenario_is_detected_by_the_console_leaving_the_map_whatever_its_turn_digest_or_loader_log(world):
    """Defect B (live, 2026-12-03 09:09-09:18): the optional WB scenario step waited minutes and ended `not offered`. A scenario
    is a map saved from an earlier game (so its digest can be one seen before), starts at the turn it was saved at (not 0), and
    with the adapter off the loader logs no decision line. The one signal is the console leaving the map and a map coming back."""
    s, env, *_ = world
    s.flow = Flow(env, s.ack, env.say, poll=1.0)
    s.fresh_process = False
    env.run_state = "True"
    env.turn, env.digest = 2, 11                     # the game up when asked: a turn-2 game
    det = s.scenario_detector()
    assert det() is None and det() is None           # the game that was up when asked is never the scenario
    env.obs_on = False                               # the operator leaves to the menu / the load screen
    assert det() is None
    env.obs_on = True                                # the scenario's map answers, at turn 2, with the very digest of the game before
    assert det() is None                             # one answer is not enough: a half-loaded screen
    got = det()
    assert got is not None and "scenario map up" in got and "the console left the map after the prompt" in got
    assert "turn 2" in got and "decision lines" in got and "new map at turn 0" not in got


def test_a_scenario_not_started_is_never_detected_from_the_game_that_was_up(world):
    s, env, *_ = world
    s.flow = Flow(env, s.ack, env.say, poll=1.0)
    s.fresh_process = False
    env.run_state = "True"
    det = s.scenario_detector()
    env.loader_log = LAN_LOG                         # a loader decision alone is not the signal either
    assert [det() for _ in range(6)] == [None] * 6
    env.digest = 99                                  # nor is a changed map digest without leaving the map
    assert [det() for _ in range(6)] == [None] * 6


def test_the_scenario_prompt_names_both_places_and_uses_the_scenario_detector(world):
    s, env, *_ = world
    import latitude_phases as ph
    assert "Saves/WorldBuilder" in ph.SCENARIO_ASK and "PrivateMaps" in ph.SCENARIO_ASK and "WBQuickSave" in ph.SCENARIO_ASK
    assert "Custom Scenario" in ph.SCENARIO_ASK and "@ACK@ not offered" in ph.SCENARIO_ASK
    used = []
    s.scenario_detector = lambda: used.append("scenario") or (lambda: "x")
    s.new_game_detector = lambda *a, **k: used.append("new") or (lambda: "x")
    s.flow = Flow(env, s.ack, env.say, poll=1.0)
    env.run_state = "True"
    s.ask_game("L4", "t", None, None, "scenario", scenario=True)
    s.ask_game("L4", "t", None, None, None)
    assert used == ["scenario", "new"]


def test_a_runner_step_shows_each_acts_result_on_its_own_line_when_the_pass_line_would_cut_them():
    from guided.runner import Act, Runner, State, Step
    long = "x" * 120
    st = State(None)
    said = []
    step = Step("S1", "A", "t", [Act("AGENT", "a", lambda c: "load " + long), Act("AGENT", "b", lambda c: "scenario " + long)])
    Runner([step], st, None, said.append).run()
    assert any(m.endswith("result: load " + long) for m in said) and any(m.endswith("result: scenario " + long) for m in said)
    assert st.d["done"]["S1"]["msg"] == "load " + long + "; scenario " + long      # the state keeps it whole


def test_decision_seq_reads_the_loaders_real_lines():
    from guided.flow import decision_seq
    assert decision_seq("") == 0 and decision_seq(None) == 0
    assert decision_seq(LAN_LOG) == 58 and decision_seq(LAN_LOG + RELOAD_LOG) == 71
    other = "seq=0000000099 2026-12-03T13:16:10.001Z tid=336 INFO version ledger: start where=civ4ml loaded=ok\n"
    assert decision_seq(LAN_LOG + other) == 58         # a line that decides nothing is not a signal


# ------------------------------------------------------------------------------------------------ a done apply on a resume

def test_a_done_apply_is_applied_again_on_a_resume_so_a_rebuilt_stage_is_installed(world):
    """A done step is skipped on --resume and a stage may have been rebuilt since: the run's recorded configuration is applied again
    (the manager's plan is empty when nothing changed). Nothing is done with no configuration recorded or under a running game."""
    s, env, *_ = world
    assert s.keep_profile_current() is None
    s.state.put("profile_config", s.profile_key("shipped", ["c2c-latitude"]))
    assert "would apply" in s.keep_profile_current(dry=True) and not any(c[1:3] == ["profile", "apply"] for c in env.calls)
    assert "applied again" in s.keep_profile_current()
    applied = [c for c in env.calls if c[1:3] == ["profile", "apply"]]
    assert len(applied) == 1 and "c2c-latitude@SM:enabled=false" in applied[0]
    env.run_state = "True"
    assert s.keep_profile_current() is None


def test_the_probe_map_script_is_placed_through_a_ledger_in_the_run_folder_and_removed(world):
    s, env, p, t = world
    src = t / "LatitudeRowsProbe.py"
    src.write_text("probe\n")
    p["probe_map_script"] = str(src)
    (t / "game" / "PublicMaps").mkdir(parents=True)
    assert "placed" in s.place_probe_map()
    assert (t / "game" / "PublicMaps" / src.name).read_text() == "probe\n" and (s.run_dir / ls.PROBE_LEDGER).is_file()
    assert "already placed" in s.place_probe_map()
    assert "removed" in s.remove_probe_map()
    assert not (t / "game" / "PublicMaps" / src.name).exists() and not (s.run_dir / ls.PROBE_LEDGER).exists()
    assert "no probe" in s.remove_probe_map()


def test_the_census_variables_are_set_in_the_game_through_the_console(world):
    """civ4ml-manager starts the game with none of the harness's environment: the two census variables go in through the console."""
    s, env, *_ = world
    assert "census seed and output set" in s.set_census_env("L1")
    req = env.requests[-1]
    assert req["write"] and "C2C_CENSUS_RNG_SEED" in req["code"] and "C2C_CENSUS_OUT" in req["code"]
    env.request = lambda *a, **k: (0, "census_env=None|None\n", "")
    with pytest.raises(Stop):
        s.set_census_env("L1")


# ------------------------------------------------------------------------------------------------ stock BTS: no console (P1)
# Live defect, 2026-12-03 09:48-09:52, S2-C.06: the step waited for the AgentRepl console (installed only in the C2C mod), the
# operator started the probe game, the prompt repeated until the operator quit. Everything below runs with a fake whose console FAILS the
# test when it is asked at all (`no_console`).

def dline(seq, text):
    return f"seq={seq:010d} 2026-12-03T14:47:07.000Z tid=340 INFO core module: {text}\n"


ARMED = dline(1, "phase=map-watch interposing exports=3 path=getprocaddress writes=exe-only")
UNAVAILABLE = ("seq=0000000001 2026-12-03T14:47:07.000Z tid=340 WARN core module: level=warn phase=map-watch unavailable "
               "reason=slot-held export=?init@CvMap@@QAEXPAUCvMapInitData@@@Z holder=other map-events=off\n")
NOT_DELIVERED = ("seq=0000000009 2026-12-03T14:47:07.000Z tid=340 WARN core module: level=warn phase=map-event event=ready origin=new-map "
                 "init_data=0 game=1 not-delivered reason=busy\n")


def NEWMAP(seq):
    return dline(seq, "phase=map-event event=ready origin=new-map init_data=0 game=1 new_maps=1 loads=0 resets=1 missed=0 handlers=1")


def LOADLN(seq):
    return dline(seq, "phase=map-event event=ready origin=load init_data=0 game=2 new_maps=1 loads=1 resets=1 missed=0 handlers=1")


GEN = "[LatitudeRowsProbe] beforeInit has=1\n[LatitudeRowsProbe] row 0 lat -90\n[LatitudeRowsProbe] afterGeneration: 136 rows\n"
C06 = "Main Menu -> Custom Game -> map LatitudeRowsProbe -> Start; stop at turn 0"


def bts_world(world):
    s, env, plan, tmp = world
    env.no_console = True
    env.obs_on = False
    env.run_state = "True"
    s.current_step = "S2-C.06"
    return s, env, tmp


def test_p1_launch_is_ready_by_the_game_process_and_the_loader_log_and_never_asks_the_console(world):
    s, env, tmp = bts_world(world)
    env.run_state = "False"
    state = {"n": 0}

    def tick():
        state["n"] += 1
        if state["n"] == 2:
            env.run_state = "True"                       # the game process appears
        if state["n"] == 5:
            env.loader_log = dline(3, "module=minimap applied plan=exe items=2")   # the loader's own log: the shim loaded
    env.on_sleep = tick
    out = s.launch("P1", no_mod=True, console=False)
    assert "stock BTS, no console" in out and "loader's log" in out
    assert env.requests == [] and state["n"] >= 5        # waited for the loader log, not for a console


def test_p1_launch_refuses_when_python_logging_is_off_and_names_the_ini_setting(world):
    s, env, tmp = bts_world(world)
    env.run_state = "False"
    env.ini = "[CONFIG]\r\nLoggingEnabled = 0\r\n"
    with pytest.raises(Stop) as e:
        s.launch("P1", no_mod=True, console=False)
    assert "LoggingEnabled = 0" in e.value.message and "LoggingEnabled = 1" in e.value.next_line
    assert not any("launch_hold" in " ".join(c) for c in env.calls)          # nothing was started
    env.ini = None
    with pytest.raises(Stop) as e:
        s.launch("P1", no_mod=True, console=False)
    assert "cannot be read" in e.value.message


def test_p1_launch_with_a_game_but_no_loader_log_is_a_stop_after_300_s(world):
    s, env, tmp = bts_world(world)
    env.run_state = "False"
    env.on_sleep = lambda: setattr(env, "run_state", "True")
    with pytest.raises(Stop) as e:
        s.launch("P1", no_mod=True, console=False)
    assert "no log" in e.value.message and env.clock >= 300


def test_the_probe_game_is_detected_from_its_own_pythondbg_lines_after_the_prompt(world):
    s, env, tmp = bts_world(world)
    env.pydbg = GEN                                      # an earlier generation: already there at the prompt, never a signal
    n = {"k": 0}

    def operator():
        n["k"] += 1
        if n["k"] == 6:
            env.pydbg = GEN + GEN                        # the operator started the probe map
    env.on_sleep = operator
    out = s.probe_new_game(C06, "probe")
    assert "afterGeneration, 2 so far, 1 at the prompt" in out and n["k"] == 6
    assert env.requests == [] and s.state.get("reached_probe") is True


def test_the_probe_game_is_detected_from_the_loader_new_map_line_after_the_prompt(world):
    s, env, tmp = bts_world(world)
    env.loader_log = NEWMAP(10)                          # from before the prompt: not a signal
    n = {"k": 0}

    def operator():
        n["k"] += 1
        if n["k"] == 4:
            env.loader_log = NEWMAP(10) + NEWMAP(11)
    env.on_sleep = operator
    out = s.probe_new_game(C06, "probe")
    assert "new-map decision after the prompt (seq 11, was 10)" in out and n["k"] == 4


def test_a_gate_verdict_alone_is_not_a_new_game_and_the_game_ending_is_the_stop_not_a_hang(world):
    """Before the fix the step waited for a console that never came, then died with 'the game ended' once the operator quit."""
    s, env, tmp = bts_world(world)
    n = {"k": 0}

    def operator():
        n["k"] += 1
        if n["k"] == 3:
            env.loader_log = dline(5, "module=bts-latitude gate verdict=active kind=single multiplayer=off")
        if n["k"] == 8:
            env.run_state = "False"                      # the operator quits
    env.on_sleep = operator
    with pytest.raises(Stop) as e:
        s.probe_new_game(C06, "probe")
    assert "the game ended while the script waited" in e.value.message and n["k"] == 8


def test_an_ack_is_the_fallback_when_the_logs_do_not_show_the_game(world):
    s, env, tmp = bts_world(world)
    n = {"k": 0}

    def operator():
        n["k"] += 1
        if n["k"] == 3:
            s.ack.post("ok")
    env.on_sleep = operator
    out = s.probe_new_game(C06, "probe")
    assert "confirmed with an ack" in out and "[gap]" in out
    assert any("session ack" in m and "the script notices it by itself; an ack is optional" in m for m in env.said)


def test_the_save_is_the_operators_and_is_detected_by_the_file_in_the_saves_folder(world):
    s, env, tmp = bts_world(world)
    n = {"k": 0}

    def operator():
        n["k"] += 1
        if n["k"] >= 3:
            (tmp / "wpg2-probe-t0.CivBeyondSwordSave").write_bytes(b"x" * 40)   # the game wrote it
    env.on_sleep = operator
    out = s.probe_save("wpg2-probe-t0")
    assert "wpg2-probe-t0.CivBeyondSwordSave is in the saves folder" in out
    assert env.requests == [] and not env.saved                                  # the script saved nothing
    assert any("Save Game -> name it exactly wpg2-probe-t0" in m for m in env.said)


def test_a_save_name_already_taken_is_never_asked_for_again(world):
    s, env, tmp = bts_world(world)
    (tmp / "wpg2-probe-t0.CivBeyondSwordSave").write_bytes(b"old")
    assert s.probe_save_name("wpg2-probe-t0") == "wpg2-probe-t0-r2"
    assert s.state.get("probe_save_name") == "wpg2-probe-t0-r2"                  # a resume asks for the same name


def test_the_load_is_read_from_the_loader_log_after_the_prompt_and_the_game_up_is_not_a_load(world):
    s, env, tmp = bts_world(world)
    env.loader_log = NEWMAP(20) + LOADLN(21)             # an earlier load, before the prompt
    n = {"k": 0}

    def operator():
        n["k"] += 1
        if n["k"] == 5:
            env.loader_log += LOADLN(22)
    env.on_sleep = operator
    out = s.probe_load("wpg2-probe-t0")
    assert "load decision after the prompt (seq 22, was 21)" in out and n["k"] == 5
    assert env.requests == []
    assert any("Load Game -> wpg2-probe-t0" in m for m in env.said)


def test_a_new_game_instead_of_a_load_is_told_and_waited_past(world):
    s, env, tmp = bts_world(world)
    env.loader_log = NEWMAP(30)
    n = {"k": 0}

    def operator():
        n["k"] += 1
        if n["k"] == 3:
            env.loader_log += NEWMAP(31)                 # a new game, not the load
        if n["k"] == 6:
            env.loader_log += LOADLN(32)
    env.on_sleep = operator
    out = s.probe_load("wpg2-probe-t0")
    assert "seq 32" in out
    assert any("WRONG (a new game was generated" in m for m in env.said)


def test_a_load_the_adapter_did_not_read_is_still_a_load_by_the_interposed_setupgraphical(world):
    s, env, tmp = bts_world(world)
    env.loader_log = NEWMAP(40)
    n = {"k": 0}

    def operator():
        n["k"] += 1
        if n["k"] == 4:
            env.loader_log += dline(41, "module=bts-latitude interposed export=?setupGraphical@CvMap@@QAEXXZ path=getprocaddress writes=exe-only")
    env.on_sleep = operator
    out = s.probe_load("wpg2-probe-t0")
    assert "loader decided anew after the prompt (seq 41, was 40)" in out
    assert "no map-event evidence" in out and "pending" in out      # the watch is not armed in this log: said, not hidden


def test_without_a_map_watch_the_fallback_signals_say_there_is_no_map_event_evidence(world):
    """No running module registered a watcher (or the loader could not arm it): no map-event line can exist. The remaining loader
    signals are used and the evidence says so; it never says nothing loaded."""
    from guided import logsig
    s, env, tmp = bts_world(world)
    env.loader_log = ""
    w = logsig.LogWatch(env)
    assert w.load() == (None, None) and "pending" in w.map_event_gap()
    env.loader_log = UNAVAILABLE
    assert "unavailable" in w.map_event_gap() and "no map-event evidence" in w.map_event_gap()
    env.loader_log = UNAVAILABLE + dline(5, "module=bts-latitude gate verdict=active kind=single multiplayer=off")
    why, wrong = w.load()
    assert wrong is None and "cannot tell a load from a new game" in why and "unavailable" in why
    env.pydbg = GEN + GEN                                    # ...and the probe map generated again: that was a new game
    why, wrong = w.load()
    assert why is None and "probe map's afterGeneration" in wrong
    env.loader_log = ARMED
    assert w.map_event_gap() == ""                           # armed: a missing map-event line means no map closed


def test_an_undelivered_map_event_is_not_a_map_that_closed(world):
    from guided.flow import decision_seq, map_watch_state
    assert decision_seq(NOT_DELIVERED) == 0
    assert map_watch_state("") == "pending" and map_watch_state(ARMED) == "on"
    assert map_watch_state(ARMED + UNAVAILABLE) == "unavailable"     # the newest word wins (a watch withdrawn after it was armed)
    assert map_watch_state(UNAVAILABLE + ARMED) == "on"


def test_step_s2_c06_runs_whole_without_the_console(world):
    s, env, tmp = bts_world(world)
    step = next(x for x in ph.sitting2(s) if x.id == "S2-C.06")
    assert all("console save" not in a.label for a in step.acts)
    n = {"k": 0}

    def operator():
        n["k"] += 1
        if n["k"] == 4:
            env.pydbg = GEN                                                         # 1: new game
        if n["k"] == 9:
            (tmp / "wpg2-probe-t0.CivBeyondSwordSave").write_bytes(b"x" * 40)       # 2: the operator saves
        if n["k"] == 16:
            env.loader_log += LOADLN(50)                                            # 3: the operator loads
    env.on_sleep = operator
    Runner([step], s.state, s, env.say).run()
    assert s.state.is_done("S2-C.06") and env.requests == []
    msg = s.state.d["done"]["S2-C.06"]["msg"]
    assert "afterGeneration" in msg and "wpg2-probe-t0.CivBeyondSwordSave" in msg and "load decision" in msg


def test_p1_is_the_only_launch_without_a_console_and_its_title_says_so(world):
    s, env, tmp = bts_world(world)
    steps = {x.id: x for x in ph.sitting2(s)}
    assert "no console" in steps["S2-C.05"].title and "console is the readiness signal" not in steps["S2-C.05"].title
    assert all("console is the readiness signal" in steps[i].title for i in ("S2-D.10", "S2-E.15"))


def test_the_p1_launch_step_runs_without_the_console(world):
    s, env, tmp = bts_world(world)
    env.run_state = "False"
    env.on_sleep = lambda: (setattr(env, "run_state", "True"), setattr(env, "loader_log", dline(3, "module=minimap applied plan=exe items=2")))
    step = next(x for x in ph.sitting2(s) if x.id == "S2-C.05")
    Runner([step], s.state, s, env.say).run()
    assert s.state.is_done("S2-C.05") and "no console" in s.state.d["done"]["S2-C.05"]["msg"]
    assert any("--no-mod" in c for c in env.calls if "launch_hold.py" in " ".join(c)) and env.requests == []


def test_a_resumed_run_launches_p1_again_when_its_game_has_ended_before_the_probe_step(world):
    s, env, tmp = bts_world(world)
    steps = {x.id: x for x in ph.sitting2(s)}
    s.state.mark_done("S2-C.05", "PASS", "the game is up for P1")
    launch = steps["S2-C.05"]
    env.run_state = "False"
    assert launch.stale(s) is True                                    # the live state of 09:52: done, game gone, S2-C.06 not done
    env.run_state = "True"
    assert launch.stale(s) is False                                   # the game runs: nothing is launched again
    env.run_state = "False"
    s.state.mark_done("S2-C.06", "PASS", "x")
    assert launch.stale(s) is False                                   # the step that needed it is done


def test_the_runner_redoes_a_stale_done_step_and_moves_its_record_to_the_history(world):
    s, env, tmp = bts_world(world)
    log = []
    st = Step("X.1", "A", "x", [Act("AGENT", "x", lambda c: log.append("ran"))])
    st.stale = lambda c: True
    s.state.mark_done("X.1", "PASS", "old")
    said = []
    Runner([st], s.state, s, said.append).run()
    assert log == ["ran"] and any(m.startswith("REDO X.1") for m in said)
    assert s.state.d["history"]["X.1"][0]["msg"] == "old"


def test_the_pythondbg_of_the_launch_is_collected_from_the_games_logs_and_graded(world):
    s, env, tmp = bts_world(world)
    env.docs_logs.mkdir()
    (env.docs_logs / "PythonDbg.log").write_text(GEN)
    (env.docs_logs / "PythonErr.log").write_text("")
    s.state.put("launch_epoch_P1", 0.0)
    out = s.collect("P1", pylog=False, docs_logs=True)
    assert "copied PythonDbg.log, PythonErr.log" in out
    assert (s.logdir("P1") / "pylog" / "PythonDbg.log").read_text() == GEN
    (env.docs_logs / "PythonDbg.log").write_text("later")
    assert "copied PythonDbg.log" in s.collect("P1", pylog=False, docs_logs=True)
    assert (s.logdir("P1") / "pylog" / "PythonDbg.log").read_text() == GEN     # never over an earlier copy
    assert s.read_logs("P1").pydbg == GEN


def test_a_pythondbg_older_than_the_launch_is_not_collected(world):
    s, env, tmp = bts_world(world)
    env.docs_logs.mkdir()
    (env.docs_logs / "PythonDbg.log").write_text("an earlier run")
    s.state.put("launch_epoch_P1", 4102444800.0)                 # the launch began in 2100: the file is older
    assert "no PythonDbg.log" in s.collect("P1", pylog=False, docs_logs=True)
    assert s.read_logs("P1").pydbg is None


def test_a_resume_dry_run_shows_skip_and_relaunch_from_the_state_file_and_writes_nothing(world, capsys):
    s, env, plan, tmp = world
    run = tmp / "rundry"
    run.mkdir()
    st = State(run / "state-s2.json")
    for sid in ("S2-A.01", "S2-A.02", "S2-B.03", "S2-C.04", "S2-C.05"):
        st.mark_done(sid, "PASS", "x")
    env.run_state, env.lock, env.swap = "False", "held", "OUTSTANDING (state swapped)"
    p = tmp / "plan.json"
    p.write_text(json.dumps({k: "x" for k in ls.REQUIRED_PLAN + ls.REQUIRED_S2} | {"stage_hashes": {}, "seed": 1,
                                                                    "fork": {"dll_sha": "1", "pdb_sha": "2"},
                                                                    "ship": {"dll": "d", "dll_sha": "3", "pdb": "p", "pdb_sha": "4"}}))
    before = (run / "state-s2.json").read_bytes()
    assert ls.main(["latitude", "--plan", str(p), "--sitting", "2", "--resume", "--dry-run", "--run-dir", str(run)], env=env) == 0
    out = capsys.readouterr().out
    assert "swap outstanding=True" in out
    assert out.count("SKIP: done in an earlier run") == 4
    assert "RE-LAUNCH" in out and ">>> OPERATOR (step S2-C.06)" in out
    assert (run / "state-s2.json").read_bytes() == before                  # nothing written
    assert not [c for c in env.calls if "swap-dll" in " ".join(c) or "install-session" in " ".join(c)]


# ------------------------------------------------------------------------------------------------ a tri-state console, WATCH, one block form

def test_a_silent_console_is_not_a_menu_and_not_a_left_map(world):
    """No answer is not an answer of "no map": the menu detector and Transition.note must not read silence as leaving the map."""
    s, env, *_ = world
    env.run_state = "True"
    s.flow = Flow(env, s.ack, env.say, poll=1.0)
    det = s.menu_detector()
    env.console_silent = True                  # the console never answered a map in this wait: silence alone is never the menu
    for _ in range(20):
        assert det() is None
    tr = ls.Transition(s.flow, exempt=False)
    tr.note(env.look())
    assert tr.silent == 1 and tr.left is False and tr.proof(None) == ["no game was up when asked"]


def test_the_menu_is_told_by_an_answer_of_no_map_twice_in_a_row(world):
    s, env, *_ = world
    env.run_state = "True"
    det = s.menu_detector()
    assert det() is None                        # a map is up
    env.obs_on = False                          # the console answers, no map
    assert det() is None
    got = det()
    assert "answers that no map is loaded" in got and got.endswith("[console]")


def test_silence_after_a_map_is_the_menu_only_as_a_labelled_inference(world):
    s, env, *_ = world
    env.run_state = "True"
    det = s.menu_detector()
    assert det() is None                        # the map is seen
    env.console_silent = True
    got = [det() for _ in range(s.SILENT_MENU_POLLS)]
    assert got[:-1] == [None] * (s.SILENT_MENU_POLLS - 1)
    assert "[inferred" in got[-1] and "stopped answering" in got[-1]


def test_a_watch_act_prints_no_operator_block_in_a_dry_run_and_a_live_run():
    from guided.runner import WATCH, AGENT, OPERATOR
    lines = []
    ran = []
    steps = [Step("S-1", "A", "wait", [Act(WATCH, "wait for the launch helper to finish", lambda c: ran.append(1) or "done"),
                                       Act(OPERATOR, "OPERATOR: Exit Game", lambda c: None, ("quit to the desktop",))])]
    Runner(steps, State(None), None, lines.append, dry_run=True).run()
    text = "\n".join(lines)
    assert "WATCH wait for the launch helper to finish" in text
    assert text.count(">>> OPERATOR (step S-1): Exit Game") == 1 and not ran
    lines.clear()
    Runner(steps[:1], State(None), None, lines.append).run()
    assert any(ln.endswith("WATCH wait for the launch helper to finish") for ln in lines) and ran == [1]
    assert not any(">>> OPERATOR" in ln for ln in lines)


def test_the_collect_step_waits_for_the_launch_helper_as_a_watch_act(world):
    s, *_ = world
    st = ph.collect_step(s, "S1-X.01", "X", "L1")
    kinds = [a.kind for a in st.acts]
    assert kinds == ["OPERATOR", "WATCH", "AGENT"]


def test_every_prompt_form_is_the_one_block(tmp_path):
    """No script prints a one-line `OPERATOR>` or `>>> OPERATOR:` prompt: prompts.operator_block is the only form."""
    import re
    root = pathlib.Path(ls.__file__).resolve().parent
    bad = []
    for f in list(root.rglob("*.py")):
        if "probe" in f.parts:
            continue
        for n, line in enumerate(f.read_text().splitlines(), 1):
            if re.search(r"OPERATOR>|OWNER>|>>> OWNER|OWNER_PREFIX|OPERATOR_PREFIX", line):
                bad.append(f"{f.name}:{n}")
    assert bad == []


def test_a_resume_of_a_run_folder_with_no_state_file_is_a_stop_before_anything_runs(world):
    """The check the removed go-ahead ledger used to make: `--resume` continues earlier work, it never starts a sitting in an empty folder."""
    plan_file, env, t = restore_world(world, swapped=False, installed=True)
    run = t / "rr-empty"
    env.calls.clear()
    rc = ls.main(["latitude", "--plan", str(plan_file), "--sitting", "1", "--resume", "--run-dir", str(run), "--poll", "1"], env=env, sleep=env.sleep)
    assert rc == report.EXIT_STOP and env.calls == [] and any("nothing to resume" in m for m in env.said)
    assert not (run / "state-s1.json").exists()


def test_silence_never_retires_the_carried_first_block_the_launch_keeps_waiting_for_an_answer(world):
    """games/Civ4/AGENTS.md § Operator-assisted tests: "no answer" never means "at the main menu", and silence never retires the first
    block (flow.py ``first_block``: only an ANSWER does). The launch loop breaks after 120 s of console silence
    (``elif st == "ok" or self.env.now() - up_since > 120: break``), and a carried announce is then retired ("game up; ... its prompt is
    retired") with nothing having answered. Here the game process runs, the console says nothing for 15 minutes, and the launch must neither
    return nor retire the block; the interrupt (the operator's Ctrl-C, here the fake clock at 900 s) ends it with the block still live."""
    s, env, *_ = world
    env.obs_on = False
    env.console_status = lambda: ("waiting", "")          # the game runs; the console never answers
    env.on_sleep = lambda: setattr(env, "run_state", "True")
    s.state.mark_done("S1-H.27b", "PASS", "earlier run")   # the announced step is carried: its block is the generic first block
    s.interrupted = lambda: env.clock > 900
    ask = Ask("S1-H.27b", "Main Menu -> Load Game -> wpg1-adapter-t1-r3, then wait", (), False)
    try:
        got = s.launch("L3", announce=ask)
    except Stop as e:
        assert e.code == 130, f"stopped for another reason than the interrupt: {e.message}"
        assert s.live.key == "S1-H.27b", "the first block was dropped while the console was silent"
        return
    retired = [m for m in env.said if "prompt is retired" in m]
    pytest.fail(f"the launch returned {got!r} at clock {env.clock:.0f} s with the console silent the whole time (live key {s.live.key!r}, "
                f"retired lines {retired}): silence retired the carried first block")


# ------------------------------------------------------------------------------------------------ `session ack` is told what a block takes

def test_the_restore_block_marks_the_ack_state_waiting_over_a_leftover_detected_state(world):
    # reviewer finding 1: a block opened with live.show and answered with ack.wait never marked ack-state.json
    plan_file, env, t = restore_world(world, swapped=True, installed=True)
    ch = AckChannel(t / "rr")
    ch.mark("detected", "S9", text="left over from an earlier step")   # a live writer (this process): the reply would claim NOT NEEDED
    seen: list[dict] = []

    def operator():
        rec = ch.read_mark()
        if rec and rec["state"] == "waiting" and not seen:
            seen.append(rec)
        ch.post("ok")
    env.on_sleep = operator
    assert run_restore(plan_file, env, t) in (0, 3)
    assert seen and seen[0]["accepts_ack"] is True and seen[0]["step"] == "restore"


def test_the_switch_block_marks_the_ack_state_waiting_over_a_leftover_idle_state(world):
    s, env, _p, _t = world
    env.enw = "False"
    s.ack.mark("idle", "S9")
    seen: list[dict] = []

    def operator_acts():
        rec = s.ack.read_mark()
        if env.enw == "False" and rec and rec["state"] == "waiting":
            seen.append(rec)
            env.enw = "True"
            s.ack.post("done")
    env.on_sleep = operator_acts
    assert "on" in s.ensure_switch()
    assert seen and seen[0]["accepts_ack"] is True and seen[0]["step"] == "switch"
    assert s.ack.read_mark()["state"] == "idle"   # the block is confirmed: nothing is open now


# ------------------------------------------------------------------------------------------------ the turn wait (owner, 2026-12-16)

def _stuck_turn(env):
    """The game takes the autoplay request but never advances the turn."""
    real = env.request

    def request(code, write=False, timeout=30.0, no_budget=False):
        if "setAIAutoPlay" in code:
            env.requests.append({"code": code, "write": write})
            return 0, "autoplay=1\n", ""
        return real(code, write, timeout, no_budget)
    env.request = request


def test_the_turn_wait_stops_at_once_when_the_autoplay_was_not_set(world):
    s, env, *_ = world
    s.flow = Flow(env, s.ack, env.say, poll=1.0)
    env.run_state = "True"
    env.autoplay_reply = 0
    t0 = env.clock
    with pytest.raises(Stop) as e:
        s.flow.play_turns(1)
    assert "autoplay was not set" in e.value.message and "autoplay=0" in e.value.message
    assert env.clock == t0 and env.turn == 1      # not one poll was waited (the fake advanced its turn by itself; the point is no wait)
    env.autoplay_reply = 1
    real = env.request
    env.request = lambda code, write=False, timeout=30.0, no_budget=False: (0, "", "") if "setAIAutoPlay" in code else real(code, write, timeout, no_budget)
    with pytest.raises(Stop) as e:
        s.flow.play_turns(1)
    assert "no autoplay line" in e.value.message and env.clock == t0


def test_the_turn_wait_stops_at_once_when_the_game_ended_during_the_turn(world):
    """Fails without the per-poll check: the old wait polled a dead game for 300 s."""
    s, env, *_ = world
    s.flow = Flow(env, s.ack, env.say, poll=1.0)
    env.run_state = "True"
    _stuck_turn(env)
    env.session_end = lambda: ("unclean", "loader.log has no `ledger: clean-exit marked=1` line; the crash ledger holds 1 non-zero slot(s)")
    ticks = []

    def on_sleep():
        ticks.append(1)
        if len(ticks) == 3:
            env.run_state = "False"      # the game dies on the third poll
    env.on_sleep = on_sleep
    t0 = env.clock
    with pytest.raises(Stop) as e:
        s.flow.play_turns(1)
    assert e.value.message.startswith("the game ended during the turn (unclean exit")
    assert "crash ledger" in e.value.message and "--cleanup" in e.value.next_line
    assert env.clock - t0 <= 4.0, env.clock - t0      # a few polls, not 300 s


def test_the_turn_wait_names_an_unclassified_exit_and_a_clean_one_truthfully(world):
    s, env, *_ = world
    s.flow = Flow(env, s.ack, env.say, poll=1.0)
    env.run_state = "True"
    _stuck_turn(env)
    env.run_state = "True"
    env.on_sleep = lambda: setattr(env, "run_state", "False")
    with pytest.raises(Stop) as e:
        s.flow.play_turns(1)
    assert "the game ended during the turn (exit not classified)" == e.value.message      # the fake has no session_end: nothing is guessed
    env.run_state = "True"
    env.session_end = lambda: ("clean", "x")
    with pytest.raises(Stop) as e:
        s.flow.play_turns(1)
    assert "(clean exit: x)" in e.value.message


def test_the_turn_wait_is_bounded_per_turn_and_scales_with_n(world):
    s, env, *_ = world
    s.flow = Flow(env, s.ack, env.say, poll=3.0)
    env.run_state = "True"
    assert s.flow.turn_wait == 60.0
    _stuck_turn(env)
    t0 = env.clock
    with pytest.raises(Stop) as e:
        s.flow.play_turns(1)
    assert "within 60 s" in e.value.message and 60.0 <= env.clock - t0 <= 66.0
    t0 = env.clock
    with pytest.raises(Stop) as e:
        s.flow.play_turns(2)
    assert "within 120 s" in e.value.message and 120.0 <= env.clock - t0 <= 126.0


def test_a_save_wait_and_a_regeneration_wait_stop_when_the_game_ended(world):
    s, env, *_ = world
    s.flow = Flow(env, s.ack, env.say, poll=1.0)
    env.run_state = "True"
    real = env.request

    def request(code, write=False, timeout=30.0, no_budget=False):
        if "saveGame" in code:
            return 0, "saved\n", ""          # the file never appears
        if "regenerateMap" in code:
            env.obs_on = False               # the game stops answering
            return 0, "result=True\n", ""
        return real(code, write, timeout, no_budget)
    env.request = request
    env.on_sleep = lambda: setattr(env, "run_state", "False")
    t0 = env.clock
    with pytest.raises(Stop) as e:
        s.flow.create_save("civgp-gone")
    assert "the game ended during the save" in e.value.message and env.clock - t0 < 5
    env.run_state, env.turn, env.obs_on = "True", 0, True
    env.on_sleep = None
    s.flow.fingerprint = lambda: Fingerprint(8, 6, 0, "SpaceStrip", "d") if env.obs_on else None
    env.on_sleep = lambda: setattr(env, "run_state", "False")
    t0 = env.clock
    with pytest.raises(Stop) as e:
        s.flow.regenerate()
    assert "the game ended during the map regeneration" in e.value.message and env.clock - t0 < 5


def test_the_run3_timeline_stops_at_the_crash_not_after_the_bound(world):
    """Run 3 (civgp-m0-20261216c): the autoplay request at 14:18:25, the crash at 14:18:29 (a MiniDump appears), the process lingers, launch-hold's
    `unclean` at 14:19:16 (t = 51 s). The old wait ran 300 s to 14:23:46. Both signals are exercised."""
    s, env, *_ = world
    s.flow = Flow(env, s.ack, env.say, poll=3.0)
    env.run_state = "True"
    _stuck_turn(env)
    start = env.clock
    dump = ("/g/MiniDump-v45.BETA.8901-20261116-141829.dmp", 1.0, 65488)
    env.new_minidumps = lambda: [dump] if env.clock - start >= 4 else []        # the dump is written 4 s after the request
    env.session_end = lambda: ("unclean", "civ4ml-version.log has no `ledger: clean-exit marked=1` line; the crash ledger holds 1 non-zero slot(s)")
    with pytest.raises(Stop) as e:
        s.flow.play_turns(1)
    assert e.value.message.startswith("the game ended during the turn (unclean exit")
    assert "MiniDump-v45.BETA.8901-20261116-141829.dmp" in e.value.message and "65488 bytes" in e.value.message
    assert env.clock - start <= 9, env.clock - start      # the dump is seen within two polls of the crash
    # without a dump (a crash the game did not dump): the process ends at 14:19:16, t = 51 s; the STOP comes then, not at 300 s
    env.new_minidumps = lambda: []
    env.run_state = "True"
    start = env.clock
    env.on_sleep = lambda: setattr(env, "run_state", "False") if env.clock - start >= 51 else None
    with pytest.raises(Stop) as e:
        s.flow.play_turns(1)
    assert "(unclean exit: civ4ml-version.log" in e.value.message and "the game ended during the turn" in e.value.message
    assert 51 <= env.clock - start <= 55, env.clock - start


def test_new_minidumps_lists_only_this_launchs_dumps_and_leaves_them(tmp_path):
    import os
    import time as _t
    from guided.game import RealEnv
    gd = tmp_path / "game"
    gd.mkdir()
    old, new = gd / "MiniDump-old.dmp", gd / "MiniDump-new.dmp"
    old.write_bytes(b"a")
    os.utime(old, (1000.0, 1000.0))
    new.write_bytes(b"bbb")
    env = RealEnv(None, gd, tmp_path / "cap", launch_epoch=_t.time() - 5)
    got = env.new_minidumps()
    assert [(pathlib.Path(p).name, sz) for p, _m, sz in got] == [("MiniDump-new.dmp", 3)]
    assert old.exists() and new.exists()

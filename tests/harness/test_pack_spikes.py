"""The guided pack-spikes script over fakes: no game, no command, no real folder. Placement and removal through the ledger, the
reading of the `[cmlspike]` lines, the dry run, a whole run of each section against a scripted fake game (blocks, ini keys,
answers with their labels, the results file), the cleanup that always runs, a resume, and the rule that nothing signals the game."""

from __future__ import annotations

import hashlib
import json
import types
import os
import pathlib
import re

import capture
import pack_results as pr
import pack_spikes as psp
import recovery
import pack_stubs as ps
import pytest
from fake_proc import standing_of
from guided import game as gmod
from guided import report
from guided.prompts import AckChannel
from guided.runner import Runner, State, Stop

import run_record as rr

def boot(tag_lines: list[str]) -> str:
    return "".join(f"[cmlspike] {t} t={i}\n" for i, t in enumerate(tag_lines))


class Layouts:
    """Throwaway game folders: every folder a stub or a save goes in."""

    def __init__(self, tmp: pathlib.Path):
        self.tmp = tmp
        self.steam, self.gog = tmp / "steam", tmp / "gog"
        for root in (self.steam, self.gog):
            for sub in ("PublicMaps", "Warlords/PublicMaps", "Beyond the Sword/PublicMaps"):
                (root / sub).mkdir(parents=True)
        self.sdocs, self.gdocs = tmp / "sdocs", tmp / "gdocs"
        for d in (self.sdocs, self.gdocs):
            (d / "PublicMaps").mkdir(parents=True)
            (d / "Logs").mkdir()
        (self.sdocs / "Saves" / "single").mkdir(parents=True)
        (self.sdocs / "CivilizationIV.ini").write_text("[CONFIG]\nHidePythonExceptions = 0\n")
        (self.gdocs / "CivilizationIV.ini").write_text("[CONFIG]\nHidePythonExceptions = 0\n")
        self.c2c = tmp / "c2c"
        (self.c2c / "PrivateMaps").mkdir(parents=True)
        self.layout = ps.Layout(self.steam, self.sdocs, self.gog, self.gdocs, self.c2c)

    def files(self) -> list[str]:
        """Every file under a game folder (the sources and the run folders excluded)."""
        out = []
        for root in (self.steam, self.gog, self.c2c, self.sdocs / "PublicMaps", self.gdocs / "PublicMaps", self.sdocs / "Saves"):
            out += sorted(str(p) for p in root.rglob("*") if p.is_file())
        return out


STATUS = ("game running: {run}\nrun lock: {lock}\nmod-DLL swap: none outstanding\nENABLE: True\n"
          "ENABLE_WRITE: True\n")


class World:
    """A fake game and system: the clock, `civ4-test status`, the game's logs and windows, and an operator who acts on the blocks."""

    def __init__(self, lay: Layouts, run_dir: pathlib.Path):
        self.lay, self.run_dir = lay, run_dir
        self.clock = 0.0
        self.running = False
        self.standing = None                   # an `own_game.Standing` that says otherwise than "the run's own while it runs"
        self.pid_now: int | None = None
        self.next_pid = 100
        self.pydbg = ""
        self.loader = ""
        self.pyerr = ""
        self.shot_times: dict[str, float] = {}
        self.said: list[str] = []
        self.popen_calls: list[list[str]] = []
        self.shots: list[str] = []
        self.wins: dict[str, str] = {}
        self.profile: list[str] | None = None   # the SPEC of the run's test profile in place (`civ4-test profile apply`), None: no run
        self.profile_calls: list[list[str]] = []
        self.apply_rc = 0
        self.console = gmod.Look(gmod.Sight.NO_ANSWER)
        self.launch_epoch = 0.0
        self.game_dir = lay.tmp / "exe"
        self.targets: list[str] = []
        self.boot_lines: dict[str, str] = {}   # launch name (its run folder) -> the PythonDbg text at the start
        self.helper_rc: int | None = None      # a launch_hold that exits with this code before any game
        self.hooks: list = []                  # (head, action, done): act once when a block with `head` was printed
        self.ended_runs: set[str] = set()      # run folders whose profile run `profile restore` ended
        self.exit_helper_after_game = True
        self.hold_code: int | None = 0         # the exit code the launch_hold records in the run folder as its last act (None: it records none)
        self.sleeps = 0
        self.map_digest = 4242                 # what the fingerprint reads from the (fake) map
        self.hook_text = "opt=0\nnopt=2\nlat0=-30\nlat3=0\nlat5=30\n"   # what the console answers to the hook read (the hidden option and three latitudes)
        self.cap_dir: pathlib.Path | None = None   # where `capture` writes (the run sets it: `env.cap_dir`)
        self.screen = "the loading screen"         # what a capture shows
        self.capture_rc = 0

    # ---- Env
    def say(self, text): self.said.append(text)
    def now(self): return self.clock

    def sleep(self, s):
        self.clock += s
        self.sleeps += 1
        assert self.sleeps < 20000, "the script is stuck waiting"
        text = "\n".join(self.said)
        for h in self.hooks:
            if not h[2] and h[0] in text:
                h[2] = True
                h[1](self)

    def on(self, head: str, action) -> None:
        self.hooks.append([head, action, False])

    def game_running(self): return self.running
    def game_standing(self, run_dir): return self.standing or standing_of(self.running)

    def run(self, argv):
        if len(argv) == 2 and argv[1] == "status":
            return 0, STATUS.format(run=self.running, lock="none" if self.profile is None else "held")
        if argv[1:2] == ["profile"]:
            self.profile_calls.append(argv[2:])
            rd = pathlib.Path(argv[argv.index("--run-dir") + 1])
            if argv[2] == "apply":
                if self.apply_rc:
                    return self.apply_rc, "STOP: profile apply refused\n"
                if str(rd) in self.ended_runs:   # profile_run.check_lock_is_ours: a restored run's folder never applies again
                    return 3, (f"STOP: the run lock {rd}/run.lock is not run {rd.name}'s: the run has ended (or its lock was lost); "
                               "a new run needs a new run folder\n")
                self.profile = argv[argv.index("--run-dir") + 2:]
                rd.mkdir(parents=True, exist_ok=True)
                (rd / "run.json").write_text("{}")
                return 0, "applied\n"
            if argv[2] == "status":
                return (0, "in place\n") if self.profile is not None else (4, "no run\n")
            if argv[2] == "restore":
                self.profile = None   # the real restore keeps run.json as the record of the ended run
                self.ended_runs.add(str(rd))
                return 0, "restored\n"
        return 0, ""

    def popen(self, argv):
        self.popen_calls.append(argv)
        env = self
        rd = argv[argv.index("--run-dir") + 1]
        # every launch of a pack run shares the run folder (its profile run): the launch is the one the run's state opened last
        name = json.loads((pathlib.Path(rd) / "state.json").read_text())["data"]["open_launch"]
        if self.helper_rc is None:
            self.running = True
            self.pid_now = self.next_pid
            self.next_pid += 1
            self.pydbg = self.boot_lines.get(name, "")
            self.loader = "loader log line\n"
            self.console = gmod.Look(gmod.Sight.NO_ANSWER)   # a new process: the console answers only once a game is loaded
            pathlib.Path(rd).mkdir(parents=True, exist_ok=True)
            (pathlib.Path(rd) / "launch_hold.log").write_text("ok\n")
            rr.begin_launch(pathlib.Path(rd), os.getpid(), 1.0)

        class P:
            def poll(self_):
                if env.helper_rc is not None:
                    return env.helper_rc
                return None if env.running else 0
        return P()

    def look(self, plots=None): return self.console
    def observe(self, plots=None): return self.console.obs

    def request(self, code, write=False, timeout=30.0, no_budget=False):
        if "saveGame" in code:
            m = re.search(r"p = '(.*)'", code)
            name = m.group(1).replace("\\\\", "\\").split("\\")[-1]
            self.save_file(name).write_bytes(b"SAVE" * 100)
            return 0, "saved\n", ""
        if "getCustomMapOption" in code:
            return 0, self.hook_text, ""
        if "fp=" in code:
            return 0, f"fp={self.map_digest}\n", ""
        return 0, "", ""

    def save_file(self, name):
        return self.lay.sdocs / "Saves" / "single" / name

    def save_target(self, name, folder="single"):
        return self.lay.sdocs / "Saves" / folder / (name + ".CivBeyondSwordSave"), "C:\\Saves\\" + name + ".CivBeyondSwordSave"

    def console_status(self): return "ok", ""
    def pydbg_text(self): return self.pydbg
    def pyerr_text(self): return self.pyerr
    def log_text(self): return self.loader
    def capture(self, name):
        """`spike capture --name NAME`: the real tool's name rule (`capture.NAME_RULE`; anything else is exit 2 before any grab), then a
        picture of what the fake screen shows (`screen`) in `cap_dir` when the run set one; `capture_rc` makes the grab itself fail."""
        if not capture.NAME_RULE.fullmatch(name):
            return capture.EXIT_USAGE
        if self.capture_rc:
            return self.capture_rc
        self.shots.append(name)
        self.shot_times[name] = self.clock
        if self.cap_dir is not None:
            pathlib.Path(self.cap_dir).mkdir(parents=True, exist_ok=True)
            (pathlib.Path(self.cap_dir) / f"{name}.png").write_bytes(f"picture of: {self.screen}".encode())
        return 0
    def pid(self): return self.pid_now
    def mark_launch(self): self.launch_epoch = self.clock
    def use(self, target): self.targets.append(target)
    def docs_logs_dir(self): return (self.lay.gdocs if self.targets and self.targets[-1] == "gog" else self.lay.sdocs) / "Logs"

    def windows(self):
        return [f'{i} "{t}": ("x" "y")  800x600+0+0  +0+0' for i, t in self.wins.items()]

    # ---- the operator's actions
    def add(self, *lines: str) -> None:
        self.pydbg += "".join(f"[cmlspike] {ln} t={self.clock}\n" for ln in lines)

    def exit_game(self) -> None:
        """The game ends and its log is complete on disk (the in-game log may lag; the file of a finished game does not)."""
        self.running = False
        self.pid_now = None
        if self.hold_code is not None:
            rr.record_hold_exit(self.run_dir, self.hold_code)
        docs = self.lay.gdocs if self.targets and self.targets[-1] == "gog" else self.lay.sdocs
        (docs / "Logs" / "PythonDbg.log").write_text(self.pydbg)


def make_args(tmp, *extra: str) -> list[str]:
    return ["--spikes-dir", str(tmp / "spikes"), "--ack-dir", str(tmp / "run"), "--poll", "0.1", "--shot-delay", "0", "--settle", "0", "--idle-wait", "1",
            "--ready-wait", "0", "--run-dir", str(tmp / "run"), *extra]


@pytest.fixture
def lay(tmp_path):
    return Layouts(tmp_path)


@pytest.fixture
def world(lay, tmp_path):
    return World(lay, tmp_path / "run")


def run_main(world, lay, tmp, *extra, resume=False):
    args = make_args(tmp, *extra) + (["--resume"] if resume else [])
    return psp.main(args, env=world, layout=lay.layout)


def results(tmp) -> dict:
    return {a["id"]: a for a in json.loads((tmp / "run" / "results.json").read_text())["answers"]}


def ack_list(world, step: str, add=(), first=None, text: str = "done") -> None:
    """An ack-driven list step: the operator acks the open list, then acks again after scrolling (the script cannot see this screen)."""
    def one(w):
        for ln in add:
            w.add(ln)
        if first is not None:
            first(w)
        AckChannel(w.run_dir).post(text)
    world.on(f"(step {step}): ", one)
    world.on(f"(step {step}): Scroll", lambda w: AckChannel(w.run_dir).post("done"))
    world.on(f"(step {step}): Page", lambda w: AckChannel(w.run_dir).post("end"))


def d_acks(world, add=("after-raise-bts getDescription civ4ml=no",), first=None, popup="no", raise_entry="raise: absent after: listed") -> None:
    world.on("(step D0b): ", lambda w: AckChannel(w.run_dir).post(popup))
    world.on("(step D0c): ", lambda w: AckChannel(w.run_dir).post("done"))
    ack_list(world, "D1", add=add, first=first)
    world.on("(step D1b): ", lambda w: AckChannel(w.run_dir).post(raise_entry))


def exit_on(world, head: str) -> None:
    world.on(head, lambda w: w.exit_game())


# ------------------------------------------------------------------------------------------------ the files

def test_a_stub_is_the_template_with_its_tag_and_mode():
    b = ps.stub_bytes("order-user", "order")
    assert b'TAG = "order-user"' in b and b'MODE = "order"' in b and b"@TAG@" not in b


def test_place_writes_the_ledger_first_then_each_file_and_remove_is_hash_checked(lay, tmp_path):
    pl = ps.Placement(tmp_path / "ledger.json", lambda: False)
    items = ps.stub_items(ps.load_stubs(lay.layout, True)) + ps.stub_items(ps.list_stubs(lay.layout))[:1]
    done = pl.place("steam-load", items)
    assert len(done) == 3 and all(it.dest.is_file() for it in items)
    led = json.loads((tmp_path / "ledger.json").read_text())
    assert [e["state"] for e in led["entries"]] == ["placed"] * 3
    assert led["entries"][0]["sha256"] == hashlib.sha256(items[0].dest.read_bytes()).hexdigest()
    pyc = items[0].dest.with_suffix(".pyc")
    pyc.write_bytes(b"compiled")                      # the game compiled the stub
    items[1].dest.write_bytes(b"someone changed it")  # not ours any more
    bad, lines = pl.remove()
    assert bad == 1 and any("NOT REMOVED (hash differs" in ln for ln in lines)
    assert not items[0].dest.exists() and not pyc.exists() and items[1].dest.exists() and not items[2].dest.exists()


def test_the_ledger_is_written_before_the_file_it_describes(lay, tmp_path, monkeypatch):
    pl = ps.Placement(tmp_path / "ledger.json", lambda: False)
    items = ps.stub_items(ps.load_stubs(lay.layout, True))
    real_open, seen = os.open, []

    def spy(path, flags, mode=0o777):
        if str(path) == str(items[0].dest):
            seen.append(json.loads((tmp_path / "ledger.json").read_text())["entries"][-1])
        return real_open(path, flags, mode)
    monkeypatch.setattr(os, "open", spy)
    pl.place("x", items)
    assert seen and seen[0]["state"] == "creating" and seen[0]["path"] == str(items[0].dest)


def test_place_and_remove_refuse_while_a_game_runs_or_a_file_is_in_the_way(lay, tmp_path):
    items = ps.stub_items(ps.load_stubs(lay.layout, True))
    with pytest.raises(ps.PlacementStop, match="game is running"):
        ps.Placement(tmp_path / "l.json", lambda: True).place("x", items)
    items[0].dest.write_text("in the way")
    with pytest.raises(ps.PlacementStop, match="exists"):
        ps.Placement(tmp_path / "l.json", lambda: False).place("x", items)
    assert items[0].dest.read_text() == "in the way" and not items[1].dest.exists()   # nothing placed, nothing overwritten
    pl = ps.Placement(tmp_path / "l2.json", lambda: False)
    items[0].dest.unlink()
    pl.place("x", items)
    pl.running = lambda: True
    with pytest.raises(ps.PlacementStop, match="game is running"):
        pl.remove()
    assert all(it.dest.exists() for it in items)


# ------------------------------------------------------------------------------------------------ reading the log

SAMPLE = """noise
[cmlspike] order-bts import name='x' file='f' cwd='C:\\\\Games\\\\Civ4' civ4-nothing t=1
[cmlspike] clash-bts import name='cmlspike_clash' file='f' cwd='/x' civ4ml=no(x) t=2
[cmlspike] clash-user import name='cmlspike_clash' file='f' cwd='/x' civ4ml=no(x) t=3
[cmlspike] gog-order-base import name='n' file='f' cwd='Z:\\\\data\\\\Civ4' civ4ml=no(x) t=4
[cmlspike] order-bts getDescription civ4ml=yes target=c2c t=5
[cmlspike] clash-bts getDescription civ4ml=no(x) t=6
[cmlspike] order-bts getDescription civ4ml=yes target=c2c t=7
[cmlspike] hidden-bts getNumCustomMapOptions civ4ml=no t=8
[cmlspike] hidden-bts getNumHiddenCustomMapOptions t=9
[cmlspike] hidden-bts getCustomMapOptionName [0] t=10
[cmlspike] hidden-bts getCustomMapOptionName [1] t=11
[cmlspike] loadlog-c2c call getWrapX args=() t=12
"""


def test_the_cmlspike_lines_are_read_in_order():
    ls = pr.parse(SAMPLE)
    assert [x.tag for x in ls][:2] == ["order-bts", "clash-bts"] and ls[0].event == "import"
    assert pr.listed(ls) == ["order-bts", "clash-bts"] and pr.imported(ls)[0] == "order-bts"
    assert pr.clash_winner(ls, "clash-") == "clash-bts" and pr.clash_winner(ls, "gog-clash-") is None
    assert pr.civ4ml_of(pr.first_description(ls)) == "yes target=c2c"
    assert pr.option_indexes(ls, "hidden-bts") == [0, 1]
    assert pr.cwd_of(ls, "gog-order-") == "Z:\\data\\Civ4"
    assert pr.import_counts(ls)["clash-bts"] == 1 and pr.parse(None) == []
    assert pr.calls(ls, "loadlog-c2c") == ["call getWrapX args=()"]


def test_results_are_written_after_every_answer_with_a_label_and_a_resumed_one_replaces(tmp_path):
    r = pr.Results(tmp_path / "r", "run1")
    r.add("A1.order", "A", "q", "a, b", "log", "ev")
    r.add("A1.order", "A", "q", "c", "log", "ev2")
    assert json.loads((tmp_path / "r" / "results.json").read_text())["answers"][0]["answer"] == "c"
    assert "[log]" in (tmp_path / "r" / "results.md").read_text()
    with pytest.raises(ValueError):
        r.add("x", "A", "q", "a", "certain")
    assert pr.Results(tmp_path / "r").items["A1.order"].answer == "c"


# ------------------------------------------------------------------------------------------------ the dry run

def test_dry_run_prints_every_block_and_file_action_and_touches_nothing(lay, tmp_path, capsys):
    rc = psp.main(["--dry-run", "--stock", "--ack-dir", str(tmp_path / "run"), "--spikes-dir", str(tmp_path / "spikes")], layout=lay.layout)
    out = capsys.readouterr().out
    assert rc == 0 and lay.files() == [] and not (tmp_path / "spikes").exists()
    assert out.index("== phase C") < out.index("== phase A") < out.index("== phase D") and "== phase B" not in out  # C first; B alone
    assert psp.main(["--dry-run", "--only", "B", "--ack-dir", str(tmp_path / "run"), "--spikes-dir", str(tmp_path / "spikes")],
                    layout=lay.layout) == 0
    out += capsys.readouterr().out
    assert lay.files() == [] and not (tmp_path / "spikes").exists()
    for sec in "ABCD":
        assert f"== file actions, section {sec}" in out and f"{sec}.place" in out and f"{sec}.remove" in out
    heads = re.findall(r">>> OPERATOR \(step ([^)]+)\)", out)
    for want in ("A1", "A2", "A5", "A5b", "A4a", "A4b", "B1", "C-c2c-make.new", "C-c2c-control.load", "C-c2c-missing.load", "C-stock-make.new",
                 "C-stock-control.load", "C-stock-missing.load", "D1", "D0i", "D1b", "C-c2c-make.screens", "C-stock-make.screens", "C-stock-control.exit", "D-raise.exit"):
        assert want in heads, want
    # a launch on the loader ends through the automation module (the Exit Game block is its fallback); the launches that run without the loader
    # (A-unmodded, B-gog, C-stock-*, D-raise: the stock game, which the module cannot be in) keep the OPERATOR block
    assert "C-c2c-control.exit" not in heads and "A-c2c.exit" not in heads and out.count("end the game through the automation module's `quit`") == 4
    assert {"A-unmodded.exit", "B-gog.exit", "C-stock-missing.exit"} <= set(heads)
    assert "place stub loadlog-c2c" in out and "place stub hidden-bts (hidden)" in out and "place save" not in out   # no save is ever made by the script's hands
    assert "World Size: the smallest in the list" in out and "cmlspike loadlog-c2c" in out and "cmlspike-stock-loadlog" in out
    assert "--ini-set CONFIG.HidePythonExceptions=0" in out and out.count("--ini-set CONFIG.HidePythonExceptions=1") >= 6
    assert "--target gog" in out and "civ4-test session ack --run-dir" in out
    assert "hook_step" not in out and "C-c2c-make.hook" in out and "C-c2c-missing.hook" in out and "choose `value 0`" in out


def test_only_selects_sections_in_the_order_given(lay, tmp_path, capsys):
    psp.main(["--dry-run", "--only", "D,C", "--spikes-dir", str(tmp_path / "s")], layout=lay.layout)
    out = capsys.readouterr().out
    assert out.index("== phase D") < out.index("== phase C") and "== phase A" not in out and "C-stock" not in out
    assert psp.main(["--only", "E", "--dry-run", "--spikes-dir", str(tmp_path)], layout=lay.layout) == 2


def test_the_default_section_order_is_c_first_and_section_b_runs_alone(lay, tmp_path, capsys):
    """Section B targets the GOG copy (its own store, so its own profile run): it is never combined with the Steam sections."""
    assert psp.DEFAULT_ORDER == ("C", "A", "D")
    assert psp.main(["--dry-run", "--only", "B,C", "--spikes-dir", str(tmp_path)], layout=lay.layout) == 2
    assert "B" in capsys.readouterr().err


# ------------------------------------------------------------------------------------------------ whole runs

def ini_args(world) -> list[list[str]]:
    return [[a for i, a in enumerate(c) if c[i - 1] == "--ini-set"] for c in world.popen_calls]


def test_section_a_reads_the_list_the_hidden_options_and_a_load_a_mod_that_stays_in_place(lay, world, tmp_path):
    boot_a = ("order-bts import name='n' file='f' cwd='/x' civ4ml=no t=1", "clash-bts import name='n' file='f' cwd='/x' civ4ml=no t=2",
              "clash-user import name='n' file='f' cwd='/x' civ4ml=no t=3")
    world.boot_lines = {"A-unmodded": boot(list(boot_a)), "A-c2c": boot(list(boot_a))}
    ack_list(world, "A1")
    world.on("(step A2)", lambda w: w.add("hidden-bts getNumCustomMapOptions civ4ml=no", "hidden-bts getNumHiddenCustomMapOptions",
                                         "hidden-bts getCustomMapOptionName [0]", "hidden-bts getCustomMapOptionName [1]"))
    world.on("(step A5)", lambda w: AckChannel(w.run_dir).post("done"))      # nothing observable happens: the operator says so
    exit_on(world, "(step A-unmodded.exit)")
    ack_list(world, "A4a", add=("order-c2cpriv getDescription civ4ml=yes target=c2c", "clash-c2cpriv getDescription civ4ml=yes"))
    world.on("(step A4b)", lambda w: w.add("hidden-c2cpriv getNumHiddenCustomMapOptions", "hidden-c2cpriv getCustomMapOptionName [0]"))
    exit_on(world, "(step A-c2c.exit)")
    assert run_main(world, lay, tmp_path, "--only", "A") == 0, "\n".join(world.said[-20:])
    r = results(tmp_path)
    assert r["A1.import-order"]["answer"] == "order-bts, clash-bts, clash-user" and r["A1.import-order"]["label"] == "log"
    assert r["A1.order"]["label"] == "screenshot" and "screenshots A1, A1-scrolled and A1-late" in r["A1.order"]["answer"] and r["A1.order"]["evidence"]
    assert {"A-unmodded-A1", "A-unmodded-A1-scrolled", "A-unmodded-A1-late"} <= set(world.shots), world.shots   # at once, scrolled, and a late one
    # the engine never logs getDescription here: "was order-user asked" is NOT established, so it is a gap, never "no [log, after exit]"
    assert r["A1.order-user"]["label"] == "gap" and "not established" in r["A1.order-user"]["answer"]
    assert r["A1.desc-calls"]["label"] == "log, after exit" and r["A1.desc-calls"]["answer"].startswith("no getDescription line")
    assert r["A1.clash-winner"]["answer"] == "clash-bts" and r["A1.clash-winner"]["label"] == "log" and "A1.first-description" not in r
    assert r["A2.option-names-asked"]["answer"] == "[0, 1]" and r["A2.hidden-count-asked"]["answer"] == "yes"
    assert r["A5.load-a-mod"]["label"] == "inferred" and "stayed in place" in r["A5.load-a-mod"]["answer"]
    assert not any(k.startswith("A5b.") for k in r)   # the second list is skipped: nothing changed
    assert r["A4.order-c2cpriv"]["answer"] == "yes" and r["A4.order-c2cpriv"]["label"] == "log" and r["A4b.calls"]["answer"] == "getCustomMapOptionName, getNumHiddenCustomMapOptions"
    assert lay.files() == []
    assert world.popen_calls[0].count("--no-mod") == 1 and "--no-mod" not in world.popen_calls[1]


def test_load_a_mod_that_restarts_the_game_is_seen_from_the_process_without_a_question(lay, world, tmp_path):
    def restart(w):
        w.pid_now = 777
        w.pydbg = boot(["order-bts import name='n' file='f' cwd='/x' civ4ml=no"])
    world.boot_lines = {"A-unmodded": boot(["order-bts import name='n' file='f' cwd='/x' civ4ml=no"]), "A-c2c": ""}
    ack_list(world, "A1")
    world.on("(step A2)", lambda w: w.add("hidden-bts getNumHiddenCustomMapOptions"))
    world.on("(step A5)", restart)
    ack_list(world, "A5b")
    exit_on(world, "(step A-unmodded.exit)")
    ack_list(world, "A4a")
    world.on("(step A4b)", lambda w: w.add("hidden-c2cpriv getNumHiddenCustomMapOptions"))
    exit_on(world, "(step A-c2c.exit)")
    assert run_main(world, lay, tmp_path, "--only", "A") == 0
    r = results(tmp_path)
    assert r["A5.load-a-mod"]["label"] == "process" and "pid 100 to 777" in r["A5.load-a-mod"]["answer"]
    assert "A5b.order" in r and not any(k == "A5.operator" for k in r)   # nobody was asked "did it restart"


def test_section_b_targets_gog_with_logging_on_and_reads_the_working_directory(lay, world, tmp_path):
    world.boot_lines = {"B-gog": boot(["gog-order-base import name='n' file='f' cwd='Z:\\\\data\\\\Civ4' civ4ml=no(x)",
                                       "gog-clash-warlords import name='n' file='f' cwd='Z:\\\\data' civ4ml=no(x)"])}
    ack_list(world, "B1")
    exit_on(world, "(step B-gog.exit)")
    assert run_main(world, lay, tmp_path, "--only", "B") == 0
    r = results(tmp_path)
    assert r["B2.cwd"]["answer"] == "Z:\\data\\Civ4" and r["B2.clash-winner"]["answer"] == "gog-clash-warlords"
    call = world.popen_calls[0]
    assert "DEBUG.LoggingEnabled=1" in call and "CONFIG.HidePythonExceptions=1" in call
    apply = next(c for c in world.profile_calls if c[0] == "apply")
    assert apply[apply.index("--target") + 1] == "gog"                 # the GOG copy is the run's target: civ4ml-manager --store heroic
    assert world.targets and set(world.targets) == {"gog"} and lay.files() == []


def test_section_d_turns_the_popup_on_and_records_windows_and_the_list(lay, world, tmp_path):
    world.boot_lines = {"D-raise": boot(["raise-bts raising at import now"])}
    world.wins = {"0x1": "Civ4"}

    world.pyerr = "Traceback (most recent call last):\nRuntimeError: cmlspike deliberate import failure\nFailed to load python module cmlspike_a_raise_bts.\n"
    d_acks(world, first=lambda w: w.wins.update({"0x2": "Python Error"}), popup="yes the popup said: RuntimeError")
    exit_on(world, "(step D-raise.exit)")
    assert run_main(world, lay, tmp_path, "--only", "D") == 0
    r = results(tmp_path)
    call = world.popen_calls[0]
    assert "CONFIG.HidePythonExceptions=0" in call and "CONFIG.HidePythonExceptions=1" not in call and "DEBUG.LoggingEnabled=1" in call
    assert r["D0.raise-import-logged"]["answer"] == "yes" and r["D0.raise-import-logged"]["label"] == "log"
    assert r["D0.raise-traceback"]["label"] == "log" and "deliberate import failure" in r["D0.raise-traceback"]["answer"]
    assert r["D0.popup"]["label"] == "operator" and r["D0.popup"]["answer"].startswith("yes")
    assert "Civ4" in r["D0.windows-at-start"]["answer"]
    assert r["D1.after-raise-present"]["answer"] == "yes" and r["D1.raise-absent"]["answer"].startswith("yes")
    assert r["D1b.raise-entry"]["answer"] == "absent" and r["D1b.after-entry"]["answer"] == "listed" and r["D1b.raise-entry"]["label"] == "operator"
    assert "Python Error" in r["D1.new-windows-at-list"]["answer"] and r["D1.new-windows-at-list"]["label"] == "process"
    assert lay.files() == []


GAME = gmod.Obs(8, 6, 0, 0, 3, 0, "cmlspike_loadlog")


def c2c_chain(world, lay, control=True, missing="a dialog says the script is missing") -> None:
    """The operator's side of the C2C chain: start the new game, load it again, load it with the stub gone."""
    world.on("(step C-c2c-make.new)", lambda w: setattr(w, "console", gmod.Look(gmod.Sight.MAP, GAME)))
    world.on("(step C-c2c-make.screens)", lambda w: AckChannel(w.run_dir).post("done"))
    exit_on(world, "(step C-c2c-make.exit)")
    if control:
        world.on("(step C-c2c-control.load)", lambda w: setattr(w, "console", gmod.Look(gmod.Sight.MAP, GAME)))
    exit_on(world, "(step C-c2c-control.exit)")
    if missing:
        world.on("(step C-c2c-missing.load)", lambda w: AckChannel(w.run_dir).post(missing))
    exit_on(world, "(step C-c2c-missing.exit)")


def test_section_c_the_game_makes_the_save_a_control_proves_the_load_and_the_missing_one_is_observed(lay, world, tmp_path):
    c2c_chain(world, lay)
    stub = lay.c2c / "PrivateMaps" / "cmlspike_loadlog.py"
    seen = {}
    world.on("(step C-c2c-missing.load)", lambda w: seen.update(stub=stub.exists(), pyc=stub.with_suffix(".pyc").exists(),
                                                                save=w.save_file("cmlspike-c2c-loadlog.CivBeyondSwordSave").is_file()))
    rc = run_main(world, lay, tmp_path, "--only", "C")
    assert rc == 0, "\n".join(world.said[-30:])
    r = results(tmp_path)
    assert r["C1.started"]["label"] == "console" and r["C1.saved"]["label"] == "console" and "fingerprint" in r["C1.saved"]["answer"]
    assert r["C2.loads"]["label"] == "console" and r["C2.loads"]["answer"].startswith("yes")
    assert r["C3.result"]["label"] == "operator" and "script is missing" in r["C3.result"]["answer"]
    assert seen == {"stub": False, "pyc": False, "save": True}, "the stub is gone (ledger, hash-checked) and the game's own save is still there"
    assert lay.files() == [], "the stubs and the game-written save are removed through the ledger"
    assert len(world.popen_calls) == 3 and "no save is binary-edited" not in "\n".join(world.said)
    assert "Load Game > cmlspike-c2c-loadlog" in "\n".join(world.said) and "World Size: the smallest" in "\n".join(world.said)


ORDERLY = "seq=9 exit-hook via=exit shutdown=delivered code=0\nclean-exit marked=1\n"


def test_stub_calls_alone_are_never_a_load_proof_the_false_positive_of_the_first_live_run(lay, world, tmp_path):
    """The first live run recorded `loads: yes` from three stub calls that were only the start-up map list, and the game quit orderly
    while the load step was live. With the console silent the control load is never a load, whatever the stub logged, and the exit is
    an answer (never a PASS); the run goes on as designed."""
    world.on("(step C-c2c-make.new)", lambda w: setattr(w, "console", gmod.Look(gmod.Sight.MAP, GAME)))
    world.on("(step C-c2c-make.screens)", lambda w: AckChannel(w.run_dir).post("done"))
    exit_on(world, "(step C-c2c-make.exit)")

    def only_enumeration_then_quit(w):
        w.add("loadlog-c2c isAdvancedMap", "loadlog-c2c getNumHiddenCustomMapOptions", "loadlog-c2c getNumCustomMapOptions")
        w.loader = ORDERLY
        w.clock += 25
        w.exit_game()      # an orderly exit(0) ~25 s after the load: no console answer ever came
    world.boot_lines = {"C-c2c-control": boot(["loadlog-c2c isAdvancedMap", "loadlog-c2c getNumHiddenCustomMapOptions"])}
    world.on("(step C-c2c-control.load)", only_enumeration_then_quit)
    world.on("(step C-c2c-missing.load)", lambda w: AckChannel(w.run_dir).post("a popup"))
    exit_on(world, "(step C-c2c-missing.exit)")
    rc = run_main(world, lay, tmp_path, "--only", "C")
    r = results(tmp_path)
    assert rc == 0, "\n".join(world.said[-20:])
    assert r["C2.loads"]["answer"].startswith("no:") and r["C2.loads"]["label"] == "process"
    assert not any(a["answer"].startswith("yes") and a["id"].endswith(".loads") for a in r.values())
    assert "orderly exit, code 0, after" in r["C2.exit"]["answer"] and r["C2.exit"]["label"] == "log" and "clean-exit" in r["C2.exit"]["evidence"]
    assert lay.files() == []


def test_a_game_that_exits_orderly_during_the_missing_load_is_an_answer_with_log_evidence(lay, world, tmp_path):
    c2c_chain(world, lay, missing="")

    def quit_orderly(w):
        w.loader = ORDERLY
        w.clock += 25
        w.exit_game()
    world.on("(step C-c2c-missing.load)", quit_orderly)
    assert run_main(world, lay, tmp_path, "--only", "C") == 0
    r = results(tmp_path)
    assert r["C3.result"]["label"] == "process" and "exited" in r["C3.result"]["answer"]
    assert "orderly exit, code 0, after 25 s" in r["C3.exit"]["answer"] and r["C3.exit"]["label"] == "log"
    assert "optional" in "\n".join(world.said) and lay.files() == []


def test_a_missing_script_load_that_the_console_shows_loaded_is_a_console_answer_and_an_exit_is_a_process_answer(lay, world, tmp_path):
    c2c_chain(world, lay, missing="")
    world.on("(step C-c2c-missing.load)", lambda w: setattr(w, "console", gmod.Look(gmod.Sight.MAP, GAME)))
    assert run_main(world, lay, tmp_path, "--only", "C") == 0
    assert results(tmp_path)["C3.result"]["label"] == "console" and results(tmp_path)["C3.result"]["answer"].startswith("it loaded")


def test_a_missing_script_load_that_ends_the_game_is_recorded_from_the_process(lay, world, tmp_path):
    c2c_chain(world, lay, missing="")
    world.on("(step C-c2c-missing.load)", lambda w: w.exit_game())
    assert run_main(world, lay, tmp_path, "--only", "C") == 0
    r = results(tmp_path)
    assert r["C3.result"]["label"] == "process" and "exited" in r["C3.result"]["answer"] and r["C3.exit-log"]["label"] == "log, after exit"


def test_write_mode_off_stops_before_anything_is_placed_and_the_script_never_creates_the_switch(lay, world, tmp_path):
    world.run = lambda argv: (0, STATUS.format(run=False, lock="none").replace("ENABLE_WRITE: True", "ENABLE_WRITE: False"))
    assert run_main(world, lay, tmp_path, "--only", "C") == report.EXIT_STOP
    assert lay.files() == [] and world.popen_calls == [] and "civ4-test repl on --write" in "\n".join(world.said)


def test_the_stock_chain_is_saved_by_the_operator_loaded_and_labelled_inferred(lay, world, tmp_path):
    c2c_chain(world, lay)
    world.on("(step C-stock-make.new)", lambda w: (w.save_file("cmlspike-stock-loadlog.CivBeyondSwordSave").write_bytes(b"S" * 50)))
    world.on("(step C-stock-make.screens)", lambda w: AckChannel(w.run_dir).post("not offered"))
    exit_on(world, "(step C-stock-make.exit)")
    world.on("(step C-stock-control.load)", lambda w: w.add("loadlog-stock call beforeInit args=()"))
    exit_on(world, "(step C-stock-control.exit)")
    world.on("(step C-stock-missing.load)", lambda w: AckChannel(w.run_dir).post("it loaded to the map screen"))
    exit_on(world, "(step C-stock-missing.exit)")
    assert run_main(world, lay, tmp_path, "--only", "C", "--stock") == 0, "\n".join(world.said[-30:])
    r = results(tmp_path)
    assert r["C4.saved"]["answer"].startswith("cmlspike-stock-loadlog") or "in the saves folder" in r["C4.saved"]["answer"]
    assert r["C5.loads"]["label"] == "inferred" and "beforeInit" in r["C5.loads"]["answer"]
    assert r["C6.result"]["label"] == "operator"
    assert lay.files() == [] and len(world.popen_calls) == 6 and [("--no-mod" in c) for c in world.popen_calls] == [False] * 3 + [True] * 3


def test_a_stock_map_the_game_does_not_offer_is_recorded_blocked_and_the_run_moves_on(lay, world, tmp_path):
    # [observed: run 20261215-225958]: C-stock-make.new took no `not offered` (ack=False, not_offered=False) and waited for ever
    c2c_chain(world, lay)
    world.on("(step C-stock-make.new)", lambda w: AckChannel(w.run_dir).post("not offered: the map is not in the Custom Game list (owner)"))
    exit_on(world, "(step C-stock-make.exit)")
    assert run_main(world, lay, tmp_path, "--only", "C", "--stock") == 0, "\n".join(world.said[-30:])
    r = results(tmp_path)
    assert r["C4.saved"]["answer"].startswith("BLOCKED: not offered") and "not in the Custom Game list (owner)" in r["C4.saved"]["answer"]
    assert r["C4.saved"]["label"] == "operator"
    assert r["C5.loads"]["answer"].startswith("BLOCKED") and r["C6.result"]["answer"].startswith("BLOCKED")
    done = json.loads((tmp_path / "run" / "state.json").read_text())["done"]
    assert done["C-stock-make.exit"]["status"] == "PASS" and done["C-stock-control.launch"]["status"] == "SKIPPED"
    assert done["C-stock-missing.unplace"]["status"] == "PASS" and done["C-stock-missing.exit"]["status"] == "SKIPPED"
    assert len(world.popen_calls) == 4, "the stock control and missing launches never start a game"
    # every skipped step has its own BLOCKED row, so the results table is complete (reviewer finding 7)
    for sid in ("C-stock-make.screens", "C-stock-make.hook", "C-stock-control.launch", "C-stock-control.hook", "C-stock-missing.launch", "C-stock-missing.exit"):
        assert r[f"{sid}.skipped"]["answer"].startswith("BLOCKED") and r[f"{sid}.skipped"]["label"] == "gap", sid
    # a resume asks the operator again: the step that took `not offered` is stale while the flag stands
    steps = psp.build_steps(psp.Pack(world, State(None), pr.Results(None), AckChannel(tmp_path / "run"), tmp_path / "run", lambda t: None,
                                     ps.Placement(tmp_path / "l.json", lambda: False), lay.layout, psp.Opts()), ["C"], True)
    new = next(x for x in steps if x.id == "C-stock-make.new")
    assert new.stale is not None
    assert lay.files() == []
    assert not any("say `not offered`" in s for s in world.said)


def test_the_noted_message_on_a_step_that_takes_not_offered_says_so(lay, world, tmp_path):
    c2c_chain(world, lay)
    world.on("(step C-stock-make.new)", lambda w: AckChannel(w.run_dir).post("hello"))
    world.on("(step C-stock-make.new)", lambda w: w.save_file("cmlspike-stock-loadlog.CivBeyondSwordSave").write_bytes(b"S" * 50))
    exit_on(world, "(step C-stock-make.exit)")
    world.on("(step C-stock-control.load)", lambda w: w.add("loadlog-stock call beforeInit args=()"))
    exit_on(world, "(step C-stock-control.exit)")
    world.on("(step C-stock-missing.load)", lambda w: AckChannel(w.run_dir).post("it loaded"))
    exit_on(world, "(step C-stock-missing.exit)")
    world.on("(step C-stock-make.screens)", lambda w: AckChannel(w.run_dir).post("done"))
    assert run_main(world, lay, tmp_path, "--only", "C", "--stock") == 0, "\n".join(world.said[-30:])
    noted = [s for s in world.said if "ack 'hello' noted" in s]
    assert noted and "takes `not offered`" in noted[0]


def test_a_save_of_that_name_already_there_is_never_overwritten_or_removed(lay, world, tmp_path):
    c2c_chain(world, lay)
    mine = lay.sdocs / "Saves" / "single" / "cmlspike-c2c-loadlog.CivBeyondSwordSave"
    mine.write_bytes(b"not ours")
    assert run_main(world, lay, tmp_path, "--only", "C") == report.EXIT_STOP
    assert mine.read_bytes() == b"not ours" and world.popen_calls == []


def test_each_launch_runs_on_the_runs_test_profile_the_loader_for_c2c_and_the_empty_profile_for_stock(lay, world, tmp_path):
    """--shim on (the default): a loader launch applies the loader's play stage with the loader as the run's test profile; a stock
    launch applies the empty profile in the same run folder; an unchanged profile in place is not applied again; the run ends with
    `profile restore`."""
    c2c_chain(world, lay)
    assert run_main(world, lay, tmp_path, "--only", "C") == 0
    applies = [c for c in world.profile_calls if c[0] == "apply"]
    assert applies and applies[0][applies[0].index("--run-dir") + 2:] == ["--target", "steam", *psp.LOADER_PROFILE]
    assert "automation@automation" in applies[0] and "--stage" in applies[0]      # the developer stage: the plan digest is the consent
    assert len(applies) < len(world.popen_calls)                         # applied once per change, not once per launch
    assert world.profile_calls[-1][0] == "restore" and world.profile is None
    assert all("--no-shim" not in c and "--env" not in c for c in world.popen_calls)


def test_shim_off_runs_every_launch_on_the_empty_profile(lay, world, tmp_path):
    c2c_chain(world, lay)
    assert run_main(world, lay, tmp_path, "--only", "C", "--shim", "off") == 0
    applies = [c for c in world.profile_calls if c[0] == "apply"]
    assert applies and all(c[c.index("--run-dir") + 2:] == ["--target", "steam"] for c in applies)


def test_a_refused_profile_apply_is_a_stop_before_the_launch(lay, world, tmp_path):
    c2c_chain(world, lay)
    world.apply_rc = 4
    assert run_main(world, lay, tmp_path, "--only", "C") == report.EXIT_STOP
    assert world.popen_calls == [] and lay.files() != []      # a STOP leaves the run resumable: what was placed stays
    assert any("profile apply" in s and "refused" in s for s in world.said)
    assert run_main(world, lay, tmp_path, "--cleanup") == 0 and lay.files() == []


# ------------------------------------------------------------------------------------------------ cleanup, resume, strictness

def test_a_launch_that_fails_leaves_the_run_resumable_and_cleanup_removes_what_was_placed(lay, world, tmp_path):
    world.helper_rc = 4
    rc = run_main(world, lay, tmp_path, "--only", "D")
    assert rc == report.EXIT_STOP and lay.files() != []
    assert any("launch_hold exited 4" in s for s in world.said) and not world.running
    assert any("--resume" in s and "--cleanup" in s for s in world.said)
    assert run_main(world, lay, tmp_path, "--cleanup") == 0 and lay.files() == []


def test_an_interrupt_with_the_game_up_never_touches_the_game_and_cleanup_refuses_until_it_is_gone(lay, world, tmp_path):
    world.boot_lines = {"D-raise": ""}
    world.on("(step D0b)", lambda w: (_ for _ in ()).throw(KeyboardInterrupt()))
    assert run_main(world, lay, tmp_path, "--only", "D") == report.EXIT_INTERRUPTED
    assert world.running and lay.files() != [] and any("the game still runs: it is not touched" in s for s in world.said)
    assert all(not any(k in " ".join(c) for k in ("kill", "TERM")) for c in world.popen_calls)
    assert run_main(world, lay, tmp_path, "--cleanup") == report.EXIT_STOP and lay.files() != []
    world.exit_game()
    assert run_main(world, lay, tmp_path, "--cleanup") == 0 and lay.files() == []


def test_an_interrupt_with_the_game_up_defers_the_cleanup_and_says_how(lay, world, tmp_path):
    pl = ps.Placement(tmp_path / "l.json", world.game_running)
    items = ps.stub_items(ps.raise_stubs(lay.layout))
    pl.place("owner-raise-bts", items)
    world.running = True
    pk = psp.Pack(world, State(None), pr.Results(None), AckChannel(tmp_path), tmp_path, world.say, pl, lay.layout, psp.Opts(poll=0.1),
                  interrupted=lambda: True)
    assert pk.cleanup() == 1
    assert all(i.dest.exists() for i in items) and any("civ4-test pack-spikes --cleanup" in s for s in world.said)
    assert world.running, "the game is not touched"


def test_a_game_that_ends_early_stops_the_run_and_a_resume_places_and_launches_again(lay, world, tmp_path):
    world.on("(step D0b)", lambda w: w.exit_game())           # the operator quit before the step could be done
    rc = run_main(world, lay, tmp_path, "--only", "D")
    assert rc == report.EXIT_STOP and lay.files() != []        # the stop left the run resumable: what was placed stays
    state = json.loads((tmp_path / "run" / "state.json").read_text())
    assert "D.place" in state["done"]                          # so a resume does not place it again; it launches again
    world.hooks.clear()
    world.said.clear()
    world.boot_lines = {"D-raise": boot(["raise-bts raising at import now"])}
    d_acks(world)
    exit_on(world, "(step D-raise.exit)")
    rc2 = run_main(world, lay, tmp_path, "--only", "D", resume=True)
    assert rc2 == 0, "\n".join(world.said[-20:])
    assert len(world.popen_calls) == 2 and results(tmp_path)["D1.after-raise-present"]["answer"] == "yes" and lay.files() == []


def test_a_resume_with_the_game_still_up_does_not_launch_again(lay, world, tmp_path):
    state = State(tmp_path / "run" / "state.json")
    steps = psp.build_steps(psp.Pack(world, state, pr.Results(tmp_path / "run"), AckChannel(tmp_path / "run"), tmp_path / "run", world.say,
                                     ps.Placement(tmp_path / "spikes" / "ledger.json", world.game_running), lay.layout, psp.Opts(poll=0.1)),
                            ["D"], False)
    pk = psp.Pack(world, state, pr.Results(tmp_path / "run"), AckChannel(tmp_path / "run"), tmp_path / "run", world.say,
                  ps.Placement(tmp_path / "spikes" / "ledger.json", world.game_running), lay.layout, psp.Opts(poll=0.1))
    spec = psp.launches("D", False)[0]
    world.running = True
    with pytest.raises(Stop, match="did not launch"):
        pk.launch(spec)                      # a game that is not this run's is never taken for it
    state.put(f"epoch_{spec.name}", 5.0)
    assert "already runs" in pk.launch(spec) and world.popen_calls == []
    assert pk.reconcile_launch(spec) == "done" and steps


def test_status_and_cleanup_use_the_ledger_only(lay, world, tmp_path, capsys):
    spikes = tmp_path / "spikes"
    pl = ps.Placement(spikes / "ledger.json", lambda: False)
    items = ps.stub_items(ps.raise_stubs(lay.layout))
    pl.place("owner-raise-bts", items)
    assert psp.main(["--status", "--spikes-dir", str(spikes)], env=world) == 0
    assert "placed" in capsys.readouterr().out
    world.running = True
    assert psp.main(["--cleanup", "--spikes-dir", str(spikes)], env=world, layout=lay.layout) == report.EXIT_STOP and all(i.dest.exists() for i in items)
    world.running = False
    assert psp.main(["--cleanup", "--spikes-dir", str(spikes)], env=world, layout=lay.layout) == 0 and lay.files() == []


def test_every_operator_block_is_the_one_form_and_the_script_never_signals(lay, world, tmp_path):
    d_acks(world)
    exit_on(world, "(step D-raise.exit)")
    assert run_main(world, lay, tmp_path, "--only", "D") == 0
    blocks = [s for s in world.said if "OPERATOR" in s]
    assert blocks and all(re.match(r">>> OPERATOR \(step [A-Za-z0-9_.-]+\): ", b) for b in blocks)
    src = (pathlib.Path(psp.__file__).read_text() + pathlib.Path(ps.__file__).read_text())
    for banned in ("os.kill", ".kill(", ".terminate(", "send_signal", "killpg", "pkill", "shutdown_game"):
        assert banned not in src, banned
    assert "Exit Game" in "\n".join(blocks)


def test_the_stub_template_is_a_python_24_probe_file_listed_for_the_lint():
    text = (pathlib.Path(psp.HERE) / "probe" / "CmlSpikeStub.py").read_text()
    assert "@TAG@" in text and "@MODE@" in text
    listing = (pathlib.Path(psp.HERE).parent / "tools" / "py24-files.txt").read_text()
    assert "harness/probe/CmlSpikeStub.py" in listing


def test_no_stub_the_spikes_place_defines_getmodpath():
    # [inferred] from [observed: run 20261215-225958]: in stock BtS and C2C a PublicMaps stub that defined getModPath (answering "") was
    # only ever asked getModPath and never listed in Custom Game; the PrivateMaps copy was never asked it and was listed. The stock
    # scripts (Arboria, Terra) and the real pack template define none. Every stub is built from the one template, in every mode.
    assert "getModPath" not in (pathlib.Path(psp.HERE) / "probe" / "CmlSpikeStub.py").read_text()
    for mode in ("order", "modprobe", "raise", "hidden", "hook"):
        assert b"getModPath" not in ps.stub_bytes("t", mode)


# The real log shapes of run 20261215-225958 (PythonDbg.log of C-c2c-missing, line numbers there): a C2C start-up line `import failed` (300, before
# BugCore init, in EVERY launch), the stock stub's own `load_module cmlspike_stocklog` (559), and the AgentRepl console probe's output
# `script=cmlspike_loadlog` (1182), which reports the map script of the loaded game and says nothing about a module load.
REAL_MISSING_LOG = (
    "EntryPoint module:cmlspike_stocklog\n\nload_module validate\n\nvalidate\n \nimport failed\n\n23:29:45 INFO : BugCore - creating uninitialized mod Advisors\n"
    "load_module cmlspike_stocklog\n\n[cmlspike] loadlog-stock import name='cmlspike_stocklog' file='assets/cmlspike_stocklog.py' civ4ml=yes t=1.0\n"
    "load_module civ4ml\nimport failed\nturn=0\n\nunits=1\n\ntop=48\n\nscript=cmlspike_loadlog\n\nupdateMiscButtons\n")


def test_module_lines_never_count_start_up_noise_or_other_scripts_as_evidence_about_the_missing_script():
    # [observed: run 20261215-225958]: the row answered `import failed | load_module cmlspike_stocklog | script=cmlspike_loadlog`
    assert pr.module_lines(REAL_MISSING_LOG, "cmlspike_loadlog") == []


def test_module_lines_keep_the_lines_that_name_the_missing_script_and_nothing_else():
    text = REAL_MISSING_LOG + "load_module cmlspike_loadlog\nFailed to load python module cmlspike_loadlog\nimport failed\n"
    assert pr.module_lines(text, "cmlspike_loadlog") == ["load_module cmlspike_loadlog", "Failed to load python module cmlspike_loadlog"]
    assert pr.module_lines("ERR: cmlspike_loadlog is missing\n", "cmlspike_loadlog") == ["ERR: cmlspike_loadlog is missing"]


def test_module_lines_match_the_dotted_and_pathed_forms_of_the_module_name():
    for shape in ("Can't find module PublicMaps.cmlspike_loadlog", "Can't find module PrivateMaps/cmlspike_loadlog.py",
                  "Failed to load python module PublicMaps.cmlspike_loadlog"):
        assert pr.module_lines(shape + "\n", "cmlspike_loadlog") == [shape], shape
    assert pr.module_lines("Can't find module cmlspike_loadlog_other\n", "cmlspike_loadlog") == []   # another script's name is not this one's


def test_hook_calls_kinds_are_judged_from_the_log_and_established_only_when_the_stub_logged():
    ls = pr.parse(boot(["t import name='n'", "t hook getTopLatitude opt=0 ret=30", "t hook getBottomLatitude opt=0 ret=-30"]))
    ans, seen = pr.evaluate("hook-calls", "t|0", ls)
    assert seen and "read opt=0 answered 30" in ans and "(2 call(s))" in ans
    assert pr.evaluate("hook-calls", "t|2", ls)[1] is False
    assert pr.evaluate("hook-read-back", "t|0|0", ls)[0].startswith("the hook read opt=0 after the load")
    assert pr.established("hook-calls", ls) and pr.established("hook-calls", [])   # the stub logs every hook call; a missing script has no stub line by design


def test_the_dry_run_header_does_not_say_every_launch_ends_with_an_exit_game_block(lay, tmp_path, capsys):
    # [observed: run 20261215-225958]: the loader launches quit through the automation module; only the launches without it keep the block
    assert psp.main(["--dry-run", "--stock", "--ack-dir", str(tmp_path / "run"), "--spikes-dir", str(tmp_path / "spikes")], layout=lay.layout) == 0
    out = capsys.readouterr().out
    assert "every launch ends with an Exit Game block" not in out
    assert "automation module" in out.split("== file actions")[0]


def test_the_runner_walks_the_same_steps_the_dry_run_prints(lay, tmp_path):
    pk = psp.Pack(None, State(None), pr.Results(None), AckChannel(tmp_path), tmp_path / "run", lambda t: None,
                  ps.Placement(tmp_path / "l.json", lambda: False), lay.layout, psp.Opts())
    steps = psp.build_steps(pk, list("CABD"), True)
    ids = [s.id for s in steps]
    assert len(ids) == len(set(ids)), "step ids are unique (a resume keys on them)"
    assert ids[:2] == ["C.repl", "C.place"] and ids.index("C.remove") < ids.index("A.place")
    assert ids.index("C-c2c-missing.unplace") < ids.index("C-c2c-missing.launch") and ids.index("C-c2c-make.save") < ids.index("C-c2c-control.launch")
    said: list[str] = []
    assert Runner(steps, State(None), pk, said.append, dry_run=True).run() == 0 and any("OPERATOR (step A5b)" in s for s in said)
    assert any("STOPs at the exit step" in s and "--restore-saves" in s and "--cleanup" in s for s in said), "A5 says what a restart means for the owner"


# ------------------------------------------------------------------------------------------------ the review's fixes

def test_an_absence_is_a_gap_while_the_game_runs_and_a_log_after_exit_once_it_has_exited(lay, world, tmp_path):
    world.boot_lines = {"D-raise": boot(["raise-bts raising at import now"])}
    seen = {}

    d_acks(world)

    def exit_with_a_late_line(w):
        seen.update(json.loads((tmp_path / "run" / "results.json").read_text()))
        w.exit_game()
    world.on("(step D-raise.exit)", exit_with_a_late_line)
    assert run_main(world, lay, tmp_path, "--only", "D") == 0
    in_game = {a["id"]: a for a in seen["answers"]}
    assert in_game["D1.raise-absent"]["label"] == "gap" and "not seen" in in_game["D1.raise-absent"]["answer"]
    r = results(tmp_path)
    assert r["D1.raise-absent"]["label"] == "log, after exit" and r["D1.raise-absent"]["answer"].startswith("yes")
    assert "complete" in r["D1.raise-absent"]["evidence"]


def test_a_log_answer_without_an_evidence_reference_is_refused():
    res = pr.Results(None)
    for label in ("log", "log, after exit", "console", "process", "screenshot"):
        with pytest.raises(ValueError, match="evidence"):
            res.add("x", "A", "q", "a", label, "")
    res.add("x", "A", "q", "a", "inferred")
    res.add("y", "A", "q", "a", "gap")
    res.add("z", "A", "q", "a", "log", "PythonDbg.log line 3")


def test_a_hash_mismatch_of_the_ini_after_the_helper_finished_is_a_stop_with_both_hashes_and_the_backup(lay, world, tmp_path):
    ini = lay.sdocs / "CivilizationIV.ini"
    before = hashlib.sha256(ini.read_bytes()).hexdigest()
    d_acks(world)

    def exit_leaving_the_ini_edited(w):
        ini.write_text("[CONFIG]\nHidePythonExceptions = 1\n")
        w.exit_game()
    world.on("(step D-raise.exit)", exit_leaving_the_ini_edited)
    rc = run_main(world, lay, tmp_path, "--only", "D")
    text = "\n".join(world.said)
    assert rc == report.EXIT_STOP or rc != 0
    assert before in text and hashlib.sha256(ini.read_bytes()).hexdigest() in text and "backup: none left" in text and "--restore-ini --yes" in text


def test_a_leftover_backup_after_the_helper_ended_stops_the_run_naming_the_recovery(lay, world, tmp_path):
    (lay.sdocs / "CivilizationIV.ini.bak-20261203-000000-pre-saves-hold").write_bytes(b"orig")
    world.exit_helper_after_game = True
    world.on("(step D-raise.exit)", lambda w: w.exit_game())
    pk = psp.Pack(world, State(tmp_path / "st.json"), pr.Results(None), AckChannel(tmp_path / "run"), tmp_path / "run", lambda t: None,
                  ps.Placement(tmp_path / "l.json", world.game_running), lay.layout, psp.Opts(poll=0.1))
    with pytest.raises(Stop, match="still beside the ini") as err:
        pk.wait_launcher(psp.launches("D", False)[0], limit=1.0)
    assert "--restore-ini --yes" in err.value.next_line


def test_a_new_launch_after_a_changed_ini_is_a_stop(lay, world, tmp_path):
    state = State(tmp_path / "st.json")
    pk = psp.Pack(world, state, pr.Results(None), AckChannel(tmp_path / "run"), tmp_path / "run", lambda t: None,
                  ps.Placement(tmp_path / "l.json", world.game_running), lay.layout, psp.Opts(poll=0.1))
    pk.check_ini("steam", "before the launch")
    (lay.sdocs / "CivilizationIV.ini").write_text("changed")
    with pytest.raises(Stop, match="sha256 was"):
        pk.check_ini("steam", "before the launch")


def test_cleanup_collects_the_open_launchs_logs_and_names_a_leftover_backup(lay, world, tmp_path, capsys):
    spikes = tmp_path / "spikes"
    run = spikes / "runs" / "20261203-000000"
    run.mkdir(parents=True)
    st = State(run / "state.json")
    st.put("sections", ["D"])
    st.put("open_launch", "D-raise")
    st.put("collected_D-raise", False)
    st.put("epoch_D-raise", 0.0)
    (lay.sdocs / "Logs" / "PythonDbg.log").write_text("[cmlspike] raise-bts raising at import now t=1\n")
    backup = lay.sdocs / "CivilizationIV.ini.bak-20261203-000000-pre-saves-hold"
    backup.write_bytes(b"orig")
    recovery.record_ini_backup(run, backup)   # this run's own: its recovery is what is printed
    rc = psp.main(["--cleanup", "--spikes-dir", str(spikes), "--ack-dir", str(tmp_path / "run")], env=world, layout=lay.layout)
    out = capsys.readouterr().out
    assert (run / "D-raise" / "logs" / "PythonDbg.log").is_file() and "INI BACKUP IS LEFT" in out and "--restore-ini --yes" in out and rc != 0


def test_no_machine_or_container_path_is_in_the_harness():
    """The harness takes every machine path from its local config, an option or the environment, never from its code."""
    harness = pathlib.Path(psp.__file__).resolve().parent
    bad = []
    for f in [*harness.rglob("*.py"), harness / "civ4-test", harness / "local.ini.example"]:
        for n, ln in enumerate(f.read_text(errors="replace").splitlines(), 1):
            if re.search(r"(?<![\w.])/(data|home)/|\.ai-scratchpad|sprint-[0-9a-f]{8}|build\.lock", ln):
                bad.append(f"{f.relative_to(harness)}:{n}: {ln.strip()[:80]}")
    assert not bad, bad


def test_list_steps_are_ack_driven_screenshot_at_once_then_scrolled_then_late(lay, world, tmp_path):
    """The engine never logs getDescription while it builds the Map list: no log line says the screen is open, so the block says it is
    ack-driven; the first screenshot follows the ack at once, the second the scrolled list, the last one the delay after."""
    acked = {}
    ack_list(world, "B1", first=lambda w: acked.update(t=w.clock))
    exit_on(world, "(step B-gog.exit)")
    assert run_main(world, lay, tmp_path, "--only", "B", "--shot-delay", "5") == 0
    said = "\n".join(world.said)
    assert "ack-driven by design" in said and "Scroll the Map dropdown so the cmlspike entries are in view" in said
    t = world.shot_times
    assert t["B-gog-B1"] - acked["t"] < 1.0, "the screenshot follows the ack at once, the operator does not hold the list for a delay"
    assert t["B-gog-B1-late"] - t["B-gog-B1-scrolled"] >= 5.0 and t["B-gog-B1"] <= t["B-gog-B1-scrolled"]


def test_getdescription_lines_alone_never_satisfy_a_list_block(lay, world, tmp_path):
    """The old detector waited for getDescription: with such lines but no ack the block must still be waiting (it is ack-driven)."""
    world.on("(step B1): ", lambda w: w.add("gog-order-base getDescription civ4ml=no"))
    with pytest.raises(AssertionError, match="stuck waiting"):
        run_main(world, lay, tmp_path, "--only", "B")


def test_an_ack_with_a_pasted_placeholder_is_rejected_and_asked_again(lay, world, tmp_path):
    ack_list(world, "B1", text="order: <the cmlspike entries top to bottom>; order-user listed: yes/no")
    world.on("still has a < or > placeholder", lambda w: AckChannel(w.run_dir).post("order-user listed: no, entries sorted by name"))
    exit_on(world, "(step B-gog.exit)")
    assert run_main(world, lay, tmp_path, "--only", "B") == 0
    said = "\n".join(world.said)
    assert "template, not an answer" in said and "[what you saw" not in said and "<" not in "".join(
        a["answer"] for a in results(tmp_path).values() if a["label"] == "operator")
    assert "sorted by name" in results(tmp_path)["B1.operator"]["answer"]


def test_listed_is_a_gap_when_the_log_has_no_getdescription_line_at_all(lay, world, tmp_path):
    ack_list(world, "B1")
    exit_on(world, "(step B-gog.exit)")
    assert run_main(world, lay, tmp_path, "--only", "B") == 0
    r = results(tmp_path)
    assert r["B1.gog-order-user"]["label"] == "gap" and "no getDescription line at all" in r["B1.gog-order-user"]["answer"]
    assert not any(a["label"] == "log, after exit" and a["answer"] == "no" for a in r.values())


def test_the_missing_script_load_records_the_engines_module_lines(lay, world, tmp_path):
    c2c_chain(world, lay, missing="a popup")
    world.boot_lines = {"C-c2c-missing": REAL_MISSING_LOG}   # the start-up noise of every launch is in the log, whatever the missing script did
    world.on("(step C-c2c-missing.load)", lambda w: setattr(w, "pydbg", w.pydbg + "load_module cmlspike_loadlog\nimport failed\n"))
    assert run_main(world, lay, tmp_path, "--only", "C") == 0
    a = results(tmp_path)["C3.module-lines"]
    assert a["label"] == "log" and a["answer"] == "load_module cmlspike_loadlog"


def test_module_lines_are_a_gap_when_only_the_start_up_noise_is_in_the_log(lay, world, tmp_path):
    c2c_chain(world, lay, missing="a popup")
    world.boot_lines = {"C-c2c-missing": REAL_MISSING_LOG}
    assert run_main(world, lay, tmp_path, "--only", "C") == 0
    a = results(tmp_path)["C3.module-lines"]
    assert a["label"] == "gap" and a["answer"] == "no such line"


def test_hook_calls_the_live_log_lacks_are_settled_after_the_exit_from_the_complete_log(lay, world, tmp_path):
    # [observed: run 20261215-225958]: the rows C2.hook-calls and C3.hook-calls stayed [gap] in results.md; they were read while the game was up
    c2c_chain(world, lay, missing="done")
    seen = {}

    def late_hooks(w):   # the log catches up only by the exit: the hook lines were not in it when the hook step read it
        seen.update(json.loads((tmp_path / "run" / "results.json").read_text()))
        w.add("loadlog-c2c hook getTopLatitude opt=0 ret=30", "loadlog-c2c hook getBottomLatitude opt=0 ret=-30")
    at = next(i for i, h in enumerate(world.hooks) if h[0] == "(step C-c2c-control.exit)")
    world.hooks.insert(at, ["(step C-c2c-control.exit)", late_hooks, False])   # runs before the exit that writes the complete log
    assert run_main(world, lay, tmp_path, "--only", "C") == 0, "\n".join(world.said[-30:])
    live = {a["id"]: a for a in seen["answers"]}
    assert live["C2.hook-calls"]["label"] == "gap"
    r = results(tmp_path)
    assert r["C2.hook-calls"]["label"] == "log, after exit" and "read opt=0 answered 30" in r["C2.hook-calls"]["answer"]
    assert r["C2.hook-read-back"]["label"] == "log, after exit" and "opt=0" in r["C2.hook-read-back"]["answer"]
    # the missing launch's log has none: settled as an absence from the complete log, not left a gap
    assert r["C3.hook-calls"]["label"] == "log, after exit" and r["C3.hook-calls"]["answer"].startswith("no hook line")


def test_the_single_player_snapshot_records_the_imports_so_far(lay, world, tmp_path):
    world.boot_lines = {"D-raise": boot(["after-raise-bts import name='n' file='f' cwd='/x' civ4ml=no"])}
    d_acks(world)
    exit_on(world, "(step D-raise.exit)")
    assert run_main(world, lay, tmp_path, "--only", "D") == 0
    a = results(tmp_path)["D0c.imports-at-single-player"]
    assert a["label"] == "log" and a["answer"] == "after-raise-bts" and "D-raise-D0c" in world.shots


def test_the_single_player_snapshot_can_be_skipped(lay, world, tmp_path):
    world.on("(step D0b): ", lambda w: AckChannel(w.run_dir).post("no"))
    world.on("(step D0c): ", lambda w: AckChannel(w.run_dir).post("not offered"))
    ack_list(world, "D1")
    world.on("(step D1b): ", lambda w: AckChannel(w.run_dir).post("raise: absent after: listed"))
    exit_on(world, "(step D-raise.exit)")
    assert run_main(world, lay, tmp_path, "--only", "D") == 0
    assert results(tmp_path)["D0c.imports-at-single-player"]["label"] == "operator" and "D-raise-D0c" not in world.shots


# ---- the run (CEF-005 item 13: the harness asks for, records and checks no approval)

def test_launch_hold_is_told_the_run_folder_and_a_resume_needs_no_words(lay, world, tmp_path):
    world.on("(step D0b)", lambda w: w.exit_game())
    assert run_main(world, lay, tmp_path, "--only", "D") == report.EXIT_STOP
    hold = world.popen_calls[0]
    assert hold[hold.index("--run-dir") + 1] == str(tmp_path / "run")
    assert not any("approval" in word or "ledger" in word for word in hold)    # a run's children pass --run-dir and nothing else of the kind
    assert not [p for p in (tmp_path / "run").iterdir() if "approval" in p.name]
    world.hooks.clear()
    world.boot_lines = {"D-raise": boot(["raise-bts raising at import now"])}
    d_acks(world)
    exit_on(world, "(step D-raise.exit)")
    assert run_main(world, lay, tmp_path, "--only", "D", resume=True) == 0
    assert len(world.popen_calls) == 2


def test_pack_spikes_takes_no_approval_option(lay, world, tmp_path):
    with pytest.raises(SystemExit):
        psp.main(make_args(tmp_path, "--only", "D", "--" + "approval", "owner: yes"), env=world, layout=lay.layout)
    assert lay.files() == [] and world.popen_calls == []


def test_a_resume_of_a_folder_with_no_state_is_refused_before_anything_happens(lay, world, tmp_path):
    """The check the removed go-ahead ledger used to make: `--resume` continues earlier work, it never starts a run in an empty folder."""
    assert run_main(world, lay, tmp_path, "--only", "D", resume=True) != 0
    assert lay.files() == [] and world.popen_calls == [] and not (tmp_path / "run" / "state.json").exists()


# ------------------------------------------------------------------------------------------------ the extensions (PACK-001 OQ 3 to 7, PACK-002 OQ 1 and 2)

def test_the_list_is_paged_to_its_end_and_a_warlords_import_is_recorded_from_the_log(lay, world, tmp_path):
    """PACK-001 Open Question 3: every page of the list (a screenshot per page, `end` on the last) and the Warlords-folder import line."""
    world.boot_lines = {"B-gog": boot(["gog-order-warlords import name='n' file='f' cwd='Z:\\\\x' civ4ml=no", "gog-order-bts import name='n' file='f' cwd='Z:\\\\x' civ4ml=no"])}
    ack_list(world, "B1")     # its Page hook answers `end` at once: one page
    exit_on(world, "(step B-gog.exit)")
    assert run_main(world, lay, tmp_path, "--only", "B") == 0, "\n".join(world.said[-20:])
    r = results(tmp_path)
    assert r["B1.warlords-imported"]["label"] == "log" and r["B1.warlords-imported"]["answer"] == "gog-order-warlords"
    assert r["B1.pages"]["answer"].startswith("1 page(s); the operator said the list ended on page 1") and r["B1.pages"]["label"] == "screenshot"
    assert "B-gog-B1-p1" in world.shots


def test_section_d_idles_at_the_main_menu_and_snapshots_the_imports_before_and_after(lay, world, tmp_path):
    """PACK-001 Open Question 5: a log snapshot at the start of the idle, one after it, the imports seen only in between, and the log's lag."""
    world.boot_lines = {"D-raise": boot(["raise-bts raising at import now"])}
    world.on("(step D0i): ", lambda w: w.add("after-raise-bts import name='n' file='f' cwd='/x' civ4ml=no"))
    d_acks(world)
    exit_on(world, "(step D-raise.exit)")
    assert run_main(world, lay, tmp_path, "--only", "D") == 0, "\n".join(world.said[-20:])
    r = results(tmp_path)
    assert r["D0i.imports-at-start"]["label"] == "gap" and r["D0i.imports-after-idle"]["answer"] == "after-raise-bts"
    assert r["D0i.import-during-idle"]["answer"].startswith("yes") and r["D0i.import-during-idle"]["label"] == "log"
    assert r["D0i.log-lag"]["label"] == "log" and "s old" in r["D0i.log-lag"]["answer"]
    assert {"D-raise-D0i-start", "D-raise-D0i-end"} <= set(world.shots)


def test_the_hook_stub_is_read_before_and_after_the_script_is_gone_and_getdescription_is_asked_of_the_whole_launch(lay, world, tmp_path):
    """PACK-001 Open Question 7 and PACK-002 Open Questions 1 and 2: the hidden option and three latitudes through the console at the make,
    the control load and the missing load; the hook lines the stub logged after each load; getDescription over the whole launch."""
    c2c_chain(world, lay, missing="")
    world.on("(step C-c2c-make.screens)", lambda w: w.add("loadlog-c2c getDescription civ4ml=yes target=mod:Caveman2Cosmos"))
    world.on("(step C-c2c-control.load)", lambda w: w.add("loadlog-c2c hook getTopLatitude opt=0 ret=30", "loadlog-c2c hook getBottomLatitude opt=0 ret=-30"))

    def gone_script(w):
        w.hook_text = "opt=0\nnopt=2\nlat0=-90\nlat3=0\nlat5=90\n"
        w.console = gmod.Look(gmod.Sight.MAP, GAME)      # the game loads without its script and the console proves it
    world.on("(step C-c2c-missing.load)", gone_script)
    assert run_main(world, lay, tmp_path, "--only", "C") == 0, "\n".join(world.said[-30:])
    r = results(tmp_path)
    assert r["C1.hook-console"]["label"] == "console" and "opt=0" in r["C1.hook-console"]["answer"] and "DEFAULT" not in r["C1.hook-console"]["answer"]
    assert r["C2.same-as-generation"]["answer"] == "identical"
    # seen during play, and still settled from the complete log after the exit (re-run 2: C1.hook-calls stayed the in-game [log] reading)
    assert r["C2.hook-calls"]["label"] == "log, after exit" and "read opt=0 answered 30" in r["C2.hook-calls"]["answer"]
    assert "opt=0" in r["C2.hook-read-back"]["answer"] and r["C2.hook-read-back"]["label"] == "log, after exit"
    assert r["C3.same-as-generation"]["answer"].startswith("DIFFERENT") and r["C3.differs-from-control"]["answer"].startswith("differs")
    assert "lat0: -30 -> -90" in r["C3.differs-from-control"]["answer"]
    assert r["C1.getDescription"]["label"] == "log" and r["C1.getDescription"]["answer"] == "yes"
    assert "Caveman2Cosmos" in r["C1.getDescription-civ4ml"]["answer"]
    assert r["C-c2c-make.screens"]["label"] == "operator"


def test_a_hidden_option_left_at_its_default_voids_the_non_default_test(lay, world, tmp_path):
    c2c_chain(world, lay)
    world.hook_text = "opt=1\nnopt=2\nlat0=-50\nlat3=0\nlat5=50\n"
    assert run_main(world, lay, tmp_path, "--only", "C") == 0
    assert "the non-default test is void" in results(tmp_path)["C1.hook-console"]["answer"]


def test_the_new_game_block_names_the_hidden_option_value_and_the_hook_stub_is_the_load_stub():
    assert "choose `value 0`" in psp.HIDDEN_SET
    assert {mode for tag, mode, _d in ps.load_stubs(ps.Layout(*(pathlib.Path("/x"),) * 5), True)} == {"hook"}
    text = ps.stub_bytes("t", "hook").decode("latin-1")
    assert 'MODE = "hook"' in text and "def getTopLatitude" in text and "getCustomMapOption(1)" in text


def run_hook_stub(monkeypatch, capsys, option):
    """The real hook stub run as Python 3 over a fake `CvPythonExtensions`: `option` is what `CyMap().getCustomMapOption(1)` answers, or an exception to raise."""
    import types
    api = types.ModuleType("CvPythonExtensions")

    class CyMap:
        def getCustomMapOption(self, i):
            if isinstance(option, Exception):
                raise option
            return option
    api.CyMap = CyMap
    monkeypatch.setitem(__import__("sys").modules, "CvPythonExtensions", api)
    ns: dict = {"__name__": "cmlspike_t"}
    exec(compile(ps.stub_bytes("t", "hook").decode("latin-1"), "<template>", "exec"), ns)
    capsys.readouterr()
    top, bottom = ns["getTopLatitude"](), ns["getBottomLatitude"]()
    return top, bottom, pr.hook_lines(pr.parse(capsys.readouterr().out), "t")


def test_a_hook_option_the_game_cannot_read_is_still_a_parsed_hook_line_naming_the_error(monkeypatch, capsys):
    """An engine that calls the hook but cannot read the option is an answer (PACK-001 OQ7, PACK-002 OQ1), not silence: the text of the error has
    whitespace and a newline, and the line still reads as one `opt=<word> ret=<n>` field set."""
    top, bottom, calls = run_hook_stub(monkeypatch, capsys, RuntimeError("no such option\nindex 1  out of range"))
    assert (top, bottom) == (90, -90)                                   # the stock band: the option was not read
    assert [c[0] for c in calls] == ["getTopLatitude", "getBottomLatitude"] and [c[2] for c in calls] == [90, -90]
    assert all(c[1] == "unreadable(no_such_option_index_1_out_of_range)" for c in calls)
    top, _bottom, calls = run_hook_stub(monkeypatch, capsys, 0)         # a readable non-default value is read back as before
    assert top == 30 and [c[1] for c in calls] == ["0", "0"]


# ------------------------------------------------------------------------------------------------ trimmed plan (2026-12-16): block texts, late acks, A5

def block_of(said: list[str], step: str) -> str:
    """The first operator block printed for `step`: its head line and its detail lines, up to the closing banner."""
    i = next(n for n, s in enumerate(said) if f">>> OPERATOR (step {step})" in s)
    out = []
    for s in said[i:]:
        if s.startswith("=" * 10):
            break
        out.append(s)
    return "\n".join(out)


def stock_chain(world, lay, late_ack: str | None = None):
    c2c_chain(world, lay)
    world.on("(step C-stock-make.new)", lambda w: (w.save_file("cmlspike-stock-loadlog.CivBeyondSwordSave").write_bytes(b"S" * 50)))
    world.on("(step C-stock-make.screens)", lambda w: AckChannel(w.run_dir).post("done"))
    exit_on(world, "(step C-stock-make.exit)")
    world.on("(step C-stock-control.load)", lambda w: w.add("loadlog-stock call beforeInit args=()"))
    if late_ack:   # the operator confirms what they saw only after the step passed on the inferred detection
        world.on("DETECTED C-stock-control.load", lambda w: AckChannel(w.run_dir).post(late_ack))
    exit_on(world, "(step C-stock-control.exit)")
    world.on("(step C-stock-missing.load)", lambda w: AckChannel(w.run_dir).post("loaded"))
    exit_on(world, "(step C-stock-missing.exit)")


def test_every_block_says_whether_an_ack_is_required_optional_or_not_taken_and_claims_no_detection_it_lacks(lay, world, tmp_path):
    """Re-run 2: the unmodded missing-script block said "if the game loads, the console proves it" (no console unmodded: only an ack could end it),
    and ack-driven blocks said "detection is automatic"."""
    stock_chain(world, lay)
    assert run_main(world, lay, tmp_path, "--only", "C", "--stock") == 0, "\n".join(world.said[-30:])
    missing = block_of(world.said, "C-stock-missing.load")
    assert "console proves it" not in missing and "detection is automatic" not in missing
    assert "an ack is required" in missing
    screens = block_of(world.said, "C-stock-make.screens")          # ack-driven: nothing in the game says the screens were opened
    assert "detection is automatic" not in screens and "does not notice" not in screens and "an ack is required" in screens
    make = block_of(world.said, "C-stock-make.new")                  # the file appearing ends it: no ack is taken, only `not offered`
    assert "no ack is taken" in make and "not offered" in make
    console = block_of(world.said, "C-c2c-missing.load")             # C2C: the console does prove a load here
    assert "an ack is optional" in console
    for step in ("C-stock-missing.load", "C-stock-make.screens", "C-stock-make.new", "C-c2c-missing.load", "C-c2c-make.new"):
        b = block_of(world.said, step)
        assert ("an ack is required" in b) + ("an ack is optional" in b) + ("no ack is taken" in b) == 1, (step, b)


def test_the_dry_run_blocks_of_ack_driven_steps_do_not_say_the_script_notices_anything(lay, tmp_path, capsys):
    assert psp.main(["--dry-run", "--only", "A", "--ack-dir", str(tmp_path / "run"), "--spikes-dir", str(tmp_path / "spikes")], layout=lay.layout) == 0
    out = capsys.readouterr().out
    a1 = out.split(">>> OPERATOR (step A1)")[1].split("=" * 10)[0]
    assert "does not notice" not in a1 and "an ack is required" in a1


def test_an_operator_confirmation_that_arrives_after_an_inferred_detection_is_recorded(lay, world, tmp_path):
    """Re-run 2: C5.loads passed on [inferred] stub calls; the owner's "loaded" came 15 s later and was dropped at the next block."""
    stock_chain(world, lay, late_ack="loaded, the map is up")
    assert run_main(world, lay, tmp_path, "--only", "C", "--stock") == 0, "\n".join(world.said[-30:])
    r = results(tmp_path)
    assert r["C5.loads"]["label"] == "inferred", "\n".join(s for s in world.said if "C-stock-control" in s or "DETECTED" in s)
    assert "C5.loads.operator" in r, "\n".join(s for s in world.said if "C-stock-control" in s or "DETECTED" in s or "ack" in s)
    assert r["C5.loads.operator"]["label"] == "operator" and "loaded, the map is up" in r["C5.loads.operator"]["answer"]


def test_load_a_mod_that_ends_the_game_with_no_new_process_is_a_stop_not_a_wait_for_ever(lay, world, tmp_path):
    """Re-run 2: the owner quit the game at A5 instead of Load a Mod; A5 waited for ever for a new pid that never came."""
    world.boot_lines = {"A-unmodded": boot(["order-bts import name='n' file='f' cwd='/x' civ4ml=no t=1"])}
    ack_list(world, "A1")
    world.on("(step A2)", lambda w: w.add("hidden-bts getNumCustomMapOptions civ4ml=no"))
    world.on("(step A5)", lambda w: w.exit_game())       # the game is gone, and nothing starts again
    rc = run_main(world, lay, tmp_path, "--only", "A")
    assert rc == report.EXIT_STOP, "\n".join(world.said[-20:])
    assert any("STOP" in s and "ended with no new process" in s for s in world.said)


# ------------------------------------------------------------------------------------------------ trimmed plan: an interrupt leaves the run resumable

def test_an_interrupt_leaves_the_run_resumable_and_the_resume_applies_no_new_run(lay, world, tmp_path):
    """Re-run 2 (2026-12-16): after a Ctrl-C the cleanup ran `profile restore`, which ended the profile run, so `--resume` failed with "the run
    lock ... is not run ...'s: the run has ended". An interrupt or a STOP now leaves the placed files, the profile run and the lock; only a
    finished run, or `--cleanup`, ends it."""
    def quit_and_interrupt(w):
        w.exit_game()                      # the operator ends the game, then presses Ctrl-C
        raise KeyboardInterrupt()
    world.on("(step D0b)", quit_and_interrupt)
    assert run_main(world, lay, tmp_path, "--only", "D") == report.EXIT_INTERRUPTED
    assert lay.files() != [], "the placed files stay for the resume"
    assert ["restore", "--run-dir", str(tmp_path / "run")] not in world.profile_calls, "the interrupt did not end the profile run"
    assert any("--resume" in s and "--cleanup" in s for s in world.said)
    world.hooks.clear()
    world.said.clear()
    world.boot_lines = {"D-raise": boot(["raise-bts raising at import now"])}
    d_acks(world)
    exit_on(world, "(step D-raise.exit)")
    assert run_main(world, lay, tmp_path, "--only", "D", resume=True) == 0, "\n".join(world.said[-20:])
    assert not any("the run has ended" in s for s in world.said)
    assert lay.files() == [] and str(tmp_path / "run") in world.ended_runs, "the finished run removed its files and ended its profile run"


def test_cleanup_ends_a_run_an_interrupt_left_open(lay, world, tmp_path):
    def quit_and_interrupt(w):
        w.exit_game()
        raise KeyboardInterrupt()
    world.on("(step D0b)", quit_and_interrupt)
    assert run_main(world, lay, tmp_path, "--only", "D") == report.EXIT_INTERRUPTED
    assert lay.files() != []
    world.said.clear()
    assert run_main(world, lay, tmp_path, "--cleanup") == 0, "\n".join(world.said[-20:])
    assert lay.files() == [] and str(tmp_path / "run") in world.ended_runs


def test_two_runs_within_one_second_get_their_own_run_folders(lay, world, tmp_path, monkeypatch):
    real = psp.time.strftime
    monkeypatch.setattr(psp.time, "strftime", lambda fmt, *a: "20261224-120000" if fmt == "%Y%m%d-%H%M%S" else real(fmt, *a))
    # each run stops at its state file, just after it has made its folder
    monkeypatch.setattr(psp, "State", lambda path: types.SimpleNamespace(unreadable=True, path=path))
    args = make_args(tmp_path)
    at = args.index("--run-dir")
    del args[at:at + 2]
    for _ in range(2):
        psp.main(args, env=world, layout=lay.layout)
    made = sorted(p.name for p in (tmp_path / "spikes" / "runs").iterdir())
    assert made == ["20261224-120000", "20261224-120000-2"], made

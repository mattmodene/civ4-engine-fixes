"""harness/await_load.py: the load verdict, run against a scripted AgentRepl status and a synthetic engine (no game, no
console). The verdict comes from the game's own state (game_epoch, context, a fresh map dump compared with --expect), never
from a command's result word."""

from __future__ import annotations

import subprocess

import await_load as al
import map_dump as md
import pytest
import repl_client
import row_census as rc
import spike
from support import ROOT
from test_map_tools import FakeRepl, World, dump_of, written


def status(epoch, context="game", session="aaaa", fp="6x5 t1 Fake", **extra):
    fields = {"session": session, "enabled": "true", "context": context, "game_epoch": str(epoch), "game_fp": fp}
    fields.update(extra)
    return 0, fields


class StatusRepl(FakeRepl):
    """A FakeRepl whose status follows a script: each `status_fields()` call returns the next entry (the last one repeats). An
    entry may be a callable that also swaps the engine (a load happening)."""

    def __init__(self, world, script, **kw):
        super().__init__(world, **kw)
        self.script, self.reads = list(script), 0

    def status_fields(self):
        entry = self.script[min(self.reads, len(self.script) - 1)]
        self.reads += 1
        return entry() if callable(entry) else entry


class Clock:
    """A fake clock: `sleep` advances it, so a timeout runs in no real time."""

    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


def run(tmp_path, repl, expect_world, *extra, clock=None, witness=None):
    """`witness` is the load witness `main` reads; None by default, so these tests never read the machine's real loader log (the default
    witness would, through local.ini, and a blind log would refuse with no-witness)."""
    expect = written(tmp_path, "expect.json", dump_of(expect_world, label="expect"))
    clock = clock or Clock()
    out = tmp_path / "work" / "fresh.json"
    argv = ["--expect", str(expect), "--dump-out", str(out), "--poll", "2", *extra]
    code = al.main(argv, repl_factory=lambda args: repl, clock=clock, sleep=clock.sleep, witness_factory=lambda args: witness)
    return code, out


def test_loaded_when_the_epoch_rises_in_a_game_and_the_fresh_map_equals_the_expected_one(tmp_path, capsys):
    world = World(6, 5)
    repl = StatusRepl(world, [status(3, context="menu"), status(3, context="menu"), status(4)])
    code, out = run(tmp_path, repl, World(6, 5))
    said = capsys.readouterr().out
    assert code == al.EXIT_LOADED == 0
    assert "verdict=loaded" in said and "baseline 3" in said and "informative only" in said and "RESULT: EQUAL" in said
    assert md.load_dump(out)["grid"] == {"w": 6, "h": 5}   # the fresh dump was written
    assert (tmp_path / "work" / "fresh.timings.json").exists()


def test_wrong_game_when_the_epoch_rose_but_the_map_differs(tmp_path, capsys):
    other = World(6, 5).set(2, 2, terrain=1, plot=0)
    repl = StatusRepl(other, [status(0, context="menu"), status(1)])
    code, out = run(tmp_path, repl, World(6, 5))
    said = capsys.readouterr().out
    assert code == al.EXIT_WRONG_GAME == 21
    assert "verdict=wrong-game" in said and "RESULT: DIVERGED" in said
    assert out.exists()   # the dump of the wrong game is kept as evidence


def test_wrong_game_when_the_map_has_another_size(tmp_path, capsys):
    repl = StatusRepl(World(8, 5), [status(0, context="menu"), status(1)])
    code, _out = run(tmp_path, repl, World(6, 5))
    assert code == 21 and "verdict=wrong-game" in capsys.readouterr().out


def test_not_loaded_when_the_epoch_never_rises_before_the_timeout(tmp_path, capsys):
    clock = Clock()
    repl = StatusRepl(World(6, 5), [status(2)])   # a game is running, the same one: nothing new loaded
    code, out = run(tmp_path, repl, World(6, 5), "--timeout", "20", clock=clock)
    said = capsys.readouterr().out
    assert code == al.EXIT_NOT_LOADED == 22 and "verdict=not-loaded" in said
    assert clock.t >= 20 and not out.exists()
    assert not any("for y in range(" in r for r in repl.requests), "no map is read when no new game appeared"


def test_the_same_game_that_matches_is_not_a_load(tmp_path):
    """The map already equals --expect, but the epoch did not rise: that is not a load (the old game could be showing)."""
    repl = StatusRepl(World(6, 5), [status(5)])
    code, _ = run(tmp_path, repl, World(6, 5), "--timeout", "10")
    assert code == 22


def test_since_epoch_sets_the_baseline_and_an_already_risen_epoch_loads_at_once(tmp_path):
    repl = StatusRepl(World(6, 5), [status(1)])
    code, _ = run(tmp_path, repl, World(6, 5), "--since-epoch", "0")
    assert code == 0 and repl.reads <= 3
    repl2 = StatusRepl(World(6, 5), [status(1)])
    sub = tmp_path / "b"
    sub.mkdir()
    code2, _ = run(sub, repl2, World(6, 5), "--since-epoch", "1", "--timeout", "6")
    assert code2 == 22


def test_a_new_game_process_counts_from_zero_again(tmp_path, capsys):
    repl = StatusRepl(World(6, 5), [status(7, session="old"), status(1, session="new")])
    code, _ = run(tmp_path, repl, World(6, 5))
    assert code == 0 and "restarted" in capsys.readouterr().out


def test_old_agentrepl_without_the_epoch_is_refused_with_exit_12(tmp_path, capsys):
    rc_, fields = status(1)
    del fields["game_epoch"]
    repl = StatusRepl(World(6, 5), [(rc_, fields)])
    code, _ = run(tmp_path, repl, World(6, 5))
    err = capsys.readouterr().err
    assert code == al.EXIT_OLD_REPL == 12 and "game_epoch" in err and "older" in err
    assert not any("for y in range(" in r for r in repl.requests)


def test_a_game_epoch_that_is_not_a_number_is_refused_not_guessed(tmp_path, capsys):
    repl = StatusRepl(World(6, 5), [(0, {**status(1)[1], "game_epoch": "abc"})])
    code, _ = run(tmp_path, repl, World(6, 5))
    assert code == 12 and "not a whole number" in capsys.readouterr().err


def test_a_non_ascii_digit_epoch_is_refused_not_a_crash(tmp_path, capsys):
    """str.isdigit() is true for a superscript two, which int() rejects: that must be exit 12, not a traceback."""
    repl = StatusRepl(World(6, 5), [(0, {**status(1)[1], "game_epoch": "²"})])
    code, _ = run(tmp_path, repl, World(6, 5))
    assert code == 12 and "not a whole number" in capsys.readouterr().err


def test_game_fp_alone_decides_nothing(tmp_path):
    """A matching fingerprint with no epoch rise is not a load, and a missing game_fp does not refuse."""
    rc_, fields = status(1, fp="-")
    del fields["game_fp"]
    repl = StatusRepl(World(6, 5), [status(0, context="menu"), (rc_, fields)])
    code, _ = run(tmp_path, repl, World(6, 5))
    assert code == 0
    same_fp = StatusRepl(World(6, 5), [status(4, fp="6x5 t1 Fake")])
    sub = tmp_path / "x"
    sub.mkdir()
    assert run(sub, same_fp, World(6, 5), "--timeout", "4")[0] == 22


def test_an_epoch_rise_in_the_menu_never_becomes_a_pass(tmp_path, capsys):
    repl = StatusRepl(World(6, 5), [status(0, context="menu"), status(1, context="menu")])
    code, _ = run(tmp_path, repl, World(6, 5), "--timeout", "10")
    assert code == al.EXIT_UNVERIFIED == 23 and "verdict=unverified" in capsys.readouterr().out
    assert not any("for y in range(" in r for r in repl.requests)


def test_a_dump_that_cannot_be_taken_is_unverified_and_one_that_works_later_loads(tmp_path):
    down = StatusRepl(World(6, 5), [status(0, context="menu"), status(1)], down=True)
    assert run(tmp_path, down, World(6, 5), "--timeout", "8")[0] == 23

    class Flaky(StatusRepl):
        def request(self, code, **kw):
            if self.reads < 4:
                return 3, "", "game not polling"
            return super().request(code, **kw)

    flaky = Flaky(World(6, 5), [status(0, context="menu"), status(1)])
    sub = tmp_path / "f"
    sub.mkdir()
    assert run(sub, flaky, World(6, 5), "--timeout", "30")[0] == 0


def test_an_epoch_that_moves_while_the_map_is_read_is_not_taken_as_the_load(tmp_path, capsys):
    steps = [status(0, context="menu"), status(1), status(2), status(2), status(2)]
    repl = StatusRepl(World(6, 5), steps)
    code, out = run(tmp_path, repl, World(6, 5), "--timeout", "30")
    said = capsys.readouterr().out
    assert "moved from 1 to 2" in said
    assert code == 0 and md.load_dump(out)   # the dump taken after the epoch settled is the one that is judged


def test_a_stale_heartbeat_is_not_a_reading(tmp_path):
    """civ4dbg exits non-zero on a stale heartbeat or a switched-off console: whatever the file still says is ignored."""
    stale = (3, status(1)[1])
    repl = StatusRepl(World(6, 5), [status(0, context="menu"), stale])
    assert run(tmp_path, repl, World(6, 5), "--timeout", "6")[0] == 22
    assert not any("for y in range(" in r for r in repl.requests)


def test_a_bad_expect_file_is_a_usage_error_before_any_polling(tmp_path, capsys):
    repl = StatusRepl(World(6, 5), [status(1)])
    bad = tmp_path / "bad.json"
    bad.write_text("{}")
    assert al.main(["--expect", str(bad), "--dump-out", str(tmp_path / "o.json")], repl_factory=lambda a: repl) == 2
    assert repl.reads == 0
    assert al.main(["--expect", str(tmp_path / "nope.json")], repl_factory=lambda a: repl) == 2


def test_an_existing_dump_out_is_never_overwritten(tmp_path, capsys):
    expect = written(tmp_path, "expect.json", dump_of(World(6, 5)))
    taken = tmp_path / "taken.json"
    taken.write_text("x")
    repl = StatusRepl(World(6, 5), [status(1)])
    assert al.main(["--expect", str(expect), "--dump-out", str(taken)], repl_factory=lambda a: repl) == 2
    assert taken.read_text() == "x" and repl.reads == 0


@pytest.mark.parametrize("bad", [["--timeout", "0"], ["--poll", "0"], ["--since-epoch", "-1"], ["--budget", "11"]])
def test_bad_options_are_usage_errors(tmp_path, bad):
    expect = written(tmp_path, "expect.json", dump_of(World(6, 5)))
    assert al.main(["--expect", str(expect), *bad], repl_factory=lambda a: StatusRepl(World(6, 5), [status(1)])) == 2


def test_each_verdict_has_its_own_exit_code():
    codes = list(al.VERDICT_CODES.values()) + [al.EXIT_OLD_REPL, al.EXIT_USAGE, al.EXIT_IO]
    assert len(set(codes)) == len(codes)


def test_the_status_reader_parses_civ4dbgs_output(monkeypatch):
    out = ("directory: /x\nENABLE: present\nsession: abc\ncontext: game\ngame_epoch: 2\ngame_fp: 6x5 t1 Fake\n"
           "heartbeat_age_s: 0.4\n")
    repl = repl_client.Repl(ROOT / "nothing.py", ROOT / "nowhere")
    monkeypatch.setattr(repl, "_run", lambda *a, **k: (0, out, ""))
    rc_, fields = repl.status_fields()
    assert rc_ == 0 and fields["game_epoch"] == "2" and fields["game_fp"] == "6x5 t1 Fake" and fields["context"] == "game"


def test_the_command_is_wired_into_the_driver_and_the_dispatcher(tmp_path, monkeypatch):
    seen = []
    import await_load
    monkeypatch.setattr(await_load, "main", lambda argv: seen.append(argv) or 22)
    assert spike.main(["await-load", "--expect", "x"]) == 22 and seen == [["--expect", "x"]]
    done = subprocess.run([str(ROOT / "harness" / "civ4-test"), "spike", "await-load", "--help"], capture_output=True, text=True)
    assert done.returncode == 0 and "--since-epoch" in done.stdout
    done = subprocess.run([str(ROOT / "harness" / "civ4-test"), "help"], capture_output=True, text=True)
    assert "await-load" in done.stdout and "21 wrong-game" in done.stdout


def test_it_reads_through_the_shared_map_dump_and_diff_not_a_copy():
    text = (ROOT / "harness" / "await_load.py").read_text()
    assert al.md is md and al.rc is rc and "map_diff.compare" in text and "md.take_dump" in text
    for word in ("--write", "write=True", "no_budget"):
        assert word not in text.replace("Nothing here writes", ""), "the verdict must stay read only"


# ---- the same-turn reload (run s5-20261215): game_epoch cannot rise on it; the automation module's map line records it (owner ruling
# 2026-12-15: that line is the only witness) ----

import load_witness as lw  # noqa: E402

M = "seq=1 2026-12-15T07:47:30.860Z tid=340 INFO core mod: level=info module=automation automation: "


def _log_dir(game):
    d = game / "civ4ml"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _log(game, name="civ4ml-version-20261215T074135Z-0000000336.log", lines=()):
    p = _log_dir(game) / name
    p.write_text("".join(line + "\n" for line in lines))
    return p


def _ready(origin, loads, new_maps=0, missed=0):
    return M + f"map-ready origin={origin} game={loads + new_maps} new-maps={new_maps} loads={loads} resets=0 missed={missed}"


def _state(word, loads=0, missed=0):
    return M + f"map-watch state={word} game=0 loads={loads} missed={missed}"


def _append(log, line):
    log.write_text(log.read_text() + line + "\n")


def written_dump(tmp_path):
    return dump_of(World(6, 5), label="expect")


def _verdict(tmp_path, witness, script, timeout=30):
    clock = Clock()
    return al.await_load(StatusRepl(World(6, 5), script), written_dump(tmp_path), since_epoch=None, timeout=timeout, poll=2,
                         dump=lambda: dump_of(World(6, 5), label="x"), clock=clock, sleep=clock.sleep, say=lambda m: None, witness=witness)


def test_a_same_turn_reload_is_loaded_by_the_module_line_though_the_epoch_never_rises(tmp_path):
    game = tmp_path / "game"
    log = _log(game, lines=[_state("on"), _ready("load", 1)])   # the launch's own load: before the mark
    witness = lw.LoadWitness(game)
    witness.mark()

    def reload():
        _append(log, _ready("load", 2))
        return status(1)

    verdict = _verdict(tmp_path, witness, [status(1), status(1), reload, status(1)])
    assert verdict.word == "loaded" and "automation module" in verdict.detail


def test_only_the_automation_module_line_counts(tmp_path):
    """No other module's line is a witness (owner ruling 2026-12-15): a latitude adapter's `origin=load` line counts for nothing."""
    game = tmp_path / "game"
    log = _log(game, lines=[_state("on")])
    witness = lw.LoadWitness(game)
    witness.mark()
    _append(log, "seq=2 INFO core mod: level=info module=c2c-latitude latitude-rows read origin=load outcome=band rows=0..55")
    _append(log, "seq=3 INFO core mod: level=info module=automations automation: map-ready origin=load game=1 new-maps=0 loads=1 resets=0 missed=0")
    assert witness.new_loads() == 0
    _append(log, _ready("load", 1))
    assert witness.new_loads() == 1


def test_a_new_map_is_not_a_load_and_the_counter_not_the_lines_is_read(tmp_path):
    game = tmp_path / "game"
    log = _log(game, lines=[_ready("load", 4)])
    witness = lw.LoadWitness(game)
    witness.mark()
    _append(log, _ready("new-map", 4, new_maps=1))
    assert witness.new_loads() == 0
    _append(log, _ready("load", 6, new_maps=1))   # two loads closed since (one line lost to the log is still counted)
    assert witness.new_loads() == 2


def test_a_new_session_log_counts_from_zero(tmp_path):
    game = tmp_path / "game"
    _log(game, name="civ4ml-version-20261215T070000Z-0000000001.log", lines=[_ready("load", 3)])
    witness = lw.LoadWitness(game)
    witness.mark()
    _log(game, name="civ4ml-version-20261215T080000Z-0000000002.log", lines=[_ready("new-map", 0, new_maps=1)])
    assert witness.new_loads() == 0
    _log(game, name="civ4ml-version-20261215T080000Z-0000000002.log", lines=[_ready("new-map", 0, new_maps=1), _ready("load", 1, new_maps=1)])
    assert witness.new_loads() == 1


def test_no_log_or_no_module_line_is_reported_not_guessed(tmp_path):
    game = tmp_path / "game"
    w = lw.LoadWitness(game)
    w.mark()
    assert w.new_loads() is None and not w.capable()
    _log(game, lines=["seq=1 INFO core session: kind=single"])
    assert w.new_loads() == 0
    assert not w.capable() and w.snapshot().state == "absent"


def test_the_watch_state_decides_whether_a_load_can_be_seen(tmp_path):
    game = tmp_path / "game"
    log = _log(game, lines=[_state("pending")])
    w = lw.LoadWitness(game)
    assert not w.capable() and w.snapshot().state == "pending"
    _append(log, _state("on"))
    assert w.capable()
    _append(log, _state("unavailable"))
    assert not w.capable() and w.snapshot().state == "unavailable"
    _append(log, _ready("load", 1))   # a map closed after it: the watch was on
    assert w.capable()
    _append(log, M + "map-watch off reason=register-refused status=3")
    assert not w.capable() and w.snapshot().state == "off"


def test_not_loaded_says_it_cannot_see_a_load_when_the_module_line_is_absent(tmp_path):
    game = tmp_path / "game"
    _log(game, lines=["seq=1 INFO core session: kind=single"])
    witness = lw.LoadWitness(game)
    witness.mark()
    v = _verdict(tmp_path, witness, [status(1)], timeout=6)
    assert v.word == "not-loaded" and "cannot see a load" in v.detail and "wrote no map line" in v.detail


def test_not_loaded_says_it_cannot_see_a_load_when_the_watch_is_unavailable(tmp_path):
    game = tmp_path / "game"
    _log(game, lines=[_state("unavailable")])
    witness = lw.LoadWitness(game)
    witness.mark()
    v = _verdict(tmp_path, witness, [status(1)], timeout=6)
    assert v.word == "not-loaded" and "cannot see a load" in v.detail and "unavailable" in v.detail


def test_not_loaded_when_the_watch_is_on_and_recorded_no_load(tmp_path):
    game = tmp_path / "game"
    _log(game, lines=[_state("on"), _ready("load", 1)])
    witness = lw.LoadWitness(game)
    witness.mark()
    v = _verdict(tmp_path, witness, [status(1)], timeout=6)
    assert v.word == "not-loaded" and "cannot see a load" not in v.detail


def test_a_missed_map_call_since_the_mark_is_unverified(tmp_path):
    game = tmp_path / "game"
    log = _log(game, lines=[_state("on", missed=1)])   # a miss before the mark is the baseline, not this load's
    witness = lw.LoadWitness(game)
    witness.mark()

    def reload():
        _append(log, _ready("load", 1, missed=2))
        return status(1)

    v = _verdict(tmp_path, witness, [status(1), reload, status(1)])
    assert v.word == "unverified" and "missed 1 map call" in v.detail


def test_a_missed_map_call_with_no_load_seen_is_unverified_not_not_loaded(tmp_path):
    game = tmp_path / "game"
    log = _log(game, lines=[_state("on")])
    witness = lw.LoadWitness(game)
    witness.mark()

    def miss():
        _append(log, _state("on", missed=1))
        return status(1)

    v = _verdict(tmp_path, witness, [status(1), miss, status(1)], timeout=6)
    assert v.word == "unverified" and "may have gone unseen" in v.detail


def test_an_unmarked_witness_counts_nothing(tmp_path):
    """Before `mark()` there is no baseline: the whole of an old session's counters must not read as new loads."""
    game = tmp_path / "game"
    _log(game, lines=[_ready("load", 3)])
    assert lw.LoadWitness(game).new_loads() == 0


def test_a_since_count_from_an_older_process_is_dropped_when_the_newest_log_holds_less(tmp_path):
    """--since-loads 5 read from the dead process; the new process's counter is 1: that is a load, not hidden under a base of 5."""
    game = tmp_path / "game"
    _log(game, lines=[_ready("load", 1)])
    w = lw.LoadWitness(game)
    w.mark(5)
    assert w.new_loads() == 1


def test_a_since_count_is_the_module_counter_before_the_load(tmp_path):
    game = tmp_path / "game"
    _log(game, lines=[_ready("load", 3)])
    w = lw.LoadWitness(game)
    w.mark(2)   # the counter read before the load command: the third load happened since
    assert w.new_loads() == 1


def test_one_snapshot_reads_the_log_once(tmp_path, monkeypatch):
    game = tmp_path / "game"
    _log(game, lines=[_ready("load", 1)])
    w = lw.LoadWitness(game)
    w.mark()
    reads = []
    real = w._read
    monkeypatch.setattr(w, "_read", lambda: (reads.append(1), real())[1])
    r = w.snapshot()
    assert (r.loads, r.missed, r.capable) == (0, 0, True) and len(reads) == 1


def test_a_missed_map_call_while_the_dump_is_read_is_unverified(tmp_path):
    game = tmp_path / "game"
    log = _log(game, lines=[_state("on")])
    witness = lw.LoadWitness(game)
    witness.mark()
    _append(log, _ready("load", 1))

    def dump():
        _append(log, _state("on", loads=1, missed=1))   # the watch loses a map call while the map is read
        return dump_of(World(6, 5), label="x")

    clock = Clock()
    v = al.await_load(StatusRepl(World(6, 5), [status(1)]), written_dump(tmp_path), since_epoch=None, timeout=6, poll=2, dump=dump,
                      clock=clock, sleep=clock.sleep, say=lambda m: None, witness=witness)
    assert v.word == "unverified" and "missed" in v.detail


# ---- `await-load` refuses up front when no witness can see a load (the word and exit code of `auto load`, AUT-002 Decision 5) ----

def test_await_load_refuses_up_front_when_no_witness_can_see_a_load(tmp_path, capsys):
    """Fails before the change: the command polled the whole --timeout (here 180 s of fake time) and ended `not-loaded` (exit 22)."""
    game = tmp_path / "game"
    _log(game, lines=["seq=1 INFO core session: kind=single"])      # a loader log with no map watch line at all: blind
    clock = Clock()
    repl = StatusRepl(World(6, 5), [status(1)])
    code, out = run(tmp_path, repl, World(6, 5), "--timeout", "180", clock=clock, witness=lw.LoadWitness(game))
    cap = capsys.readouterr()
    assert code == al.EXIT_NO_WITNESS == lw.EXIT_NO_WITNESS == 24
    assert "no-witness" in cap.err and "nothing was waited for" in cap.err and "verdict=" not in cap.out
    assert repl.reads == 0 and clock.t == 0.0 and not out.exists()   # no status read, no time spent, no dump


def test_await_load_and_auto_load_refuse_with_one_word_and_one_text_from_shared_code():
    import auto
    assert auto.NO_WITNESS is lw.NO_WITNESS or auto.NO_WITNESS == lw.NO_WITNESS == "no-witness"
    assert auto.EXIT_NO_WITNESS == al.EXIT_NO_WITNESS == 24
    text = lw.no_witness_refusal("await-load", "nothing was waited for")
    assert text.startswith("await-load: no-witness: ") and "nothing was waited for" in text
    assert "no_witness_refusal" in open(auto.__file__).read() and "no_witness_refusal" in open(al.__file__).read()   # reused, not duplicated


@pytest.mark.parametrize("line", [_state("pending"), _state("unavailable"), M + "map-watch off reason=register-refused status=3"])
def test_await_load_refuses_for_each_blind_watch_state(tmp_path, capsys, line):
    game = tmp_path / "game"
    _log(game, lines=[line])
    code, _out = run(tmp_path, StatusRepl(World(6, 5), [status(1)]), World(6, 5), witness=lw.LoadWitness(game))
    assert code == 24 and "no-witness" in capsys.readouterr().err


def test_await_load_with_an_armed_witness_still_waits_and_decides(tmp_path):
    game = tmp_path / "game"
    _log(game, lines=[_state("on")])
    repl = StatusRepl(World(6, 5), [status(3, context="menu"), status(4)])
    code, _out = run(tmp_path, repl, World(6, 5), witness=lw.LoadWitness(game))
    assert code == 0


def test_the_default_witness_of_main_is_the_installed_mods_game_log(tmp_path, monkeypatch):
    """The refusal reads the witness `default_witness` builds (the real command's route): a blind log there refuses."""
    game = tmp_path / "game"
    _log(game, lines=["seq=1 INFO core session: kind=single"])
    monkeypatch.setattr(al, "default_witness", lambda args: lw.LoadWitness(game))
    expect = written(tmp_path, "expect.json", dump_of(World(6, 5), label="expect"))
    assert al.main(["--expect", str(expect), "--dump-out", str(tmp_path / "o.json")],
                   repl_factory=lambda a: StatusRepl(World(6, 5), [status(1)])) == 24

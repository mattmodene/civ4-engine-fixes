"""The load witness also reads the loader's own map-event line (the run m2-20261218-164458 L1a, a game with no automation module).

The log lines are reduced and synthetic (the shapes `core/modhost.cpp` writes; no mod bytes). AgentRepl's ``game_epoch`` stays fixed, as
in a same-turn quick-load. Cases: loader line only, module line only, both agreeing, both disagreeing, neither armed (``no-witness``,
up front, no wait) and the same-turn reload twice. Nothing touches a game or the process table."""

from __future__ import annotations

import auto
import await_load as al
import load_witness as lw
import pytest
from test_auto import GAME_STATUS, expect_file, go, make
from test_await_load import Clock, StatusRepl, status
from test_map_tools import World, dump_of

PFX = "seq={n:010d} 2026-12-18T21:45:{s:02d}.000Z tid=340 INFO core module: "
MOD = "seq={n:010d} 2026-12-18T21:45:{s:02d}.000Z tid=340 INFO core mod: level=info module=automation automation: "
ARMED = "phase=map-watch interposing exports=3 path=getprocaddress writes=exe-only"
UNAVAILABLE = "phase=map-watch unavailable reason=no-window"


def loader_ready(origin, game, loads, new_maps=1, missed=0):
    return f"phase=map-event event=ready origin={origin} init_data=0 game={game} new_maps={new_maps} loads={loads} resets={loads} missed={missed} handlers=0"


def module_ready(origin, game, loads, new_maps=1, missed=0):
    return f"map-ready origin={origin} game={game} new-maps={new_maps} loads={loads} resets={loads} missed={missed}"


def put(path, loader=(), module=(), start=1):
    """Append lines: the loader's (with the loader prefix) and the module's (with the module prefix)."""
    text = path.read_text() if path.exists() else ""
    n = start
    for t in loader:
        text += PFX.format(n=n, s=10 + n % 40) + t + "\n"
        n += 1
    for t in module:
        text += MOD.format(n=n, s=10 + n % 40) + t + "\n"
        n += 1
    path.write_text(text)


def game_log(tmp_path, loader=(), module=()):
    d = tmp_path / "game" / "civ4ml"
    d.mkdir(parents=True)
    log = d / "civ4ml-version-20261218T214503Z-0000000336.log"
    put(log, loader, module)
    return tmp_path / "game", log


def verdict(game, log, after, timeout=60, script_len=3):
    """Mark, then run await_load while ``after`` (a function writing lines) happens at the second status read; the epoch stays 1."""
    w = lw.LoadWitness(game)
    w.mark()
    clock = Clock()
    world = World(6, 5)

    def happens():
        after(log)
        return status(1)

    return al.await_load(StatusRepl(world, [status(1), happens, status(1)]), dump_of(world, label="expect"), since_epoch=1, timeout=timeout,
                         poll=2, dump=lambda: dump_of(world, label="x"), clock=clock, sleep=clock.sleep, say=lambda m: None, witness=w)


BOOT = [ARMED, loader_ready("new-map", 1, 0, missed=0)]


def test_loader_line_only_is_loaded_with_the_epoch_fixed(tmp_path):
    """The L1a case: no module, the loader's own `event=ready origin=load ... loads=1` line is the only evidence."""
    game, log = game_log(tmp_path, BOOT)
    v = verdict(game, log, lambda p: put(p, [loader_ready("load", 2, 1)], start=20))
    assert v.word == "loaded" and (v.epoch, v.baseline) == (1, 1)
    assert "loader" in v.detail


def test_module_line_only_is_still_loaded(tmp_path):
    game, log = game_log(tmp_path, module=["map-watch state=on game=0 loads=0 missed=0"])
    v = verdict(game, log, lambda p: put(p, module=[module_ready("load", 2, 1)], start=20))
    assert v.word == "loaded" and "automation module" in v.detail


def test_both_sources_agreeing_is_loaded(tmp_path):
    game, log = game_log(tmp_path, BOOT, ["map-watch state=on game=1 loads=0 missed=0"])
    v = verdict(game, log, lambda p: put(p, [loader_ready("load", 2, 1)], [module_ready("load", 2, 1)], start=20))
    assert v.word == "loaded"


def test_the_module_line_lagging_the_loader_line_is_still_loaded(tmp_path):
    """The module writes at its tick, after the loader's line: a poll between the two sees them differ; the next sees them agree."""
    game, log = game_log(tmp_path, BOOT, ["map-watch state=on game=1 loads=0 missed=0"])
    w = lw.LoadWitness(game)
    w.mark()
    put(log, [loader_ready("load", 2, 1)], start=20)
    r = w.snapshot()
    assert r.loads == 0 and r.disagree          # not a proof yet
    put(log, module=[module_ready("load", 2, 1)], start=30)
    r = w.snapshot()
    assert r.loads == 1 and not r.disagree


def test_both_sources_disagreeing_is_not_loaded_it_is_unverified(tmp_path):
    """The loader says two loads since the mark, the module's line says one and stays there: no verdict can rest on either."""
    game, log = game_log(tmp_path, BOOT, ["map-watch state=on game=1 loads=0 missed=0"])
    v = verdict(game, log, lambda p: put(p, [loader_ready("load", 2, 1), loader_ready("load", 3, 2)], [module_ready("load", 2, 1)], start=20))
    assert v.word == "unverified" and v.code == 23 and "disagree" in v.detail


def test_two_same_turn_reloads_in_a_row_each_count(tmp_path):
    game, log = game_log(tmp_path, BOOT)
    put(log, [loader_ready("load", 2, 1)], start=20)
    v = verdict(game, log, lambda p: put(p, [loader_ready("load", 3, 2)], start=30))   # the second reload; the mark was taken at loads=1
    assert v.word == "loaded"
    w = lw.LoadWitness(game)
    assert w.snapshot().loads == 0   # unmarked: nothing counts


def test_a_loader_line_before_the_mark_is_not_a_load(tmp_path):
    game, log = game_log(tmp_path, BOOT + [loader_ready("load", 2, 1)])
    v = verdict(game, log, lambda p: None, timeout=6)
    assert v.word == "not-loaded"


def test_an_unarmed_loader_log_is_blind(tmp_path):
    game, log = game_log(tmp_path, ["phase=session kind=single"])
    w = lw.LoadWitness(game)
    w.mark()
    assert not w.capable() and w.snapshot().state == "absent"
    put(log, [UNAVAILABLE], start=5)
    assert not w.capable()
    put(log, [ARMED], start=6)
    assert w.capable()


def test_another_modules_line_cannot_spoof_the_loader_line():
    """A module's text is `core mod: level=.. module=<id> <text>`: only the loader's own `core module:` lines are its map lines."""
    import loader_map_line as LM
    spoof = (MOD.format(n=1, s=1) + "echo " + loader_ready("load", 1, 9) + "\n"
             + MOD.format(n=2, s=2) + ARMED + "\n")
    assert LM.counters(spoof) == (0, 0, "pending")
    real = PFX.format(n=3, s=3) + loader_ready("load", 1, 2) + "\n"
    assert LM.counters(spoof + real) == (2, 0, "on")


def test_the_loader_line_parser_is_the_one_logsig_uses():
    import loader_map_line as LM
    from guided import logsig
    assert logsig.ORIGIN.pattern == LM.READY_HEAD   # one definition, not a copy
    line = PFX.format(n=1, s=1) + loader_ready("load", 2, 1)
    assert logsig.origin_of(line) == "load" and LM.counters(line) == (1, 0, "on")


# ------------------------------------------------------------------------------------------------ auto load: no witness up front

def test_auto_load_with_no_witness_refuses_up_front_without_waiting(tmp_path, capsys):
    path, doc = expect_file(tmp_path)
    env = make(tmp_path, reply=(0, "called\n", ""), armed=False)
    env.dump_doc = doc
    code = go(env, "load", str(env.save), "--expect", str(path), "--load-timeout", "180", "--verdict-poll", "2")
    cap = capsys.readouterr()
    assert code == auto.EXIT_NO_WITNESS == 24
    assert "no-witness" in cap.err and "verdict=" not in cap.out
    assert env.r.requests == [] and env.t == 0.0     # nothing sent, no time spent


def test_auto_load_with_the_loader_line_only_is_loaded_exit_0(tmp_path, capsys):
    path, doc = expect_file(tmp_path)
    env = make(tmp_path, {**GAME_STATUS}, reply=(0, "called\n", ""))   # armed by the default loader line
    env.dump_doc = doc
    env.r.on_request = lambda repl, code: env.log(PFX.format(n=2, s=2) + loader_ready("load", 2, 1) + "\n")
    code = go(env, "load", str(env.save), "--expect", str(path), "--load-timeout", "30", "--verdict-poll", "2")
    out = capsys.readouterr().out
    assert code == 0 and "verdict=loaded" in out


@pytest.mark.parametrize("line", [ARMED, "map-watch state=on game=1 loads=0 missed=0"])
def test_armed_by_either_source_lets_auto_load_start(tmp_path, capsys, line):
    path, doc = expect_file(tmp_path)
    env = make(tmp_path, reply=(0, "called\n", ""), armed=False)
    env.dump_doc = doc
    env.log((PFX if line is ARMED else MOD).format(n=1, s=1) + line + "\n")
    assert go(env, "load", str(env.save), "--expect", str(path), "--load-timeout", "10", "--verdict-poll", "2") == 22   # armed, nothing loaded
    assert "verdict=not-loaded" in capsys.readouterr().out

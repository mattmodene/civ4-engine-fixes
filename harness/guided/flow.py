"""The launch, save and verify flow, reusable by any monitored session.

The owner's words (2026-12-03): "I start a game to get the console ready and then scripts use REPL to create saves, run
tests, detect if the correct save is loaded, etc." So everything here goes through AgentRepl, in write mode where a step
changes the game (a save, a turn played, a regeneration), and the operator is asked only for what Python cannot do.

What Python can and cannot do, from the published source of the mod's game DLL (CyGameInterface.cpp, CyGame.cpp, CvGame.cpp,
CvGameInterface.cpp in upstream C2C Sources (read via c2c-fork or upstream, never copied)), the game's Python files and AUT-002 (2026-12-13):
  * Load a named save: inside a running single-player game, `CyInterface().exitingToMainMenu(<absolute path>, False)` is bound
    (its signature is `(std::string, bool)`; the one-argument form raises) and loads the save, confirmed twice by a map dump equal to
    the save's (`Flow.load_named`, through `console_load`'s one fixed request; only `False` has ever been sent). At the main menu the
    same call does nothing. There the first game of a process comes from `/FXSLOAD` at launch (`civ4-test launch-hold --load-save`,
    which hands the save to the manager's launcher), or from a quit and a relaunch in an agent-launched run
    (`lifecycle.quit_and_relaunch`), or from the operator's Load Game. `CyGame.doControl(CONTROL_LOAD_GAME)` only opens the load screen
    and `CONTROL_QUICK_LOAD` loads the quick-save slot, not a file of a chosen name.
  * Start a game (menus, Custom Game, Play Now, Hotseat, LAN, PBEM, a scenario): CyGame has no new-game call; the unattended new game
    is a `quickstart` launch (`civ4-test new-game`, AUT-003); inside a running game the only map-level call is `regenerateMap()`
    (single player, turn 0, no World Builder script: CvGame::canRegenerateMap).
  * Leave to the main menu or quit to the desktop: the automation module's `menu` and `quit` commands (SetDone(true)); the
    console alone has no call that does it (CONTROL_RETIRE only opens a dialog, and `canExitToMainMenu` is a C++ query not bound
    to Python). Python's own `sys.exit` is not used: it would end the game process from inside.
What Python can do, and this module does through the console: `saveGame(path)`, `setAIAutoPlay(player, n)` (turns),
`regenerateMap()`, the census, and reading which game is loaded (`Fingerprint`): the answer to "is this the save the operator
was asked to load, at that turn?".
"""

from __future__ import annotations

import dataclasses
import hashlib
import pathlib
import re
import time
from collections.abc import Callable

import await_load as AW
import console_load as CL
import loader_map_line as LM
import own_game
import waits
from repl_client import kind_code, parse_kind

from . import lifecycle
from .game import NOT_IN_A_GAME, Look, Obs, ReplEnv, Sight
from .loading import ROUTE_CONSOLE, ROUTE_OPERATOR, ROUTE_RELAUNCH, VERDICT_FAIL, LoadContext, LoadResult
from .prompts import AGENT_MARK, REPRINT_EVERY, AckChannel, LiveOperator, is_not_offered, live_operator
from .runner import Stop, not_own_stop


# ------------------------------------------------------------------------------------------------ what game is loaded

@dataclasses.dataclass(frozen=True)
class Fingerprint:
    """Enough of a loaded game to tell it from another: the grid, the turn, the map script and a digest over every plot's
    terrain, plot type and feature. A save made by `Flow.create_save` records its fingerprint; a load is verified by equality."""

    w: int
    h: int
    turn: int
    script: str
    digest: str

    def same_game(self, other: "Fingerprint") -> bool:
        return (self.w, self.h, self.turn, self.script, self.digest) == (other.w, other.h, other.turn, other.script, other.digest)

    def as_dict(self) -> dict:
        return dataclasses.asdict(self)

    @staticmethod
    def from_dict(d: dict) -> "Fingerprint":
        return Fingerprint(int(d["w"]), int(d["h"]), int(d["turn"]), str(d["script"]), str(d["digest"]))

    def short(self) -> str:
        return f"{self.w}x{self.h} turn {self.turn} map {self.digest[:8]}"


# The loader's own map-event line for a map the host's map watch closed: defined once in `loader_map_line` (shared with the load witness).
MAP_READY = LM.READY_HEAD
# The loader's other decisions in its log: the session-kind ask, the gate verdict, the map-event ready line and the interposed
# `?setupGraphical`. A load or a new game makes the loader decide again (`seq` grows), the game that was already up does not.
DECISION_LINE = re.compile(r"^seq=(\d+)\s.*?(?:session-kind result=|gate verdict=|" + MAP_READY + r"|"
                           r"interposed export=\?setupGraphical)", re.M)

map_watch_state = LM.map_watch_state   # the loader's map-watch state (`on`, `unavailable`, `pending`), defined in `loader_map_line`


def no_map_event_evidence(log: str | None) -> str:
    """"" when the map watch is armed (a missing map-event line then means no map closed); else the honest words for the evidence."""
    st = map_watch_state(log)
    if st == "on":
        return ""
    return (f"no map-event evidence: the loader's map watch is {st} "
            + ("(no running module registered a map watcher)" if st == "pending" else "(the loader could not arm it)")
            + "; the other loader signals are used")


def decision_seq(log: str) -> int:
    """The highest `seq` among the loader decision lines of a loader log text (0 when there is none)."""
    return max((int(m.group(1)) for m in DECISION_LINE.finditer(log or "")), default=0)


CHUNK_PLOTS = 1500   # plots per request: inside the in-game budget (the same size reveal_all uses)

# Long game actions run WITHOUT the console's execution budget (`#@ budget none`, AgentRepl protocol 4, write mode). The budget's
# tracer raises a Timeout in whatever Python is running when it expires, and an engine action that calls back into Python (the
# map generation runs the map script) is hit inside the callback; even a save, a C call with no Python in it, is hit at the next
# line that runs after it returns. The host's own wait is then the one bound, set per action here.
SAVE_REQUEST_WAIT = 180.0     # seconds a save request may take (a C2C save of a Small map is a few seconds)
REGEN_REQUEST_WAIT = 900.0    # seconds regenerateMap may take (C2C generation measured about 1.5 minutes)
# What counts as a Python exception in the live PythonErr.log text written since a long action began.
PYERR_BAD = re.compile(r"Traceback|Error|Exception|Timeout")
# Console actions and their budget (audit of the script's console use): reads and the setAIAutoPlay call (it sets a counter; the
# turns are played by the game's own loop after the request returned, outside any tracer) keep the default budget; saveGame and
# regenerateMap run with no budget.


REGENERATE_CODE = "g = gc.getGame()\nif g.canRegenerateMap():\n    print('result=%s' % g.regenerateMap())\nelse:\n    print('not-offered')\n"


def fingerprint_chunk_code(w: int, y0: int, y1: int) -> str:
    """A read-only request: a rolling hash over the plots of rows y0..y1-1. get* names only; plain integers (Python 2.4)."""
    return (f"m = gc.getMap()\nacc = 0\nfor y in range({int(y0)}, {int(y1)}):\n    for x in range({int(w)}):\n"
            "        p = m.plot(x, y)\n"
            "        acc = (acc * 31 + p.getTerrainType() * 7 + p.getPlotType() * 3 + p.getFeatureType() + 5) % 2147483647\n"
            "print('fp=%d' % acc)\n")


class Transition:
    """Proof that the game now up is NOT the one that was already up when the operator was asked to load or start something.

    A fingerprint match alone cannot tell a reload from the game that never left: the LAN game the script has just saved at turn 0
    IS the saved game (live defect, 2026-12-03 08:16, step S1-H.29 passed nine seconds after it asked for the reload). So a
    load or a new game is taken only with at least one of three signals, all read after the prompt was shown, and the evidence
    names every one that fired:
      * the console left the map (it ANSWERED that no map is loaded while the game runs: its status says `context: menu` or
        `worldbuilder`, or the probe found no map) and came back. A console that merely did not answer is not that signal (it may be off, busy or timing out): it is counted
        (`silent`) and never proof;
      * the loader decided again: a session-kind ask, a gate verdict or the loader's map-event `ready` line with a `seq` above the highest
        one at the prompt;
      * the game up differs from the one up at the prompt (grid, turn, script or map digest).
    `exempt`: the first game of a process this script launched (nothing was up before it)."""

    def __init__(self, flow: "Flow", exempt: bool = False):
        self.flow, self.env, self.exempt = flow, flow.env, exempt
        self.log_base = decision_seq(self.env.log_text())
        self.left = False
        self.silent = 0       # polls the console did not answer at all: never proof of anything
        look = self.env.look()
        self.up = look.state is Sight.MAP
        self.base = flow.fingerprint() if self.up and not exempt else None
        if look.state in NOT_IN_A_GAME and self.env.game_running():
            self.left = True      # already at the menu (or a load screen, or WorldBuilder) when asked

    def note(self, look: Look) -> None:
        """Every poll tells what the console saw: an answer of no map while the game runs is the game having been left; no answer
        is only counted."""
        if look.state in NOT_IN_A_GAME and self.env.game_running():
            self.left = True
        elif look.state is Sight.NO_ANSWER:
            self.silent += 1

    def cheap(self) -> list[str]:
        """The signals that need no fingerprint."""
        out = []
        if self.left:
            out.append("the console left the map after the prompt (main menu or load screen)")
        seq = decision_seq(self.env.log_text())
        if seq > self.log_base:
            out.append(f"the loader decided anew after the prompt (seq {seq}, was {self.log_base})")
        return out

    def proof(self, fp: "Fingerprint | None") -> list[str]:
        """Every signal that says the game up is not the one that was up at the prompt; empty: not proven."""
        if self.exempt:
            return ["the first game of this launch"]
        if not self.up:
            return ["no game was up when asked"]
        out = self.cheap()
        if fp is not None and self.base is not None and not fp.same_game(self.base):
            out.append(f"a different game from the one up at the prompt ({fp.short()}, was {self.base.short()})")
        return out


# How long ONE turn may take before the wait stops: an early-game turn of the AI-autoplay hand-over is seconds, not minutes (owner, 2026-12-16: "It should not
# take anywhere near this long for a single turn to be played. Also, the timeouts are far too long to considering that."). The bound is this times the
# number of turns asked for; it is a ceiling for a stuck game, never a wait the script expects to use.
TURN_WAIT_PER_TURN = waits.TURN_WAIT_PER_TURN
# What a STOP says when the game is gone while a wait was running (the turn, a save settling, a regeneration): the same check runs on every poll of each.
GAME_GONE_NEXT = ("the game is gone, so nothing more is polled: `civ4-test status` must show no game; end the run with its cleanup "
                  "(the session's `--cleanup`: swap-back, module removal, the run's saves, profile restore)")

BASELINE_WAIT = 30.0   # how long the operator route waits for a fresh status before it stops (no baseline, no operator load)


class Flow:
    """Launch, save and verify through AgentRepl. `env` is a `ReplEnv`; `ack` the operator's answers; `say` the screen and log."""

    def __init__(self, env: ReplEnv, ack: AckChannel, say: Callable[[str], None], poll: float = 3.0,
                 interrupted: Callable[[], bool] = lambda: False, save_wait: float = 120.0, live: LiveOperator | None = None,
                 turn_wait: float = TURN_WAIT_PER_TURN):
        self.env, self.ack, self.say, self.poll = env, ack, say, poll
        self.interrupted, self.save_wait, self.turn_wait = interrupted, save_wait, turn_wait
        self.live = live if live is not None else live_operator(say, ack)   # the one live operator instruction (shared with the session)

    # ---- the console
    def wait_console(self, what: str = "the game", timeout: float | None = None) -> Obs | None:
        """First-launch helper: the operator starts a game (or the script launched one); wait until the console answers from a
        loaded game and return what it sees. A console that is off or refuses the probe is a STOP (told at once); one that
        does not answer yet is normal and is waited for, with a line every 30 s."""
        t0, last = self.env.now(), -1e9
        while True:
            o = self.env.observe()
            if o is not None:
                st, detail = self.env.console_status()
                if st in ("rejected", "off"):
                    raise Stop(f"CONSOLE PROBE FAILED: {detail}", "NEXT: the operator runs `civ4-test repl status` (and `civ4-test "
                               "repl on --write` on a terminal if it is off), then --resume")
                return o
            st, detail = self.env.console_status()
            if st in ("rejected", "off"):
                raise Stop(f"CONSOLE PROBE FAILED: {detail}", "NEXT: the operator runs `civ4-test repl status` (and `civ4-test "
                           "repl on --write` on a terminal if it is off), then --resume")
            if self.env.now() - last >= 30:
                last = self.env.now()
                self.say(f"waiting for the console of {what} (it answers once a game is loaded or started)...")
            if self.interrupted():
                return None
            if timeout is not None and self.env.now() - t0 >= timeout:
                return None
            self.env.sleep(self.poll)

    def stop_if_game_gone(self, during: str) -> None:
        """STOP at once when the game is gone: the process is gone (the launch-hold ended), or it crashed and still lingers (a new `MiniDump-*.dmp` of this
        launch stands in the game folder: run 3 of the CIVGP spike crashed at 14:18:29 and the process lasted until 14:19:16, which the process check alone
        waited out). A wait for a game that no longer exists is never kept up. The exit is classified from the loader's own log when the environment
        can (`session_end`: clean, unclean, unknown), never guessed; a crash dump is named (path, mtime, size) and left where it is."""
        lister = getattr(self.env, "new_minidumps", None)
        dumps: list = []
        if callable(lister):
            try:
                dumps = list(lister())
            except Exception:    # noqa: BLE001 - a listing that fails adds nothing and changes nothing
                dumps = []
        running = self.env.game_running()
        if running and not dumps:
            return
        kind, why = "unknown", ""
        reader = getattr(self.env, "session_end", None)
        if running:       # still in the process table, but it wrote a crash dump: the loader log is not final yet, so the exit is the crash
            kind, why = "unclean", "the process still lingers, but it wrote a crash dump"
        elif callable(reader):
            try:
                kind, why = reader()
            except Exception as exc:    # noqa: BLE001 - a classification that cannot be made is "unknown", never a reason to keep waiting
                kind, why = "unknown", f"the exit could not be classified ({exc})"
        word = {"unclean": "unclean exit", "clean": "clean exit"}.get(kind, "exit not classified")
        if kind != "clean" and dumps:
            why += ("; " if why else "") + "minidump (left where it is): " + ", ".join(
                f"{p} (mtime {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(m))}, {sz} bytes)" for p, m, sz in dumps)
        raise Stop(f"the game ended during {during} ({word}{': ' + why if why else ''})", "NEXT: " + GAME_GONE_NEXT)

    def fingerprint(self) -> Fingerprint | None:
        """The loaded game's fingerprint, or None when no map is loaded or a request failed."""
        o = self.env.observe()
        if o is None:
            return None
        sums = []
        y = 0
        rows = max(1, CHUNK_PLOTS // max(1, o.w))
        while y < o.h:
            y1 = min(o.h, y + rows)
            rc, out, _err = self.env.request(fingerprint_chunk_code(o.w, y, y1), timeout=60.0)
            m = re.search(r"^fp=(\d+)$", out, re.M)
            if rc != 0 or not m:
                return None
            sums.append(m.group(1))
            y = y1
        digest = hashlib.sha256(",".join(sums).encode()).hexdigest()
        return Fingerprint(o.w, o.h, o.turn, o.script, digest)

    def session_kind(self) -> str:
        rc, out, _err = self.env.request(kind_code())
        return parse_kind(out) if rc == 0 else "unknown"

    # ---- the operator, with detection
    @staticmethod
    def instruction(text: str, allow_not_offered: bool = True, ack_ok: bool = False, detects: bool | None = None,
                    ack_cmd: str = "civ4-test session ack") -> str:
        """The instruction as the operator reads it: the action, then how it is answered, in one of three ways that never claim a detection the
        step lacks (re-run 2 of the pack spikes: an unmodded block said the console proves a load, with no console to do it):

        * no ack taken (`ack_ok` False): the script notices it by itself;
        * an ack is optional (`ack_ok` and `detects`): the script notices it by itself, and the ack is the answer when it does not;
        * an ack is required (`ack_ok`, `detects` False): nothing in the game shows it, so only the ack ends the step.

        `detects` None means "as `ack_ok` implies": a step that takes an ack is one only the ack ends, one that takes none is detected.
        `ack_cmd`: the exact command of the run's ack folder (`AckChannel.command`), `--run-dir` included when it is not the default one."""
        detects = (not ack_ok) if detects is None else detects
        if not ack_ok:
            how = "the script notices it by itself; no ack is taken"
        elif detects:
            how = f"the script notices it by itself; an ack is optional: `{ack_cmd}` only if it does not"
        else:
            how = f"an ack is required: `{ack_cmd}` when it is done"
        return f"{text} ({how}" + (f"; `{ack_cmd} not offered` if the game has no such menu)" if allow_not_offered else ")")

    def operator_action(self, text: str, detect: Callable[[], str | None], allow_not_offered: bool = True,
                     gone: Callable[[], bool] | None = None, ack_ok: bool = False, step: str | None = None,
                     detail: tuple[str, ...] | list[str] = (), key: str | None = None, detects: bool | None = None) -> tuple[str, str]:
        """Ask the operator for one in-game action and wait for it. Returns (how, text): `detected` (the console saw it),
        `acked` (the operator said it is done; only when `ack_ok`, for what the console cannot see), `not-offered`. If `gone()`
        says the game ended first, ("gone", ""). The instruction is one marked block (`=====`, `>>> OPERATOR (step ..): ...`, the
        exact settings, `=====`), printed again every 60 s while it waits; it is the one live instruction until this returns
        (`key`: the step it belongs to, so a block announced at launch time is the same instruction, shown again here). `detects`: whether
        `detect` can see the action at all, for the wording only (`instruction`)."""
        self.ack.skip_pending()
        sid = step or key or text
        self.live.show(key or step or text, self.instruction(text, allow_not_offered, ack_ok, detects, self.ack.command()), step, detail,
                       accepts_ack=ack_ok, not_offered=allow_not_offered)
        last = self.env.now()
        found: str | None = None
        try:
            while True:
                got = detect()
                if got is not None:
                    found = got
                    return "detected", got
                a = self.ack.poll()
                if a is not None:
                    if allow_not_offered and is_not_offered(a):
                        return "not-offered", a
                    if ack_ok:
                        return "acked", a
                    self.say(f"{AGENT_MARK}ack {a!r} noted; this step is detected from the game, not from an ack"
                             + (" (it takes `not offered` if the game has no such path)" if allow_not_offered else " (it takes no ack)"))
                if gone is not None and gone():
                    return "gone", ""
                if self.interrupted():
                    raise Stop("interrupted while waiting for the operator; the game was not touched",
                               "NEXT: run again with --resume", 130)
                self.env.sleep(self.poll)
                if self.env.now() - last >= REPRINT_EVERY:
                    last = self.env.now()
                    self.live.reprint()
        finally:
            self.live.confirm()   # the ack state goes idle with the block; a detection marks it detected after that
            if found is not None:
                self._signal_detected(sid, found)

    def _signal_detected(self, step: str, text: str) -> None:
        """The operator is told the step was completed by detection and needs no ack: a line in the log and on the screen, the desktop
        notification (when there is one) and the state `civ4-test session ack` answers from. It never touches the game."""
        self.ack.mark("detected", step, text=text[:160])
        self.say(f"{AGENT_MARK}DETECTED {step}: no ack needed ({text[:120]})")
        self.ack.signal("detected", step, text, self.say)   # never raises; its result goes to the session log

    def await_load(self, text: str, fp: Fingerprint, gone: Callable[[], bool] | None = None, stale: Fingerprint | None = None,
                   settle: int = 2, step: str | None = None, key: str | None = None, first_game: bool = False) -> tuple[str, str]:
        """The operator loads a save the script made: prompt the exact menu path, then verify through the console that the loaded
        game IS that save (grid, turn, map digest) AND that a load happened after the prompt (`Transition`): the game that was
        already up, even the same map at the same turn, is never the answer. A different game is told at once and waited past.
        `first_game`: the first game of a process the script launched (a cold load): nothing was up before it."""
        told: set[str] = set()
        tr = Transition(self, exempt=first_game)

        def detect() -> str | None:
            look = self.env.look()
            tr.note(look)
            o = look.obs
            if o is None:
                return None
            if (o.w, o.h, o.turn) != (fp.w, fp.h, fp.turn):
                key = f"{o.w}x{o.h}t{o.turn}"
                if key not in told and (stale is None or (o.w, o.h, o.turn) != (stale.w, stale.h, stale.turn)):
                    told.add(key)
                    self.live.replace(f"WRONG GAME ({o.w}x{o.h} turn {o.turn} is up, wanted {fp.w}x{fp.h} turn {fp.turn}). Do this: {text}", step)
                return None
            for _ in range(settle):
                self.env.sleep(self.poll)
            got = self.fingerprint()
            if got is None:
                return None
            if got.same_game(fp):
                why = tr.proof(got)
                if why:
                    return f"the loaded game is the saved one ({got.short()}); a load happened: " + "; ".join(why)
                if "still" not in told:
                    told.add("still")
                    self.live.replace("NOT LOADED YET (the game that is up is the one that was already up when this was asked, not a "
                                      f"load). Do this: {text}", step)
                return None
            key = got.digest[:8]
            if key not in told:
                told.add(key)
                self.live.replace(f"WRONG GAME (the grid and turn match but the map is not the saved one: {got.short()} vs {fp.short()}). "
                                  f"Do this: {text}", step)
            return None

        return self.operator_action(text, detect, allow_not_offered=False, gone=gone, step=step, key=key)

    # ---- loading a named save (AUT-002)
    FIRST_BLOCK = "Load any game or start one, so the console answers (this run does not need a particular one)"

    def first_block(self, step: str, text: str | None = None, timeout: float | None = None, gone: Callable[[], bool] | None = None) -> Look | None:
        """The first OPERATOR block of a cold start, "load or start any game", and the one thing that retires it: the console ANSWERS. With
        the automation module installed and enabled the console answers at the main menu (`context: menu`) and in WorldBuilder as well as
        in a game, so the block is shown only until the first answer and the operator is not needed at a cold start. Silence never retires
        it: "no answer" is not "at the main menu" (a console that is off, not up yet or busy says nothing), and a timeout or an interrupt
        leaves the block live. Returns the look that answered, or None at the timeout (the block stays live). `gone` ends the wait
        early when the game is gone."""
        t0, last = self.env.now(), self.env.now()
        self.live.show("first-block", self.instruction(text or self.FIRST_BLOCK, True, False, ack_cmd=self.ack.command()), step,
                       not_offered=True)
        while True:
            look = self.env.look()
            if look.state is not Sight.NO_ANSWER:
                self.live.confirm()
                self._signal_detected(step, "the console answers")
                return look
            if gone is not None and gone():
                return None
            if self.interrupted():
                raise Stop("interrupted while waiting for the console; the game was not touched", "NEXT: run again with --resume", 130)
            if timeout is not None and self.env.now() - t0 >= timeout:
                return None
            self.env.sleep(self.poll)
            if self.env.now() - last >= REPRINT_EVERY:
                last = self.env.now()
                self.live.reprint()

    def load_named(self, save: pathlib.Path, expect: dict, ctx: LoadContext, step: str = "load") -> LoadResult:
        """Load the named ``save`` and accept it only by the load verdict (AUT-002 Decision 5: ``game_epoch`` above the baseline,
        ``context: game``, a fresh map dump equal to ``expect``, a dump of the save; the console route 30 s and the relaunch route 60 s, `waits.py`). The route follows where the game is:

        * in a game: the console route (``console_load``: one fixed request that refuses ``not-in-game``, ``gate-kind`` and
          ``not-run-save`` before it calls ``CyInterface().exitingToMainMenu(<path>, False)``). A route refusal (a write mode that is
          off, no answer, an old AgentRepl, ``not-in-game``) goes to the OPERATOR Load Game block; ``gate-kind`` and ``not-run-save`` are a STOP
          (exit 4, the message verbatim and a NEXT line: no operator load in a game of another kind or of a save the run did not make); a lost
          reply (``unknown-reply``) is decided by the load verdict from the baseline; ``called`` is not a result;
        * at the main menu in an agent-launched run: ``lifecycle.quit_and_relaunch`` (the module's quit, a relaunch with ``/FXSLOAD`` in
          the same run), then the verdict. The named call is never made at the menu;
        * at the main menu of an attached game (one the run did not launch, never relaunched): the OPERATOR Load Game block;
        * a TAINTED process (a named call was made at the menu, AUT-002 Decision 6): an agent-launched run quits and relaunches before
          any further load, whatever the context; in an attached game this STOPS and tells the developer;
        * WorldBuilder: the console route refuses it (``not-in-game``), so the OPERATOR block;
        * no answer at all (or a load screen): STOP. Silence is never taken for the main menu, and nothing is relaunched on it.

        ``save`` is a run's own, ledgered save (the console route checks it); ``expect`` a map dump of it (``spike mapdump``)."""
        look = self.env.look()
        fields_rc, fields = ctx.repl.status_fields()
        session = fields.get("session") if fields_rc == 0 else None
        try:
            agent = ctx.agent_launched()
            taint = CL.taint_stop(ctx.run_dir, session)
        except CL.rr.UnprovenGame as exc:   # neither the run's own game nor an attached one: nothing is loaded in it, nor asked of the operator
            raise not_own_stop(own_game.NotOwnGame(str(exc), ctx.run_dir)) from exc
        except CL.rr.RunRecordError as exc:   # a record that cannot be read is never taken for "clean", and never relaunched over
            raise Stop(f"a record of the run (its game, or its taint) cannot be read: {exc}", "NEXT: `civ4-test auto status --run-dir DIR`; the developer or owner repairs or removes it", 4) from exc
        if taint:
            if not agent:
                raise Stop(taint, "NEXT: the developer decides; this script does not relaunch an attached game", 4)
            self.say(f"{AGENT_MARK}{taint}")
            return self._relaunch(save, expect, ctx, step, f"the process is tainted: {taint}", tainted=True)
        if look.state is Sight.MAP:
            if ctx.witness is not None:
                ctx.witness.mark()   # before the call: a same-turn reload moves no game_epoch
            attempt, verdict = CL.load_and_verify(
                ctx.repl, save, expect, profile=ctx.profile, run_dir=ctx.run_dir, work=ctx.work, to_windows=ctx.to_windows, dump=ctx.dump,
                timeout=ctx.timeout, poll=ctx.poll, say=lambda m: self.say(AGENT_MARK + m), clock=self.env.now, sleep=self.env.sleep,
                witness=ctx.witness)
            if verdict is not None:
                return LoadResult(ROUTE_CONSOLE, verdict.word, verdict.detail, "in a game: the console route")
            if attempt.word == CL.UNKNOWN_REPLY:
                # the call may have been made and a load be under way: no operator block over it, and no guess: the load verdict from the
                # baseline read before the call says whether the game loaded the save (a window that sees no load ends as not-loaded)
                self.say(f"{AGENT_MARK}the console's reply was lost ({attempt.detail}); the load verdict decides")
                lost = CL.verify(ctx.repl, expect, since_epoch=attempt.baseline, dump=ctx.dump, timeout=ctx.timeout, poll=ctx.poll,
                                 say=lambda m: self.say(AGENT_MARK + m), clock=self.env.now, sleep=self.env.sleep, witness=ctx.witness)
                return LoadResult(ROUTE_CONSOLE, lost.word, f"{lost.detail} (after a lost reply: {attempt.detail})", "in a game: the console route",
                                  refusal=attempt.word)
            if attempt.word in (CL.GATE_KIND, CL.NOT_RUN_SAVE):
                # a game that is not a single-player game of this run's, or a save the run did not make: the refusal is the answer (AUT-002
                # Decisions 2 and 3; games/Civ4/AGENTS.md: never touch a network, PBEM or hotseat game or any game the run did not start)
                raise Stop(f"the console load was refused ({attempt.word}): {attempt.detail}",
                           "NEXT: no operator load is asked for: the owner decides what game or save this run may use; --resume only after that", 4)
            self.say(f"{AGENT_MARK}the console load was refused ({attempt.word}): {attempt.detail}")
            return self._operator_load(save, expect, ctx, step, f"the console route refused it ({attempt.word})", refusal=attempt.word)
        if look.state is Sight.MENU:
            if agent:
                return self._relaunch(save, expect, ctx, step, "at the main menu of an agent-launched run: `exitingToMainMenu` does nothing there")
            return self._operator_load(save, expect, ctx, step, "at the main menu of an attached game, which is never relaunched")
        if look.state is Sight.WORLDBUILDER:
            return self._operator_load(save, expect, ctx, step, "in WorldBuilder: the console route refuses it (not-in-game)", refusal=CL.NOT_IN_GAME)
        raise Stop(f"the console says {look.state.value} (context {look.context!r}): where the game is cannot be told, and silence is not the main menu; "
                   "nothing was called and nothing was relaunched", "NEXT: `civ4-test auto status --run-dir DIR`, then --resume", 4)

    def _relaunch(self, save: pathlib.Path, expect: dict, ctx: LoadContext, step: str, why: str, tainted: bool = False) -> LoadResult:
        relaunch = ctx.relaunch or lifecycle.quit_and_relaunch
        self.say(f"{AGENT_MARK}{step}: {why}: quit and relaunch with the save loaded at launch")
        if ctx.witness is not None:
            ctx.witness.mark()   # the dead session's log is the baseline: the new process's own log (a newer one) counts from 0
        out = relaunch(ctx.run, ctx.client, ctx.repl, ctx.tail, load_save=save, save_copy_dir=ctx.save_copy_dir, mod=ctx.mod, no_mod=ctx.no_mod,
                       step=step, say=self.say, err_log=ctx.err_log)
        if out.verdict == VERDICT_FAIL:   # tested first: a FAIL is recorded and nothing goes on, whatever `ok` says (AUT-004 Decision 6: no relaunch follows it)
            return LoadResult(ROUTE_RELAUNCH, VERDICT_FAIL, f"{out.reason}: {out.why}", why, tainted=tainted)
        if not out.ok:
            raise Stop(f"the relaunch was not made: {out.why}", "NEXT: read the line above; --resume", 4)
        if hasattr(self.env, "mark_launch"):
            self.env.mark_launch()
        # the game is a new process: its game_epoch counts from 0 (`await-load --since-epoch 0` for a launch with --load-save)
        verdict = CL.verify(ctx.repl, expect, since_epoch=0, dump=ctx.dump, timeout=ctx.timeout, poll=ctx.poll,
                            say=lambda m: self.say(AGENT_MARK + m), clock=self.env.now, sleep=self.env.sleep, witness=ctx.witness)
        return LoadResult(ROUTE_RELAUNCH, verdict.word, verdict.detail, why, tainted=tainted)

    def _operator_load(self, save: pathlib.Path, expect: dict, ctx: LoadContext, step: str, why: str, refusal: str | None = None) -> LoadResult:
        """The OPERATOR Load Game block, accepted only by the same load verdict (a single pass each poll, from the epoch read now)."""
        rc, fields = ctx.repl.status_fields()
        waited = 0.0
        while (rc != 0 or not fields) and waited < BASELINE_WAIT:   # a stale status: wait (bounded) for a fresh one, never guess a baseline of 0
            self.env.sleep(self.poll)
            waited += self.poll
            rc, fields = ctx.repl.status_fields()
        if rc != 0 or not fields:
            raise Stop(f"{step}: AgentRepl's status is stale or missing for {BASELINE_WAIT:.0f} s: no game_epoch baseline can be read, so a load by the "
                       "operator could not be told from the game that is already up", "NEXT: `civ4-test auto status --run-dir DIR`; --resume", 12)
        try:
            baseline = AW.read_epoch(fields)
        except AW.OldAgentRepl as exc:
            raise Stop(str(exc), "NEXT: reinstall AgentRepl (`civ4-test repl install`), then --resume", 12) from exc
        if ctx.witness is not None:
            ctx.witness.mark()
        text = f"Main Menu > Load Game > {save.stem}"
        told: set[str] = set()
        seen: dict[str, AW.Verdict] = {}

        def detect() -> str | None:
            v = AW.await_load(ctx.repl, expect, since_epoch=baseline, timeout=0, poll=0, dump=ctx.dump, sleep=lambda _s: None, say=lambda _m: None,
                                witness=ctx.witness)
            if v.word == "loaded":
                seen["v"] = v
                return f"the game loaded the save ({v.detail})"
            if v.word == "wrong-game" and "wrong" not in told:
                told.add("wrong")
                self.live.replace(f"WRONG GAME (the map differs from {save.name}). Do this: {text}", step)
            return None

        self.say(f"{AGENT_MARK}{step}: {why}: the operator loads it")
        how, got = self.operator_action(text, detect, allow_not_offered=False, step=step, detail=(f"save: {save.name}",))
        if how == "detected":
            return LoadResult(ROUTE_OPERATOR, "loaded", got, why, refusal=refusal)
        return LoadResult(ROUTE_OPERATOR, "not-loaded", f"the operator step ended as {how}", why, refusal=refusal)

    # ---- the script's own actions in the game
    def create_save(self, name: str, folder: str = "single") -> tuple[pathlib.Path, Fingerprint]:
        """Save the loaded game under `name` through the console (write mode), refusing in game too if the file exists, wait
        for the file to be complete, and return it with the fingerprint taken just before the save."""
        host, win = self.env.save_target(name, folder)
        if "'" in win or "\n" in win:
            raise Stop(f"the save path {win!r} cannot be put in a request", "NEXT: the operator saves it by hand")
        fp = self.fingerprint()
        if fp is None:
            raise Stop(f"no game answers on the console: cannot save {name}", "NEXT: start or load a game, then --resume")
        quoted = win.replace("\\", "\\\\")
        code = (f"import os\np = '{quoted}'\nif os.path.exists(p):\n    print('exists')\nelse:\n"
                "    gc.getGame().saveGame(p)\n    print('saved')\n")
        rc, out, err = self.env.request(code, write=True, timeout=SAVE_REQUEST_WAIT, no_budget=True)
        text = (out + err).strip()
        if "exists" in text:
            raise Stop(f"{host} already exists; a save is never overwritten", f"NEXT: the operator decides about {host.name}")
        if rc != 0 or "saved" not in text:
            raise Stop(f"the game did not save {name} (console exit {rc}: {text[-200:]})",
                       "NEXT: check `civ4-test repl status` (write mode must be on: ENABLE_WRITE True)")
        last, same = -1, 0
        for _ in range(int(self.save_wait / max(self.poll, 0.1))):
            size = host.stat().st_size if host.is_file() else -1
            if size > 0 and size == last:
                same += 1
                if same >= 2:
                    return host, fp
            else:
                same = 0
            last = size
            self.stop_if_game_gone("the save")
            self.env.sleep(self.poll)
        raise Stop(f"the file {host} did not appear complete within {self.save_wait:.0f} s", "NEXT: look in the saves folder, then --resume")

    def play_turns(self, n: int) -> Obs:
        """Play `n` turns through the console (the active player on AI autoplay, which hands control back after n turns)."""
        o0 = self.env.observe()
        if o0 is None:
            raise Stop("no game answers on the console: cannot play a turn", "NEXT: start or load a game, then --resume")
        if o0.active < 0:
            raise Stop("no active player: the turn is not played", "NEXT: look at the game; --resume when a player is active")
        kind = self.session_kind()
        if kind != "single":   # autoplay of a hotseat, network or PBEM game (or one whose kind cannot be read) is never started here
            raise Stop(f"the game is not a single-player game (kind {kind}): the turn is not played", "NEXT: the operator plays the turn, then --resume")
        code = (f"g = gc.getGame()\np = g.getActivePlayer()\ng.setAIAutoPlay(p, {int(n)})\n"
                "print('autoplay=%d' % g.getAIAutoPlay(p))\n")
        rc, out, err = self.env.request(code, write=True)
        if rc != 0:
            raise Stop(f"the turn request failed (exit {rc}): {(out + err).strip()[-200:]}",
                       "NEXT: check `civ4-test repl status` (write mode on?), or the operator plays the turn")
        # The request must have SET the autoplay: `autoplay=<n>` with n > 0 is printed right after it. Anything else (no line, 0) means no turn is
        # coming, so the wait is not started (it would only run out its bound).
        got = re.search(r"^autoplay=(-?\d+)\s*$", out, re.M)
        if got is None or int(got.group(1)) <= 0:
            raise Stop(f"the autoplay was not set (the request printed {'autoplay=' + got.group(1) if got else 'no autoplay line'}; wanted autoplay>0): the turn is not coming",
                       "NEXT: look at the game (write mode on? a player active?); the operator may end the turn by hand, then --resume")
        bound = self.turn_wait * max(int(n), 1)
        t0 = self.env.now()
        while True:
            self.stop_if_game_gone("the turn")      # every poll: a dead game is never waited on
            o = self.env.observe()
            if o is not None and o.turn >= o0.turn + n:
                self.env.sleep(self.poll)
                return self.env.observe() or o
            if self.interrupted():
                raise Stop("interrupted while the turn played", "NEXT: --resume", 130)
            if self.env.now() - t0 >= bound:
                break
            self.env.sleep(self.poll)
        self.stop_if_game_gone("the turn")
        raise Stop(f"the turn did not advance from {o0.turn} within {bound:.0f} s (the game is still running)",
                   "NEXT: look at the game; the operator may end the turn by hand, then --resume")

    def regenerate(self) -> str:
        """`regenerateMap()` when the game allows it (single player, turn 0, no scenario script): 'regenerated', or the reason
        it is not offered (so the step is recorded as not reached, never forced). Besides the engine's own gate, this asks for
        what the step means: a single-player game at turn 0 (anything else is `not-offered`, nothing is requested)."""
        o = self.env.observe()
        if o is None or o.turn != 0 or self.session_kind() != "single":
            return "not-offered"
        before = self.fingerprint()
        err0 = self.env.pyerr_text()
        if before is None or err0 is None:
            raise Stop("the regenerate is not started: " + ("the map before it cannot be read" if before is None else "PythonErr.log cannot be read")
                       + ", so its completion could not be confirmed", "NEXT: check the console and the game's Logs folder, then --resume")
        # No in-game budget (see the constants): the request returns when the generation is finished, and nothing is believed
        # until the game itself shows it: a new map, and no Python exception written meanwhile (the census is checked by the step).
        rc, out, err = self.env.request(REGENERATE_CODE, write=True, timeout=REGEN_REQUEST_WAIT, no_budget=True)
        text = (out + err).strip()
        if rc != 0:
            raise Stop(f"the regenerate request failed (exit {rc}): {text[-300:]}",
                       "NEXT: if the message says the installed AgentRepl is older, the owner reinstalls it and runs `civ4-test repl on --write`; "
                       "otherwise look at the game, then --resume")
        if "not-offered" in text:
            return "not-offered"
        after = None
        for _ in range(int(120 / max(self.poll, 0.1))):   # the game answers again once the generation is done
            after = self.fingerprint()
            if after is not None:
                break
            self.stop_if_game_gone("the map regeneration")
            if self.interrupted():
                raise Stop("interrupted while the regenerated map was awaited", "NEXT: --resume", 130)
            self.env.sleep(self.poll)
        if after is None:
            raise Stop("the regenerate request returned but the game shows no map", "NEXT: look at the game, then --resume")
        if after.digest == before.digest:
            raise Stop(f"regenerateMap returned but the map did not change ({after.short()})", "NEXT: look at the game; nothing after this is taken")
        err1 = self.env.pyerr_text()
        if err1 is None:
            raise Stop("PythonErr.log cannot be read after the regenerate: no Python exception can be ruled out", "NEXT: check the game's Logs folder, then --resume")
        fresh = err1[len(err0):] if len(err1) >= len(err0) and err1.startswith(err0) else err1
        bad = [ln.strip() for ln in fresh.splitlines() if PYERR_BAD.search(ln)]
        if bad:
            raise Stop(f"PythonErr.log has a Python exception since the regenerate began: {bad[0][:200]}",
                       "NEXT: read PythonErr.log; the generation did not finish cleanly; nothing after this is taken")
        return "regenerated"


def file_appeared(path: pathlib.Path) -> Callable[[], str | None]:
    """A `detect` for `operator_action`: the operator saves under a name (a save the script could not make, for example in a game
    where the console's save is refused); detected when the file is there and stopped growing."""
    state = {"size": -2}

    def detect() -> str | None:
        size = path.stat().st_size if path.is_file() else -1
        ok = size > 0 and size == state["size"]
        state["size"] = size
        return f"{path.name} is in the saves folder ({size} bytes)" if ok else None
    return detect

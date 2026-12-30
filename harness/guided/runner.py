"""The step and phase runner of a monitored session, with a state file that makes it resumable.

A session is a list of `Step`s (an id, a phase, a title and a list of `Act`s). The runner prints one line per step, in the
form `PASS S1-D09 <what> | NEXT: S1-D10 <what comes next>`, and after every completed step writes the state file. A step
that changes the machine (an install, a swap) is `risky`: its id is written to the state BEFORE it runs, and on `--resume`
a step found in that state is not repeated: its `reconcile` function reads the real state (status, ledger, hashes) and says
whether the step is `done`, never started (`redo`), or must `halt`.

Acts are data first: `--dry-run` prints each act (the command, the prompt, the check) and runs none of them.
"""

from __future__ import annotations

import dataclasses
import json
import os
import pathlib
import re
import time
from collections.abc import Callable

import own_game
import run_lock
import run_record

from .prompts import ACK_COMMAND, AGENT_MARK, operator_block
from .report import EXIT_STOP

SCHEMA = 1
AGENT, OPERATOR, WATCH = "AGENT", "OPERATOR", "WATCH"   # the act kinds


class Stop(Exception):
    """A STOP or a refusal: the run halts at once with this message verbatim and a NEXT line, and never retries the act
    with other flags. `code` is the script's exit code."""

    def __init__(self, message: str, next_line: str = "", code: int = EXIT_STOP):
        super().__init__(message)
        self.message, self.next_line, self.code = message, next_line, code


def not_own_stop(exc: own_game.NotOwnGame) -> Stop:
    return Stop(exc.why, "NEXT: " + exc.next_steps, exc.code)


def own_game_now(env, run_dir: pathlib.Path) -> own_game.Standing:
    """Whether the game that is up is the run's own (`own_game.standing`, asked through the session's `Env`). A game that is not proven to be
    it is a STOP: no step of a session goes on with it, whether or not the session has a console."""
    found = env.game_standing(run_dir)
    if found.word == own_game.FOREIGN:
        raise not_own_stop(own_game.NotOwnGame(found.why, run_dir))
    return found


def own_game_settled(env, run_dir: pathlib.Path, interrupted: Callable[[], bool], poll: float) -> bool:
    """For a resume: whether the run's own game is up, once a launch that is still being recorded or judged has been. The wait ends with that
    event (the record changes, or the launching process ends, which is then a STOP or no game)."""
    while (found := own_game_now(env, run_dir)).word == own_game.WAITING:
        if interrupted():
            raise Stop("interrupted while a launch was being recorded (the game was not touched)", "NEXT: --resume", 130)
        env.sleep(poll)
    return found.word == own_game.OWN


@dataclasses.dataclass
class Act:
    """One thing a step does. `kind` is AGENT (runs a command or a check), OPERATOR (asks the operator and waits: it prints
    one `>>> OPERATOR` block) or WATCH (only waits for the game or a helper to reach a state, observed through `civ4-test status`,
    the console or the logs: it asks nothing, prints no block, and never touches the game). `label` is what a dry run prints;
    `fn(ctx)` does it (it may return a short result text)."""

    kind: str
    label: str
    fn: Callable[["object"], str | None]
    detail: tuple[str, ...] = ()   # an OPERATOR act's exact settings, one line each: a dry run prints them in the operator's block


@dataclasses.dataclass
class Step:
    id: str
    phase: str
    title: str
    acts: list[Act]
    risky: bool = False
    reconcile: Callable[[object], str] | None = None   # -> "done" | "redo"; raises Stop to halt
    optional: bool = False                             # a failure of its checks does not halt (verdicts carry it)
    # a DONE step that must run again on a resume (a launch whose game ended before the step that needed it was done): the real
    # state decides, and the old record moves to the history
    stale: Callable[[object], bool] | None = None
    # a DONE install step (or reconfigure) that is checked again on a resume: `keep_current(ctx, dry)` refreshes what the step
    # installed when the real state shows it fell behind (a rebuilt stage), or with `dry` only says what it would do; None = nothing
    keep_current: Callable[[object, bool], str | None] | None = None
    # what a re-run needs to know (`--rerun`, see guided/rerun.py); all filled by the phases' annotate(), none changes a normal run
    needs: tuple[str, ...] = ()      # steps that must run again with this one (launch, swap, install, preflight): machine state
    launch: str = ""                 # the launch (L1..L5) this step belongs to; its outputs carry that launch's attempt suffix
    role: str = ""                   # "launch" (starts the game), "collect" or "check" (settle the launch's logs and verdicts)
    settles: tuple[str, ...] = ()    # the checks this step's evidence decides (a re-run re-evaluates a check only when all of them re-run)
    inputs: tuple[str, ...] = ()     # artifacts made by earlier steps that this one reads (verified, never rebuilt, by a re-run)
    # a step whose precondition the run found gone (the operator reported a menu path the game does not offer, so the save the step loads was never made):
    # `skip(ctx)` returns why, and the step is recorded done as SKIPPED without running any act; None (or no text) runs it as usual
    skip: Callable[[object], str | None] | None = None


class State:
    """The resume record: which steps are done, which risky step was in flight, and the facts later steps need (backup
    folder of a swap, the launch counter, the fingerprints of saves the script made, how much of ack.txt it has read)."""

    def __init__(self, path: pathlib.Path | None):
        self.path = path
        self.d: dict = {"schema": SCHEMA, "done": {}, "pending": None, "data": {}}
        self.unreadable = False   # a state file exists but cannot be used: the run must not start over as if it were new
        if path is not None and path.is_file():
            try:
                loaded = json.loads(path.read_text())
                if loaded.get("schema") == SCHEMA and all(k in loaded for k in ("done", "pending", "data")):
                    self.d = loaded
                else:
                    self.unreadable = True
            except (OSError, ValueError, AttributeError):
                self.unreadable = True

    def save(self) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps(self.d, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        os.replace(tmp, self.path)

    # ---- steps
    def is_done(self, step_id: str) -> bool:
        return step_id in self.d["done"]

    def mark_done(self, step_id: str, status: str, msg: str, build: str | None = None) -> None:
        rec = {"status": status, "msg": msg, "at": time.strftime("%Y-%m-%dT%H:%M:%S")}
        if build:
            rec["build"] = build   # the id of the staged build set the step ran with (State.data["build_sets"])
        self.d["done"][step_id] = rec
        if self.d["pending"] == step_id:
            self.d["pending"] = None
        self.save()

    def supersede(self, step_ids: list[str], note: str = "") -> list[str]:
        """A re-run: the done record of each named step moves to `history` (never deleted) and the step is no longer done, so
        the runner runs it again. Returns the ids that had a record."""
        moved = []
        for sid in step_ids:
            rec = self.d["done"].pop(sid, None)
            if rec is not None:
                self.d.setdefault("history", {}).setdefault(sid, []).append({**rec, "superseded": time.strftime("%Y-%m-%dT%H:%M:%S"), "note": note})
                moved.append(sid)
            if self.d["pending"] == sid:
                self.d["pending"] = None
        if moved or step_ids:
            self.save()
        return moved

    def mark_pending(self, step_id: str) -> None:
        self.d["pending"] = step_id
        self.save()

    @property
    def pending(self) -> str | None:
        return self.d["pending"]

    # ---- facts
    def get(self, key: str, default=None):
        return self.d["data"].get(key, default)

    def put(self, key: str, value) -> None:
        self.d["data"][key] = value
        self.save()


HELPER_FAILED = "launch_hold_failed"   # state data: launch name -> the non-zero exit of its launch_hold (None: it recorded no code)
HELPER = "hold"   # state data: the newest launch_hold: its launch, the launch ids recorded before it, pid, start; `ended` once its end was read


def start_helper(state: State, run_dir: pathlib.Path, launch: str, popen: Callable[[], object]) -> object:
    """Start the launch_hold of `launch` and note in the state what a resumed session needs to find it and its recorded exit code. The note is
    there before the process is, so an interrupt in between leaves a helper with no code and not an earlier helper's note."""
    note = {"launch": launch, "before": [e.get("id") for e in run_record.launches(run_dir)], "pid": None, "start": None}
    state.put(HELPER, note)
    proc = popen()
    pid = getattr(proc, "pid", None)
    state.put(HELPER, {**note, "pid": pid, "start": None if pid is None else run_lock.pid_start(pid)})
    return proc


def helper_read(state: State) -> None:
    """How the newest launch_hold ended is known: a resume does not read it again."""
    hold = state.get(HELPER)
    if hold and not hold.get("ended"):
        state.put(HELPER, {**hold, "ended": True})


def helper_unread(state: State) -> bool:
    """Whether a launch_hold was started and no session has read yet how it ended."""
    return bool(state.get(HELPER)) and not state.get(HELPER).get("ended")


def earlier_helper_runs(state: State) -> bool:
    """Whether the newest launch_hold is still running (its pid with its recorded start time)."""
    hold = state.get(HELPER) or {}
    return hold.get("start") is not None and run_lock.pid_start(hold["pid"]) == hold["start"]


def earlier_helper_ended(state: State, run_dir: pathlib.Path, log_tail: str) -> None:
    """`helpers_ended` for a resumed session, which holds no handle of the helper an earlier one started. That process has ended, and its exit code
    is the one it recorded in the run folder. A non-zero code, or none, fails the session until that launch has run again. Read once."""
    if not helper_unread(state):
        return
    hold = state.get(HELPER)
    code = run_record.hold_exit(run_dir, hold["before"])
    helper_read(state)
    if code != 0:
        _helper_failed(state, hold["launch"], code, log_tail)


def _helper_failed(state: State, launch: str, code: int | None, log_tail: str) -> None:
    state.put(HELPER_FAILED, {**(state.get(HELPER_FAILED) or {}), launch: code})
    how = "ended without recording an exit code" if code is None else f"exited {code}"
    raise Stop(f"launch_hold of {launch} {how}: the launch did not end as it must (its exit codes are in the module text of "
               f"harness/launch_hold.py):\n{log_tail}",
               "NEXT: read the STOP or WARNING line above and do what it says (the Saves folder or the ini may still need a recovery); then --resume")


def helpers_ended(procs: list, state: State, launch: str, log_tail: str) -> None:
    """Every launch_hold of `launch` has ended. A non-zero exit fails the session: the code goes into the state (a resume does not lose it, and
    `helper_failures` keeps the session's exit non-zero) and the run stops, showing the end of the helper's log."""
    ended = [p.poll() for p in procs]
    if ended and ended[-1] is not None:
        helper_read(state)
    codes = [rc for rc in ended if rc]
    if codes:
        _helper_failed(state, launch, codes[-1], log_tail)


def launched_again(state: State, launch: str) -> None:
    """`launch` runs again: what its earlier launch_hold ended with no longer decides the session's exit."""
    failed = dict(state.get(HELPER_FAILED) or {})
    if launch in failed:
        del failed[launch]
        state.put(HELPER_FAILED, failed)


def helper_failures(state: State) -> str:
    """The launches whose launch_hold ended non-zero or recorded no code, for the line and the exit code at the end of a session ("" when none did)."""
    return ", ".join(f"{name} ({'no exit code recorded' if rc is None else f'exit {rc}'})" for name, rc in sorted((state.get(HELPER_FAILED) or {}).items()))


class Runner:
    def __init__(self, steps: list[Step], state: State, ctx, say: Callable[[str], None], dry_run: bool = False,
                 phases: set[str] | None = None, start_at: str | None = None, rerun_ids: set[str] | None = None,
                 stop_after: str | None = None):
        self.steps, self.state, self.ctx, self.say, self.dry_run = steps, state, ctx, say, dry_run
        self.phases, self.start_at = phases, start_at
        self.rerun_ids = rerun_ids or set()   # steps being run again: a risky one is reconciled with the real state first
        self.stop_after = stop_after          # a step id: the run ends after it (None: after the last selected step)

    def selected(self) -> list[Step]:
        out = [s for s in self.steps if self.phases is None or s.phase in self.phases]
        if self.start_at:
            ids = [s.id for s in out]
            if self.start_at not in ids:
                raise Stop(f"--from {self.start_at}: no such step in the selected phases",
                           "NEXT: use a step id from --dry-run")
            out = out[ids.index(self.start_at):]
        if self.stop_after and self.stop_after not in [s.id for s in out]:
            raise Stop(f"--stop-after {self.stop_after}: no such step among the selected steps", "NEXT: use a step id from --dry-run")
        return out

    def dry(self) -> int:
        phase = None
        for s in self.selected():
            if s.phase != phase:
                phase = s.phase
                self.say(f"== phase {phase}")
            mark = ""
            if self.state.d["done"] or self.state.pending:   # a resume's dry run: what each step would do from the state file
                if self.state.is_done(s.id):
                    if s.stale is not None and s.stale(self.ctx):
                        mark = "  [RE-LAUNCH: done earlier, but its game has ended and the step that needs it is not done]"
                    else:
                        plan = s.keep_current(self.ctx, True) if s.keep_current is not None else None
                        if plan:
                            self.say(f"  {s.id} {s.title}  [REINSTALL: done in an earlier run, but what it installed is behind the current stage]")
                            self.say(f"      AGENT {plan}")
                            continue
                        mark = f"  [SKIP: done in an earlier run ({self.state.d['done'][s.id]['status']}); not repeated]"
                elif self.state.pending == s.id:
                    mark = "  [RECONCILE: in flight when the last run stopped; the real state decides, nothing is repeated blindly]"
            self.say(f"  {s.id} {s.title}" + ("  [risky: reconciled on resume]" if s.risky else "") + mark)
            if mark.startswith("  [SKIP"):
                continue
            for a in s.acts:
                if a.kind == OPERATOR:
                    # the operator's instruction exactly as the live run prints it: one marked block with its settings
                    text = a.label[len("OPERATOR: "):] if a.label.startswith("OPERATOR: ") else a.label
                    text = re.sub(r" \[(?:settings checked through the console|read from [^\]]*|the file in the saves folder)\]$", "", text)
                    for ln in operator_block(text, s.id, a.detail, getattr(getattr(self.ctx, "ack", None), "command", lambda: ACK_COMMAND)()):
                        self.say("      " + ln)
                else:
                    self.say(f"      {a.kind:<5} {a.label}")
        return 0

    def run(self) -> int:
        """The selected steps. Whatever a step was doing, a game that is not the run's own ends the run as a STOP."""
        if self.dry_run:
            return self.dry()
        try:
            return self._run()
        except own_game.NotOwnGame as exc:
            raise not_own_stop(exc) from exc

    def _run(self) -> int:
        todo = self.selected()
        for i, s in enumerate(todo):
            nxt = f"NEXT: {todo[i + 1].id} {todo[i + 1].title}" if i + 1 < len(todo) else "NEXT: end of the selected steps"
            if self.state.is_done(s.id) and self.state.d["done"][s.id]["status"] == "SKIPPED" and s.skip is not None and not s.skip(self.ctx):
                self.say(f"REDO {s.id} {s.title}: it was skipped in an earlier run, and what skipped it no longer holds")
                self.state.supersede([s.id], "its skip no longer holds (resume)")
            if self.state.is_done(s.id) and s.stale is not None and s.stale(self.ctx):
                self.say(f"REDO {s.id} {s.title}: done in an earlier run, but the game it started has ended and the step that needs it is not done")
                self.state.supersede([s.id], "its game ended before the next step was done (resume)")
            if self.state.is_done(s.id):
                if s.keep_current is not None:
                    done = s.keep_current(self.ctx, False)
                    if done:
                        self.say(f"REINSTALL {s.id} {s.title}: done in an earlier run, and refreshed now: {done}")
                self.say(f"SKIP {s.id} {s.title} (done in an earlier run: {self.state.d['done'][s.id]['status']})")
                if self.stop_after == s.id:
                    self.say(f"STOP-AFTER {s.id}: the run ends here, as asked")
                    return 0
                continue
            why = s.skip(self.ctx) if s.skip is not None else None
            if why:
                self.state.mark_done(s.id, "SKIPPED", why, self._build())
                self.say(f"SKIPPED {s.id} {s.title}: {why} | {nxt}")
                if self.stop_after == s.id:
                    self.say(f"STOP-AFTER {s.id}: the run ends here, as asked")
                    return 0
                continue
            if self.state.pending == s.id or (s.id in self.rerun_ids and s.risky and s.reconcile is not None):
                # an interrupted risky step, or one a re-run repeats (the swap, the install, the launch): the real state decides
                if s.reconcile is None:
                    raise Stop(f"{s.id} was interrupted and has no way to tell what it did; nothing is repeated",
                               "NEXT: run `civ4-test status`, put the machine in a known state by hand, then --resume --from "
                               f"{s.id}")
                verdict = s.reconcile(self.ctx)
                self.say(f"RECONCILE {s.id}: the real state says {verdict}")
                if verdict == "done":
                    self.state.mark_done(s.id, "PASS", ("already in place (state re-read, not repeated)" if s.id in self.rerun_ids
                                                        else "completed before the interruption (state re-read, not repeated)"), self._build())
                    if self.stop_after == s.id:
                        self.say(f"STOP-AFTER {s.id}: the run ends here, as asked")
                        return 0
                    continue
            if s.risky:
                self.state.mark_pending(s.id)
            self.say(f"STEP {s.id} {s.title}")
            try:
                self.ctx.current_step = s.id   # the operator's instructions name the step they belong to
            except AttributeError:
                pass
            results: list[str] = []
            for a in s.acts:
                if a.kind != OPERATOR:   # an operator act prints its own marked block; the agent's own detail lines are indented and led by a dot
                    self.say(f"{AGENT_MARK}{a.kind} {a.label}")
                r = a.fn(self.ctx)
                if r:
                    results.append(r)
            msg = "; ".join(results) if results else "done"
            if len(msg) > 200 and len(results) > 1:
                # the PASS line below is cut at 200 characters, and a step's results are several acts' evidence joined: show each act's
                # own result on its own line first, so no evidence is cut and none is read as another act's (the state keeps msg whole)
                for r in results:
                    self.say(f"{AGENT_MARK}result: {r}")
            self.state.mark_done(s.id, "PASS", msg, self._build())
            self.say(f"PASS {s.id} {msg[:200]} | {nxt}")
            if self.stop_after == s.id:
                self.say(f"STOP-AFTER {s.id}: the run ends here, as asked")
                return 0
        return 0

    def _build(self) -> str | None:
        """The id of the staged build set the context holds now (None for a context that has no builds)."""
        fn = getattr(self.ctx, "build_id", None)
        return fn() if callable(fn) else None

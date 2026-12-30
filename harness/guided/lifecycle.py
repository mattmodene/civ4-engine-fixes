"""The edges of a guided session: signals to the DRIVER while the game runs, the unattended end of the game (the module's quit, then a
relaunch), and a teardown (`civ4-test profile restore`, a probe removal) that is never run under a live game.

A signal to the driver script only stops the script's watching; the game keeps running, and the cleanup waits until it is gone.
Nothing in this file signals, kills or attaches to the game. The game's end goes through ``hung_quit.quit_game`` (the automation module's
`quit`; the ONE module of the harness that may signal, and only after a requested quit failed to complete: CEF-005 item 15, bounded 120 s
after the module's `accepted command=quit` line or 300 s without one, SIGTERM then SIGKILL to the game's recorded pid, always a FAIL
`hung-quit`). ``quit_and_relaunch`` is the lifecycle step of AUT-002 decision 3: quit, wait until the status check shows neither a running
game nor a `lingering` launcher, then relaunch through the one launcher (``launch_hold.start_game``) with the save loaded at launch. A module
that refuses the quit, is absent or disabled gets the operator's Exit Game block instead, and nothing is signalled. A quit that hung (the
ladder ran) is a FAIL `hung-quit` and never a relaunch, after that same block where the game may still be up (``hung_quit.settle_quit``).
"""

from __future__ import annotations

import dataclasses
import os
import pathlib
import subprocess
import time
from collections.abc import Callable

import common
import config
import hung_quit as hq
import launch_hold as lh
import run_record as rr
import mods
import own_game
import profile_run as pr
import saves
import signal_hold
import waits

from . import prompts
from . import status as status_mod
from .game import Env


class DriverSignals(lh.Signals):
    """Flag-only like launch_hold's (no mask, nothing raised), plus one line at once, so Ctrl-C is not silent while a prompt waits."""

    def _handler(self, signum: int, _frame: object) -> None:
        super()._handler(signum, _frame)
        try:
            os.write(2, (f"\n{self.last} received by the driver: it stops watching. The game is NOT stopped; quit it yourself. "
                         "Cleanup runs only once the game is gone.\n").encode())
        except OSError:
            pass


def gated_uninstall(cmds: list[list[str]], env: Env, say: Callable[[str], None],
                    run: Callable[..., subprocess.CompletedProcess] = subprocess.run,
                    busy: Callable[[], bool] | None = None, who: str = "session_driver.py") -> bool:
    """Run each uninstall command only when no game runs (or lingers) and the launcher (`busy`) is not still alive: a
    launcher that is alive with no game yet is a game being STARTED. Say what to do otherwise. True when all went through. A signal does
    not cut it short (``signal_hold``)."""
    clean = True
    with signal_hold.hold():
        for cmd in cmds:
            if env.game_running() or (busy is not None and busy()):
                say(f"{who}: the game is still running: NOT running `{' '.join(cmd[1:])}`; run it after the game exits")
                clean = False
                continue
            rc = run_step(cmd, run).returncode
            if rc != 0:
                say(f"{who}: `{' '.join(cmd[1:])}` failed (exit {rc}); run it by hand")
                clean = False
    return clean


def run_step(cmd: list[str], run: Callable[..., subprocess.CompletedProcess] = subprocess.run) -> subprocess.CompletedProcess:
    """One install or uninstall command of a plan; one that applies or restores a profile is never stopped half-way (``signal_hold``)."""
    return signal_hold.run_child(cmd, run) if signal_hold.changes_the_profile(cmd) else run(cmd)


@dataclasses.dataclass
class Relaunch:
    """What ``quit_and_relaunch`` did. ``ok`` means "carry on": the game was started again with the save (``pid`` set) AND the quit was not a
    FAIL. It is False whenever ``verdict`` is ``FAIL``, whatever else happened (the invariant is structural: ``__post_init__`` forces it), so a
    caller that tests only ``ok`` can never carry on past a ``hung-quit``. ``relaunched`` says whether a game was started again at all (never
    after a hung quit). ``route`` is how the old game ended: ``gone`` (it was not up), ``module``, ``operator``, or ``hung-quit`` (the ladder
    ended it; no relaunch is made).
    ``why`` says what stopped a relaunch that did not happen."""

    ok: bool
    route: str
    pid: int | None = None
    verdict: str | None = None
    reason: str | None = None
    why: str = ""

    def __post_init__(self) -> None:
        if self.verdict == hq.VERDICT:
            self.ok = False

    @property
    def relaunched(self) -> bool:
        return self.pid is not None


def wait_until_down(state: Callable[[], str], say: Callable[[str], None], timeout: float, poll: float = 2.0,
                    clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep) -> bool:
    """Wait on the harness's status check (``common.game_state``, the detector `civ4-test status` reports) until it is neither ``running`` nor
    ``lingering``; False after ``timeout``. A launcher that still names the exe is waited for, never signalled."""
    deadline = clock() + timeout
    told = False
    while state() != common.STATE_ABSENT:
        if clock() >= deadline:
            return False
        if not told:
            say("waiting for `civ4-test status` to show no running or lingering game before the next launch")
            told = True
        sleep(poll)
    return True


def operator_exit(say: Callable[[str], None], step: str, state: Callable[[], str], timeout: float,
                  clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep, poll: float = 5.0,
                  ack: prompts.AckChannel | None = None) -> bool:
    """The OPERATOR fallback: one `Exit Game` block, then the wait on the status check. True when the game is gone within ``timeout``.
    The block goes through the one prompt channel (`prompts.operator_banner`: session log, desktop notification, the ack state file); ``ack`` is the
    run's channel, none given the fixed default one. The "still waiting" note repeats the block's one line, and the block is closed in the state file when the wait ends."""
    prompt = prompts.operator_banner(say, step, "Exit Game (quit to the desktop)",
                                     [f"the script never stops the game; it waits up to {timeout:.0f}s (`civ4-test status`) and then goes on"],
                                     **({"ack": ack} if ack is not None else {}))
    note = getattr(prompt, "note", None)
    deadline = clock() + timeout
    try:
        return status_mod.wait_game_exit(lambda: state() != common.STATE_ABSENT, sleep, say, interrupted=lambda: clock() >= deadline, poll=poll,
                                         now=clock, prompt=note() if callable(note) else "")
    finally:
        close = getattr(prompt, "close", None)
        if callable(close):
            close()


def quit_and_relaunch(run: pr.Run, client, repl, tail, *, load_save: pathlib.Path, save_copy_dir: str | None = None, mod: str | None = None,
                      no_mod: bool = False, step: str = "relaunch", say: Callable[[str], None] = print, repl_timeout: float = 30.0,
                      accept_timeout: float = waits.MODULE_ACCEPT_TIMEOUT, poll: float = 0.5, down_timeout: float = 300.0, exit_timeout: float = 900.0,
                      err_log: pathlib.Path | None = None, state: Callable[[], str] | None = None,
                      grab: Callable[[pathlib.Path], str] | None = None, clock: Callable[[], float] = time.monotonic,
                      sleep: Callable[[float], None] = time.sleep) -> Relaunch:
    """AUT-002 decision 3, inside the run (CEF-005 item 12): end the run's game with the module's quit, wait until the status
    check shows no running or lingering game, then start the game again with ``load_save`` loaded at launch, in the same run.

    * ``run``, ``client``: the run (``profile_run.Run.load``) and its manager client (``profile_run.run_manager``). The run lock must be the run's
      (``launch_hold.prepare`` checks it, and the profile applied) or nothing is started.
    * ``repl``, ``tail``: the AgentRepl client (``request(code, write=True, ...)``) and the loader-log tail (``automation_log.LogTail``).
    * ``load_save``: the save to load, ``save_copy_dir`` the folder its verified copy goes in (``launch_hold.plan_load`` rules). ``mod``/``no_mod``
      as the launch tools (default: the mod target's own).
    * Returns a ``Relaunch``. A hung quit (the ladder ran: it signalled, or it refused) is ``ok=False``, ``verdict="FAIL"``, ``reason="hung-quit"``,
      ``why`` the ladder's own words and ``relaunched`` False: no relaunch is ever made after a hung quit (AUT-004 Decision 6), not after the ladder
      signalled, not after it refused, and not after an operator's exit. The caller records the FAIL and stops. A module that refuses the quit, is
      absent or disabled (no ladder) leads to the operator's Exit Game block (``exit_timeout``) and then the relaunch (``ok``). Nothing here edits
      the ini: a caller that needs ini changes holds its own ``IniGuard``.
    The window for the game to reach the loaded save is the caller's (``Flow.await_load``)."""
    # said before the old game is told to quit: the holder of the guards never sees a moment with nothing outstanding between the two games
    announced = rr.announce_launch(run.run_dir, os.getpid(), exit_timeout + down_timeout + waits.GAME_WATCH)
    try:
        state = state or (lambda: common.game_state().state)
        out = hq.quit_game(repl, tail, run, repl_timeout=repl_timeout, accept_timeout=accept_timeout, poll=poll, say=say, step=step, err_log=err_log,
                           grab=grab, clock=clock, sleep=sleep)
        # The shared decision (hung_quit.settle_quit): the Exit Game block and the wait on the status check whenever the game may still be up (the
        # module refused, or the ladder refused / lost to the game), no block when the ladder ended it. A hung quit (the ladder ran) is a FAIL and
        # NO relaunch follows it, not after the ladder signalled, not after it refused, not after the operator's exit (AUT-004 Decision 6).
        def ask_exit() -> bool:
            own_game.require(run.run_dir)   # the operator is asked to exit the run's own game only
            return operator_exit(say, step, state, exit_timeout, clock, sleep)

        try:
            sq = hq.settle_quit(out, say, step, ask_exit)
        except own_game.NotOwnGame as exc:
            if out.ladder is None:
                raise
            return Relaunch(False, out.route, verdict=hq.VERDICT, reason=hq.REASON, why=f"{out.why}; {exc}")   # the hung quit stays a FAIL
        if sq.failed:
            return Relaunch(False, out.route, verdict=hq.VERDICT, reason=hq.REASON, why=sq.why)
        verdict, reason = None, None
        if not sq.exited:
            return Relaunch(False, out.route, verdict=verdict, reason=reason, why=f"the game was still up {exit_timeout:.0f} s after the Exit Game block")
        if not wait_until_down(state, say, down_timeout, clock=clock, sleep=sleep):
            return Relaunch(False, out.route, verdict=verdict, reason=reason, why=f"the status check still showed a running or lingering game after {down_timeout:.0f} s")
        note = lh.Note(run.run_dir, echo=True)
        try:
            load = lh.plan_load(str(load_save), save_copy_dir, run, config.work_dir())
            saves.prepare_save_copy(load.src, load.sha, load.copy.parent, note)
            lh.prepare(run, client)
            pid = lh.start_game(run, client, None if no_mod else (mod or mods.current().mod_name or None), load.copy, note)
        except (lh.Stop, pr.RunError, common.HarnessError, OSError) as exc:
            return Relaunch(False, out.route, verdict=verdict, reason=reason, why=f"the relaunch was not made: {exc}")
        if pid is None:
            return Relaunch(False, out.route, verdict=verdict, reason=reason, why="no game process appeared after the launch")
        return Relaunch(True, out.route, pid=pid, verdict=verdict, reason=reason)
    finally:   # no-op once start_game has taken the announcement up: otherwise no relaunch was made
        rr.update_launch(run.run_dir, announced, ("announced",), state="refused")

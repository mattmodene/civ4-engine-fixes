"""Watching the game: say lines (screen and log), the loader log of one launch, and the recognition of a load or a new game
through the AgentRepl console.

`Watcher` is a base class. A session script gives it two things that are its own business: `signature(obs)`, the tuple that
changes when a different map or save is up, and `plots_for(step)`, the plots to count units on (or None). Everything else,
the polling, the settle (two equal observations in a row), the stale-map guard (the map still loaded from the previous step is
not a load), the console self-test and the signal handling, is here. Nothing in this module signals or stops the game.
"""

from __future__ import annotations

import pathlib
import time

from .game import Env, Obs
from .prompts import AGENT_MARK, close_prompt, operator_banner

POLL = 3.0


class Watcher:
    WAIT_NOTE = 15.0   # seconds between "still waiting" lines
    POLL = POLL

    cur_step: object | None = None
    last_obs: Obs | None = None
    stale_sigs: frozenset = frozenset()
    stale_noted = False
    console_failed = False
    console_pending = True
    _last_wait_note = -1e9

    def __init__(self, env: Env, log_path: pathlib.Path | None = None, signals=None):
        self.env, self.log_path, self.signals = env, log_path, signals
        self.interrupted = False
        self.stopped = False
        self.ack = None            # the run's AckChannel when a driver has one; None: the fixed default channel (`prompts.default_ack`)
        self._prompt = None        # the operator block that is open now (closed by the next one, by `close_operator`)
        self.log_name = ""
        self.log_mark = 0

    # ---- output
    def say(self, text: str) -> None:
        self.env.say(text)
        if self.log_path is not None:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.log_path, "a", encoding="utf-8") as fh:
                fh.write(f"{time.strftime('%H:%M:%S')} {text}\n")

    def operator(self, text: str, step: str | None = None, detail: tuple[str, ...] | list[str] = ()) -> None:
        """One operator instruction, in the one block form through the one prompt channel (`prompts.operator_banner`: the block in the log, the desktop
        notification and the ack state file as an open prompt). The previous block is closed first; `close_operator` closes the last one."""
        self.close_operator()
        self._prompt = operator_banner(self.say, step or "", text, detail, ack=self.ack)

    def close_operator(self) -> None:
        """The wait for the open operator block ended (answered, detected, the step finished or the run ended): mark it answered in the state file."""
        prompt, self._prompt = self._prompt, None
        if prompt is not None:
            close_prompt(prompt)

    def note(self, text: str) -> None:
        """An information line of the script's own (never an instruction): indented and led by a middle dot."""
        self.say(AGENT_MARK + text)

    # ---- the log of THIS launch only
    def sync_log(self) -> str:
        """The current launch's log text; when the file changed (rotation, a new file) or shrank, the mark goes back to 0 so
        nothing is read at a stale offset. (The env offers only logs written since this launch started.)"""
        text = self.env.log_text()
        name = self.env.log_name()
        if name != self.log_name or len(text) < self.log_mark:
            self.log_name, self.log_mark = name, 0
        return text

    def pause(self, seconds: float) -> None:
        """Sleep, and notice a signal to the driver: the run then winds down (the game is never touched)."""
        self.env.sleep(seconds)
        if self.signals is not None and self.signals.count and not self.interrupted:
            self.interrupted = True
            self.stopped = True
            self.say(f"{self.signals.last} received: the driver stops watching. The game is NOT stopped; quit it yourself. "
                     "Cleanup (uninstall) runs only once the game is gone.")

    # ---- what a session script supplies
    def signature(self, o: Obs) -> tuple:
        raise NotImplementedError

    def plots_for(self, step) -> list[tuple[int, int]] | None:
        return None

    # ---- load recognition
    def wait_for_load(self, step, prev: tuple | None) -> tuple[Obs, tuple] | None:
        """Block until a load that differs from `prev` is seen and has settled; None when the game exits first."""
        manual_after = 0
        self.cur_step = step
        while self.env.game_running() and not self.interrupted:
            o = self.env.observe(self.plots_for(step))
            if o is not None and self.console_pending:
                # the first answer: the full self-test (base probe and marker-plot probe) runs now, before any verdict
                if not self.console_check():
                    self.stopped = True
                    return None
                self.console_pending = False
            if o is not None:
                sig = self.signature(o)
                stale = self.stale_sigs and sig in self.stale_sigs
                if (prev is None or sig != prev) and not stale:
                    return self.settle(o)
                if stale and not self.stale_noted:
                    self.say(f"{step.id}: still the previous step's map ({o.w}x{o.h}, units {o.units}): waiting for the load")
                    self.stale_noted = True
            elif self.console_pending and not self.console_check():
                self.stopped = True
                return None
            self.pause(self.POLL)
            if self.interrupted:
                return None
            manual_after += 1
            if getattr(step, "reload", False) and manual_after == 20:  # a same-state reload that left no sign: ask once
                if self.env.ask("Load finished? (press Enter once the save is up)") is not None:
                    o = self.env.observe()
                    if o is not None:
                        return o, self.signature(o)
        return None

    def settle(self, o: Obs) -> tuple[Obs, tuple]:
        last = self.signature(o)
        for _ in range(10):
            self.pause(self.POLL)
            o2 = self.env.observe(self.plots_for(self.cur_step))
            self.last_obs = o2
            if o2 is None:
                continue
            s2 = self.signature(o2)
            if s2 == last:
                return o2, s2
            o, last = o2, s2
        return o, last

    def console_check(self) -> bool:
        """Called while no map has been observed: a console that REFUSES the probe (or is switched off) is told at once; one
        that does not answer yet is normal (it answers only once a game is running) and is waited for, with a line every
        WAIT_NOTE seconds so the screen is never silent. False when the console failed (the run stops)."""
        status, detail = self.env.console_status()
        if status in ("rejected", "off"):
            self.say(f"CONSOLE PROBE FAILED: {detail}")
            self.operator("Exit Game: the driver cannot read the game, so nothing was recognised or changed", getattr(self.cur_step, "id", None))
            self.console_failed = True
            return False
        if status == "ok":
            self.console_pending = False
            return True
        now = self.env.now()
        if now - self._last_wait_note >= self.WAIT_NOTE:
            self._last_wait_note = now
            self.note("still waiting for the console (it answers once a game is loaded or started)...")
        return True

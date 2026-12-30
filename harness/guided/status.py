"""`civ4-test status` read as data, and the wait for a game to end.

The wait never kills, signals or attaches to the game (games/Civ4/AGENTS.md, "Running-game safety"): it only asks the
reviewed game-state check again, through `civ4-test status`, until it says no game runs. `lingering` (no game process, a
launcher or wrapper still names the exe) counts as running: the game is starting or shutting down.
"""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Callable


@dataclasses.dataclass(frozen=True)
class Status:
    """What `civ4-test status` printed. `ok` is False when the text could not be read as a status at all."""

    ok: bool
    game_running: bool | None      # None: the text does not say
    game_state: str                # absent | running | lingering | "" (not said)
    run_lock: str                  # the profile runs' lock: "none" | "held" | "stale" | "unreadable" | "" (not said)
    swap_outstanding: bool | None  # None: the text does not say
    swap_state: str
    enable: str                    # "True" | "False" | "" (the console line is absent)
    enable_write: str
    text: str


def write_mode_off_text(enable_write: str | None) -> str | None:
    """Why a run must stop at its start, or None when AgentRepl write mode is on (``ENABLE_WRITE`` reads ``True``; any other word, and
    a console line that is absent, count as off). Starting a run does not turn write mode on: that stays the owner's manual
    step, and no script ever creates ``ENABLE`` or ``ENABLE_WRITE`` (CEF-005 item 13; games/Civ4/AGENTS.md, "AgentRepl write mode")."""
    if enable_write == "True":
        return None
    return (f"AgentRepl write mode is off (ENABLE_WRITE={enable_write or 'not reported'}): a run stops at its start when it is off, before "
            "anything is installed, swapped or launched. The owner turns it on with `civ4-test repl on --write` in a terminal (the "
            "starting a run does not, and a script never creates ENABLE or ENABLE_WRITE); then the run is started again")


def read_mode_off_text(enable: str | None) -> str | None:
    """Why a run must stop at its start when AgentRepl's read switch is off, or None when ``ENABLE`` reads ``True`` (any other word, and a console line that is
    absent, count as off: AgentRepl is then not installed, or its switch is off). The twin of `write_mode_off_text`, which covers ``ENABLE_WRITE`` only.
    The owner turns the switch on; a run never does."""
    if enable == "True":
        return None
    return (f"AgentRepl is off (ENABLE={enable or 'not reported'}): the run needs AgentRepl installed with its read switch on, before anything is installed, applied or "
            "launched. The manager profile does not install AgentRepl, and a script never creates ENABLE or ENABLE_WRITE. The owner installs it and turns it on "
            "(`civ4-test repl on` in a terminal), then the run is started again")


def parse_status(text: str) -> Status:
    """Read the lines of `civ4-test status` (harness/spike.py `cmd_status`). Never raises: a field the text lacks is empty. A field's value is on its own
    line: the separator is spaces or tabs only, so an empty value never reads the next line's first word."""
    running: bool | None = None
    state = ""
    m = re.search(r"^game running:[ \t]+(\w+)(?: \(state: (\w+))?", text, re.M)
    if m:
        running = m.group(1) != "False"
        state = m.group(2) or ("running" if running else "absent")
    lock = ""
    km = re.search(r"^run lock: (none|held|STALE|UNREADABLE)", text, re.M)
    if km:
        lock = km.group(1).lower()
    swap: bool | None = None
    swap_state = ""
    if re.search(r"^mod-DLL swap:[ \t]+none outstanding", text, re.M):
        swap = False
    else:
        sm = re.search(r"^mod-DLL swap:[ \t]+OUTSTANDING \(state (\w+)\)", text, re.M)
        if sm:
            swap, swap_state = True, sm.group(1)
    en = re.search(r"^ENABLE:[ \t]+(\w+)", text, re.M)
    ew = re.search(r"^ENABLE_WRITE:[ \t]+(\w+)", text, re.M)
    return Status(ok=running is not None and swap is not None, game_running=running, game_state=state,
                  run_lock=lock, swap_outstanding=swap, swap_state=swap_state,
                  enable=en.group(1) if en else "", enable_write=ew.group(1) if ew else "", text=text)


def read_status(run: Callable[[list[str]], tuple[int, str]], dispatcher: str) -> tuple[int, Status]:
    """Run `civ4-test status` through `run` (argv -> (exit code, text)) and parse it."""
    rc, out = run([dispatcher, "status"])
    return rc, parse_status(out)


def wait_game_exit(status_now: Callable[[], bool | None], sleep: Callable[[float], None], say: Callable[[str], None],
                   interrupted: Callable[[], bool] = lambda: False, poll: float = 5.0, note_every: float = 60.0,
                   now: Callable[[], float] = lambda: 0.0, max_polls: int | None = None, prompt: str = "") -> bool:
    """Wait until `status_now()` says no game runs (False). `None` (the status could not be read) keeps waiting and says so
    once: it is never taken for "the game is gone". Returns True when the game is gone, False when `interrupted()` or
    `max_polls` ended the wait first. Nothing here signals or stops the game."""
    last_note = now()
    told_unreadable = False
    polls = 0
    while True:
        running = status_now()
        if running is False:
            return True
        if running is None and not told_unreadable:
            say("the game state could not be read from `civ4-test status`; still waiting (a game is never assumed gone)")
            told_unreadable = True
        if interrupted():
            return False
        polls += 1
        if max_polls is not None and polls >= max_polls:
            return False
        if now() - last_note >= note_every:
            last_note = now()
            say("still waiting for the game to end (quit it yourself; this script never stops it)" + (f"; open prompt, step {prompt}" if prompt else ""))
        sleep(poll)


def wait_helpers_done(polls: list[Callable[[], int | None]], sleep: Callable[[float], None], say: Callable[[str], None], now: Callable[[], float],
                      limit: float = 180.0, poll: float = 1.0, interrupted: Callable[[], bool] = lambda: False) -> tuple[bool, list[int | None]]:
    """Wait for background helpers (each a `poll()` that is None while it runs and its exit code once it ended: a `launch_hold` subprocess) to have EXITED.
    `launch_hold` puts the ini back and then the Saves folder as its last acts, and its next start refuses while a `-pre-saves-hold` backup stands, so nothing
    may be launched, swapped or installed between a game's end and its helper's exit (run 5 of the CIVGP spike relaunched 45 s early and was refused, exit 4). This is
    the helper's own exit, never a sleep. Bounded by `limit` seconds: (True, exit codes) when all ended, (False, codes so far) on the limit or an interrupt. Nothing
    is signalled."""
    t0 = now()
    told = False
    while True:
        codes = [p() for p in polls]
        if all(c is not None for c in codes):
            return True, codes
        if interrupted() or now() - t0 >= limit:
            return False, codes
        if not told:
            say("the launch helper is still restoring the ini and the Saves folder after the game ended; waiting for its exit (it is not signalled)")
            told = True
        sleep(poll)

"""The console load (AUT-002 Decision 2): load a run's own save inside a running single-player game with ONE fixed ``#@ write`` request.

Decision 2: inside a running game the way to load a named save is the console call ``CyInterface().exitingToMainMenu(<absolute Windows
path>, False)``; the automation module has no ``load`` command (code 3 is retired, AUT-002 Decision 4) and AgentRepl has no staging. The
call bypasses the module, so the module's own kind check moves into the request, and the request refuses before it calls.

**The template** (``TEMPLATE``) is the only code this module ever sends for a load. It is Python 2.4 source (the game's Python), read here
as text. In the same request, before the call, it prints a refusal word and calls nothing unless all of these hold:

* ``not-in-game``: ``CyInterface().isInMainMenu()`` is false and a map is loaded (the harness has also read AgentRepl's ``context`` and
  sends nothing unless it is ``game``);
* ``gate-kind``: the game is not a network, PBEM or hotseat game (the module's kind rule, AUT-001 item 2);
* ``not-run-save``: the path is printable ASCII, at most 259 characters, ends in ``.CivBeyondSwordSave``, names a regular file, and is
  one of the paths the harness passes as ledgered. The harness passes only the one path it has just verified (``check_run_save``: a regular
  file that a run made and recorded, its sha256 matching the record, outside the quick-save slot and every link). A path inside the owner's
  ``Saves`` is therefore refused unless it is that ledgered save; there is no separate "inside Saves" test, because membership in the
  ledger already decides it and a second test of the same fact could not fail alone. The result of each test is printed first, so that
  a refusal names the one that failed. "Names a regular file" is asked in the game: the game runs in a container that shares only some
  folders of the host (the prefix, the game's libraries, those its launch options name), so a save elsewhere is not there for it.

Otherwise it calls ``exitingToMainMenu(<path>, False)`` once and prints ``called``. **No code path sends ``True``**: the second argument is
the literal ``False`` in the one call line, no value is substituted into it, and ``build_request`` takes only the path and the ledger
list (``tests/harness/test_console_load.py`` proves the literal and mutation-proves it). What ``True`` does is ``[gap]`` (AUT-002) and
only the owner may ask for it.

**What counts as loaded** is never the reply. ``called`` means only that the checks passed and the call returned
(AUT-002 Decision 5): ``load_and_verify`` reads ``game_epoch`` before the call (the baseline), sends the request, and then asks
``await_load.await_load`` (the same verdict as ``civ4-test spike await-load``; the console route waits 30 s, ``waits.CONSOLE_LOAD_VERDICT``) for the verdict against a map dump of the save.

**The tainted process** (AUT-002 Decision 6). The template refuses at the menu, so a named request is never left pending there. If one is
made anyway (a request whose reply is lost while the context is not ``game``), ``mark_tainted`` records it in the run folder
(``run_record.mark_tainted``) and ``taint_stop`` tells what the next load must do.

Standard library only. Sends nothing but its template; never signals, launches or installs.
"""

from __future__ import annotations

import dataclasses
import pathlib
import re
import sys
from collections.abc import Callable
from typing import Any

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))  # python3 -I does not add the script folder
import await_load as AW  # noqa: E402
import quick_slot as qs  # noqa: E402
import run_record as rr  # noqa: E402
import waits  # noqa: E402
from saves import SAVE_EXT  # noqa: E402

CALLED = "called"
NOT_IN_GAME, GATE_KIND, NOT_RUN_SAVE = "not-in-game", "gate-kind", "not-run-save"
TEMPLATE_REFUSALS = (NOT_IN_GAME, GATE_KIND, NOT_RUN_SAVE)
# words only the harness side says (nothing was sent): the console's switches, its answer, the process's taint
WRITE_OFF, NO_ANSWER, OLD_AGENTREPL, TAINTED, UNKNOWN_REPLY = "write-mode-off", "no-answer", "old-agentrepl", "tainted", "unknown-reply"
MAX_PATH = 259
REFUSAL_TEXT = {NOT_IN_GAME: "no game is loaded or the game is at the main menu", GATE_KIND: "the game is a network, PBEM or hotseat game",
                NOT_RUN_SAVE: "the path is not a ledgered save of this run, or not a regular file the game can open"}
TESTS_LINE = re.compile(r"^tests((?: [a-z]+=[01])+)$", re.M)   # what the template prints of the path before it decides
TEST_TEXT = {"short": f"the path is longer than {MAX_PATH} characters", "extension": f"it does not end in {SAVE_EXT}",
             "printable": "it holds a character that is not printable ASCII", "ledgered": "it is not on the list of ledgered paths",
             "folder": "the game does not see the folder (a folder the game's container does not share is not there for the game)",
             "file": "the game sees no such file"}

# Python 2.4 (no conditional expressions, no `with`, no `any`). {path} and {ledger} are filled by `build_request` from validated text.
TEMPLATE = """from CvPythonExtensions import *
import os
p = {path}
ledger = {ledger}
i = CyInterface()
g = gc.getGame()
word = ''
if i.isInMainMenu() or gc.getMap().getGridWidth() <= 0:
    word = 'not-in-game'
elif g.isNetworkMultiPlayer() or g.isHotSeat() or g.isPbem():
    word = 'gate-kind'
else:
    short = len(p) <= 259
    ext = p.endswith('.CivBeyondSwordSave')
    plain = 1
    for c in p:
        if ord(c) < 32 or ord(c) > 126:
            plain = 0
    folder = os.path.isdir(p[:p.rfind(chr(92))])
    isfile = os.path.isfile(p)
    ours = p.lower() in ledger
    print('tests short=%d extension=%d printable=%d folder=%d file=%d ledgered=%d' % (short, ext, plain, folder, isfile, ours))
    if not (short and ext and plain and isfile and ours):
        word = 'not-run-save'
if word:
    print(word)
else:
    i.exitingToMainMenu(p, False)
    print('called')
"""


class LoadRefused(Exception):
    """The harness will not send the request (``word`` says why); nothing was sent."""

    def __init__(self, word: str, why: str) -> None:
        super().__init__(f"{word}: {why}")
        self.word, self.why = word, why


def _printable(text: str) -> bool:
    return text.isascii() and all(32 <= ord(c) <= 126 for c in text)


def literal(text: str) -> str:
    """A Python 2.4 single-quoted string literal for a Windows path: backslashes doubled; refuses what cannot sit in one request line."""
    if not _printable(text) or "'" in text:
        raise LoadRefused(NOT_RUN_SAVE, f"{text!r} is not printable ASCII without a quote")
    return "'" + text.replace("\\", "\\\\") + "'"


def check_windows_path(win: str) -> None:
    """The path rules the template tests again in the game (printable ASCII, at most 259 characters, the save extension, no quote)."""
    if len(win) > MAX_PATH:
        raise LoadRefused(NOT_RUN_SAVE, f"the game path is {len(win)} characters (the limit is {MAX_PATH})")
    if not win.endswith(SAVE_EXT):
        raise LoadRefused(NOT_RUN_SAVE, f"the game path does not end in {SAVE_EXT}")
    literal(win)


def build_request(win_path: str, ledgered: list[str]) -> str:
    """The one request: ``TEMPLATE`` with the path and the list of ledgered paths (lower case, as the game's file system compares them).
    The call line is part of the template text and takes nothing from the caller."""
    check_windows_path(win_path)
    return TEMPLATE.format(path=literal(win_path), ledger="[" + ", ".join(literal(x.lower()) for x in ledgered) + "]")


def parse_reply(out: str) -> str:
    """The word the request printed: its last non-empty line when it is ``called`` or a template refusal; else ``unknown-reply``."""
    lines = [ln.strip() for ln in (out or "").splitlines() if ln.strip()]
    word = lines[-1] if lines else ""
    return word if word == CALLED or word in TEMPLATE_REFUSALS else UNKNOWN_REPLY


def refusal_text(word: str, out: str) -> str:
    """Why the template refused: for ``not-run-save`` each test that failed, by the line the template printed of them."""
    line = TESTS_LINE.search(out or "") if word == NOT_RUN_SAVE else None
    failed = [name for name, value in (w.split("=") for w in line[1].split()) if value == "0"] if line else []
    return "; ".join(f"{name}: {TEST_TEXT.get(name, 'failed')}" for name in failed) or REFUSAL_TEXT[word]


def check_run_save(save: pathlib.Path, *, profile: pathlib.Path, run_dir: pathlib.Path, work: pathlib.Path) -> None:
    """The ledger check of ``not-run-save``, the one ``spike quick-slot place`` uses (``quick_slot.check_source``): a regular
    ``.CivBeyondSwordSave`` file, no link on the way, made by this run and recorded (path and sha256 matching) under ``<work>/spike-saves``,
    outside the quick-save slot. A save of the owner's has no record and is refused wherever it lies. Raises LoadRefused."""
    try:
        qs.check_source(pathlib.Path(save), pathlib.Path(profile), pathlib.Path(run_dir), pathlib.Path(work))
    except qs.QuickError as exc:
        raise LoadRefused(NOT_RUN_SAVE, str(exc)) from exc


def write_mode_problem(fields: dict[str, str]) -> str | None:
    """Why a write request cannot be sent, or None. ``ENABLE_WRITE`` is the owner's switch and is never created here."""
    if fields.get("ENABLE") != "present":
        return "AgentRepl is switched off (no ENABLE): the owner runs `civ4-test repl on --write`"
    if fields.get("ENABLE_WRITE") != "present" or fields.get("write_enabled", "true") != "true":
        return "AgentRepl write mode is off (no ENABLE_WRITE): the owner runs `civ4-test repl on --write` in a terminal"
    return None


@dataclasses.dataclass
class Attempt:
    """What one console load did. ``word`` is ``called`` (the call returned; not a load), a template refusal, or a harness word
    (``write-mode-off``, ``no-answer``, ``old-agentrepl``, ``tainted``, ``unknown-reply``). ``sent`` says whether the request was sent."""

    word: str
    detail: str = ""
    sent: bool = False
    baseline: int | None = None
    session: str | None = None
    win_path: str | None = None

    @property
    def called(self) -> bool:
        return self.word == CALLED


def request_load(repl: Any, save: pathlib.Path, *, profile: pathlib.Path, run_dir: pathlib.Path, work: pathlib.Path,
                 to_windows: Callable[[pathlib.Path], str | None], timeout: float = 30.0) -> Attempt:
    """Check, then send the template once. The order: the run's ledger (``not-run-save``), the game path, the console's switches
    (``write-mode-off``), the console's context (``not-in-game`` unless ``game``), the process's taint, the epoch baseline read BEFORE
    the call, then the request. Nothing is sent before every check passes. A reply that is not a word of the template is
    ``unknown-reply``; if the context was not ``game`` when that happens the process is marked tainted."""
    try:
        check_run_save(save, profile=profile, run_dir=run_dir, work=work)
        win = to_windows(pathlib.Path(save))
        if win is None:
            raise LoadRefused(NOT_RUN_SAVE, f"{save} is in no folder the game is known to see (the run's prefix; in a replay, its save-copy folder)")
        request = build_request(win, [win])
    except LoadRefused as exc:
        return Attempt(exc.word, exc.why)
    rc, fields = repl.status_fields()
    if rc != 0 or not fields:
        return Attempt(NO_ANSWER, "AgentRepl's status is stale, missing or the console is off; nothing was sent", win_path=win)
    problem = write_mode_problem(fields)
    if problem:
        return Attempt(WRITE_OFF, problem + "; nothing was sent", win_path=win)
    session = fields.get("session")
    context = fields.get("context")
    if context != "game":
        return Attempt(NOT_IN_GAME, f"the console context is {context!r}, not 'game'; nothing was sent", session=session, win_path=win)
    try:
        baseline = AW.read_epoch(fields)
    except AW.OldAgentRepl as exc:
        return Attempt(OLD_AGENTREPL, str(exc), win_path=win)
    try:
        taint = taint_stop(run_dir, session)
    except rr.RunRecordError as exc:   # a taint record that cannot be read is never taken for "clean"
        return Attempt(TAINTED, f"the taint record is unreadable ({exc}); nothing was sent", session=session, win_path=win)
    if taint:
        return Attempt(TAINTED, taint, session=session, win_path=win)
    rc, out, err = repl.request(request, write=True, timeout=timeout)
    word = parse_reply(out) if rc == 0 else UNKNOWN_REPLY
    if word == UNKNOWN_REPLY:
        rc_after, after = repl.status_fields()
        now_context = after.get("context") if rc_after == 0 else None   # an unreadable status says nothing: it is never taken for "game"
        if now_context != "game":   # a call may have been made and the game is not in a game: never leave it unrecorded
            mark_tainted(run_dir, session, save, f"a named request whose reply was lost (exit {rc}) while the context is {now_context!r}")
        return Attempt(UNKNOWN_REPLY, f"console exit {rc}: {(out or err or '').strip()[-200:]}", True, baseline, session, win)
    return Attempt(word, "" if word == CALLED else refusal_text(word, out), True, baseline, session, win)


def mark_tainted(run_dir: pathlib.Path, session: str | None, save: pathlib.Path | str | None, reason: str) -> None:
    """Record a named ``exitingToMainMenu`` call made, or possibly made, at the main menu (AUT-002 Decision 6). Any path that makes
    such a call (the S6b one-off, a spike, a future route) records it through here."""
    rr.mark_tainted(run_dir, session=session, reason=reason, save=None if save is None else str(save))


def taint_stop(run_dir: pathlib.Path, session: str | None) -> str | None:
    """None when the process is clean; else what the next load must do (AUT-002 Decision 6): in an agent-launched run quit and relaunch
    before any further load (the game's record in the run folder says the run launched it); in an attached game stop and tell the
    developer. Either way a game entry is accepted only by the load verdict against the intended save."""
    record = rr.read_taint(run_dir, session)
    if record is None:
        return None
    base = f"this game process is tainted ({record['reason']})"
    if rr.read_game(run_dir) is not None:
        return base + ": a clean quit and a relaunch (`civ4-test auto quit --run-dir DIR`, then the run's launch with the save; `Flow.load_named` does both) must come before any " \
                      "further load; the next game entry is accepted only by the load verdict against the save meant to be entered"
    return base + " and the game is not one the run launched: STOP and tell the developer; the harness does not relaunch an attached game"


def verify(repl: Any, expect: dict[str, Any], *, since_epoch: int | None, dump: Callable[[], dict[str, Any]], timeout: float = waits.CONSOLE_LOAD_VERDICT,
           poll: float = waits.VERDICT_POLL, clock: Callable[[], float] | None = None, sleep: Callable[[float], None] | None = None,
           say: Callable[[str], None] = print, after_dump: Callable[[dict[str, Any]], None] | None = None, witness: Any = None) -> AW.Verdict:
    """The load verdict (``await_load.await_load``, the one of `civ4-test spike await-load`): ``game_epoch`` above the baseline,
    ``context: game``, and a fresh map dump equal to ``expect`` (re-read if the epoch moves while it is read); a load the automation module's
    map line records (``witness``, marked before the call) counts as a new game too, since a same-turn reload never moves the epoch. The console-route window
    (``waits.CONSOLE_LOAD_VERDICT``, 30 s) is the default. Raises ``await_load.OldAgentRepl``."""
    import time  # noqa: PLC0415

    return AW.await_load(repl, expect, since_epoch=since_epoch, timeout=timeout, poll=poll, dump=dump, clock=clock or time.monotonic,
                         sleep=sleep or time.sleep, say=say, after_dump=after_dump, witness=witness)


def load_and_verify(repl: Any, save: pathlib.Path, expect: dict[str, Any], *, profile: pathlib.Path, run_dir: pathlib.Path, work: pathlib.Path,
                    to_windows: Callable[[pathlib.Path], str | None], dump: Callable[[], dict[str, Any]], timeout: float = waits.CONSOLE_LOAD_VERDICT,
                    poll: float = waits.VERDICT_POLL, request_timeout: float = 30.0, clock: Callable[[], float] | None = None,
                    sleep: Callable[[float], None] | None = None, say: Callable[[str], None] = print,
                    after_dump: Callable[[dict[str, Any]], None] | None = None, witness: Any = None) -> tuple[Attempt, AW.Verdict | None]:
    """``request_load``, then, only when the request returned ``called``, the load verdict against ``expect`` from the baseline read before
    the call. A refusal returns ``(attempt, None)``: no verdict is run for a call that was not made. ``called`` is never the result."""
    attempt = request_load(repl, save, profile=profile, run_dir=run_dir, work=work, to_windows=to_windows, timeout=request_timeout)
    if not attempt.called:
        return attempt, None
    say(f"console-load: called (not a load yet); waiting up to {timeout:.0f} s for the load verdict (game_epoch above {attempt.baseline})")
    verdict = verify(repl, expect, since_epoch=attempt.baseline, dump=dump, timeout=timeout, poll=poll, clock=clock, sleep=sleep, say=say,
                     after_dump=after_dump, witness=witness)
    return attempt, verdict


__all__ = ["TEMPLATE", "Attempt", "LoadRefused", "build_request", "parse_reply", "request_load", "load_and_verify", "verify", "check_run_save",
           "mark_tainted", "taint_stop"]

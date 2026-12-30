"""The automation module's command channel as the harness drives it: stage one command through AgentRepl and read the module's answer
from the loader's session log. The one parser of those log lines, so it has one place to be kept aligned with the module.

Staging. ``automationStage(name)`` is AgentRepl's (civ4-debug-tools CDT-002): callable only inside a ``#@ write`` request, it returns the
command's AgentRepl sequence number. The harness sends exactly one such request per command (``stage``), through the repl client's
``request(..., write=True)``; the game side refuses it while ``ENABLE_WRITE`` is off.

The module's lines (``modules/automation/core/command.h``), written through the loader's log as
``... mod: level=info module=automation automation: <text>``:

    automation: accepted command=<name> seq=<n>                 an accepted command, before its call
    automation: command=<name> seq=<n> result=<word>[ ...]      after the call, or alone for a refusal

``seq`` is the module's own count, not AgentRepl's, so the harness matches by order (channel P is serialised): the first line naming the
command after the log offset taken before the stage is the module's answer to that stage. A refused command writes no ``accepted`` line.

The words (``command.h``, ``direct_fill.h``) fall into the categories ``word_category`` returns; a word this table does not know is
``unknown`` and the caller reports it verbatim, so a module that grows a word fails loudly here instead of passing.

``LogTail`` reads only what a session log gained after an offset (never the whole file twice), and follows the newest session log in
``<game>/civ4ml/`` (``loader_logs.newest_log``). Standard library only; reads files, writes nothing.
"""

from __future__ import annotations

import dataclasses
import pathlib
import re
import sys
import time
from collections.abc import Callable

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))  # python3 -I does not add the script folder
import loader_logs  # noqa: E402

MODULE_ID = "automation"
COMMANDS = ("menu", "quit", "load-quick", "fill-light", "fill-rebuild", "dismiss-popups", "reveal-map")
FILL_COMMANDS = {"light": "fill-light", "rebuild": "fill-rebuild"}
# Codes 7 and 8 call the console's own Python (AgentRepl.automationDismissPopups / automationRevealMap, published Python API only) and log
# ` count=<n>` after `result=called`: the screens closed, the plots revealed.
PYTHON_COMMANDS = ("dismiss-popups", "reveal-map")

# One regex for both line shapes; the module id and the `automation: ` prefix are the module's own (attach.py reads the same prefix).
COMMAND_LINE = re.compile(r"module=" + MODULE_ID + r" automation: (?P<accepted>accepted )?command=(?P<name>[a-z-]+) seq=(?P<seq>\d+)"
                          r"(?: result=(?P<word>[a-z-]+))?(?P<rest>.*)$")

CALLED = "called"
# command.h and direct_fill.h, by what the harness does about them
REFUSED_STATE = ("gate-kind", "not-in-game", "no-create-fill", "nested")
REFUSED_LOCATION = ("text-unknown", "window-missing", "window-ambiguous", "entry-outside-text", "global-outside-image")
REFUSED_INTERFACE = ("interface-not-captured", "slot-out-of-range", "vtable-outside-image", "vtable-outside-text", "interface-null")
REFUSED_CODE = ("route-removed", "unknown-code")
# The Python commands' words: the console's own failure (`python-error`, a negative result) and the pump's words for a failed python_call
REFUSED_PYTHON = ("python-error", "console-not-found", "console-raised", "bridge-not-ready", "bridge-unsupported", "loader-lock",
                  "not-permitted", "refused")


def word_category(word: str | None) -> str:
    """`called`, `state` (the game is not one the command may act in), `location` (the exe routine was not located), `interface` (the
    held engine interface failed a check), `code` (a code the module does not carry out), `python` (a Python command failed in the
    console) or `unknown`."""
    if word == CALLED:
        return "called"
    for name, words in (("state", REFUSED_STATE), ("location", REFUSED_LOCATION), ("interface", REFUSED_INTERFACE), ("code", REFUSED_CODE),
                        ("python", REFUSED_PYTHON)):
        if word in words:
            return name
    return "unknown"


class AutomationError(Exception):
    """Staging failed (the console refused the request, or AgentRepl refused the command); ``code`` is the exit code to use."""

    def __init__(self, message: str, code: int = 12) -> None:
        super().__init__(message)
        self.code = code


@dataclasses.dataclass
class CommandLine:
    name: str
    seq: int
    accepted: bool
    word: str | None
    line: str


def parse_command_line(line: str) -> CommandLine | None:
    m = COMMAND_LINE.search(line)
    if m is None:
        return None
    return CommandLine(m.group("name"), int(m.group("seq")), bool(m.group("accepted")), m.group("word"), line.rstrip("\r\n"))


@dataclasses.dataclass
class Outcome:
    """The module's answer to one stage: `word` is the result word (None while only the `accepted` line is there)."""

    name: str
    seq: int | None = None
    accepted: bool = False
    word: str | None = None
    lines: list[str] = dataclasses.field(default_factory=list)

    @property
    def done(self) -> bool:
        return self.word is not None

    @property
    def category(self) -> str:
        return word_category(self.word)

    @property
    def fields(self) -> dict[str, str]:
        """The ` name=value` fields after the result word on the result line (``count``, ``closed``, ``cleared``, ``left``, ``native``)."""
        for line in reversed(self.lines):
            m = re.search(r" result=[a-z-]+((?: [a-z]+=[^ ]+)*)\s*$", line)
            if m:
                return dict(re.findall(r" ([a-z]+)=([^ ]+)", m.group(1)))
        return {}

    def number(self, name: str) -> int | None:
        """One field as a whole number, None when it is absent or not a number (``left=unknown``)."""
        value = self.fields.get(name)
        return int(value) if value is not None and value.isdigit() else None

    @property
    def count(self) -> int | None:
        """The ` count=<n>` of a Python command's result line (screens closed, plots revealed), None when the line has none."""
        for line in reversed(self.lines):
            m = re.search(r" result=[a-z-]+ count=(\d+)", line)
            if m:
                return int(m.group(1))
        return None


def answer_in(text: str, name: str, outcome: Outcome | None = None) -> Outcome:
    """Fold the command lines of ``text`` (what the log gained since the stage) into the answer to the stage of ``name``: the first line
    naming ``name`` fixes the module's seq; an ``accepted`` line marks it accepted; the result line with that seq ends it. Lines of other
    commands, and of other seqs once one is fixed, are ignored."""
    out = outcome or Outcome(name)
    for raw in text.splitlines():
        cl = parse_command_line(raw)
        if cl is None or cl.name != name or out.done:
            continue
        if out.seq is None:
            out.seq = cl.seq
        if cl.seq != out.seq:
            continue
        out.lines.append(cl.line)
        if cl.accepted:
            out.accepted = True
        elif cl.word is not None:
            out.word = cl.word
    return out


TRANSITION_COMMANDS = ("menu", "load-quick", "quit")   # commands after which the old game's state may be torn down


def pending_transition(text: str) -> str | None:
    """The name of a menu, load-quick or quit command in ``text`` (a session log) that was staged or accepted and has no result line yet:
    the game is on its way out of, or into, a game, so a terrain fill must not be handed over. None when there is none."""
    seqs: dict[tuple[str, int], bool] = {}     # (name, seq) -> a result line was seen
    for raw in text.splitlines():
        cl = parse_command_line(raw)
        if cl is None or cl.name not in TRANSITION_COMMANDS:
            continue
        key = (cl.name, cl.seq)
        seqs[key] = seqs.get(key, False) or cl.word is not None
    open_ = [name for (name, _seq), done in seqs.items() if not done]
    return open_[-1] if open_ else None


class LogTail:
    """What the newest session log of a game folder gained after ``mark()``. A log that is replaced by a newer session starts over at 0."""

    def __init__(self, game_dir: pathlib.Path, newest: Callable[[pathlib.Path], pathlib.Path | None] = loader_logs.newest_log) -> None:
        self.game_dir = pathlib.Path(game_dir)
        self._newest = newest
        self.path: pathlib.Path | None = None
        self.start = 0
        self.offset = 0

    def mark(self) -> pathlib.Path | None:
        """Start reading at the current end of the newest log (None: there is no log yet; reading then starts with the first one)."""
        self.path = self._newest(self.game_dir)
        self.offset = self._size(self.path) if self.path is not None else 0
        self.start = self.offset
        return self.path

    def adopt(self) -> pathlib.Path | None:
        """With no log at the mark: take the newest log now, from its start (it began after the mark). The path, or None."""
        if self.path is None:
            self.path = self._newest(self.game_dir)
            self.offset = self.start = 0
        return self.path

    @staticmethod
    def _size(path: pathlib.Path) -> int:
        try:
            return path.stat().st_size
        except OSError:
            return 0

    def read(self) -> str:
        """The text added since the last read (complete lines only; a partial last line is read next time)."""
        newest = self._newest(self.game_dir)
        if newest is not None and newest != self.path:
            self.path, self.offset, self.start = newest, 0, 0
        if self.path is None or self.path.is_symlink():
            return ""
        try:
            with open(self.path, "rb") as fh:
                fh.seek(self.offset)
                data = fh.read()
        except OSError:
            return ""
        end = data.rfind(b"\n")
        if end < 0:
            return ""
        self.offset += end + 1
        return data[:end + 1].decode("utf-8", errors="replace")

    def whole(self) -> str:
        """The newest session log from its first line (complete lines); empty when there is none."""
        path = self._newest(self.game_dir)
        if path is None or path.is_symlink():
            return ""
        try:
            data = path.read_bytes()
        except OSError:
            return ""
        end = data.rfind(b"\n")
        return data[:end + 1].decode("utf-8", errors="replace") if end >= 0 else ""

    def since_mark(self) -> str:
        """Everything the log holds from the mark to its current end (complete lines), read again from the file."""
        if self.path is None or self.path.is_symlink():
            return ""
        try:
            with open(self.path, "rb") as fh:
                fh.seek(self.start)
                data = fh.read()
        except OSError:
            return ""
        end = data.rfind(b"\n")
        return data[:end + 1].decode("utf-8", errors="replace") if end >= 0 else ""


def stage_code(name: str) -> str:
    """The one request a stage sends (Python 2.4, run inside AgentRepl with `#@ write`)."""
    if name not in COMMANDS:
        raise ValueError(f"not an automation command: {name!r}")
    return f"print('staged=%d' % automationStage('{name}'))\n"


def stage(repl, name: str, timeout: float = 30.0) -> int:
    """Stage ``name`` through one ``#@ write`` request; AgentRepl's sequence number. Raises AutomationError (exit 12) when the console
    refuses or does not answer: write mode off (civ4dbg exit 5), the console off (4), no answer (3), AgentRepl's own refusal (1)."""
    rc, out, err = repl.request(stage_code(name), write=True, timeout=timeout)
    m = re.search(r"^staged=(\d+)$", out or "", re.M)
    if rc != 0 or m is None:
        hint = {5: " (write mode is off: the owner runs `civ4-test repl on --write`)", 4: " (the console is switched off)",
                3: " (the console did not answer)"}.get(rc, "")
        raise AutomationError(f"automationStage('{name}') was not staged: console exit {rc}{hint}: {(err or out or '').strip()[:300]}")
    return int(m.group(1))


def wait_answer(tail: LogTail, name: str, timeout: float, poll: float = 0.5, sleep: Callable[[float], None] = time.sleep,
                clock: Callable[[], float] = time.monotonic, alive: Callable[[], bool] | None = None) -> Outcome:
    """Poll the log tail until the module's answer to the stage of ``name`` is complete (a result word) or ``timeout`` passes; the answer so
    far either way (``done`` says which). ``alive`` (optional) ends the wait early when it turns false (the game is gone)."""
    out = Outcome(name)
    deadline = clock() + timeout
    while True:
        answer_in(tail.read(), name, out)
        if out.done or clock() >= deadline or (alive is not None and not alive()):
            answer_in(tail.read(), name, out)
            return out
        sleep(poll)


DISMISS_REPEATS = 4   # dismiss-popups asks at most this many times in a row (run 5: the Dawn of Man screen needed three calls)
DISMISS_GAP = 2.0     # seconds between two asks


def repeat_dismiss(ask: Callable[[], dict], repeats: int = DISMISS_REPEATS, gap: float = DISMISS_GAP,
                   sleep: Callable[[float], None] = time.sleep) -> list[dict]:
    """Ask ``dismiss-popups`` again until it reports ``left`` 0, at most ``repeats`` times (at least once), ``gap`` seconds apart. ``ask``
    returns the record of one ask (``done``, ``word``, ``left``; ``error`` when it could not be staged). It stops early on an ask that
    was not answered, was refused or errored, or whose ``left`` is unknown: another ask would not tell more. Why a repeat and not a fix in
    the module: run 5 (2026-12-14) found ``closed=1 left=1`` twice, nine seconds apart, then ``closed=0 left=0`` on the third ask, so the
    hide is still not visible some seconds after the call (the cause is not observed: a frame's delay, or a screen that needs a second
    hide); a loop inside one Python call cannot wait for a frame, and the harness's repeat covers both causes. Returns every record."""
    records: list[dict] = []
    for i in range(max(1, repeats)):
        if i:
            sleep(gap)
        rec = ask()
        records.append(rec)
        left = rec.get("left")
        if rec.get("error") or not rec.get("done") or rec.get("word") != "called" or left is None or left <= 0:
            break
    return records

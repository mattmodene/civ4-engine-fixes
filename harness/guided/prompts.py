"""Operator prompts and the operator's answers for a script the operator follows with `tail -f`.

There is ONE prompt form, `operator_block`; every script (the guided sessions, the FIX-001 driver, `spike.py`) prints it. A line that
is only information is an agent line (`AGENT_MARK`), never a one-line `>>> OPERATOR`.

A prompt is one clearly marked block (a `=====` banner, `>>> OPERATOR (step ID): <what to do>`, the exact settings one indented
line each, a closing banner), written to the screen and the log, printed again every 60 s while the script waits for it, and
the only live one until it is confirmed (`LiveOperator`). The script's own detail lines are indented and led by a middle dot
(`AGENT_MARK`), so the block stands out. The operator answers on a second
terminal with `civ4-test session ack [TEXT]`, which appends a line to `ack.txt` in the ACK FOLDER; the script reads the new
lines. The ack folder is one place for every guided script: `<output root>/session-run` (`latitude_session.default_run_dir`) unless the script is
given another (`--run-dir` of the latitude session, `--ack-dir` of `pack-spikes` and `pack-phase5`); then the block prints the exact command,
`--run-dir` included (`AckChannel.command`). It is not the script's own run folder. stdin is never used, so the script can run under `tail -f`, in the background or after a resume. A stray ack typed
before a prompt is kept and answers the next prompt: say what you mean in TEXT (`go`, `done`, `not offered`).
"""

from __future__ import annotations

import argparse
import dataclasses
import itertools
import json
import os
import pathlib
import sys
import time
from collections.abc import Callable

from .notify import Notice, NullNotifier, describe

_PROMPT_SEQ = itertools.count(1)
OPERATOR_MARK = ">>> OPERATOR: "
ACK_FILE = "ack.txt"
ACK_LOG_FILE = "ack-log.jsonl"      # one JSON line per ack: when, the text, who said it (`--by`), and whether it came from a terminal (H9)
ACK_STATE_FILE = "ack-state.json"   # what the script is waiting for now, written beside ack.txt so `session ack` can answer the operator
ACK_COMMAND = "civ4-test session ack"
ACK_TOKEN = "@ACK@"   # in a block's text, where the ack command goes: `operator_block` / `LiveOperator` write the channel's exact command there
NOT_OFFERED = "not offered"      # the operator's word for a path the game does not offer: recorded as not reached, never forced
GO_WORDS = ("go", "done", "ok", "yes", "y", "ready", "continue")


def is_not_offered(text: str) -> bool:
    t = text.strip().lower()
    return t.startswith(NOT_OFFERED) or t in ("n/a", "not-offered", "notoffered")


def one_line(text: str, limit: int = 160) -> str:
    return " ".join(text.split())[:limit]


BANNER = "=" * 72
AGENT_MARK = "    · "     # an agent detail line: indented and led by a middle dot, so the operator's block stands out from it
REPRINT_EVERY = 60.0        # seconds: a live operator instruction is printed again this often while the script waits


def operator_block(text: str, step: str | None = None, detail: tuple[str, ...] | list[str] = (), ack_cmd: str = ACK_COMMAND) -> list[str]:
    """The lines of one operator instruction, as ONE clearly marked block: a `=====` banner, `>>> OPERATOR (step S1-E.13): ...`,
    the exact settings (one indented line each), a closing banner."""
    head = (f">>> OPERATOR (step {step}): " if step else OPERATOR_MARK) + " ".join(text.split())
    return [ln.replace(ACK_TOKEN, ack_cmd) for ln in (BANNER, head, *("    " + " ".join(d.split()) for d in detail), BANNER)]


@dataclasses.dataclass(frozen=True)
class Ask:
    """An operator instruction known ahead of the step that waits for it, so it can be printed at launch time, before the console
    answers (the operator reaches the main menu and must already know what to do there)."""

    step: str
    text: str
    detail: tuple[str, ...] = ()
    not_offered_ok: bool = True
    ack_ok: bool = False


class OperatorConflict(RuntimeError):
    """A second operator instruction was about to be printed while the first is not confirmed (a bug in the script, never in a run)."""


class LiveOperator:
    """The one live operator instruction. At most one at a time: `show` of another key before `confirm` raises `OperatorConflict`.
    The same key shows again (the operator is told again once the console answers) and `replace` swaps the text of the live one
    (a correction such as WRONG GAME). `reprint` prints the live block again; the caller does it every `REPRINT_EVERY` s.
    A script builds the live operator of its channel with `live_operator`, never by hand: that one place wires the command, the mark and the signal."""

    def __init__(self, say: Callable[[str], None], command: Callable[[], str] = lambda: ACK_COMMAND, mark: Callable[..., None] | None = None,
                 signal: Callable[[str, str, str], object] | None = None):
        self.say = say
        self.mark = mark   # `AckChannel.mark`: every block that opens or closes is written to the ack state, whoever shows it (`session ack` answers from it)
        self.command = command   # the exact ack command of the run's channel (`AckChannel.command`), written where a block's text has ACK_TOKEN
        self.signal = signal     # `(kind, step, text)`: the desktop signal of a NEW block (`AckChannel.signal`, kind `operator`); not on a re-show or a reprint
        self.key: str | None = None
        self.lines: list[str] = []
        self.step = ""

    def _print(self) -> None:
        for ln in self.lines:
            self.say(ln)

    def show(self, key: str, text: str, step: str | None = None, detail: tuple[str, ...] | list[str] = (),
             accepts_ack: bool = False, not_offered: bool = False) -> None:
        """`accepts_ack` / `not_offered`: what an ack does at this block (a block that waits for the game, such as Exit Game, takes none)."""
        if self.key is not None and self.key != key:
            raise OperatorConflict(f"operator instruction {key!r} would be printed while {self.key!r} is not confirmed")
        new = self.key != key
        self.key, self.lines, self.step = key, operator_block(text, step, detail, self.command()), step or key
        if self.mark is not None:
            self.mark("waiting", self.step, accepts_ack, not_offered, one_line(text))
        self._print()
        if new and self.signal is not None:
            self.signal("operator", self.step, " ".join(text.split())[:160])

    def replace(self, text: str, step: str | None = None, detail: tuple[str, ...] | list[str] = ()) -> None:
        if self.key is None:
            raise OperatorConflict("no live operator instruction to correct")
        self.lines = operator_block(text, step, detail, self.command())
        self._print()

    def reprint(self) -> None:
        if self.key is not None:
            self._print()

    def confirm(self) -> None:
        if self.key is not None and self.mark is not None:
            self.mark("idle", self.step)
        self.key, self.lines = None, []


class AckChannel:
    """The operator's answers: lines appended to `<ack folder>/ack.txt`. `offset` (kept in the state file) is how far the script
    has read, so a resumed run does not take an old answer for a new one. `default_dir` is the folder `civ4-test session ack` writes to
    when told nothing (None: unknown, the command then always names the folder). `notifier` signals a step completed by detection."""

    def __init__(self, run_dir: pathlib.Path, offset: int = 0, default_dir: pathlib.Path | None = None, notifier=None):
        self.path = run_dir / ACK_FILE
        self.state_path = run_dir / ACK_STATE_FILE
        self.offset = offset
        self.default_dir = default_dir
        self.created = time.strftime("%Y-%m-%dT%H:%M:%S")   # an ack-log record older than this channel is never this run's (H9)
        self.last_end = None   # byte offset just past the line `poll` returned last: the key that ties an answer to its who-record
        self.run_id = ""   # the run this channel belongs to (its folder name), written into the state so a reply can name it
        self.run_path = ""   # the run folder itself (a driver sets it), written into the state so a watcher can find the run's session log
        self.prompt_n = 0
        self._prompt: dict | None = None   # the block that is open now: id, step, one-line text
        self.notifier = notifier if notifier is not None else NullNotifier()

    def command(self) -> str:
        """The exact command that answers a block: `--run-dir` only when this folder is not the one the bare command uses."""
        if self.default_dir is not None and self.path.parent == self.default_dir:
            return ACK_COMMAND
        return f"{ACK_COMMAND} --run-dir {self.path.parent}"

    # ---- what the script waits for, for the reply of `session ack`
    def mark(self, state: str, step: str = "", accepts_ack: bool = False, not_offered: bool = False, text: str = "") -> None:
        """`waiting` (a block is open; `accepts_ack`: an ack answers it; `not_offered`: `not offered` does), `detected` (the step just completed by
        detection) or `idle` (no block is open). Best effort: the file is only a courtesy to the operator."""
        # the prompt record (the one channel of every operator block, `civ4-test watch-prompts` reads it): an id per opened block, `open` while
        # it waits, `answered` once the block is confirmed, answered by detection or its wait ended (the record stays until the next one replaces it)
        if state == "waiting":
            if self._prompt is None or self._prompt["step"] != step:
                self.prompt_n = next(_PROMPT_SEQ)   # process-wide: bare banners build a new channel each, and an id must never repeat in one process
                self._prompt = {"id": f"{os.getpid()}-{self.prompt_n}", "step": step, "text": text}
            elif text:
                self._prompt["text"] = text
            prompt_state = "open"
        else:
            prompt_state = "answered" if self._prompt is not None else "none"
        p = self._prompt or {"id": "", "step": "", "text": ""}
        rec = {"state": state, "step": step, "accepts_ack": accepts_ack, "not_offered": not_offered, "text": text,
               "at": time.strftime("%H:%M:%S"), "pid": os.getpid(), "started": (proc_start(os.getpid()) or ("", ""))[1], "boot": boot_id(), "run": self.run_id,
               "prompt_id": p["id"], "prompt_step": p["step"], "prompt_text": p["text"], "prompt_state": prompt_state, "run_dir": self.run_path,
               "time": time.strftime("%Y-%m-%dT%H:%M:%S")}
        if state != "waiting":
            self._prompt = None
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.state_path.with_name(self.state_path.name + ".tmp")
            tmp.write_text(json.dumps(rec) + "\n", encoding="utf-8")
            os.replace(tmp, self.state_path)
        except OSError:
            pass

    def signal(self, kind: str, step: str, text: str, say: Callable[[str], None]) -> Notice:
        """The desktop signal of `kind` (`operator`, `detected`, `quit`: `notify.URGENCY`) through this channel's notifier, and its result written
        with `say` (the session log), shown or not and why. Never raises: a signal is a courtesy and never stops a run."""
        try:
            notice = self.notifier.notify(kind, step, text)
        except Exception as exc:  # noqa: BLE001 - whatever a notifier does, the run goes on
            notice = Notice(False, f"the notifier failed ({type(exc).__name__}: {exc})")
        if not isinstance(notice, Notice):
            notice = Notice(bool(notice), "handed over" if notice else "not handed over")
        say(AGENT_MARK + describe(kind, step, notice))
        return notice

    def clear(self) -> None:
        """The run ended cleanly: no block is open, and the state says nothing any more."""
        try:
            self.state_path.unlink()
        except OSError:
            pass

    def read_mark(self) -> dict | None:
        try:
            rec = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return rec if isinstance(rec, dict) else None

    def post(self, text: str, by: str | None = None, via: str | None = None) -> None:
        """Append an answer. `by` names who gave it (`session ack --by NAME`; none given is recorded as `unspecified`, never guessed from the
        environment) and `via` is `tty` or `no-tty` (a terminal answers as a person does; a script has none), both written to `ack-log.jsonl`
        beside `ack.txt` (H9). `ack.txt` keeps its one-answer-per-line shape, so the reader below is unchanged."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        line = " ".join((text or "ok").split())
        with open(self.path, "ab") as fh:
            fh.write((line + "\n").encode("utf-8"))
            end = fh.tell()    # the answer's place in ack.txt: the unambiguous key of its who-record (`who_acked`)
        rec = {"end": end, "at": time.strftime("%Y-%m-%dT%H:%M:%S"), "text": line, "by": (by or "").strip() or "unspecified", "via": via or "unknown"}
        try:
            with open(self.path.with_name(ACK_LOG_FILE), "a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec) + "\n")
        except OSError:
            pass   # the who-record is a courtesy to the report: the answer itself is already written

    def who_acked(self, text: str, end: int | None = None) -> dict | None:
        """Who gave the answer the reader returned last (or the one ending at byte `end` of ack.txt) (H9). The who-record is matched by that
        position, never by the text alone, so an answer appended straight to `ack.txt` (no record) or an older "ok" of another run is never
        attributed to someone: None means "no who-record for this answer". Records older than this channel are ignored. `by` is what the
        answerer CLAIMED with `--by`, not an identity; `via` says only whether a terminal gave the answer."""
        end = self.last_end if end is None else end
        if end is None:
            return None
        try:
            lines = self.path.with_name(ACK_LOG_FILE).read_text(encoding="utf-8").splitlines()
        except OSError:
            return None
        want = " ".join((text or "ok").split())
        for raw in reversed(lines):
            try:
                rec = json.loads(raw)
            except ValueError:
                continue
            if isinstance(rec, dict) and rec.get("end") == end and rec.get("text") == want and str(rec.get("at", "")) >= self.created:
                return rec
        return None

    def poll(self) -> str | None:
        """The next unread answer, or None."""
        try:
            data = self.path.read_bytes()
        except OSError:
            return None
        if self.offset >= len(data):
            return None
        nl = data.find(b"\n", self.offset)
        if nl < 0:
            return None   # a half-written line
        line = data[self.offset:nl].decode("utf-8", "replace")
        self.offset = nl + 1
        self.last_end = self.offset
        return line.strip()

    def skip_pending(self) -> int:
        """Drop every answer written so far (a new prompt that must not be answered by an old line); the count dropped."""
        n = 0
        while self.poll() is not None:
            n += 1
        return n

    def wait(self, sleep: Callable[[float], None], interrupted: Callable[[], bool] = lambda: False, poll: float = 2.0,
             accept: Callable[[str], bool] | None = None, max_polls: int | None = None) -> str | None:
        """Block for the next answer that `accept` takes (default: any). None when interrupted or `max_polls` ran out."""
        polls = 0
        while True:
            line = self.poll()
            if line is not None and (accept is None or accept(line)):
                return line
            if interrupted():
                return None
            polls += 1
            if max_polls is not None and polls >= max_polls:
                return None
            sleep(poll)


LATEST_FILE = "LATEST"   # in the spikes `runs` folder: one line, the active run's folder (written when a driver starts a run)


def write_latest(run_dir: pathlib.Path) -> None:
    """Point `<runs folder>/LATEST` at the run that starts now (atomic; best effort). `civ4-test watch-prompts` follows it, so no watcher globs over run ids."""
    run_dir = pathlib.Path(run_dir)
    try:
        run_dir.parent.mkdir(parents=True, exist_ok=True)
        tmp = run_dir.parent / (LATEST_FILE + ".tmp")
        tmp.write_text(str(run_dir) + "\n", encoding="utf-8")
        os.replace(tmp, run_dir.parent / LATEST_FILE)
    except OSError:
        pass


def read_latest(runs_dir: pathlib.Path) -> pathlib.Path | None:
    try:
        line = (pathlib.Path(runs_dir) / LATEST_FILE).read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return pathlib.Path(line) if line else None


def default_ack() -> AckChannel | None:
    """The channel of a bare operator block (one a script prints with no channel of its own): the fixed ack folder, `civ4-test session ack`'s default
    (`<output root>/session-run`), with the desktop notifier. None under pytest (no test writes the real state file; a test gives a channel) and when
    no output root is configured."""
    from .notify import DesktopNotifier, under_test
    if under_test():
        return None
    try:
        import config
        folder = pathlib.Path(config.work_dir(None)) / "session-run"
    except Exception:  # noqa: BLE001 - no output root: the block still prints and rings
        return None
    ch = AckChannel(folder, default_dir=folder, notifier=DesktopNotifier())
    latest = read_latest(folder.parent / "spikes" / "runs")
    if latest is not None:
        ch.run_path, ch.run_id = str(latest), latest.name
    return ch


class OperatorPrompt:
    """An open operator block of a bare banner: `note` is the one line a "still waiting" note repeats, `close` marks the block answered in the state file
    (the wait ended: the game is gone, the answer came, or the bound ran out)."""

    def __init__(self, ack: AckChannel | None, step: str, text: str):
        self.ack, self.step, self.text = ack, step, one_line(text)
        self.closed = False

    def note(self) -> str:
        return f"{self.step}: {self.text}"

    def close(self) -> None:
        if not self.closed and self.ack is not None:
            self.ack.mark("idle", self.step)
        self.closed = True


def close_prompt(prompt: object) -> None:
    """Close the prompt a (possibly faked) `operator_banner` returned: a wait that ended answers its block in the state file."""
    close = getattr(prompt, "close", None)
    if callable(close):
        close()


def operator_banner(log: Callable[[str], None], step: str, text: str, detail: list[str] | tuple[str, ...] = (),
                    ack: AckChannel | None | bool = None) -> OperatorPrompt:
    """The ONE way a script that has no `LiveOperator` shows an operator block: ring the terminal bell, print the block (``operator_block``) to `log`
    (the session log), write the block to the ack state file (`AckChannel.mark`: prompt id, step, text, run folder, time, `open`) and send the desktop
    notification (`AckChannel.signal`, kind `operator`, critical), its result in the log. The bell is never the only signal. `ack` is the run's channel;
    none given, the fixed default channel (`default_ack`). The caller calls `close()` on the result when the wait ends."""
    sys.stderr.write("\a")
    sys.stderr.flush()
    ch = None if ack is False else (ack if ack is not None else default_ack())   # `ack=False`: print only (a dry run signals nothing)
    ch_cmd = ch.command() if ch is not None else ACK_COMMAND
    for line in operator_block(text, step, detail, ch_cmd):
        log(line)
    if ch is not None:
        ch.mark("waiting", step, False, False, one_line(text))
        ch.signal("operator", step, one_line(text), log)
    return OperatorPrompt(ch, step, text)


def proc_start(pid: int) -> tuple[str, str] | None:
    """(state letter, start time) of a process from its own /proc/<pid>/stat (the start time is field 22: a reused pid started later; the comm
    may hold spaces and `)`, so the fields are counted after the LAST `)`). None when there is no such process."""
    try:
        data = pathlib.Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return None
    if ")" not in data:
        return None
    rest = data[data.rindex(")") + 1:].split()
    return (rest[0], rest[19]) if len(rest) > 19 else None


def boot_id() -> str:
    """This boot's id: the same pid and start tick after a reboot is not the same process."""
    try:
        return pathlib.Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    except OSError:
        return ""


def writer_alive(mark: dict) -> bool:
    """Whether the process that wrote the state is still the run's: it exists, is not a zombie, started when the writer did (not a reused
    pid) and in the same boot. Not covered: another pid namespace or container (the ack command run there sees a live run as ended)."""
    pid = mark.get("pid")
    if not isinstance(pid, int):
        return False
    now = proc_start(pid)
    if now is None or now[0] in ("Z", "X"):
        return False
    if mark.get("boot") not in (None, boot_id()):
        return False
    return mark.get("started") in (None, now[1])


def ack_reply(mark: dict | None, text: str) -> str | None:
    """What `session ack` tells the operator about the ack just written, from what the script last marked; None when it marked nothing."""
    if not mark:
        return None
    step, at = mark.get("step") or "?", mark.get("at") or "?"
    if not writer_alive(mark):
        return (f"no live run is waiting; the state is from a run that ended (run {mark.get('run') or '?'}, last step {step} at {at}). "
                "This ack is not read by any run until a new run starts, and is dropped when its first block opens.")
    state = mark.get("state")
    if state == "detected":
        what = f" ({mark['text']})" if mark.get("text") else ""
        return (f"NOT NEEDED: step {step} was already completed by detection at {at}{what}; no ack was needed. This ack answers nothing: "
                "it is dropped when the next block opens. The run is moving on by itself.")
    if state == "waiting":
        if mark.get("not_offered") and is_not_offered(text):
            return f"taken: step {step} is waiting and takes `not offered`."
        if mark.get("accepts_ack"):
            return f"taken: step {step} is waiting for an answer."
        return (f"NOT TAKEN: step {step} takes no ack: it is completed by detection from the game, and this ack will be ignored."
                + (" Only `not offered` is taken here, if the game has no such path." if mark.get("not_offered") else ""))
    return f"NOT TAKEN: no operator block is open (last step {step}, at {at}); this ack is dropped when the next block opens."


def ack_main(argv: list[str], default_run_dir: pathlib.Path) -> int:
    """`civ4-test session ack [--run-dir DIR] [TEXT ...]`: tell the running script the operator is done (or `go`, or `not offered`)."""
    ap = argparse.ArgumentParser(prog="civ4-test session ack",
                                 description="Answer the script's `>>> OPERATOR:` prompt from a second terminal. TEXT is "
                                             "free (default: ok). Say `not offered` for a menu path the game does not have.")
    ap.add_argument("text", nargs="*")
    ap.add_argument("--run-dir", type=pathlib.Path, default=default_run_dir, help="the session's run folder (default: %(default)s)")
    ap.add_argument("--by", default=None, help="who is answering (recorded with the ack in ack-log.jsonl and in the run's report; default: unspecified)")
    ns = ap.parse_args(argv)
    ch = AckChannel(ns.run_dir)
    text = " ".join(ns.text) or "ok"
    ch.post(text, by=ns.by, via="tty" if sys.stdin.isatty() else "no-tty")
    print(f"ack written to {ch.path}: {text!r} ({time.strftime('%H:%M:%S')})", file=sys.stdout)
    reply = ack_reply(ch.read_mark(), text)
    if reply:
        print(reply, file=sys.stdout)
    return 0


def live_operator(say: Callable[[str], None], ack: AckChannel) -> LiveOperator:
    """The live operator of a script's channel: the channel's exact ack command in every block, every block written to the ack state
    (`session ack` answers from it) and a desktop signal for each new block, its result in the log. The only way the scripts build one."""
    return LiveOperator(say, ack.command, ack.mark, lambda kind, step, text: ack.signal(kind, step, text, say))


def ack_channel(ack_dir: pathlib.Path | None, default_dir: pathlib.Path, live: bool = False) -> AckChannel:
    """The ack channel of a guided script: `ack_dir` (the script's option) or the default ack folder, the one `civ4-test session ack` writes to.
    `live`: a run that really starts (not a dry run, a cleanup or a re-read): the desktop notification on detection is on (`notify.DesktopNotifier`)
    and an ack state left by an earlier run is cleared, so `session ack` never answers from it."""
    from .notify import DesktopNotifier
    ch = AckChannel(ack_dir or default_dir, default_dir=default_dir, notifier=DesktopNotifier() if live else None)
    if live:
        ch.clear()
    return ch

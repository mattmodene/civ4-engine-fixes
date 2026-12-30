"""`civ4-test watch-prompts`: the way an orchestrator watches a live session for operator prompts, one anchored line per event.

Every operator block of the harness and of the live-run drivers goes through one channel (`guided.prompts`): the session log, a desktop
notification and the FIXED state file `<output root>/session-run/ack-state.json` (prompt id, step, text, run folder, time, `open` or `answered`).
A driver also points `<spikes>/runs/LATEST` at the run it starts. This command follows both, so no watch ever globs over run ids (a glob
misses ids, fails on an unmatched pattern and matches step text; the incidents of 2026-12-18):

* the state file: a prompt that opens, a prompt that is answered (the operator answered, detection completed the step, the game ended or the wait ran out);
* the active run's `session.log` (read through `LATEST`, followed when `LATEST` moves to a new run): a line that starts with a time and `STOP`, `FAIL`,
  `UNEXPECTED` or `interrupted`, or `PASS END.` (the run's last step).

Output, one line per event on stdout, flushed, each starting with the anchor `PROMPT-WATCH ` and `event=`; `text=` is last and runs to the end of the line:

    PROMPT-WATCH event=open run=<run id> step=<step> id=<prompt id> text=<one line>
    PROMPT-WATCH event=answered run=<run id> step=<step> id=<prompt id> text=<one line>
    PROMPT-WATCH event=stop|fail|end run=<run id> step=- id=- text=<the log line>
    PROMPT-WATCH event=run run=<run id> step=- id=- text=following <run folder>      (LATEST moved)

A consumer matches `^PROMPT-WATCH event=open ` and never a bare word. Waiting is `inotifywait` over the state folder, the runs folder and the run folder when
it is installed (a wake-up only: the files are read on every wake), else a poll every `--poll` seconds (1). It runs until stopped, or with
`--until-run-ends` until the run ends (exit 0 for `end`, 3 for `stop` or `fail`). Read only: it never touches the game or any run file.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Callable

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))  # python3 -I does not add the script folder

import config  # noqa: E402
from guided import prompts  # noqa: E402

ANCHOR = "PROMPT-WATCH "
EXIT_END, EXIT_STOPPED = 0, 3
LOG_EVENT = re.compile(r"^\d{2}:\d{2}:\d{2} (?P<word>STOP|FAIL|UNEXPECTED|interrupted)\b")
LOG_END = re.compile(r"^\d{2}:\d{2}:\d{2} PASS END\.")


def line(event: str, run: str, step: str, pid: str, text: str) -> str:
    return f"{ANCHOR}event={event} run={run or '-'} step={step or '-'} id={pid or '-'} text={' '.join(str(text).split())}"


class Watcher:
    """The state of one watch: what was seen of the state file, of `LATEST` and of the active run's log. `poll_once` returns the new lines."""

    def __init__(self, state_file: pathlib.Path, runs_dir: pathlib.Path, from_start: bool = False):
        self.state_file, self.runs_dir = state_file, runs_dir
        self.seen: dict[str, str] = {}      # prompt id -> the last state emitted (`open` or `answered`)
        self.run: pathlib.Path | None = None
        self.offset = 0
        self.from_start = from_start
        self.ended: str | None = None       # the last run event word, once seen

    def read_state(self) -> dict | None:
        try:
            rec = json.loads(self.state_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return rec if isinstance(rec, dict) else None

    def prompt_lines(self) -> list[str]:
        rec = self.read_state()
        if not rec or not rec.get("prompt_id"):
            return []
        pid, st = str(rec["prompt_id"]), str(rec.get("prompt_state"))
        if st == "open" and pid not in self.seen and not prompts.writer_alive(rec):
            return []     # a block left open by a process that is gone (a killed run): not a prompt anyone can answer now
        run = pathlib.Path(rec["run_dir"]).name if rec.get("run_dir") else str(rec.get("run") or (self.run.name if self.run else ""))
        step, text = str(rec.get("prompt_step") or rec.get("step") or ""), str(rec.get("prompt_text") or "")
        out: list[str] = []
        if st in ("open", "answered") and pid not in self.seen:
            out.append(line("open", run, step, pid, text))       # also when the answer came between two reads
            self.seen[pid] = "open"
        if st == "answered" and self.seen.get(pid) == "open":
            out.append(line("answered", run, step, pid, text))
            self.seen[pid] = "answered"
        return out

    def run_lines(self) -> list[str]:
        out: list[str] = []
        latest = prompts.read_latest(self.runs_dir)
        if latest is not None and latest != self.run:
            first = self.run is None
            self.run, self.ended = latest, None
            # the first run found is followed from its end (old events are not replayed) unless `from_start`; a run that began later is read whole
            self.offset = 0 if (self.from_start or not first) else self._size(latest / "session.log")
            out.append(line("run", latest.name, "", "", f"following {latest}"))
        if self.run is None:
            return out
        try:
            data = (self.run / "session.log").read_bytes()
        except OSError:
            return out
        if self.offset > len(data):
            self.offset = 0
        nl = data.rfind(b"\n")
        chunk = data[self.offset:nl + 1] if nl >= self.offset else b""
        self.offset += len(chunk)
        for raw in chunk.decode("utf-8", "replace").splitlines():
            m = LOG_EVENT.match(raw)
            word = m.group("word").lower() if m else ("end" if LOG_END.match(raw) else "")
            if word:
                word = {"unexpected": "fail", "interrupted": "stop"}.get(word, word)
                self.ended = word
                out.append(line(word, self.run.name, "", "", raw))
        return out

    @staticmethod
    def _size(path: pathlib.Path) -> int:
        try:
            return path.stat().st_size
        except OSError:
            return 0

    def poll_once(self) -> list[str]:
        # the run first: a driver that switched runs changes the folder the prompt's run name refers to
        run = self.run_lines()
        return run[:1] + self.prompt_lines() + run[1:] if run and run[0].startswith(ANCHOR + "event=run ") else self.prompt_lines() + run


def inotify_wait(folders: list[pathlib.Path], seconds: float) -> bool:
    """Wake on a change in any folder, or after `seconds`. False when `inotifywait` is not installed (the caller sleeps)."""
    exe = shutil.which("inotifywait")
    if exe is None:
        return False
    existing = [str(f) for f in folders if f.is_dir()]
    if not existing:
        return False
    try:
        subprocess.run([exe, "-q", "-t", str(max(1, int(seconds))), "-e", "close_write,moved_to,create,modify", *existing],
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False, timeout=seconds + 5)
    except (OSError, subprocess.SubprocessError):
        return False
    return True


def watch(w: Watcher, emit: Callable[[str], None], until_run_ends: bool = False, poll: float = 1.0, sleep: Callable[[float], None] = time.sleep,
          wait: Callable[[list[pathlib.Path], float], bool] = inotify_wait, max_polls: int | None = None) -> int:
    n = 0
    while True:
        for ln in w.poll_once():
            emit(ln)
        if until_run_ends and w.ended is not None:
            return EXIT_END if w.ended == "end" else EXIT_STOPPED
        n += 1
        if max_polls is not None and n >= max_polls:
            return 0
        folders = [w.state_file.parent, w.runs_dir] + ([w.run] if w.run is not None else [])
        if not wait(folders, poll):
            sleep(poll)


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="civ4-test watch-prompts", description="One anchored line per operator prompt event (open, answered) and per run end (stop, fail, end).")
    ap.add_argument("--ack-dir", type=pathlib.Path, help="the folder of ack-state.json (default: <output root>/session-run)")
    ap.add_argument("--spikes-dir", type=pathlib.Path, help="the spikes folder whose runs/LATEST names the active run (default: the configured one, else <output root>/spikes)")
    ap.add_argument("--until-run-ends", action="store_true", help="exit when the active run ends: 0 on its last step, 3 on a STOP or FAIL")
    ap.add_argument("--from-start", action="store_true", help="read the active run's session log from its start (default: from its end)")
    ap.add_argument("--poll", type=float, default=1.0, help="seconds between reads when inotifywait is absent, and the longest wait on it (default: 1)")
    ns = ap.parse_args(argv)
    try:
        work = pathlib.Path(config.work_dir(None))
    except config.ConfigError as exc:
        print(f"watch-prompts: {exc}", file=sys.stderr)
        return 2
    ack_dir = ns.ack_dir or work / "session-run"
    spikes = ns.spikes_dir or config.spikes_dir(None) or work / "spikes"
    w = Watcher(ack_dir / prompts.ACK_STATE_FILE, pathlib.Path(spikes) / "runs", ns.from_start)

    def emit(text: str) -> None:
        print(text, flush=True)
    try:
        return watch(w, emit, ns.until_run_ends, ns.poll)
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

"""The latitude session, guided: `civ4-test session latitude --plan FILE --sitting 1|2`.

The script does everything Python can do and asks the operator only for the in-game actions it cannot:
  agent   status, hash checks, the SpaceStrip install (after a backup), the run's test profiles (`civ4-test profile apply`:
          civ4ml-manager installs them; `profile restore` ends the run), launch_hold in the background, swap-dll and swap-dll-back (the owner's standing approval of 2026-12-03, ledgered, hash-checked
          backup first, swap-back at the end), row-census, row-compare, log collection, every save (through the console in write
          mode), turns played, regenerating a map, and the checks of the runbook, written as verdicts.
  operator   load a named save, start a game from the menus (new, hotseat, Play Now, LAN, PBEM, scenario), leave to the main menu,
          quit to the desktop. The API reasons are in `guided/flow.py`.
Each operator instruction is one marked block (`=====`, `>>> OPERATOR (step S1-E.13): ...` with the exact menu path, the exact settings,
`=====`), printed when the game is started (before the console can answer), every 60 s while it waits, and when the console first
answers; only one is live at a time. The script's own detail lines are indented and led by a middle dot. Follow the run with
`tail -f <run folder>/session.log` and answer from a second terminal: `civ4-test session ack [TEXT]` (TEXT `not offered` for a
menu path the game does not have). Most actions are detected from the game itself (a new map at turn 0 whose settings are the
plan's, the saved game loaded at its turn, the game ended); a game with other settings is told as `WRONG GAME (...)` and waited
past, taking no census and making no save; an ack is asked for only where nothing can be detected, or for a setting the
console cannot read (named in the block). A failed or `[gap]` L1 check halts the run before the swap.

Resume: `--resume` re-reads the real state first (`civ4-test status`: run lock, swap, running game; `civ4-test profile status
--expect-run`; the hashes) and never repeats an apply or a swap blindly: a step that was in flight is reconciled from that state. A STOP or refusal of a driver command
halts the run with its text verbatim and a NEXT line; the command is never retried with other flags. `--restore` runs only the
end phase (swap-back, `profile restore`) after the operator confirms.
`--dry-run` prints every phase's commands, prompts and checks and runs nothing, not even `status`.
Re-run: `--rerun STEP ...`, `--rerun-launch L [--only STEP ...]` and `--revalidate STEP ...` continue an existing run folder from a
failed launch (see HELP_EPILOG and guided/rerun.py): the earlier PASS verdicts stay, a re-evaluated check gets a new attempt, the
FAIL stays recorded as attempt 1, and a PASS taken with other staged bytes than the ones staged now is labelled `[old build]`.

Exit: 0 all checks pass, 1 a check failed, 3 something was not reached, 4 STOP/refusal, 5 cleanup needed, 2 usage, 130 interrupted.
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import os
import pathlib
import re
import shutil
import sys
import time
from collections.abc import Callable

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))  # python3 -I does not add the script folder

import latitude_checks as chk  # noqa: E402
import latitude_phases as ph  # noqa: E402
import own_game  # noqa: E402
import recovery  # noqa: E402
import signal_hold  # noqa: E402
from guided import game, report  # noqa: E402
from guided import rerun as rr  # noqa: E402
from guided import status as gstatus  # noqa: E402
from guided import settings as gset  # noqa: E402
from guided import logsig  # noqa: E402
from guided.flow import Fingerprint, Flow, Transition, file_appeared  # noqa: E402
from guided.prompts import AGENT_MARK, GO_WORDS, REPRINT_EVERY, AckChannel, Ask, ack_channel, ack_main, live_operator  # noqa: E402
from guided.runner import (  # noqa: E402
    Runner, State, Stop, earlier_helper_ended, earlier_helper_runs, helper_failures, helper_read, helper_unread, helpers_ended,
    launched_again, own_game_now, own_game_settled, start_helper)

DEFAULT_RUN = pathlib.Path("session-run")
CT = str(game.DISPATCHER)
SPIKE = [CT, "spike"]
S1_PHASES = list("ABCDEFGHIJ")
S1_CHECKS = ["G1-01", "G1-02", "G1-03", "G1-04", "G1-05", "G1-07a", "G1-07b", "G1-07c", "MP-1", "MP-3", "MP-4", "MP-5", "MP-6",
             "MP-7", "MP-8", "MP-9", "START", "WPM1", "WPL2", "CLASS"]
S2_CHECKS = ["G1-06", "MP-2", "MP-8b", "MP-10", "MAPTRACE"]
AGREED_GAPS = chk.AGREED_GAPS   # the two checks with no steps (owner decision, runbook § 4): a recorded gap that is not a failure
REQUIRED_S2 = ("module_ini_mp2", "module_ini_mp10", "probe_map_script", "stage_loader_maptrace", "grader")
RETIRED_PROFILE_KEY = re.compile(r"[ML]( |$)")   # the configuration names before the profile terms (`M`, `L`): never read back
CONSOLE_SILENCE_LIMIT = 1800.0   # a launch whose game runs but whose console says nothing: bounded like the 30-minute no-game wait; never read as "at the menu"
PLAY_MODULES = ("minimap", "c2c-latitude", "bts-latitude")   # this repository's play stage (tools/stage-manifest.txt)
PROBE_LEDGER = "probe-map-ledger.json"   # the probe map script placed in the game's PublicMaps (sitting 2), in the run folder
REQUIRED_PLAN = ("game_dir", "mod_dir", "work", "census_dir", "census_out_host_dir", "census_out_win_dir", "stage_loader",
                 "stage_module", "seed", "dll_dir", "fork", "ship", "collect_script", "c2c_tool",
                 "install_py", "spacestrip_dir", "spacestrip_backup", "pylog_root", "stage_hashes")


def default_run_dir() -> pathlib.Path:
    """The run folder both the session and `session ack` use unless told otherwise: <output root>/session-run (output is outside every repository)."""
    try:
        import config
        return pathlib.Path(config.work_dir(None)) / "session-run"
    except Exception:  # no output root configured: a relative folder, `--run-dir` names it for both commands
        return DEFAULT_RUN


def load_plan(path: pathlib.Path, sitting: int = 1) -> dict:
    try:
        plan = json.loads(path.read_text())
    except (OSError, ValueError) as exc:
        raise Stop(f"the plan {path} cannot be read: {exc}", "NEXT: copy harness/latitude_plan.example.json and fill it in") from exc
    missing = [k for k in REQUIRED_PLAN + (REQUIRED_S2 if sitting == 2 else ()) if k not in plan]
    if missing:
        raise Stop(f"the plan {path} lacks: {', '.join(missing)}", "NEXT: see harness/latitude_plan.example.json")
    return plan


def sha256(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for blk in iter(lambda: fh.read(1 << 20), b""):
            h.update(blk)
    return h.hexdigest()


def tree_digest(root: pathlib.Path) -> list[tuple[str, str]]:
    """(relative path, sha256) of every file under `root`, sorted: two folders with equal digests hold the same files."""
    return sorted((p.relative_to(root).as_posix(), sha256(p)) for p in root.rglob("*") if p.is_file() and not p.is_symlink())


def ini_overlay(path: pathlib.Path) -> dict[str, dict[str, str]]:
    """An overlay civ4ml.ini as ``{section: {key: value}}`` (the loader's grammar: ``[section]``, ``key=value``, ``;`` and ``#``
    comments), for the profile's loader options and module keys. A line of another form is a STOP."""
    out: dict[str, dict[str, str]] = {}
    sec = None
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise Stop(f"the overlay ini {path} cannot be read: {exc.strerror}", "NEXT: fix the plan's path, then --resume") from exc
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith((";", "#")):
            continue
        if line.startswith("[") and line.endswith("]"):
            sec = line[1:-1].strip()
            out.setdefault(sec, {})
        elif "=" in line and sec is not None:
            k, v = line.split("=", 1)
            out[sec][k.strip()] = v.strip()
        else:
            raise Stop(f"{path}:{n}: not a section or key=value line: {raw!r}", "NEXT: fix the overlay ini, then --resume")
    return out


class NullEnv:
    """The environment of a dry run: nothing is touched, nothing answers."""

    def say(self, text: str) -> None:
        print(text, flush=True)


class Session:
    def __init__(self, plan: dict, env, state: State, store: report.VerdictStore, ack: AckChannel, run_dir: pathlib.Path,
                 say: Callable[[str], None], poll: float = 3.0, interrupted: Callable[[], bool] = lambda: False,
                 dispatcher: str = CT):
        self.p, self.env, self.state, self.store, self.ack, self.run_dir, self.say = plan, env, state, store, ack, run_dir, say
        self.poll, self.interrupted = poll, interrupted
        self.ct = dispatcher
        self.spike = [dispatcher, "spike"]
        self.live = live_operator(say, ack)      # the one live operator instruction: the next is never printed before this one is confirmed
        self.current_step: str | None = None   # set by the runner: the step an operator instruction belongs to
        self.unread_settings: list[str] = []   # settings of the accepted game the console could not read (the operator confirms them)
        self.settings_seen: gset.Seen | None = None
        self.flow = Flow(env, ack, say, poll=poll, interrupted=interrupted, live=self.live) if hasattr(env, "request") else None
        # True from the moment THIS script starts a game process until the first game of it is taken: that game is the first and
        # nothing was up before it. In every other case (a resumed run, a re-run, a second game) a load or a new game must be proven
        # a transition (guided/flow.py `Transition`): the game already up is never the answer to "load X" or "start Y".
        self.fresh_process = False
        self.work = pathlib.Path(plan["work"])
        self.census_dir = pathlib.Path(plan["census_dir"])
        self.seed = str(plan["seed"])
        self.procs: list = []
        # a re-run (guided/rerun.py): the steps run again (None: a normal run), which launch each step belongs to, which steps must all
        # run again for a check to be evaluated again, and the staged build of this session (read once)
        self.rerun_steps: set[str] | None = None
        self.step_launch: dict[str, str] = {}
        self.check_steps: dict[str, tuple[str, ...]] = {}
        self._builds: dict[str, str] | None = None
        self.store.stale_fn = chk.stale_labels

    def set_steps(self, steps) -> None:
        self.step_launch = {s.id: s.launch for s in steps if s.launch}
        self.check_steps = ph.check_steps(steps)

    def check_in_scope(self, check: str) -> bool:
        """In a re-run a check is evaluated again only when every step that decides it runs again (a check no step declares: yes)."""
        need = self.check_steps.get(check)
        return self.rerun_steps is None or not need or set(need) <= self.rerun_steps

    # ------------------------------------------------------------------ commands
    def cmd(self, argv: list[str], ok: tuple[int, ...] = (0,), what: str = "") -> str:
        """Run a driver command through `env.run`. Any exit outside `ok` is a STOP with the command's text verbatim; it is
        never retried with other flags."""
        shown = " ".join(a if " " not in a else f"'{a}'" for a in argv)
        rc, out = self.env.run(argv)
        if rc not in ok:
            lines = out.rstrip().splitlines()
            # stdout and stderr share one pipe, and the child's buffered stdout can come out after its STOP line: show the whole
            # text unless it is long, then its start and its end
            tail = "\n".join(lines) if len(lines) <= 120 else "\n".join([*lines[:30], f"... ({len(lines) - 110} lines omitted) ...", *lines[-80:]])
            raise Stop(f"{what or 'command'} refused or failed (exit {rc}): {shown}\n{tail}",
                       self.next_hint())
        return out

    def next_hint(self) -> str:
        return ("NEXT: read the message above, run `civ4-test status`, fix the cause by hand, then `civ4-test session latitude "
                "... --resume` (an outstanding swap is undone with `--restore`)")

    def status(self) -> gstatus.Status:
        rc, st = gstatus.read_status(self.env.run, self.ct)
        if not st.ok:
            raise Stop("`civ4-test status` could not be read as a status:\n" + st.text[-800:], self.next_hint())
        return st

    def game_is_ours(self) -> bool:
        """A re-run that resumes: the game running now was launched by this run for the launch being re-run (its launch epoch is
        recorded under the current attempt's name) and is proven to be the run's own, so a running game is expected, not a stray one."""
        if self.rerun_steps is None or self.env.game_standing(self.run_dir).word != own_game.OWN:
            return False
        return any(self.attempt(l) > 1 and self.state.get(f"launch_epoch_{self.lt(l)}") is not None for l in ("L1", "L2", "L3", "L4", "L5"))

    def restore_launch_epoch(self) -> float | None:
        """A resumed or re-run process starts with a fresh `env.launch_epoch` (its own start), so the loader log and PythonDbg.log of a
        game launched by an EARLIER invocation (older than that start) would read as empty: no loader decision line, so no
        new-game/load transition signal from the logs (the only evidence stock BTS has). Put the latest recorded launch's start back
        while a game runs; with no game running the next launch marks its own. Returns the epoch restored, else None."""
        epochs = [float(v) for k, v in (self.state.d.get("data") or {}).items() if k.startswith("launch_epoch_") and isinstance(v, int | float)]
        if not epochs or not hasattr(self.env, "launch_epoch") or not self.env.game_running():
            return None
        self.env.launch_epoch = max(epochs)
        return self.env.launch_epoch

    def launch_status(self) -> bool | None:
        try:
            return bool(self.status().game_running)
        except Stop:
            return None

    def launch_lost(self, follows: str) -> bool:
        """A launch step that is done, whose game has ended before the step that needs it (`follows`) was done: on a resume it
        launches again (the live defect of 2026-12-03: the operator quit the game and the resumed run waited for a game that was
        gone). False when the game runs, when `follows` is done, or when the game state cannot be read (a game is never assumed gone)."""
        if self.state.is_done(follows):
            return False
        try:
            return self.launch_status() is False
        except Exception:  # noqa: BLE001 - an unreadable state never relaunches
            return False

    # ------------------------------------------------------------------ small helpers
    def file_sha(self, path: str) -> str:
        return sha256(pathlib.Path(path))

    # ------------------------------------------------------------------ re-runs: attempts, names, builds, artifacts
    def attempt(self, launch: str) -> int:
        """Which time this launch is being run (1; a re-run of its launch step makes it 2, ...)."""
        return int((self.state.get("attempts") or {}).get(launch, 1))

    def lt(self, launch: str) -> str:
        """The launch's name for everything it writes: `L3` the first time, `L3-r2` the second. Nothing an earlier attempt wrote is
        overwritten or moved: logs, census files and game saves of a re-run have their own names."""
        n = self.attempt(launch)
        return launch if n <= 1 else f"{launch}-r{n}"

    def step_sfx(self) -> str:
        """The `-rN` suffix of the launch the running step belongs to ('' for attempt 1 or a step with no launch)."""
        launch = self.step_launch.get(self.current_step or "", "")
        n = self.attempt(launch) if launch else 1
        return f"-r{n}" if n > 1 else ""

    def sname(self, name: str) -> str:
        """The name a save was actually made under (a re-run's save has a suffix; `name` is the one the plan's text uses)."""
        return self.versioned("save_names", name, "save")

    def cname(self, name: str) -> str:
        """The census file a base name stands for now (`wpg1s1-coldload.json`, or the `-r2` file a re-run made of it)."""
        return self.versioned("census_names", name, "census")

    def versioned(self, key: str, name: str, kind: str) -> str:
        """The name an artifact has now: the one recorded when it was made, else the one the launch's current attempt will give it
        (known before the step runs, so a prompt or a later step names a re-run's save correctly)."""
        got = (self.state.get(key) or {}).get(name)
        if got:
            return got
        art = ph.ARTIFACTS.get(name)
        n = self.attempt(ph.LAUNCH_OF.get(art[1], "")) if art and art[0] == kind else 1
        if n <= 1:
            return name
        return name[:-len(".json")] + f"-r{n}.json" if kind == "census" else f"{name}-r{n}"

    def builds(self) -> dict[str, str]:
        """label -> sha256 of every staged file of the plan, read now (the build every verdict of this session is taken with)."""
        if self._builds is None:
            self._builds = {lab: (rr.file_hash(pathlib.Path(path)) or "missing") for lab, (path, _want) in sorted(self.p["stage_hashes"].items())}
        return self._builds

    def build_id(self) -> str:
        bid = report.build_id(self.builds())
        sets = self.state.d["data"].setdefault("build_sets", {})
        if bid not in sets:
            sets[bid] = self.builds()   # saved with the next state write
        return bid

    def artifact_path(self, key: str) -> pathlib.Path:
        kind = ph.ARTIFACTS[key][0]
        rec = (self.state.get("artifacts") or {}).get(key)
        if rec:
            return pathlib.Path(rec["path"])
        if kind == "census":
            return self.census_dir / self.cname(key)
        if kind == "save":
            return self.env.save_target(self.sname(key))[0]
        return self.logdir(key.split(":", 1)[1])

    def record_artifact(self, key: str, path: pathlib.Path | None = None) -> None:
        """Remember the hash of an artifact when it is made, so a later re-run can tell it was not changed since."""
        kind, step = ph.ARTIFACTS[key]
        path = path or self.artifact_path(key)
        h = rr.digest(path)
        if h is None:
            return
        arts = dict(self.state.get("artifacts") or {})
        arts[key] = {"kind": kind, "path": str(path), "sha256": h, "step": step, "at": time.strftime("%Y-%m-%dT%H:%M:%S")}
        self.state.put("artifacts", arts)

    def check_inputs(self, keys: list[str], adopt: bool) -> tuple[list[str], list[str]]:
        """Verify the artifacts a re-run reads: each must exist and match the hash recorded when its step made it. A run from before
        hashes were kept has none: the artifact then counts as unchanged when nothing in it is newer than the step that made it
        finished, and its hash is recorded now (`adopt`; a dry run only says so). Returns (what is fine, what refuses the run)."""
        ok, bad = [], []
        arts = self.state.get("artifacts") or {}
        for key in keys:
            kind, step = ph.ARTIFACTS[key]
            rec = arts.get(key)
            try:
                path = pathlib.Path(rec["path"]) if rec else self.artifact_path(key)
            except Exception as exc:  # noqa: BLE001 - a save folder that cannot be resolved is a refusal, with the reason
                bad.append(f"{key}: its place cannot be found ({exc})")
                continue
            cur = rr.digest(path)
            if cur is None:
                bad.append(f"{key} (made by {step}): missing: {path}")
            elif rec and rec["sha256"] != cur:
                bad.append(f"{key} (made by {step}): changed since it was made (recorded {rec['sha256'][:12]}, now {cur[:12]}): {path}")
            elif rec:
                ok.append(f"{key}: matches the hash recorded by {rec['step']} ({cur[:12]})")
            else:
                made = (self.state.d["done"].get(step) or {}).get("at")
                if rr.old_enough(path, made):
                    ok.append(f"{key}: no hash was recorded (a run from before hashes were kept); nothing in it is newer than step {step}'s "
                              f"finish at {made}, so it counts as unchanged; hash {cur[:12]} {'recorded now' if adopt else 'would be recorded'}")
                    if adopt:
                        self.record_artifact(key, path)
                else:
                    bad.append(f"{key} (made by {step}): no hash was recorded and it was modified after step {step} finished at {made}: {path}")
        return ok, bad

    def set_census_env(self, launch: str) -> str:
        """civ4ml-manager starts the game with none of the harness's environment (CMM-011 A.5: the argument route only), so the two
        variables the mod's census reads, ``C2C_CENSUS_RNG_SEED`` and ``C2C_CENSUS_OUT``, are set in the game's own process through the
        console (write mode) before the operator starts a map, and read back. A console that does not answer yet is a STOP: a map made
        before they are set would carry no forced seed. [unverified in game: that the census reads them at map time, not at start]"""
        _, win = self.census_out(launch)
        seed = str(self.seed)
        code = ("import os\nos.environ['C2C_CENSUS_RNG_SEED'] = %r\nos.environ['C2C_CENSUS_OUT'] = %r\n"
                "print('census_env=%%s|%%s' %% (os.environ.get('C2C_CENSUS_RNG_SEED'), os.environ.get('C2C_CENSUS_OUT')))\n") % (seed, win)
        rc, out, err = self.env.request(code, write=True)
        if rc != 0 or f"census_env={seed}|{win}" not in out:
            raise Stop(f"the census variables could not be set in the game through the console (exit {rc}): {(out + err).strip()[-300:]}",
                       "NEXT: `civ4-test repl status` (write mode on, the console answering at the menu); then --resume (the launch is not repeated)")
        return f"census seed and output set in the game ({launch})"

    def stale_now(self) -> dict[str, list[str]]:
        """The PASS verdicts that were taken with a build other than the one staged now (labels), or with none recorded (`?`)."""
        return self.store.stale(self.builds())

    def census_out(self, launch: str) -> tuple[pathlib.Path, str]:
        launch = self.lt(launch)
        name = f"wpg1s1-{launch}-census.json"
        return pathlib.Path(self.p["census_out_host_dir"]) / name, self.p["census_out_win_dir"].rstrip("\\") + "\\" + name

    def census_sig(self, launch: str) -> tuple | None:
        f, _ = self.census_out(launch)
        try:
            s = f.stat()
        except OSError:
            return None
        return (s.st_mtime_ns, s.st_size)

    def logdir(self, launch: str) -> pathlib.Path:
        return self.work / self.lt(launch)

    def rec(self, rows: list[chk.Res]) -> None:
        for r in rows:
            self.store.record(r.check, r.status, r.evidence)
            self.say(f"VERDICT {r.check} {r.status}: {r.evidence[:160]}")

    # ------------------------------------------------------------------ the pieces steps are made of
    def gen_copy(self, launch: str, dest: str, required: bool = False) -> str:
        """After a generation was detected: COPY the SpaceStrip census (overwritten by the next generation) into the run's
        folder, never overwriting an earlier copy. `required`: a generation whose census is not there is a STOP (the oracle and
        the first adapter generation: nothing after them can be compared without it), not a `[gap]` in a passing step."""
        f, _ = self.census_out(launch)
        last = self.state.get(f"census_sig_{self.lt(launch)}")
        sig = self.census_sig(launch)
        for _ in range(20):
            if sig is not None and list(sig) != last:
                break
            self.env.sleep(self.poll)
            sig = self.census_sig(launch)
        if sig is None or list(sig) == last:
            if required:
                raise Stop(f"no new SpaceStrip census for {dest} (the game is not a SpaceStrip generation, or the file was not written)",
                           "NEXT: the operator checks the map script of the game; nothing after this step is taken; --resume re-asks this step")
            return f"no new SpaceStrip census for {dest} (not a SpaceStrip generation, or the file was not written): [gap]"
        base = self.logdir(launch) / f"spacestrip-{dest}.json"
        base.parent.mkdir(parents=True, exist_ok=True)
        want = hashlib.sha256(f.read_bytes()).hexdigest()
        n = 1
        while True:
            # the name is free, or it holds this very census (an interrupted copy, resumed), or it holds a DIFFERENT file (an earlier
            # generation's): that one is never overwritten, the next `-rN` name is tried
            target = base if n == 1 else base.with_name(f"{base.stem}-r{n}{base.suffix}")
            if not target.exists():
                break
            if hashlib.sha256(target.read_bytes()).hexdigest() == want:
                self.state.put(f"census_sig_{self.lt(launch)}", list(sig))
                self.state.put(f"census_copy_{self.lt(launch)}_{dest}", target.name)
                return f"{target.name} already copied"
            n += 1
        with open(f, "rb") as src, open(target, "xb") as out:   # exclusive create: never over a file that appeared meanwhile
            shutil.copyfileobj(src, out)
        shutil.copystat(f, target)
        self.state.put(f"census_sig_{self.lt(launch)}", list(sig))
        self.state.put(f"census_copy_{self.lt(launch)}_{dest}", target.name)   # the file every later reader of this attempt reads
        return f"copied the SpaceStrip census to {target.name}"

    def census_copy_path(self, launch: str, dest: str) -> tuple[pathlib.Path, str]:
        """The copy of the census `gen_copy` made for this attempt of the launch (the base name or a `-rN` one), and a note: empty
        when the path was recorded, else the statement that the base name is used because the run predates the recorded path."""
        name = self.state.get(f"census_copy_{self.lt(launch)}_{dest}")
        if name:
            return self.logdir(launch) / name, ""
        return self.logdir(launch) / f"spacestrip-{dest}.json", f"no census path recorded for {dest} (a run from before it was kept): the base name spacestrip-{dest}.json was read"

    def read_settings(self) -> gset.Seen:
        """The settings of the loaded game through the read-only console (published CyMap, CyGlobalContext and CyPlayer reads;
        see `guided/settings.py`). Anything the console does not give is None in the result."""
        try:
            rc, out, _err = self.env.request(gset.SETTINGS_CODE, timeout=30.0)
        except Exception:  # noqa: BLE001 - a console that cannot be asked reads as "unreadable", never as a match
            return gset.Seen()
        return gset.parse_seen(out) if rc == 0 else gset.Seen()

    def scenario_detector(self) -> Callable[[], str | None]:
        """Detect a World Builder scenario started from the menus. A scenario is a map saved from a game that was up earlier, so
        its map digest may equal an earlier game's, it starts at the turn the map was saved at (not necessarily 0), and with the
        adapter off the loader logs no decision lines (live defect, 2026-12-03, S1-I.33: minutes of waiting, then `not offered`).
        None of the new-game tests (turn 0, a new digest, a loader decision) is therefore relied on. The one signal is the console
        leaving the map after the prompt (main menu, load screen) and a map coming back; the evidence says so, and names the
        other signals only as extra."""
        tr = Transition(self.flow, exempt=False)
        state = {"seen": 0}

        def detect() -> str | None:
            look = self.env.look()
            tr.note(look)
            o = look.obs
            if o is None:
                state["seen"] = 0
                return None
            if not tr.left:
                return None   # the game that was up when asked: never a scenario that was started after it
            state["seen"] += 1
            if state["seen"] < 2:   # the map must answer on two polls in a row: not a half-loaded screen
                return None
            fp = self.flow.fingerprint()
            if fp is None:
                return None
            extra = [w for w in tr.cheap() if not w.startswith("the console left")]
            if tr.base is not None and not fp.same_game(tr.base):
                extra.append(f"a different game from the one up at the prompt (was {tr.base.short()})")
            return (f"scenario map up ({fp.short()}): the console left the map after the prompt (main menu or load screen) and a map came back"
                    + ("; also: " + "; ".join(extra) if extra else "; the loader's decision lines and the map digest were not needed (they are not reliable for a scenario)"))
        return detect

    def new_game_detector(self, launch: str, kind: str | None = None, want: gset.Expected | None = None,
                          text: str = "") -> Callable[[], str | None]:
        """Detect a new game at turn 0: a console that sees turn 0 and either a map not seen before or the same map after the main
        menu was seen (or, for `kind`, the session kind). The census seed is forced on every launch, and the parity runs mean the
        same settings, so a NEW game very often has the digest of the one before: only a map that is the previous game's and was
        never left (no menu seen since) is the old game."""
        cache: dict = {"obs": None, "menu": False, "fp": None}
        tr = Transition(self.flow, exempt=self.fresh_process)   # what was up when the operator was asked (the same guard as a load)

        def detect() -> str | None:
            look = self.env.look()
            tr.note(look)
            o = look.obs
            if o is None:
                if look.state is game.Sight.NO_MAP and self.env.game_running():   # the console answered "no map"; a silent console says nothing
                    cache["menu"], cache["obs"], cache["fp"] = True, None, None   # the previous game was left: whatever comes next is a new one
                return None
            if o.turn != 0:
                return None
            key = (o.w, o.h, o.units, o.script)
            held = cache["obs"] == key and cache["fp"] is not None   # the game up was held back (not yet shown to be a new one)
            if cache["obs"] == key and not held:
                return None
            if held:   # re-read the map now and then (a new game of the same shape is told by its digest), at once when a signal fired
                cache["n"] = cache.get("n", 0) + 1
                if not tr.cheap() and cache["n"] % 4:
                    return None
            fp = self.flow.fingerprint()
            if fp is None:
                return None
            cache["obs"] = key
            if fp.digest == self.state.get("last_digest") and not (cache["menu"] or tr.left):
                return None
            why = tr.proof(fp)
            if not why:
                cache["fp"] = fp
                if not cache.get("told"):
                    cache["told"] = True
                    self.say(f"{AGENT_MARK}the game that is up is the one that was up when this was asked, not a new one; "
                             "waiting for the operator to leave to the menu and start it")
                return None
            cache["fp"] = None
            if kind is not None and self.flow.session_kind() != kind:
                self.say(f"{AGENT_MARK}a new game is up, but it is not a {kind} game; start a {kind} game")
                return None
            if want is not None:
                # a game is accepted only when its settings are the plan's: no census, no save, no digest kept before that
                seen = self.read_settings()
                diffs, unread = gset.compare(seen, want)
                if diffs:
                    self.live.replace(f"WRONG GAME ({'; '.join(diffs)}). Quit to the main menu and start again with: {text}",
                                      self.current_step, want.lines())
                    return None
                self.unread_settings = unread
                self.settings_seen = seen
            self.state.put("last_digest", fp.digest)
            self.fresh_process = False
            return f"new map at turn 0 ({fp.short()}); not the game that was up when asked: " + "; ".join(why)
        return detect

    def ask(self, text: str, detect: Callable[[], str | None], reached_key: str | None = None, not_offered_ok: bool = True,
            detail: tuple[str, ...] | list[str] = ()) -> str:
        how, got = self.flow.operator_action(text, detect, allow_not_offered=not_offered_ok, gone=lambda: self.launch_status() is False,
                                          step=self.current_step, detail=detail, key=self.current_step)
        if how == "gone":
            raise Stop("the game ended while the script waited for an in-game action", "NEXT: --resume starts from this step")
        if how == "not-offered":
            if reached_key:
                self.state.put(f"reached_{reached_key}", False)
            return f"NOT REACHED (operator: not offered): {text}"
        if reached_key:
            self.state.put(f"reached_{reached_key}", True)
        return got

    def ask_game(self, launch: str, text: str, want: gset.Expected | None, kind: str | None = None, reached_key: str | None = None,
                 not_offered_ok: bool = True, scenario: bool = False) -> str:
        """The operator starts a new game: the instruction (with the exact settings) is shown, a game is taken only when its settings
        are the plan's (`want`; a wrong one is told and waited past, no census and no save), and what the console cannot read is
        confirmed by the operator with an ack, saying which setting. Only then does this return (and the next act may census and save)."""
        self.unread_settings, self.settings_seen = [], None
        if want is not None and want.options is None and want.profile_note and self.state.get("options_ref") is not None:
            # "the same inner profile as before" is the custom map options of the first accepted game (the oracle): compared, not asked
            want = dataclasses.replace(want, options=tuple(self.state.get("options_ref")))
        got = self.ask(text, self.scenario_detector() if scenario else self.new_game_detector(launch, kind, want, text), reached_key, not_offered_ok,
                       detail=want.lines() if want is not None else ())
        if got.startswith("NOT REACHED") or want is None:
            return got
        seen = self.settings_seen
        if seen is not None:
            got += (f"; settings read: script {seen.script}, world {seen.world}, sea level {seen.sealevel}, climate {seen.climate}, "
                    f"{seen.humans} human and {seen.ai} AI")
        names = list(self.unread_settings)
        if want.options is None and want.profile_note:
            names.append(f"custom map options (read as {list(seen.options) if seen is not None and seen.options is not None else 'unreadable'}; "
                         f"the plan: {want.profile_note})")
        if names:
            got += "; " + self.confirm_settings(names, want)
        if seen is not None and seen.options is not None and self.state.get("options_ref") is None and want.profile_note:
            self.state.put("options_ref", list(seen.options))   # confirmed by the operator: the later games are compared with it
        return got

    # ------------------------------------------------------------------ stock BTS: no console, everything from the logs
    def require_py_logging(self) -> None:
        """The probe's lines reach PythonDbg.log only with `LoggingEnabled = 1` in CivilizationIV.ini (the game's own setting; the
        launch helper keeps the owner's value and changes only the autosave). Read before a console-free launch."""
        text = self.env.ini_text()
        if text is None:
            raise Stop("CivilizationIV.ini cannot be read: PythonDbg logging cannot be checked, and the stock BTS steps are read from it",
                       "NEXT: `civ4-test status`; check the game's documents folder; then --resume")
        logging_on = logsig.ini_value(text, "LoggingEnabled")
        if logging_on != "1":
            raise Stop(f"CivilizationIV.ini has LoggingEnabled = {logging_on}: the probe map's PythonDbg lines would not be written",
                       "NEXT: the operator (game closed) sets `LoggingEnabled = 1` (and `HidePythonExceptions = 0`) in CivilizationIV.ini, then --resume")

    def ask_logs(self, text: str, detect: Callable[[], str | None], reached_key: str | None = None, not_offered_ok: bool = True,
                 detail: tuple[str, ...] | list[str] = ()) -> str:
        """`ask` for a game with no console: `detect` reads the logs; an ack is the fallback when they do not show the action."""
        how, got = self.flow.operator_action(text, detect, allow_not_offered=not_offered_ok, gone=lambda: self.launch_status() is False,
                                          ack_ok=True, step=self.current_step, detail=detail, key=self.current_step, detects=True)
        if how == "gone":
            raise Stop("the game ended while the script waited for an in-game action", "NEXT: --resume starts from this step")
        if how == "not-offered":
            if reached_key:
                self.state.put(f"reached_{reached_key}", False)
            return f"NOT REACHED (operator: not offered): {text}"
        if reached_key:
            self.state.put(f"reached_{reached_key}", True)
        if how == "acked":
            return f"the operator confirmed with an ack ({got!r}); the logs did not show it: [gap] in the evidence"
        return got

    def probe_new_game(self, text: str, reached_key: str | None, detail: tuple[str, ...] | list[str] = ()) -> str:
        """P1: the operator starts the probe map from the menus; detected from the loader log and PythonDbg.log (no console)."""
        watch = logsig.LogWatch(self.env)
        got = self.ask_logs(text, watch.new_game, reached_key, detail=detail)
        self.fresh_process = False
        return got

    def probe_save_name(self, base: str) -> str:
        """The name the operator is told to save under: `base`, or `base-r2`, ... when a save of that name is already there (the
        game would ask to overwrite it, and a save is never overwritten)."""
        name = self.state.get("probe_save_name")
        if name:
            return name
        n, name = 1, base
        while self.env.save_target(name)[0].exists():
            n += 1
            name = f"{base}-r{n}"
        self.state.put("probe_save_name", name)
        return name

    def probe_save(self, base: str) -> str:
        """P1: the operator saves the game (Esc menu -> Save Game) under the name the script gives; the file appearing in the saves
        folder, complete, is the detection. The script cannot save: there is no console."""
        name = self.probe_save_name(base)
        host, _win = self.env.save_target(name)
        if host.is_file() and host.stat().st_size > 0:
            return f"{host.name} is already in the saves folder"
        got = self.ask_logs(f"Game menu (Esc) -> Save Game -> name it exactly {name} -> Save; then wait", file_appeared(host), None,
                            not_offered_ok=False, detail=(f"save name: {name}",))
        return got

    def probe_load(self, base: str) -> str:
        """P1: the operator loads that save; detected from the loader log after the prompt (a load decision, or any new decision that is
        not a new game), never from the console and never from the game that was already up."""
        name = self.probe_save_name(base)
        text = f"Exit to Main Menu -> Load Game -> {name}; then wait"
        watch = logsig.LogWatch(self.env)
        told: set[str] = set()

        def detect() -> str | None:
            why, wrong = watch.load()
            if wrong and wrong not in told:
                told.add(wrong)
                self.live.replace(f"WRONG ({wrong}). Do this: {text}", self.current_step)
            return why
        got = self.ask_logs(text, detect, None, not_offered_ok=False)
        self.fresh_process = False
        return got

    def confirm_settings(self, names: list[str], want: gset.Expected) -> str:
        """What the console could not check is the operator's to confirm: one block naming each setting, answered with `session ack`."""
        text = ("CONFIRM what the script could not read (" + "; ".join(names) + "): if this game was started with exactly the "
                "settings below, answer `@ACK@ go`; if not, quit to the main menu and say `@ACK@ wrong`")
        how, got = self.flow.operator_action(text, lambda: None, allow_not_offered=False, gone=lambda: self.launch_status() is False,
                                          ack_ok=True, step=self.current_step, detail=want.lines(), key=self.current_step)
        if how == "gone":
            raise Stop("the game ended while the script waited for the operator's confirmation", "NEXT: --resume starts from this step")
        if got.strip().lower() not in GO_WORDS:
            raise Stop(f"the operator says this is not the planned game (ack {got!r}); no census, no save",
                       "NEXT: the operator quits to the main menu, then --resume (the step asks again)")
        return "the operator confirmed: " + "; ".join(names)

    def launch(self, launch: str, no_shim: bool = False, no_mod: bool = False, profile: str = "shipped", header: str = "",
               announce: Ask | None = None, console: bool = True) -> str:
        """Start `launch_hold` in the background on this run's profile (its own gate checks that the run's profile is the one applied,
        with no drift; civ4ml-manager starts the game) and wait for the console. `profile` names the configuration this script checks
        first (`shipped` or `maptrace`, as the profile run records it); `no_shim` is a launch with no loader in the profile (checked the same way).
        `console=False` (every launch of stock BTS: AgentRepl is installed only in the C2C mod, so the game has no console): the
        console is never asked, and the launch is ready when the game process runs and, with the shim on, the loader has written
        its log; the game's own logs (`PythonDbg.log`) must be on, which is checked before the launch.
        The console answers only once a game runs, so the operator reaches the main menu with no prompt unless it is printed
        first: `announce` (the operator's next instruction) is printed as one block as soon as the game is started, before the
        wait, printed again every 60 s, and again by its own step when the console first answers."""
        self.say(f"== {launch}{(' ' + header) if header else ''} ==")
        if self.env.game_running():
            if self.state.get(f"launch_epoch_{self.lt(launch)}") is None:
                # the launch ledger holds no launch of this step: this run never started the game that is up (the owner's own, or
                # another run's), and the launch checks must not be run on it
                raise Stop(f"a game is running, but this run has not launched it for {launch} (no launch is recorded for this step): it is left alone",
                           "NEXT: when no game is running, `civ4-test session latitude ... --resume` launches it (if it is your own game, play on)")
            own_game_now(self.env, self.run_dir)
            if announce is not None and self.live.key == announce.step:
                self.live.confirm()
            return "the game already runs (a resumed run): not launched again"
        if helper_unread(self.state):   # an earlier invocation's: nothing is launched before it has put things back, and how it ended counts
            self.wait_launcher(launch)
        argv = [sys.executable, "-I", str(HERE / "launch_hold.py"), "--run-dir", str(self.run_dir)]   # launch_hold checks the run lock
        if no_mod:
            argv.append("--no-mod")
        if not console:
            self.require_py_logging()
        self.cmd(self.profile_cli("status", "--expect-run"), what="profile status --expect-run")
        config_now = self.recorded_profile_key()
        if launch in ("L1", "L2", "L3") and config_now not in (None, self.profile_key("shipped")):
            # a re-run of an early launch after L4 rewrote the shipped profile (the adapter configured off): this launch needs the plain profile
            raise Stop(f"the run's profile is configured as {config_now}, not as {launch} needs it (the shipped profile as staged)",
                       "NEXT: `civ4-test session latitude ... --restore` (swap back and profile restore), then `--rerun-launch` again (it applies the plain profile)")
        if hasattr(self.env, "mark_launch"):
            self.env.mark_launch()
        self.state.put(f"launch_epoch_{self.lt(launch)}", self.env.now())   # a loader log older than this is an earlier launch's (read_logs)
        for name in (launch, *(f"{launch}-r{n}" for n in range(2, self.attempt(launch) + 1))):
            launched_again(self.state, name)
        proc = start_helper(self.state, self.run_dir, self.lt(launch), lambda: self.env.popen(argv))
        self.procs.append(proc)
        self.fresh_process = True    # a new process: its first game is the first, and nothing was up before it
        if console:
            self.say(f"{AGENT_MARK}launch_hold started for {launch}; waiting for the game's console (it answers only once a game is loaded or started)")
        else:
            self.say(f"{AGENT_MARK}launch_hold started for {launch}; stock BTS has no console: ready when the game runs"
                     + ("" if no_shim else " and the loader has logged") + "; every later step is read from the logs")
        carried = announce is not None and self.state.is_done(announce.step)   # its step is carried: its own instruction is never asked again
        if announce is not None:
            if carried:
                self.live.show(announce.step, Flow.instruction("Load any game or start one, so the console answers (this run does not need a particular one)", True, False,
                                                ack_cmd=self.ack.command()), announce.step, not_offered=True)
            else:
                self.live.show(announce.step, Flow.instruction(announce.text, announce.not_offered_ok, announce.ack_ok, ack_cmd=self.ack.command()), announce.step,
                               announce.detail, accepts_ack=announce.ack_ok, not_offered=announce.not_offered_ok)
        t0, up_since, no_game, last = self.env.now(), None, 0, self.env.now()
        while True:
            if announce is not None and self.env.now() - last >= REPRINT_EVERY:
                last = self.env.now()
                self.live.reprint()
            rc = proc.poll()
            if rc is not None:
                helper_read(self.state)
            if rc is not None and rc != 0:
                tail = self.launch_log_tail()
                raise Stop(f"launch_hold exited {rc} before the game was up:\n{tail}",
                           "NEXT: read the STOP line above; fix it; --resume (the launch is not retried with other flags)")
            if own_game_now(self.env, self.run_dir).word == own_game.OWN:   # recorded and proven; any other game is a STOP
                no_game = 0
                if up_since is None:
                    up_since = self.env.now()
                if not console:
                    # no console in stock BTS: the readiness signal is the loader's own log (written as the game starts)
                    if no_shim and self.env.now() - up_since >= 30:
                        break
                    if not no_shim and self.env.log_text().strip():
                        break
                    if not no_shim and self.env.now() - up_since > 300:
                        raise Stop(f"the game runs but the loader has written no log for {launch} after 300 s (the shim is not loaded)",
                                   "NEXT: `civ4-test status`; the operator quits the game; `civ4-test profile status --run-dir <run folder>`; then --resume")
                elif self.env.observe() is not None:
                    break
                else:
                    st, detail = self.env.console_status()
                    if st == "off":
                        # the owner's manual step, but not now: the operator's instruction above is live, and a second one is never printed
                        raise Stop(f"the AgentRepl console is switched off while the game starts: {detail}",
                                   "NEXT: the owner runs `civ4-test repl on --write` in a terminal, then --resume (the launch is not repeated)")
                    elif st == "rejected":
                        raise Stop(f"CONSOLE PROBE FAILED: {detail}", "NEXT: `civ4-test repl status`; then --resume")
                    elif st == "ok":
                        break   # the console answers (at the menu, in WorldBuilder or in a game): only an ANSWER ends this wait
                    elif self.env.now() - up_since > CONSOLE_SILENCE_LIMIT:
                        # silence is never "at the main menu" (guided/flow.py `Flow.first_block`: only an answer retires the first block): the
                        # wait is bounded, and the stop leaves the operator's block live
                        raise Stop(f"the game runs but the console has not answered for {CONSOLE_SILENCE_LIMIT / 60:.0f} minutes ({detail or 'no detail'}); "
                                   "the operator's block above is still the live instruction",
                                   "NEXT: `civ4-test auto status --run-dir <run folder>` and `civ4-test repl status`; the operator loads or starts a game; --resume")
            elif rc is not None and not self.env.game_running():
                no_game += 1   # the helper ended and no game process is there: it did not start, or it already quit
                if no_game >= 3:
                    raise Stop(f"launch_hold ended (exit {rc}) and no game is running:\n{self.launch_log_tail()}",
                               "NEXT: read the launch log above; --resume (the launch is not retried with other flags)")
            if self.env.now() - t0 > 1800 and up_since is None:
                raise Stop("no game process appeared within 30 minutes of the launch", "NEXT: `civ4-test status`; --resume")
            if self.interrupted():
                raise Stop("interrupted while the game started (the game was not touched)", "NEXT: --resume", 130)
            self.env.sleep(self.poll)
        if carried and self.live.key == announce.step:
            self.live.confirm()
            self.say(f"{AGENT_MARK}game up; {announce.step} carried, its prompt is retired")
        if console:
            self.set_census_env(launch)
        if not console:
            return (f"the game is up for {launch} (stock BTS, no console: ready by the game process"
                    + ("" if no_shim else " and the loader's log") + "); the operator starts a game from the menu when asked")
        return f"the game is up for {launch}; the operator starts a game from the menu when asked"

    def launch_log_tail(self) -> str:
        f = pathlib.Path(self.p.get("launch_log", self.work / "launch_hold.log"))
        try:
            return "\n".join(f.read_text(errors="replace").rstrip().splitlines()[-25:])
        except OSError:
            return "(no launch_hold.log)"

    def quit_wait(self, launch: str, text: str = "Exit Game (quit to the desktop)") -> str:
        own_game_now(self.env, self.run_dir)   # the operator is asked to exit the run's own game only
        self.live.show(self.current_step or f"quit-{launch}", text, self.current_step)
        ok = gstatus.wait_game_exit(self.launch_status, self.env.sleep, lambda t: (self.say(AGENT_MARK + t), self.live.reprint()),
                                    self.interrupted, poll=self.poll, note_every=REPRINT_EVERY, now=self.env.now)
        self.live.confirm()
        if not ok:
            raise Stop("interrupted while waiting for the game to end; the game was not stopped",
                       "NEXT: quit the game yourself, then --resume")
        return "the game ended"

    def wait_launcher(self, launch: str, limit: float = 180.0) -> str:
        """The WATCH act after an Exit Game: wait for the launch_hold helper(s) this run started to exit. They put the ini and the Saves folder
        back as their last act, and nothing may install, swap or launch before that. A helper is only polled, never signalled; one that ended
        non-zero fails the session (`helpers_ended`). A resumed run waits for the recorded process and reads the exit code it recorded
        (`earlier_helper_ended`)."""
        t0 = self.env.now()
        while any(p.poll() is None for p in self.procs) or (not self.procs and earlier_helper_runs(self.state)):
            if self.env.now() - t0 > limit:
                raise Stop("the launch_hold helper is still running more than %d s after the game ended (the ini is restored when it exits)" % limit,
                           f"NEXT: read launch_hold.log; only if it was killed, {recovery.launch_steps(self.run_dir)}; then --resume")
            if self.interrupted():
                raise Stop("interrupted while the launch helper finished (it is not signalled)", "NEXT: --resume", 130)
            self.env.sleep(self.poll)
        procs, self.procs = self.procs, []
        helpers_ended(procs, self.state, self.lt(launch), self.launch_log_tail())
        earlier_helper_ended(self.state, self.run_dir, self.launch_log_tail())
        return "the launch helper finished (ini restored)"

    def collect_docs_logs(self, launch: str) -> str:
        """Stock BTS (no mod, so no `c2c logs collect`): copy PythonDbg.log and PythonErr.log of the game's own Logs folder (under the
        Wine prefix's My Games/Beyond the Sword) into the launch's folder, `pylog/`. A copy is never made over an earlier one."""
        src = self.env.docs_logs_dir()
        dest = self.logdir(launch) / "pylog"
        if src is None or not src.is_dir():
            return "the game's Logs folder cannot be found: no PythonDbg.log collected [gap]"
        got = []
        since = self.state.get(f"launch_epoch_{self.lt(launch)}")
        for name in ("PythonDbg.log", "PythonErr.log"):
            f = src / name
            if since is not None and f.is_file() and not game.in_launch(f.stat().st_mtime, since):
                continue   # written before this launch: an earlier run's file is not this launch's evidence
            if f.is_file() and not (dest / name).exists():
                dest.mkdir(parents=True, exist_ok=True)
                shutil.copy2(f, dest / name)
            if (dest / name).is_file():
                got.append(name)
        return "copied " + ", ".join(got) if got else "no PythonDbg.log in the game's Logs folder [gap]"

    def collect(self, launch: str, pylog: bool = True, docs_logs: bool = False) -> str:
        out = self.logdir(launch) / "loader"
        out.parent.mkdir(parents=True, exist_ok=True)
        rc, text = self.env.run(["bash", self.p["collect_script"], self.lt(launch), "--from", self.p["game_dir"], "--out", str(out), "--allow-outside"])
        note = "collected" if rc == 0 else f"collect-logs exit {rc} (nothing found or a file refused): {text.strip().splitlines()[-1] if text.strip() else ''}"
        if docs_logs:
            note += "; " + self.collect_docs_logs(launch)
        if pylog:
            self.cmd([self.p["c2c_tool"], "logs", "collect", f"wpg1s1-{self.lt(launch)}"], ok=(0,), what="c2c logs collect")
        if f"logs:{launch}" in ph.ARTIFACTS:
            self.record_artifact(f"logs:{launch}", self.logdir(launch))
        return note

    def read_logs(self, launch: str) -> chk.Logs:
        loader = None
        d = self.logdir(launch) / "loader"
        files = sorted(d.rglob("civ4ml-*.log")) if d.is_dir() else []
        since = self.state.get(f"launch_epoch_{self.lt(launch)}")
        if since is not None:
            # collect-logs.sh takes the NEWEST log in the game folder: after a launch that wrote none (L5 has no shim), that is the
            # previous launch's. A log that began before this launch is not this launch's evidence.
            files = [f for f in files if (st := game.log_stamp(f)) is None or game.in_launch(st, since)]
        if files:
            loader = "\n".join(f.read_text(errors="replace") for f in files)

        def py(name: str) -> str | None:
            own = self.logdir(launch) / "pylog" / name   # stock BTS: copied from the game's own Logs folder (collect_docs_logs)
            if own.is_file():
                return own.read_text(errors="replace")
            root = pathlib.Path(self.p["pylog_root"])
            # `c2c logs collect NAME` writes <root>/<date>-<time>-NAME/Logs: the folder name does NOT begin with NAME
            tag = self.lt(launch)
            hits = sorted(h for h in root.glob(f"**/*wpg1s1-{tag}*/**/{name}")
                          if re.search(rf"wpg1s1-{re.escape(tag)}(?!-r\d)", str(h.relative_to(root)))) if root.is_dir() else []   # L3 is not L3-r2's
            return hits[-1].read_text(errors="replace") if hits else None
        return chk.Logs(loader, py("PythonDbg.log"), py("PythonErr.log"))

    def census(self, out: str, name: str, seed: bool = True) -> str:
        base, sfx = out, self.step_sfx()
        if sfx:   # a re-run's census has its own file: a census is never written over an existing one
            out, name = out[:-len(".json")] + sfx + ".json", name + sfx
        argv = [*self.spike, "row-census", "--out", out, "--name", name]
        if seed:
            argv += ["--seed", self.seed]
        self.cmd(argv, ok=(0,), what="row-census")
        names = dict(self.state.get("census_names") or {})
        if names.get(base, base) != out:
            names[base] = out
            self.state.put("census_names", names)
        if base in ph.ARTIFACTS:
            self.record_artifact(base, self.census_dir / out)
        return f"census {out}"

    def compare(self, a: str, b: str, key: str, latitude_only: bool = True, rows: str | None = None, keep_output: bool = False) -> str:
        """`keep_output` (the full compare): every diverging row is listed (`--max-diff-rows 0`) and the output is kept in the
        state as `<key>_out`, which G1-01 judges (natural-wonder drift)."""
        argv = [*self.spike, "row-compare", str(self.census_dir / self.cname(a)), str(self.census_dir / self.cname(b))]
        if latitude_only:
            argv.append("--latitude-only")
        if rows:
            argv += ["--rows", rows]
        if keep_output:
            argv += ["--max-diff-rows", "0"]
        rc, out = self.env.run(argv)
        self.state.put(key, rc)
        if keep_output:
            self.state.put(f"{key}_out", out[-200000:])
        if rc not in (0, 1, 2):
            raise Stop(f"row-compare refused (exit {rc}):\n{out[-800:]}", self.next_hint())
        return f"row-compare {a} {b}{' --rows ' + rows if rows else ''}: exit {rc}"

    def compare_bands(self, a: str, b: str, key: str) -> str:
        """G1-01 (e): the band-end rows 0..K and E-1-K..E-1 and the space rows E..H-1 compared on their own (every class), which
        must be equal when the full compare shows only natural-wonder drift. E and H come from the oracle's SpaceStrip census."""
        path, note = self.census_copy_path("L1", "oracle")
        try:
            grid = json.loads(path.read_text())["grid"]
            e, h = int(grid["earth_rows"]), int(grid["height_total"])
        except (OSError, ValueError, KeyError, TypeError):
            return (f"[gap] the oracle's SpaceStrip census (L1/{path.name}) has no earth_rows / height_total: the band-end and space "
                    "compares were not run" + (f" ({note})" if note else ""))
        k = chk.ICE_ROWS_K
        spans = {"lo": f"0..{k}", "hi": f"{e - 1 - k}..{e - 1}", "space": f"{e}..{h - 1}"}
        got = []
        for name, span in spans.items():
            got.append(self.compare(a, b, f"{key}_{name}", latitude_only=False, rows=span))
        return "; ".join(got)

    def make_save(self, name: str, key: str) -> str:
        base, name = name, name + self.step_sfx()   # a re-run's save has its own name: a save is never overwritten
        have = self.state.get(f"fp_{key}")
        host, win = self.env.save_target(name)
        if have is not None and host.is_file() and self.sname(base) == name:
            return f"{name} was already saved in an earlier run"
        host_, fp = self.flow.create_save(name)
        self.state.put(f"fp_{key}", fp.as_dict())
        names = dict(self.state.get("save_names") or {})
        if names.get(base, base) != name:
            names[base] = name
            self.state.put("save_names", names)
        if base in ph.ARTIFACTS:
            self.record_artifact(base, host_)
        return f"saved {host_.name} ({fp.short()})"

    def load_prompt(self, name: str, text: str) -> str:
        """The operator's instruction names the save a re-run made, if there is one (`wpg1-adapter-t1-r2`), not the first attempt's."""
        return text.replace(name, self.sname(name))

    def load_save(self, name: str, key: str, prompt_path: str) -> str:
        fp = Fingerprint.from_dict(self.state.get(f"fp_{key}"))
        prompt_path = self.load_prompt(name, prompt_path)
        how, got = self.flow.await_load(f"{prompt_path}, then wait", fp, gone=lambda: self.launch_status() is False,
                                        step=self.current_step, key=self.current_step, first_game=self.fresh_process)
        if how == "gone":
            raise Stop("the game ended while the script waited for the load", "NEXT: --resume")
        self.fresh_process = False
        return got

    # ------------------------------------------------------------------ swap
    def swap_argv(self, dry: bool) -> list[str]:
        f, s = self.p["fork"], self.p["ship"]
        argv = [*self.spike, "swap-dll", "--source-dll", s["dll"], "--expect-source-dll", s["dll_sha"], "--expect-current-dll",
                f["dll_sha"], "--source-pdb", s["pdb"], "--expect-source-pdb", s["pdb_sha"], "--expect-current-pdb", f["pdb_sha"]]
        return argv + (["--dry-run"] if dry else [])

    def dll_pair(self) -> tuple[str, str]:
        d = pathlib.Path(self.p["dll_dir"])
        return sha256(d / "CvGameCoreDLL.dll"), sha256(d / "CvGameCoreDLL.pdb")

    def reconcile_swap(self, _ctx=None) -> str:
        st = self.status()
        dll, pdb = self.dll_pair()
        f, s = self.p["fork"], self.p["ship"]
        if st.swap_outstanding and (dll, pdb) == (s["dll_sha"], s["pdb_sha"]):
            return "done"
        if not st.swap_outstanding and (dll, pdb) == (f["dll_sha"], f["pdb_sha"]):
            return "redo"
        raise Stop(f"the swap state is neither done nor not started (swap outstanding={st.swap_outstanding}, dll {dll[:12]}, pdb {pdb[:12]})",
                   "NEXT: `civ4-test spike swap-dll-back` decides by hash; if it refuses, report. Then --resume")

    def swap_is_outstanding(self) -> bool:
        """Read from `civ4-test status` each time it is asked: the swap-back runs only when a swap is on the record
        (`swap-dll-back` refuses with a STOP when none is, which would end `--restore` before its uninstall)."""
        return bool(self.status().swap_outstanding)

    def reconcile_swap_back(self, _ctx=None) -> str:
        st = self.status()
        dll, pdb = self.dll_pair()
        f = self.p["fork"]
        if not st.swap_outstanding and (dll, pdb) == (f["dll_sha"], f["pdb_sha"]):
            return "done"
        if st.swap_outstanding:
            return "redo"
        raise Stop(f"no swap is outstanding but the installed pair is not the fork's (dll {dll[:12]}, pdb {pdb[:12]})", self.next_hint())

    # ------------------------------------------------------------------ the profile run (CEF-007)
    # The sitting is one profile run in the session's run folder (the harness asks for no approval). Each configuration the runbook
    # names (the shipped profile as staged, the shipped profile with a module configured off, the shipped profile with an overlay ini, the
    # map-trace profile) is the run's test profile written again and applied (`civ4-test profile apply --run-dir`); `civ4-test profile restore --run-dir` ends the run and puts back what was
    # applied before it. civ4ml-manager installs and removes every file; this script writes none in the game folder but the probe map
    # script of sitting 2 (ledgered, in the run folder).
    def profile_cli(self, verb: str, *extra: str) -> list[str]:
        return [self.ct, "profile", verb, "--run-dir", str(self.run_dir), *extra]

    def profile_key(self, which: str, off: list[str] | tuple[str, ...] = (), ini: str | None = None) -> str:
        """The name of a configuration (``shipped``, ``maptrace``), recorded in the state when it is applied (a resume compares it)."""
        return which + (" off=" + ",".join(sorted(off)) if off else "") + (f" ini={os.path.abspath(ini)}" if ini else "")

    def recorded_profile_key(self) -> str | None:
        """The configuration the state records as applied. A state file written before the profile terms were renamed holds ``M`` or ``L``
        (the retired install-recipe names): it is refused here, whole and by name, rather than compared and found different."""
        key = self.state.get("profile_config")
        if isinstance(key, str) and RETIRED_PROFILE_KEY.match(key):
            raise Stop(f"the state file records the profile configuration {key!r}, written under the retired names `M` and `L`; this version "
                       "names the configurations `shipped` and `maptrace` and does not read the old value. Nothing was changed",
                       "NEXT: `civ4-test session latitude ... --restore` (it needs no readable state), then start the sitting again in a new run folder")
        return key

    def shipped_specs(self, off: list[str] | tuple[str, ...] = (), ini: str | None = None) -> list[str]:
        """The shipped profile as a test profile: the loader (its play stage, ``stage_loader``), this repository's play modules from
        ``stage_module``, and the automation module from ``stage_automation`` when the plan names it. ``off``: modules configured
        off (``enabled=false``); ``ini``: an overlay civ4ml.ini, read section by section into the loader's options and the modules' keys."""
        overlay = ini_overlay(pathlib.Path(ini)) if ini else {}
        specs = ["--stage", self.p["stage_loader"], "--stage", self.p["stage_module"], "--loader"]
        specs += [f"--loader-option={k}={v}" for k, v in overlay.pop("loader", {}).items()]
        mods = [(m, self.p["stage_module"]) for m in PLAY_MODULES]
        if self.p.get("stage_automation"):
            specs += ["--stage", self.p["stage_automation"]]
            mods.append(("automation", self.p["stage_automation"]))
        for name, stage in mods:
            keys = dict(overlay.pop(name, {}))
            if name in off:
                keys["enabled"] = "false"
            specs += ["--module", f"{name}@{stage}" + (":" + ",".join(f"{k}={v}" for k, v in keys.items()) if keys else "")]
        if overlay:
            raise Stop(f"the overlay ini {ini} has sections this profile has no module for: {', '.join(sorted(overlay))}", self.next_hint())
        return specs

    def apply_argv(self, specs: list[str]) -> list[str]:
        """``profile apply`` dry-runs first by itself (its document is kept in the run folder) and applies only the plan it showed."""
        return self.profile_cli("apply", *specs)

    def apply_profile_config(self, key: str, specs: list[str]) -> str:
        self.cmd(self.apply_argv(specs), what=f"profile apply ({key})")
        self.state.put("profile_config", key)
        self.cmd(self.profile_cli("status", "--expect-run"), what="profile status --expect-run")
        return f"profile applied: {key}"

    def profile_in_place(self, key: str) -> bool:
        rc, _out = self.env.run(self.profile_cli("status", "--expect-run"))
        return rc == 0 and self.recorded_profile_key() == key

    def reconcile_end_run(self, _ctx=None) -> str:
        """The run's end: done when the run lock is gone (`profile restore` ran)."""
        st = self.status()
        return "done" if st.run_lock in ("none", "") else "redo"

    def reconcile_apply_profile(self, _ctx=None) -> str:
        return "done" if self.profile_in_place(self.profile_key("shipped")) else "redo"

    def keep_profile_current(self, dry: bool = False) -> str | None:
        """For a step already DONE in an earlier run: the stage may have been rebuilt since, so the run's current configuration is
        applied again (the manager's plan is empty when nothing changed). None when no configuration is recorded or a game runs."""
        key = self.recorded_profile_key()
        if key is None or self.env.game_running():
            return None
        if dry:
            return f"would apply the run's profile again ({key}), so it matches the current stages"
        self.apply_profile_config(key, self.specs_for(key))
        return f"applied again from the current stages ({key})"

    def specs_for(self, key: str) -> list[str]:
        if key == self.profile_key("maptrace"):
            return self.maptrace_specs()
        off = re.search(r" off=(\S+)", key)
        ini = re.search(r" ini=(.+)$", key)
        return self.shipped_specs(off.group(1).split(",") if off else (), ini.group(1) if ini else None)

    def reconcile_launch(self, _ctx=None) -> str:
        """The launch happened when the run's own game is up. A game that is not proven to be it is a STOP."""
        return "done" if own_game_settled(self.env, self.run_dir, self.interrupted, self.poll) else "redo"

    def apply_shipped_argv(self) -> list[str]:
        return self.apply_argv(self.shipped_specs())

    def rewrite_profile_argv(self, off: list[str] | None = None, ini: str | None = None) -> list[str]:
        return self.apply_argv(self.shipped_specs(off or [], ini))

    def reconcile_rewrite_profile(self, off: list[str], ini: str | None) -> Callable[..., str]:
        """What `--resume` decides for a rewrite step: `done` when the run's profile is applied with no drift and recorded as this
        configuration, else `redo` (an apply on the same run replaces the test profile; nothing else is touched)."""
        def reconcile(_ctx=None) -> str:
            return "done" if self.profile_in_place(self.profile_key("shipped", off, ini)) else "redo"
        return reconcile

    # ------------------------------------------------------------------ the map-trace profile (the loader's map-trace TEST BUILD)
    def maptrace_specs(self) -> list[str]:
        """The map-trace profile (the loader's runbook calls it Session L): the loader's map-trace test build (``stage_loader_maptrace``,
        a test stage, so only a test profile may name it) and no module."""
        return ["--stage", self.p["stage_loader_maptrace"], "--loader"]

    def apply_maptrace_argv(self) -> list[str]:
        return self.apply_argv(self.maptrace_specs())

    def verify_maptrace_argv(self) -> list[str]:
        return self.profile_cli("status", "--expect-run")

    def reconcile_apply_maptrace(self, _ctx=None) -> str:
        return "done" if self.profile_in_place(self.profile_key("maptrace")) else "redo"

    # ------------------------------------------------------------------ the probe map script (sitting 2)
    def place_probe_map(self) -> str:
        """The probe map script in the game's PublicMaps, placed by the harness's ledgered placement (hash-checked, exclusive, never
        over a file it did not place); the ledger is in the run folder and `remove_probe_map` takes it out at the run's end."""
        import placement   # noqa: PLC0415
        import saves   # noqa: PLC0415
        src = pathlib.Path(self.p["probe_map_script"])
        maps = pathlib.Path(self.p["game_dir"]) / "PublicMaps"
        ledger = self.run_dir / PROBE_LEDGER
        if ledger.exists():
            return "the probe map script is already placed (its ledger is in the run folder)"
        if self.env.game_running():
            raise Stop("a game is running: the probe map script is placed only before the launch", self.next_hint())
        placement.install([(saves.sha256_file(src), src, src.name)], maps, ledger, "latitude-probe", self.say, pyc_siblings={src.name})
        return f"placed {src.name} in {maps} (ledger {ledger.name})"

    def remove_probe_map(self) -> str:
        import placement   # noqa: PLC0415
        ledger = self.run_dir / PROBE_LEDGER
        if not ledger.exists():
            return "no probe map script placed"
        if self.env.game_running():
            raise Stop("a game is running: the probe map script is removed only after it ended", self.next_hint())
        if placement.uninstall(ledger, self.say) != 0:
            raise Stop(f"the probe map script could not be removed cleanly (ledger {ledger} kept)", self.next_hint())
        return "the probe map script is removed"

    SILENT_MENU_POLLS = 4   # a console that goes quiet this many polls in a row, after it answered with a map, is taken as the menu

    def menu_detector(self) -> Callable[[], str | None]:
        """The main menu, told from what the console says, with the game still running:
          * it ANSWERS that no map is loaded (width 0), on two polls in a row: the strong signal [console];
          * it stops answering altogether for `SILENT_MENU_POLLS` polls in a row after it showed a map in this wait: weaker, and
            said so in the evidence [inferred: a console that is off or busy is silent too; whether the handler still ticks at the
            menu after a game was up is a [gap]]. A console never seen answering with a map is never taken as the menu by silence."""
        seen = {"n": 0, "quiet": 0, "map": False}

        def detect() -> str | None:
            if not self.env.game_running():
                seen["n"] = seen["quiet"] = 0
                return None
            look = self.env.look()
            if look.state is game.Sight.MAP:
                seen["n"] = seen["quiet"] = 0
                seen["map"] = True
            elif look.state is game.Sight.NO_MAP:
                seen["quiet"] = 0
                seen["n"] += 1
                if seen["n"] >= 2:
                    return "the console answers that no map is loaded (main menu) [console]"
            else:
                seen["n"] = 0
                seen["quiet"] += 1
                if seen["map"] and seen["quiet"] >= self.SILENT_MENU_POLLS:
                    return (f"the console stopped answering for {seen['quiet']} polls after it showed a map (main menu or a load "
                            "screen) [inferred: a silent console is not an answer]")
            return None
        return detect

    def grade_maptrace(self) -> str:
        d = self.logdir("MT") / "loader"
        grader = self.p["grader"]
        rc, out = self.env.run(["python3", "-I", grader, "L1", str(d)])   # `L1` is the loader's grader's own name for its map-trace launch
        lines = [ln for ln in out.splitlines() if re.match(r"\s*(FAIL|MISSING)\b", ln)]
        logs = self.read_logs("MT")
        codec = [ln for ln in (logs.pyerr or "").splitlines() if "no codec search functions" in ln]
        if rc == 0 and not codec:
            self.rec([chk.Res("MAPTRACE", report.V_PASS, "the loader's grader passed L1 (exit 0); PythonErr.log has no codec line"
                              + ("" if logs.pyerr is not None else " ([gap] PythonErr.log was not collected)"))])
        elif rc == 1 or codec:
            self.rec([chk.Res("MAPTRACE", report.V_FAIL, "; ".join([*(lines[:6] or [f"grader exit {rc}"]), *codec[:1]]))])
        elif rc == 3:
            self.rec([chk.Res("MAPTRACE", report.V_GAP, "[gap] the grader could not grade every item: " + "; ".join(lines[:6]))])
        else:
            raise Stop(f"the grader failed (exit {rc}):\n{out[-600:]}", self.next_hint())
        return f"grader exit {rc}"

    # ------------------------------------------------------------------ the console switch (the operator's, never the script's)
    def ensure_switch(self) -> str:
        """AgentRepl needs ENABLE and ENABLE_WRITE. Turning them on is the owner's manual step (`civ4-test repl on --write`, a
        terminal and a typed confirmation); this script never creates either file. Off: one `>>> OPERATOR:` line, wait for the
        ack, re-read `civ4-test status`, and ask again until both read True."""
        told = False
        ver = installed_repl_version(pathlib.Path(self.p["mod_dir"]))
        if ver is not None and ver < REPL_NO_BUDGET_VERSION:
            raise Stop(f"the AgentRepl installed in the mod is protocol {ver}; the regeneration and the saves need {REPL_NO_BUDGET_VERSION} "
                       "(no in-game budget), so the run is not started",
                       "NEXT: reinstall AgentRepl (civ4-debug-tools tools/agentrepl_install.py install --mod-dir <mod>), the operator runs "
                       "`civ4-test repl on --write` (a reinstall removes ENABLE and ENABLE_WRITE), then starts the game and --resume")
        import config
        import repl_client as sp
        mod = pathlib.Path(self.p["mod_dir"])
        if sp.agentrepl_currency(mod, config.debug_tools(None)) == "too-old":   # judged by content (the installed file, then civ4-debug-tools' published status output), never by the protocol version
            raise Stop(sp.AGENTREPL_TOO_OLD.replace("<mod>", str(mod)) + "; the console steps of this run need it, so the run is not started",
                       "NEXT: reinstall AgentRepl (`civ4-test repl install`, which runs civ4-debug-tools' "
                       "tools/agentrepl_install.py install --mod-dir <mod>), the operator runs `civ4-test repl on --write` (a reinstall removes ENABLE and "
                       "ENABLE_WRITE), then starts the game and --resume", sp.EXIT_REPL)
        while True:
            st = self.status()
            if st.enable == "True" and st.enable_write == "True":
                if self.live.key == "switch":
                    self.live.confirm()
                return "AgentRepl ENABLE and ENABLE_WRITE are on"
            if not told:
                self.live.show("switch", "AgentRepl is off (ENABLE=%s, ENABLE_WRITE=%s): run `civ4-test repl on --write` in a terminal, "
                               "then `@ACK@`" % (st.enable or "?", st.enable_write or "?"), self.current_step, accepts_ack=True)
                told = True
            got = None
            while got is None:   # the block is printed again every 60 s until the operator answers
                got = self.ack.wait(self.env.sleep, self.interrupted, poll=self.poll, max_polls=max(1, int(REPRINT_EVERY / max(self.poll, 0.1))))
                if got is None:
                    if self.interrupted():
                        raise Stop("interrupted while waiting for the owner to switch AgentRepl on", "NEXT: `civ4-test repl on --write`, then --resume", 130)
                    self.live.reprint()
            told = False

    # ------------------------------------------------------------------ checks of the machine
    def require_idle(self) -> str:
        st = self.status()
        if st.game_running or st.game_state == "lingering":
            raise Stop("a game runs or lingers; nothing is swapped, installed or removed under it", "NEXT: the operator quits the game; wait until `civ4-test status` says absent; --resume")
        return "no game"

    def require_no_run_lock(self) -> str:
        st = self.status()
        if st.run_lock not in ("none", ""):
            raise Stop(f"the run did not end cleanly (run lock {st.run_lock})", self.next_hint())
        return "no run lock"

    def run_started(self) -> bool:
        return (self.run_dir / "run.json").is_file()

    def require_clean_start(self) -> str:
        st = self.status()
        if st.run_lock not in ("none", "") and not self.run_started():
            raise Stop(f"another profile run holds the run lock ({st.run_lock})",
                       "NEXT: `civ4-test profile status`; end that run, " + recovery.steps("<its run folder>") + "; then --resume")
        return "nothing left by an earlier run"

    def shipped_profile_in_place(self) -> str:
        if not self.profile_in_place(self.profile_key("shipped")):
            raise Stop(f"the run's profile is not the shipped profile as staged in place (recorded: {self.state.get('profile_config')!r}; "
                       "`civ4-test profile status --run-dir` names the difference)", self.next_hint())
        return "the run's profile (the shipped profile as staged) is applied with no drift"

    def swap_readback(self) -> str:
        st, (dll, pdb), sh = self.status(), self.dll_pair(), self.p["ship"]
        if not st.swap_outstanding or (dll, pdb) != (sh["dll_sha"], sh["pdb_sha"]):
            raise Stop(f"the swap did not read back (outstanding={st.swap_outstanding}, dll {dll[:12]}, pdb {pdb[:12]})", self.next_hint())
        return "the shipped pair is installed; the swap is outstanding and ledgered"

    def fork_back(self) -> str:
        if self.reconcile_swap_back() != "done":
            raise Stop("the fork pair is not back", self.next_hint())
        return "the fork pair is installed again; no swap outstanding"

    def end_state(self) -> str:
        st = self.status()
        if st.swap_outstanding or st.run_lock not in ("none", ""):
            raise Stop(f"end state not reached (run lock {st.run_lock}, swap {st.swap_outstanding})", self.next_hint())
        return "the profile run ended (run lock released), no swap, fork DLL restored"

    def c2c_logs_ready(self) -> str:
        out = self.cmd([self.p["c2c_tool"], "logs", "status"], what="c2c logs status")
        if "fully applied" in out:
            return "profile fully applied"
        self.cmd([self.p["c2c_tool"], "logs", "on"], what="c2c logs on")
        return "profile was not applied; `c2c logs on` run"

    def no_make(self) -> str:
        for _ in range(int(600 / max(self.poll, 0.1))):
            rc, out = self.env.run(["pgrep", "-x", "make"])
            if rc != 0 and not out.strip():
                return "no make runs"
            self.say("a make is running; waiting (builds and installs never overlap)")
            self.env.sleep(self.poll)
        raise Stop("a make still runs after 10 minutes", "NEXT: wait for it; --resume")

    def backup_spacestrip(self) -> str:
        src, dst = pathlib.Path(self.p["spacestrip_dir"]), pathlib.Path(self.p["spacestrip_backup"])
        if dst.exists():
            return f"backup {dst.name} exists; kept, never overwritten"
        if not src.is_dir():
            raise Stop(f"{src} is not a folder: nothing to back up", self.next_hint())
        part = dst.with_name(dst.name + ".partial")
        if part.exists():
            raise Stop(f"{part} is left from an interrupted backup: the backup {dst.name} does not exist, and the install --force "
                       "is NOT run over an unbacked copy", f"NEXT: the operator looks at {part.name} and removes it, then --resume")
        shutil.copytree(src, part, symlinks=True)   # the backup name appears only once the copy is whole (an interrupted copy is never taken for a backup)
        if tree_digest(part) != tree_digest(src):
            raise Stop(f"the backup copy {part.name} does not equal {src}", "NEXT: the operator looks at it; nothing was installed over the map script")
        part.rename(dst)
        return f"backed up to {dst.name} (verified)"

    def reconcile_spacestrip(self) -> str:
        dst = pathlib.Path(self.p["spacestrip_backup"])
        if not dst.exists():
            return "redo"
        rc, out = self.env.run(["python3", "-I", self.p["install_py"], "install", "--census", "--dry-run", "--mod-dir", self.p["mod_dir"]])
        return "done" if rc == 0 and "was changed since it was installed" not in out else "redo"

    # ------------------------------------------------------------------ the console
    def play_to(self, turn: int) -> str:
        o = self.env.observe()
        if o is not None and o.turn >= turn:
            return f"already at turn {o.turn}"
        got = self.flow.play_turns(turn - (o.turn if o else 0))
        return f"played to turn {got.turn}"

    def play_one(self) -> str:
        return self.play_to(1)

    def play_one_flag(self, key: str) -> str:
        o = self.env.observe()
        r = self.play_to((o.turn if o else 1) + 1) if not self.state.get(key) else "already played"
        self.state.put(key, True)
        return r

    def regen(self) -> str:
        res = self.flow.regenerate()
        self.state.put("reached_regen", res == "regenerated")
        return "regenerated the map" if res == "regenerated" else "regenerate not offered (not single player, turn 0 or a scenario): NOT REACHED"

    def regen_census(self) -> str:
        """The map script's census of the regeneration: required once the map was regenerated (a regeneration the script did not
        census is a STOP, and the step's PASS is never given on the request returning); skipped when it was not offered."""
        if not self.state.get("reached_regen"):
            return "regenerate not offered: no census expected"
        return self.gen_copy("L2", "regen", required=True)

    def make_save_soft(self, name: str, key: str) -> str:
        try:
            return self.make_save(name, key)
        except Stop as exc:
            self.state.put(f"reached_{key}_save", False)
            return f"[gap] the save of {name} did not work: {exc.message[:160]}"

    def load_save_soft(self, name: str, key: str, path: str) -> str:
        if self.state.get(f"fp_{key}") is None:
            self.state.put("reached_netload", False)
            return "NOT REACHED: there is no save to load (the network save did not work)"
        return self.load_save(name, key, path)

    # ------------------------------------------------------------------ verdicts
    def eval_one(self, fn: Callable[[], list[chk.Res]], launch: str = "") -> str:
        """Write a launch's checks and halt before the next launch if any of them FAILED, or is a `[gap]` the plan does not
        expect (`chk.plan_expects_gap`: the two agreed gaps and the documented FIX-002 ones). A check that is NOT-REACHED
        because the operator said a menu path is not offered is not a failure. The verdicts are written first, so the halt
        leaves the evidence on disk (as the L1 gate does)."""
        rows = fn()
        if self.rerun_steps is not None:   # a re-run settles only the checks whose steps all ran again; the others stay as they were
            kept = [r for r in rows if self.check_in_scope(r.check)]
            carried = sorted({r.check for r in rows} - {r.check for r in kept})
            if carried:
                self.say(f"{AGENT_MARK}carried, not evaluated again (their steps did not re-run): {', '.join(carried)}")
            rows = kept
        self.rec(rows)
        bad = [r for r in rows if r.status == report.V_FAIL or (r.status == report.V_GAP and not chk.plan_expects_gap(r))]
        if bad:
            who = f"the {launch} checks" if launch else "these checks"
            raise Stop(f"{who} did not pass, so the run goes no further (no other launch, no other check): "
                       + "; ".join(f"{r.check} {r.status}: {r.evidence[:200]}" for r in bad),
                       "NEXT: read verdicts-s1.md in the run folder and fix the cause (the collected logs are under <work>/<launch>); then "
                       "`civ4-test session latitude ... --rerun-launch <launch>` re-runs just that launch and what it needs, on the same "
                       "run folder: the FAIL stays recorded as an earlier attempt and the new attempt supersedes it. (`--restore` swaps "
                       "back and uninstalls once the operator confirms.)")
        return f"{len(rows)} check(s) written, none failed"

    def eval_l1_gate(self) -> str:
        """L1 is the reference run: its checks are written, and a FAIL or a `[gap]` among them halts the session here, before the
        swap (the next steps put the shipped DLL in and launch again; none of that is worth doing on a reference that is wrong)."""
        rows = chk.eval_l1(self.read_logs("L1"), (self.census_dir / "wpg1s1-oracle.json").is_file())
        if self.rerun_steps is not None:   # as `eval_one`: a re-run settles only the checks whose steps all ran again (WPM1 is also S1-G.20's)
            kept = [r for r in rows if self.check_in_scope(r.check)]
            carried = sorted({r.check for r in rows} - {r.check for r in kept})
            if carried:
                self.say(f"{AGENT_MARK}carried, not evaluated again (their steps did not re-run): {', '.join(carried)}")
            rows = kept
        self.rec(rows)
        bad = [r for r in rows if r.status != report.V_PASS]
        if bad:
            raise Stop("the L1 checks did not pass, so the run goes no further (no swap, no launch, no other check): "
                       + "; ".join(f"{r.check} {r.status}: {r.evidence[:200]}" for r in bad),
                       "NEXT: read verdicts-s1.md in the run folder and fix the cause (the collected L1 logs are under <work>/L1); then "
                       "`civ4-test session latitude ... --rerun-launch L1` re-runs the reference launch on the same run folder (the FAIL stays "
                       "recorded as an earlier attempt and the new attempt supersedes it), or `--restore` (the run's test profile is applied, nothing "
                       "is swapped) to re-apply the profile from before the run")
        return f"{len(rows)} check(s) written, all PASS"

    def eval_l2_all(self) -> list[chk.Res]:
        st = self.state
        reached = {"new": True, "hotseat": st.get("reached_hotseat"), "playnow": st.get("reached_playnow"), "regen": st.get("reached_regen")}
        reached = {k: v for k, v in reached.items() if v is not None}
        if self.rerun_steps is not None:   # only the start paths this re-run played are in the new logs
            paths = {"new": "S1-G.20", "hotseat": "S1-G.23", "playnow": "S1-G.24a", "regen": "S1-G.24b"}
            reached = {k: v for k, v in reached.items() if paths[k] in self.rerun_steps}
        l1, l2 = self.read_logs("L1"), self.read_logs("L2")
        census: dict[str, dict | None] = {}
        notes: list[str] = []
        for name in ("regen", "playnow"):
            path, note = self.census_copy_path("L2", name)
            try:
                census[name] = json.loads(path.read_text())
                if note:
                    notes.append(note)
            except (OSError, ValueError):
                census[name] = None
        bands = {n: st.get(f"rc_parity_band_{n}") for n in ("lo", "hi", "space")}
        rows = chk.eval_l2(l2, reached, census)
        if notes:   # said in the evidence of the check that read them
            for r in rows:
                if r.check == "START":
                    r.evidence += " [" + "; ".join(notes) + "]"
        return [*rows,
                chk.eval_parity_logs(l1, l2, st.get("rc_parity_lat"), st.get("rc_parity_full"), st.get("rc_parity_full_out"), bands)]

    def eval_l3_all(self) -> list[chk.Res]:
        st = self.state
        net = {"lan": bool(st.get("reached_lan")), "pbem": bool(st.get("reached_pbem")), "netload": st.get("reached_netload") is not False}
        return chk.eval_l3(self.read_logs("L3"), st.get("rc_coldload"), net, True)

    def eval_l45_all(self) -> list[chk.Res]:
        st = self.state
        return chk.eval_l4_l5(self.read_logs("L4"), self.read_logs("L5"), st.get("rc_noadapter"), st.get("rc_disabled"),
                              bool(st.get("l4_played")), bool(st.get("reached_scenario")))

    def eval_mp10_all(self) -> list[chk.Res]:
        net = self.state.get("reached_lan10")
        return [chk.eval_mp10(self.read_logs("N2"), None if net is False else True)]

    def finish(self, expected: list[str], gaps: dict[str, str]) -> str:
        for c, why in gaps.items():
            if self.store.status_of(c) != report.V_GAP:   # a re-run does not make a new attempt of a gap that is already recorded
                self.store.record(c, report.V_GAP, why)
        for c in expected:
            if self.store.status_of(c) is None:
                self.store.record(c, report.V_NOT_REACHED, "no step of this run reached the check")
        self.store.save()
        return f"verdicts written to {self.store.md_path}"

    def final_sitting1(self) -> str:
        gaps = {"G1-05": "[gap] check 5 (capability withdrawn during play) has no steps; off-game evidence only (runbook § 4)",
                "MP-9": "[gap] MP-9 (gamestate module without the gate bit) has no steps (runbook § 4)"}
        return self.finish(S1_CHECKS, gaps)

    def final_sitting2(self) -> str:
        return self.finish(S2_CHECKS, {})


# ------------------------------------------------------------------------------------------------ main

HELP_EPILOG = """\
Following a run:  tail -f <run folder>/session.log        (every line; an operator instruction is a `=====` block whose first line starts
                                                           `>>> OPERATOR (step ID):`, repeated every 60 s while it waits; the script's own
                                                           detail lines are indented and start with a middle dot)
Answering:        civ4-test session ack [TEXT]             (writes ack.txt in the ack folder, <output root>/session-run unless --run-dir; TEXT `not offered` skips a menu path the
                                                           game does not have; `go` confirms a setting the console cannot read, `wrong`
                                                           stops the run; most prompts are detected from the game and need no ack)
Wrong game:       the settings of a new game are read through the console and compared with the plan; `>>> OPERATOR: WRONG GAME (...)`
                  means quit to the main menu and start again with the settings shown (nothing was taken from that game)
Halt:             a failed or [gap] L1 check stops the run before the swap, with a NEXT line (then --rerun-launch L1, or --restore)
AgentRepl:        the owner switches it on, once, with `civ4-test repl on --write`; the script never does and asks if it is off.
First launch:     civ4-test session first-launch           (you start a game; the script waits for the console)

Re-running (sitting 1; the same --plan and --run-dir; no move-aside, nothing earlier is lost):
  --rerun-launch L3 [--only S1-H.27b ...]   a failed launch: its steps again (or just those named), with the steps they need (the
                    preflight, the install, the swap, the launch: each risky one is reconciled with the real state first, so a swap
                    or install already in place is not repeated) and the steps that collect and evaluate the launch; then the run
                    goes on with what has not run (L4, L5, the end) unless --stop-after STEP|L says otherwise
  --rerun STEP ...  the same for named steps
  --revalidate STEP ...   a --rerun of a cheap subset as a regression check on a rebuilt module (S1-G.20 S1-G.22 re-evaluates G1-01,
                    G1-07a, MP-5, MP-6, WPL2, CLASS); it ends after the subset
  Every earlier PASS verdict and its evidence stays. A check a re-run evaluates again gets a NEW ATTEMPT: verdicts-s1.md shows the
  current verdict and the history (attempt 1 FAIL with its time, reason and staged build hashes; attempt 2 PASS), and the FAIL is never
  deleted. A re-run's logs, census files and saves have their own names (L3-r2, ...-r2.json), never over the first attempt's.
  Inputs from earlier steps (saves, census files, collected logs) are checked against the hash recorded when they were made; a missing
  or changed one refuses the run, nothing changed. A run from before hashes were kept is adopted when nothing is newer than its step.
  PASS verdicts taken with other staged files than the ones staged now (per check: BUILD_LABELS in latitude_checks.py) are listed and
  labelled [old build] in verdicts-s1.md, never current until re-run; --taken-with PLAN names the build of a run that recorded none.
  --dry-run with any of these prints which steps run, which verdicts and steps are carried and which are old-build, and writes nothing.
"""


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="civ4-test session latitude", description=__doc__.split("\n\n")[0], epilog=HELP_EPILOG,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--plan", type=pathlib.Path, required=True, help="the plan JSON (copy harness/latitude_plan.example.json)")
    ap.add_argument("--sitting", type=int, choices=(1, 2), required=True)
    ap.add_argument("--resume", action="store_true", help="continue a run: re-read status, ledger, swap and hashes, repeat nothing blindly")
    ap.add_argument("--restore", action="store_true", help="only the end phase (swap-back, uninstall), after the operator confirms")
    ap.add_argument("--dry-run", action="store_true", help="print every phase's commands and prompts; run nothing, touch nothing")
    ap.add_argument("--check-plan", action="store_true", help="readiness check: every file exists, every hash matches, the inis pass the "
                    "loader's ini-check, the PDB map name is right; reads files only, never contacts the game; exit 0 ready, 1 not")
    ap.add_argument("--phase", action="append", help="only this phase letter (repeatable)")
    ap.add_argument("--from", dest="from_step", help="start at this step id")
    ap.add_argument("--run-dir", type=game.abs_path, help="the run folder (default: <output root>/session-run; `session ack` uses the same default)")
    ap.add_argument("--poll", type=float, default=3.0)
    rg = ap.add_argument_group("re-run selected steps (sitting 1; continues the existing run folder, no move-aside)")
    rg.add_argument("--rerun", nargs="+", metavar="STEP", help="run these steps again, with the steps they need (the launch, the swap, the install, "
                    "the preflight; each risky one is reconciled with the real state first) and the steps that settle their launch (collect, "
                    "evaluate); then go on with what has not run (L4, L5, the end), unless --stop-after says otherwise")
    rg.add_argument("--rerun-launch", metavar="L", help="run this launch's steps again (L1..L5); with --only, just those of its steps")
    rg.add_argument("--only", nargs="+", metavar="STEP", help="with --rerun-launch: only these steps of the launch (and what they need)")
    rg.add_argument("--revalidate", nargs="+", metavar="STEP", help="a --rerun of a cheap subset as a regression check on a rebuilt module "
                    "(for example S1-G.20 S1-G.22); the run stops after it; the checks it does not re-run stay, labelled as taken with the old build")
    rg.add_argument("--stop-after", metavar="STEP|L", help="end the run after this step, or after this launch's last step")
    rg.add_argument("--taken-with", type=pathlib.Path, metavar="PLAN", help="a run that did not record its staged build: a plan (or JSON with stage_hashes) "
                    "naming the build its earlier verdicts were taken with; recorded once, then used to tell which verdicts are of an old build")
    return ap


REPL_NO_BUDGET_VERSION = 4   # the first AgentRepl protocol with `#@ budget none` (civ4-debug-tools, 2026-12-03)


def installed_repl_version(mod_dir: pathlib.Path) -> int | None:
    """The protocol version of the AgentRepl.py installed in the mod (its `VERSION = "N"` line), None when it cannot be read.
    The file is read, never run; the running game may still hold an older one until it is restarted."""
    try:
        text = (mod_dir / "Assets" / "Python" / "BUG" / "AgentRepl.py").read_text(errors="replace")
    except OSError:
        return None
    m = re.search(r'^VERSION = "(\d+)"', text, re.M)
    return int(m.group(1)) if m else None


def check_plan(plan: dict, sitting: int, say: Callable[[str], None] = print) -> int:
    """Readiness check: read-only, never contacts the game. Every file exists, every hash matches, the inis pass the loader's
    ini-check, the PDB map's name is `<32 hex GUID>-<age>.map` and agrees with its header, no value is still a placeholder.
    Exit 0 when everything is ready, 1 otherwise. (The installed DLL pair is read, never written.)"""
    bad = 0

    def res(ok: bool, text: str) -> None:
        nonlocal bad
        bad += 0 if ok else 1
        say(("OK   " if ok else "FAIL ") + text)

    def walk(v):
        if isinstance(v, dict):
            for x in v.values():
                yield from walk(x)
        elif isinstance(v, list):
            for x in v:
                yield from walk(x)
        else:
            yield v
    holes = [str(v) for v in walk(plan) if isinstance(v, str) and "<" in v and ">" in v]
    res(not holes, "no placeholder is left in the plan" if not holes else f"placeholders left: {holes[:3]}")
    keys = REQUIRED_PLAN + (REQUIRED_S2 if sitting == 2 else ())
    for k in keys:
        res(k in plan, f"plan key {k}") if k not in plan else None
    if any(k not in plan for k in keys):
        return 1
    for k in ("game_dir", "mod_dir", "dll_dir", "census_out_host_dir", "stage_loader", "stage_module", "spacestrip_dir"):
        res(pathlib.Path(plan[k]).is_dir(), f"folder {k}: {plan[k]}")
    if sitting == 2:
        res(pathlib.Path(plan["stage_loader_maptrace"]).is_dir(), f"folder stage_loader_maptrace: {plan['stage_loader_maptrace']}")
    for k in ("collect_script", "c2c_tool", "install_py", *(("grader", "probe_map_script", "module_ini_mp2", "module_ini_mp10") if sitting == 2 else ())):
        res(pathlib.Path(plan[k]).is_file(), f"file {k}: {plan[k]}")
    for label, (path, want) in sorted(plan["stage_hashes"].items()):
        p = pathlib.Path(path)
        got = sha256(p) if p.is_file() else None
        res(got == want, f"hash {label}" + ("" if got == want else f": {'missing' if got is None else 'differs'} {path}"))
    f, s = plan["fork"], plan["ship"]
    for kind in ("dll", "pdb"):
        p = pathlib.Path(s[kind])
        got = sha256(p) if p.is_file() else None
        res(got == s[f"{kind}_sha"], f"shipped {kind} hash")
    ver = installed_repl_version(pathlib.Path(plan["mod_dir"]))
    res(ver is not None and ver >= REPL_NO_BUDGET_VERSION,
        f"AgentRepl installed in the mod is protocol {ver if ver is not None else 'unknown'}; the regeneration and the saves need "
        f"{REPL_NO_BUDGET_VERSION} (`#@ budget none`): reinstall with civ4-debug-tools' tools/agentrepl_install.py, then the operator runs "
        "`civ4-test repl on --write` (a reinstall removes ENABLE) and restarts the game")
    d = pathlib.Path(plan["dll_dir"])
    try:
        pair = (sha256(d / "CvGameCoreDLL.dll"), sha256(d / "CvGameCoreDLL.pdb"))
    except OSError:
        pair = ("", "")
    known = {(f["dll_sha"], f["pdb_sha"]): "fork", (s["dll_sha"], s["pdb_sha"]): "shipped"}
    res(pair in known, "installed DLL pair is " + (known.get(pair, "neither the fork nor the shipped pair")))
    say("INFO spacestrip backup " + ("exists and is kept, never overwritten" if pathlib.Path(plan["spacestrip_backup"]).exists() else "will be made"))
    if plan.get("pdb_map"):   # a plan key of earlier runs: the manager writes the map from the installed DLL's PDB at profile apply
        say(f"INFO the plan's pdb_map ({plan['pdb_map']}) is not installed: civ4ml-manager writes the C2C adapter's PDB map "
            "from the installed DLL's PDB when the profile is applied (FIX-002 item 2)")
    if sitting == 2:
        binary = pathlib.Path(plan.get("ini_check") or HERE.parent / "build" / "tools" / "ini-check")
        usable = binary.is_file() and not binary.is_symlink()
        res(usable, f"ini-check binary {binary} (built by `make stage-play`; it checks the overlay inis in the loader's grammar)")
        for k in ("module_ini_mp2", "module_ini_mp10"):
            p = pathlib.Path(plan[k])
            if usable and p.is_file():
                import subprocess
                done = subprocess.run([str(binary), "-"], input=p.read_bytes(), capture_output=True, timeout=30, check=False)
                res(done.returncode == 0, f"{k} passes the loader's ini-check (exit {done.returncode})")
    return 1 if bad else 0


def real_env(plan: dict, run_dir: pathlib.Path | None = None):
    import argparse as ap_

    import repl_client
    ns = ap_.Namespace(mod_root=None, debug_tools=None, repl_timeout=30.0, run_dir=run_dir)
    return game.RealEnv(repl_client.make_repl(ns), pathlib.Path(plan["game_dir"]), pathlib.Path(plan["work"]) / "captures")


# ------------------------------------------------------------------------------------------------ re-running selected steps

FP_KEYS = {"wpg1-oracle-t0": "oracle", "wpg1-adapter-t0": "t0", "wpg1-adapter-t1": "t1", "wpg1-net-t0": "net"}   # save name -> state key of its fingerprint


def read_builds_file(path: pathlib.Path) -> dict[str, str]:
    """`--taken-with FILE`: a plan (or any JSON with `stage_hashes`: label -> [path, sha256], or label -> sha256) naming the
    staged files an earlier run was taken with. Returns label -> sha256."""
    try:
        data = json.loads(path.read_text())
        raw = data.get("stage_hashes", data)
        return {str(k): str(v[1] if isinstance(v, list) else v) for k, v in raw.items()}
    except (OSError, ValueError, AttributeError, IndexError, TypeError) as exc:
        raise Stop(f"--taken-with {path} cannot be read as a plan or a label -> sha256 map: {exc}", "NEXT: name the plan the run started with", 2) from exc


def stale_verdicts(store: report.VerdictStore, now: dict[str, str], taken_with: dict[str, str] | None) -> dict[str, list[str]]:
    """The PASS verdicts taken with staged files other than the ones staged now (label list), or with no recorded build (`["?"]`;
    `taken_with` names the build of a run that did not record one)."""
    out: dict[str, list[str]] = {}
    for k, v in sorted(store.items.items()):
        if v.status != report.V_PASS:
            continue
        bid = v.history[-1].get("build") if v.history else None
        then = store.build_sets.get(bid) if bid else taken_with
        labels = chk.stale_labels(k, then, now)
        if labels:
            out[k] = labels
    return out


def describe_stale(labels: list[str]) -> str:
    return "build not recorded" if labels == ["?"] else "changed since: " + ", ".join(labels)


def rerun_prepare(s: Session, steps, args, taken_with: dict[str, str] | None, say: Callable[[str], None], adopt: bool):
    """Work out and print what a re-run does, and what refuses it. Returns (scope, stop_after step id or None, problems).
    Read-only unless `adopt` (then an input from before hashes were kept gets its hash recorded)."""
    by = {x.id: x for x in steps}
    ids = [x.id for x in steps]
    scope = rr.plan_scope(steps, ph.SETTLE, tuple(args.revalidate or args.rerun or ()), args.rerun_launch or "", tuple(args.only or ()))
    problems: list[str] = []
    now = s.builds()
    # stop-after: a step id, a launch name (its last step), or after a revalidation the last step of the scope
    stop = None
    if args.stop_after:
        if args.stop_after in ph.LAUNCH_STEPS:
            last = [*ph.LAUNCH_STEPS[args.stop_after], *ph.SETTLE.get(args.stop_after, ())]
            stop = max(last, key=ids.index)
        elif args.stop_after in by:
            stop = args.stop_after
        else:
            raise Stop(f"--stop-after {args.stop_after}: neither a step nor a launch", "NEXT: use a step id or L1..L5", 2)
    elif args.revalidate or scope.checks_only:   # a checks-only re-run evaluates from collected evidence and goes no further
        stop = scope.run[-1]
    # the steps the run goes on to fresh (not done, not re-run, not after the stop): they are part of this run, so the checks they
    # settle are written as a normal run writes them (Defect A, 2026-12-03: S1-I.36 ran as a THEN step after a re-run of L3 and wrote
    # no check, because the scope filter counted only the re-run steps)
    scope.fresh = [x.id for x in steps if x.id not in scope.run and x.id not in s.state.d["done"]
                   and not (stop is not None and ids.index(x.id) > ids.index(stop))]
    first = min(ids.index(t) for t in scope.targets)
    for x in steps[:first]:   # what the re-run stands on: every earlier step it does not repeat finished with PASS
        if x.id in scope.run:
            continue
        rec = s.state.d["done"].get(x.id)
        if rec is None or rec.get("status") != "PASS":
            problems.append(f"{x.id} {x.title} is {'not done' if rec is None else rec.get('status')}: a re-run continues a run whose earlier steps "
                            "passed (`--resume` runs what never ran)")
    wanted: list[str] = []
    for sid in scope.run:
        for key in by[sid].inputs:
            if ph.ARTIFACTS[key][1] not in scope.run and key not in wanted:
                wanted.append(key)
    ok, bad = s.check_inputs(wanted, False)
    if adopt and not bad and not problems:   # a refused re-run changes nothing: hashes are adopted only once every input is fine
        ok, bad = s.check_inputs(wanted, True)
    problems += [f"input {b}" for b in bad]
    redone = [c for c in sorted(s.check_steps) if set(s.check_steps[c]) <= set(scope.run) | set(scope.fresh)]
    stale = {k: v for k, v in stale_verdicts(s.store, now, taken_with).items() if k not in redone}   # a check evaluated again is not carried
    kind = "REVALIDATE" if args.revalidate else "RERUN"
    say(f"{kind} (sitting 1): {len(scope.run)} step(s) run again, the earlier PASS verdicts and evidence stay as they are")
    say(f"  staged build now: {report.build_id(now)} ({len(now)} files)" + ("" if now else " (the plan names none)"))
    for x in steps:
        rec = s.state.d["done"].get(x.id)
        if x.id in scope.run:
            say(f"  RUN     {x.id} {x.title}  <- {scope.why[x.id]}" + ("  [risky: reconciled with the real state first]" if x.risky and x.reconcile else ""))
        elif rec is not None:
            then = (s.state.d["data"].get("build_sets") or {}).get(rec.get("build")) if rec.get("build") else taken_with
            lab = sorted({lb for c in x.settles for lb in chk.stale_labels(c, then, now)})
            tag = "" if not lab else ("  [old build: build not recorded]" if lab == ["?"] else f"  [old build: {', '.join(lab)}]")
            say(f"  CARRIED {x.id} {x.title}  ({rec['status']} {rec.get('at', '')}){tag}")
        elif stop is not None and ids.index(x.id) > ids.index(stop):
            say(f"  AFTER   {x.id} {x.title}  (not done; after --stop-after {stop})")
        else:
            say(f"  THEN    {x.id} {x.title}  (not done yet: the run goes on to it, as a resume does)")
    say("  inputs verified (made by earlier steps, never rebuilt): " + (", ".join(wanted) if wanted else "none"))
    for line in ok:
        say(f"    ok  {line}")
    for line in bad:
        say(f"    REFUSED  {line}")
    if stale:
        say(f"  {len(stale)} earlier PASS verdict(s) taken with an older build (kept, labelled, never current until re-run): "
            + "; ".join(f"{k} ({describe_stale(v)})" for k, v in stale.items()))
    else:
        say("  no earlier PASS verdict was taken with another build than the one staged now")
    keep = sorted(c for c in s.store.items if c not in redone)
    say(f"  checks evaluated again (a new attempt each, the old one stays): {', '.join(redone) or 'none'}")
    say(f"  verdicts carried unchanged: {', '.join(keep) or 'none'}")
    return scope, stop, problems


def begin_rerun(s: Session, scope, args, taken_with: dict[str, str] | None) -> None:
    """The changes a real re-run makes before its first step: the superseded steps' records move to `history`, a launch run again
    gets its next attempt (its logs, census files and saves then have their own names), a run from before builds were recorded
    gets the build it names, and the verdicts of this session are attempts of the build staged now."""
    st = s.state
    if taken_with is not None:
        if st.get("taken_with") not in (None, taken_with):
            raise Stop("--taken-with differs from the build recorded for this run earlier", "NEXT: the run's first build is kept; drop the option", 2)
        st.put("taken_with", taken_with)
        s.store.fill_unrecorded(taken_with, "build named with --taken-with, not recorded by the run")
    attempts = dict(st.get("attempts") or {})
    prev = (st.d.get("reruns") or [None])[-1]
    same_again = prev is not None and prev.get("kind") == ("revalidate" if args.revalidate else "rerun") and set(prev.get("steps", ())) == set(scope.run)
    for launch in scope.launches:
        if same_again and st.get(f"launch_epoch_{launch if attempts.get(launch, 1) <= 1 else launch + '-r' + str(attempts[launch])}") is not None:
            continue   # the same re-run again after it stopped: this launch's attempt was already made (and its game may be up); it is not a new attempt
        if any(i in st.d["done"] for i in ph.LAUNCH_STEPS[launch]):
            attempts[launch] = attempts.get(launch, 1) + 1
            for save, key in FP_KEYS.items():
                if ph.LAUNCH_OF.get(ph.ARTIFACTS[save][1]) == launch:
                    st.put(f"fp_{key}", None)    # the re-run saves again: the old save's fingerprint is not this game's
    st.put("attempts", attempts)
    note = ("revalidation" if args.revalidate else "re-run") + f" ({', '.join(scope.targets)})"
    moved = st.supersede(scope.run, note)
    st.d.setdefault("reruns", []).append({"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "steps": scope.run, "superseded": moved,
                                           "attempts": attempts, "kind": "revalidate" if args.revalidate else "rerun"})
    st.save()
    s.store.begin(s.builds(), rerun=True, note=note)
    s.build_id()
    s.rerun_steps = set(scope.run) | set(scope.fresh)


def rerun_dry_run(args, plan: dict, run_dir: pathlib.Path) -> int:
    """`--dry-run` of a re-run: reads the run folder's state and verdicts and the files the inputs are, writes nothing."""
    path = run_dir / "state-s1.json"
    state = State(path)
    if state.unreadable or not path.is_file():
        print(f"STOP: no readable state file {path}: a re-run continues an existing run folder", file=sys.stderr)
        return report.EXIT_STOP
    ne = NullEnv()
    try:
        ne.save_target = real_env(plan).save_target   # only to find where a save is; the game is never asked
    except Exception:  # noqa: BLE001 - without it a save input is reported as not found
        pass
    store = report.VerdictStore(run_dir / "verdicts-s1.json", run_dir / "verdicts-s1.md", chk.CHECK_TITLES)
    s = Session(plan, ne, state, store, ack_channel(run_dir, default_run_dir()), run_dir, print)
    steps = ph.sitting1(s)
    s.set_steps(steps)
    print(f"DRY RUN of a re-run of sitting 1 on {run_dir}: nothing is run, written, installed, swapped or launched; the files named are only read")
    try:
        taken = read_builds_file(args.taken_with) if args.taken_with else state.get("taken_with")
        scope, stop, problems = rerun_prepare(s, steps, args, taken, print, adopt=False)
    except Stop as exc:
        print(f"STOP: {exc.message}\n{exc.next_line}", file=sys.stderr)
        return exc.code
    print("  after the re-run steps the run continues with the steps above marked THEN" + (f", and ends after {stop}" if stop else " (L4, L5, the end phase)"))
    if problems:
        print("WOULD REFUSE:")
        for p in problems:
            print(f"  - {p}")
        return report.EXIT_STOP
    print("READY: nothing would be refused")
    return 0


def main(argv: list[str] | None = None, env=None, sleep: Callable[[float], None] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "ack":
        return ack_main(argv[1:], default_run_dir())
    if argv and argv[0] == "first-launch":
        return first_launch(argv[1:], env)
    if argv and argv[0] == "latitude":
        argv = argv[1:]
    args = build_parser().parse_args(argv)
    try:
        plan = load_plan(args.plan, args.sitting)
    except Stop as exc:
        print(f"STOP: {exc.message}\n{exc.next_line}", file=sys.stderr)
        return exc.code
    if args.check_plan:
        rc = check_plan(plan, args.sitting)
        print("READY: the plan is complete and every check passed" if rc == 0 else "NOT READY: fix the FAIL lines above")
        return rc
    run_dir = args.run_dir or default_run_dir()
    rerun_mode = bool(args.rerun or args.rerun_launch or args.revalidate)
    if (args.only or args.stop_after or args.taken_with) and not rerun_mode:
        print("STOP: --only, --stop-after and --taken-with belong to a re-run (--rerun, --rerun-launch, --revalidate)", file=sys.stderr)
        return 2
    if rerun_mode:
        bad = ("--rerun, --rerun-launch and --revalidate are alternatives: name one" if sum(map(bool, (args.rerun, args.rerun_launch, args.revalidate))) > 1
               else "a re-run is for sitting 1 (sitting 2 declares no prerequisites yet)" if args.sitting != 1
               else "a re-run cannot be combined with --restore, --phase or --from" if (args.restore or args.phase or args.from_step) else "")
        if bad:
            print(f"STOP: {bad}", file=sys.stderr)
            return 2
        if args.dry_run:
            return rerun_dry_run(args, plan, run_dir)
    if args.dry_run and args.resume:
        # a resume's dry run: the state file and `civ4-test status` are READ (nothing is written, launched, installed or swapped), so each
        # step shows what a real `--resume` would do with it: skip it, reconcile it, or launch it again
        dstate = State(run_dir / f"state-s{args.sitting}.json")
        if dstate.unreadable:
            print(f"STOP: the state file {dstate.path} exists but cannot be read", file=sys.stderr)
            return report.EXIT_STOP
        try:
            denv = env or real_env(plan, run_dir)
        except Exception as exc:  # noqa: BLE001 - a dry run never fails for a missing game setup: the game state then reads as unknown
            print(f"(the game setup could not be resolved: {exc}; the game state reads as unknown, so no step shows RE-LAUNCH)")
            denv = NullEnv()
        s = Session(plan, denv, dstate, report.VerdictStore(run_dir / "dry.json", run_dir / "dry.md"), ack_channel(run_dir, default_run_dir()), run_dir, print)
        steps = ph.sitting1(s) if args.sitting == 1 else ph.sitting2(s)
        print(f"DRY RUN of sitting {args.sitting} --resume: the state file and `civ4-test status` are read; no command that changes anything runs")
        try:
            st = s.status()
            print(f"STATE NOW: game running={st.game_running}, run lock={st.run_lock}, swap outstanding={st.swap_outstanding}"
                  + (f" ({st.swap_state})" if st.swap_state else ""))
        except Exception as exc:  # noqa: BLE001
            print(f"STATE NOW: unreadable ({str(exc)[:120]})")
        return Runner(steps, dstate, s, print, dry_run=True, phases=set(args.phase) if args.phase else None, start_at=args.from_step).run()
    if args.dry_run:
        s = Session(plan, NullEnv(), State(None), report.VerdictStore(run_dir / "dry.json", run_dir / "dry.md"), ack_channel(run_dir, default_run_dir()), run_dir, print)
        steps = ph.sitting1(s) if args.sitting == 1 else ph.sitting2(s)
        print(f"DRY RUN of sitting {args.sitting}: no command runs, nothing is read or written, the game and its folder are not touched")
        return Runner(steps, State(None), s, print, dry_run=True, phases=set(args.phase) if args.phase else None, start_at=args.from_step).run()
    env = env or real_env(plan, run_dir)
    run_dir.mkdir(parents=True, exist_ok=True)
    logf = run_dir / "session.log"

    def say(text: str) -> None:
        env.say(text)
        with open(logf, "a", encoding="utf-8") as fh:
            fh.write(f"{time.strftime('%H:%M:%S')} {text}\n")
    state = State(run_dir / f"state-s{args.sitting}.json")
    if state.unreadable and args.restore:
        say(f"the state file {state.path} cannot be read: the restore does not need it and leaves it as it is (no state is written)")
        state = State(None)
    elif state.unreadable:
        say(f"STOP: the state file {state.path} exists but cannot be read; a run never starts over from a state it cannot read")
        say("NEXT: look at the file; if it is lost, `civ4-test session latitude ... --restore` (it needs no state), then move the file aside")
        return report.EXIT_STOP
    if rerun_mode and not (state.path and state.path.is_file()):
        say(f"STOP: no state file {state.path}: a re-run continues an existing run folder (name it with --run-dir)")
        return report.EXIT_STOP
    if args.resume and not args.restore and not (state.path and state.path.is_file()):
        say(f"STOP: nothing to resume: no state file {state.path} (a resume continues an existing run folder: name it with --run-dir)")
        return report.EXIT_STOP
    if not args.resume and not args.restore and not rerun_mode and (state.d["done"] or state.pending):
        say("STOP: a state file of an earlier run exists; run with --resume to continue it, or move run/state-s*.json aside")
        say("NEXT: civ4-test session latitude ... --resume")
        return report.EXIT_STOP
    ack = ack_channel(run_dir, default_run_dir(), live=True)
    ack.run_id = run_dir.name
    if args.resume or args.restore or rerun_mode:
        ack.offset = ack.path.stat().st_size if ack.path.is_file() else 0
    store = report.VerdictStore(run_dir / f"verdicts-s{args.sitting}.json", run_dir / f"verdicts-s{args.sitting}.md", chk.CHECK_TITLES)
    if store.preserved is not None:
        say(f"WARNING: the verdicts file {store.json_path.name} could not be read; its bytes are kept as {store.preserved.name} "
            "and this run's verdicts start empty (look at the copy before relying on the new file)")
    sig = {"stop": False}
    if sleep is not None:
        env.sleep = sleep
    s = Session(plan, env, state, store, ack, run_dir, say, poll=args.poll, interrupted=lambda: sig["stop"])
    steps = ph.sitting1(s) if args.sitting == 1 else ph.sitting2(s)
    s.set_steps(steps)
    phases = set(args.phase) if args.phase else None
    rerun_ids: set[str] | None = None
    stop_after: str | None = None
    try:
        pre = (rr.plan_scope(steps, ph.SETTLE, tuple(args.revalidate or args.rerun or ()), args.rerun_launch or "", tuple(args.only or ()))
               if rerun_mode else None)
        if not args.restore and not (pre is not None and pre.checks_only):
            # A run whose AgentRepl write mode is off stops here, before anything is installed, swapped or launched (the owner's switch)
            off = gstatus.write_mode_off_text(s.status().enable_write)
            if off:
                raise Stop(off, "NEXT: the owner runs `civ4-test repl on --write`; then run the same command again (nothing was "
                           "installed, swapped or launched)")
        if rerun_mode:
            # a checks-only re-run (every step a pure check over collected evidence) needs a machine at rest: no game, no swap, no
            # ledger. It is refused otherwise, before anything is read or changed, and it launches, installs and swaps nothing.
            assert pre is not None
            if pre.checks_only:
                st0 = s.status()
                busy = [x for x, bad in (("a game is running", st0.game_running), ("a swap is outstanding", st0.swap_outstanding),
                                         (f"a profile run holds the run lock ({st0.run_lock})", st0.run_lock not in ("none", "", None))) if bad]
                if busy:
                    raise Stop("a checks-only re-run (" + ", ".join(pre.run) + ") is refused: " + "; ".join(busy) + ". It stands on collected logs and "
                               "censuses only and wants no game and no swap; nothing was changed",
                               "NEXT: `civ4-test status`; finish or undo what it shows (`--restore` for a swap), then run the same command again")
                say(f"CHECKS ONLY ({', '.join(pre.run)}): no game, no swap (status read); nothing is launched, installed or swapped")
            # plan first (read-only; an input from before hashes were kept is adopted by its hash now), refuse before anything changes
            taken = read_builds_file(args.taken_with) if args.taken_with else state.get("taken_with")
            scope, stop_after, problems = rerun_prepare(s, steps, args, taken, say, adopt=True)
            if problems:
                raise Stop("the re-run is refused, nothing was changed:\n  - " + "\n  - ".join(problems),
                           "NEXT: fix what is named above (an input that changed means the earlier step must run again: name it with --rerun); then run the same command again")
            begin_rerun(s, scope, args, taken)
            steps = ph.sitting1(s)   # again: a re-run's saves and census files have new names, and the steps' texts name them
            s.set_steps(steps)
            rerun_ids = set(scope.run)
        checks_only = rerun_mode and scope.checks_only
        if args.resume or args.restore or rerun_mode:
            st = s.status()
            say(f"RESUME CHECK: game running={st.game_running}, run lock={st.run_lock}, "
                f"swap outstanding={st.swap_outstanding}, ENABLE={st.enable}, ENABLE_WRITE={st.enable_write}")
            if st.game_running:
                say("the game runs: steps in flight are reconciled; no launch is repeated")
                if s.restore_launch_epoch() is not None:
                    say("the game's launch time is read back from the state file (its loader log and PythonDbg.log are this launch's evidence)")
            if not args.restore and not checks_only:   # a checks-only re-run never asks the console
                s.ensure_switch()
        if args.restore:
            st = s.status()
            if st.swap_outstanding or s.run_started():
                s.live.show("restore", "confirm the restore (swap-back, then `civ4-test profile restore`) with `@ACK@ ok`; nothing runs until then",
                            accepts_ack=True)
                got = None
                while got is None:   # printed again every 60 s until answered
                    got = ack.wait(env.sleep, lambda: sig["stop"], poll=args.poll, max_polls=max(1, int(REPRINT_EVERY / max(args.poll, 0.1))))
                    if got is None:
                        if sig["stop"]:
                            return report.EXIT_INTERRUPTED
                        s.live.reprint()
                s.live.confirm()
            phases = {"J"} if args.sitting == 1 else {"G"}
        rc = Runner(steps, state, s, say, phases=phases, start_at=args.from_step, rerun_ids=rerun_ids, stop_after=stop_after).run()
        if rerun_mode:
            late = s.stale_now()
            if late:
                say("carried from an older build (labelled in verdicts-s1.md, not current until re-run): "
                    + "; ".join(f"{k} ({describe_stale(v)})" for k, v in late.items()))
    except Stop as exc:
        say(f"STOP: {exc.message}")
        say(exc.next_line or s.next_hint())
        try:
            if s.status().swap_outstanding:
                say("NOTE: a mod-DLL swap is outstanding; undo it with `civ4-test session latitude ... --restore` (the operator confirms) once the game is closed")
        except Stop:
            pass
        return exc.code
    except KeyboardInterrupt:
        say("interrupted; the game was not touched. NEXT: --resume"
            + (f"; or end the run and its test profile {recovery.steps(run_dir)}" if s.run_started() else ""))
        return report.EXIT_INTERRUPTED
    finally:
        ack.clear()   # no block is open once the run ends: `session ack` must not answer from a state that is over
    failed = helper_failures(state)
    if failed:   # a launch whose helper failed and which did not run again since: the steps may all have passed, the session has not
        say(f"FAIL: launch_hold did not end as it must for {failed}; see launch_hold.log in the run folder")
        rc = rc or 1
    if stop_after is not None:   # a re-run that ends early: the verdicts it wrote decide (1 a FAIL, else 0); the whole run's exit is for the end
        return rc or (1 if any(s.store.status_of(c) == report.V_FAIL for c in s.store.touched) else 0)
    if phases is not None and not (args.sitting == 1 and "J" in phases) and not (args.sitting == 2 and "G" in phases):
        return rc
    return rc or store.exit_code(S1_CHECKS if args.sitting == 1 else S2_CHECKS, AGREED_GAPS if args.sitting == 1 else ())


def first_launch(argv: list[str], env=None) -> int:
    """`civ4-test session first-launch`: you start the game and a game; wait until the console answers and say what it sees."""
    ap = argparse.ArgumentParser(prog="civ4-test session first-launch", description="Wait until the game's AgentRepl console answers from a "
                                 "loaded game, then print the map, the turn and the map script it sees.")
    ap.add_argument("--timeout", type=float, default=1800.0)
    ap.add_argument("--poll", type=float, default=3.0)
    args = ap.parse_args(argv)
    if env is None:
        env = real_env({"work": "."})
    flow = Flow(env, ack_channel(None, default_run_dir()), env.say, poll=args.poll)
    try:
        o = flow.wait_console("the game you started", args.timeout)
    except Stop as exc:
        print(f"STOP: {exc.message}\n{exc.next_line}", file=sys.stderr)
        return exc.code
    except own_game.NotOwnGame as exc:   # a harness run holds the lock, and this is not its game
        print(f"STOP: {exc}", file=sys.stderr)
        return exc.code
    if o is None:
        print("the console did not answer in time", file=sys.stderr)
        return 3
    print(f"console ready: map {o.w}x{o.h}, turn {o.turn}, script {o.script}, active player {o.active}")
    return 0


if __name__ == "__main__":
    with signal_hold.unwind():   # a SIGTERM or a hangup ends the session like Ctrl-C: with the state kept and the next command named
        sys.exit(main())

"""``civ4-test fix001 provoke --run-dir D --what light|rebuild``: FIX-001 ledger row 15's direct terrain fill, with no operator and no
Ctrl+D (owner decision 2026-12-14: the call lives in the automation module, commands ``fill-light`` and ``fill-rebuild``).

1. **Gates.** The run's own game (``map_shot.run_game_ident``: the run lock holds this run's id, and the one running game is the pid and
   start time ``run-game.json`` recorded; exit 4 otherwise); AgentRepl on with write mode (exit 12 otherwise: the owner runs
   ``civ4-test repl on --write``); ``context: game`` (exit 4 otherwise); and no ``menu``, ``load-quick`` or ``quit`` command in the log
   without a result yet (a state change is under way: exit 4, nothing staged). The fill is staged alone, never with such a command.
2. **Stage.** The end of the newest loader session log is marked, then one ``#@ write`` request ``automationStage("fill-light")`` (or
   ``fill-rebuild``) is sent (``automation_log.stage``).
3. **The module's answer** (``automation_log.wait_answer``): ``automation: accepted command=fill-... seq=<n>`` and the result line with that
   seq. ``result=called`` goes on; a refusal maps to an exit code by its word (``automation_log.word_category``): the game state
   (``gate-kind``, ``not-in-game``, ``no-create-fill``, ``nested``) 4, the routine not located (``window-missing`` and the rest) or an
   interface check 14, any other word 1 (quoted, so a word the module adds is seen). No answer in ``--timeout``: 6.
4. **The fill.** A fill trace line with ``in-create=0`` after the command's ``accepted`` line (matched by name and seq) and before the next
   command's ``accepted`` line. The module calls the routine synchronously, so the fill is logged BEFORE the ``result=called`` line (seen
   live); a fill of an earlier command precedes the accepted line and is never credited (the minimap TEST build's fill trace; a release
   build logs none, which is exit 3, not exercised).
5. **The checks** on a snapshot of the whole log copied into ``--out-dir`` (default ``<run>/provoke``): ``session_checks`` ``trace-shade``
   over the whole snapshot and ``trace-direct`` over the command's slice (accepted line to the next command); both are written with the module's lines into
   ``provoke-<what>-<stamp>.json``.

Exit: 0 both checks pass, 1 a check fails (or an unknown word), 3 called but no direct fill logged, 4 refused (no go-ahead, not in game, the
module's state refusal), 5 file error, 6 no answer from the module, 12 the console not ready, 14 the routine not located or an interface
check failed. Never signals or kills anything. Standard library only.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import shutil
import sys
import time

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))  # python3 -I does not add the script folder: the harness folder
sys.path.insert(0, str(HERE))
import automation_log as AL  # noqa: E402
import config  # noqa: E402
import session_checks as sc  # noqa: E402
from common import EXIT_IO, HarnessError  # noqa: E402
from config import ConfigError  # noqa: E402

EXIT_OK, EXIT_FAILED, EXIT_USAGE, EXIT_NOT_EXERCISED, EXIT_REFUSED, EXIT_TIMEOUT, EXIT_REPL, EXIT_NOT_LOCATED = 0, 1, 2, 3, 4, 6, 12, 14
CATEGORY_EXIT = {"state": EXIT_REFUSED, "location": EXIT_NOT_LOCATED, "interface": EXIT_NOT_LOCATED, "code": EXIT_FAILED,
                 "unknown": EXIT_FAILED}


class Env:
    """What provoke talks to; tests pass a fake with the same methods."""

    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args

    def go_ahead(self, run_dir: pathlib.Path) -> dict:
        import map_shot  # noqa: PLC0415

        try:
            return map_shot.run_game_ident(run_dir)
        except map_shot.ShotStop as exc:
            raise HarnessError(str(exc), exc.code) from None

    def game_dir(self, run_dir: pathlib.Path) -> pathlib.Path:
        import profile_run  # noqa: PLC0415

        return profile_run.Run.load(run_dir).target.game_dir

    def repl(self):
        import repl_client  # noqa: PLC0415

        return repl_client.make_repl(self.args)

    def tail(self, game_dir: pathlib.Path) -> AL.LogTail:
        return AL.LogTail(game_dir)

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)

    def clock(self) -> float:
        return time.monotonic()


def gates(repl) -> dict[str, str]:
    """Write mode on and a loaded game; raises HarnessError (12 or 4). Sends nothing."""
    rc, fields = repl.status_fields()
    if fields.get("ENABLE") != "present":
        raise HarnessError("AgentRepl is switched off (no ENABLE): the owner runs `civ4-test repl on --write`; nothing was staged", EXIT_REPL)
    if fields.get("ENABLE_WRITE") != "present" or fields.get("write_enabled", "true") != "true":
        raise HarnessError("AgentRepl WRITE MODE IS OFF, and staging a command needs it. The owner turns it on (it needs a terminal): "
                           "`civ4-test repl on --write`. Nothing was staged", EXIT_REPL)
    if rc != 0:
        raise HarnessError(f"the console is not ready (status exit {rc}: the heartbeat is stale); nothing was staged", EXIT_REPL)
    if fields.get("context") != "game":
        raise HarnessError(f"the console context is {fields.get('context')!r}, not a loaded game: a terrain fill is provoked only in a game; "
                           "nothing was staged", EXIT_REFUSED)
    return fields


def wait_fill(env, tail: AL.LogTail, name: str, seq: int, timeout: float, poll: float) -> tuple[list[dict[str, str]], str]:
    """(direct fills of the command `name` `seq`, everything since the mark) once one is logged, or at the timeout. The fill is logged
    between the command's `accepted` line and its result line (the module calls the routine synchronously), so the anchor is the accepted
    line and the seq, never the result line."""
    deadline = env.clock() + timeout
    while True:
        text = tail.since_mark()
        found = sc.direct_fills_of_command(text, name, seq)
        if found or env.clock() >= deadline:
            return found, text
        env.sleep(poll)


def run(args: argparse.Namespace, env=None) -> int:
    env = env or Env(args)
    name = AL.FILL_COMMANDS[args.what]
    run_dir = pathlib.Path(args.run_dir).resolve()
    if args.out_dir:   # the output goes outside every repository, and a refusal comes before anything is staged
        import capture  # noqa: PLC0415

        why = capture.outside_every_repo(pathlib.Path(args.out_dir))
        if why:
            raise HarnessError(why, EXIT_REFUSED)
    ident = env.go_ahead(run_dir)
    repl = env.repl()
    gates(repl)
    tail = env.tail(env.game_dir(run_dir))
    pending = AL.pending_transition(tail.whole())   # a fill goes only to a confirmed loaded game, never behind a menu, load or quit
    if pending:
        raise HarnessError(f"the automation module has a `{pending}` command with no result yet: the game is changing state, and a terrain "
                           "fill is handed over only to a loaded game; wait for it to settle (context `game`) and run again. Nothing was staged",
                           EXIT_REFUSED)
    if tail.mark() is None:
        raise HarnessError(f"no loader session log in {tail.game_dir / 'civ4ml'}: the module's answer could not be read; nothing was staged", EXIT_IO)
    seq = AL.stage(repl, name, timeout=args.repl_timeout)
    print(f"provoke: {name} staged (AgentRepl seq {seq}); reading {tail.path}")
    answer = AL.wait_answer(tail, name, args.timeout, poll=args.poll, sleep=env.sleep, clock=env.clock)
    verdict: dict = {"schema": "civ4-fix001-provoke", "version": 1, "what": args.what, "command": name, "agentrepl_seq": seq,
                     "game": {"pid": ident.get("pid"), "pid_start": ident.get("pid_start")}, "log": str(tail.path),
                     "module": {"seq": answer.seq, "accepted": answer.accepted, "word": answer.word, "lines": answer.lines}}
    out_dir = pathlib.Path(args.out_dir) if args.out_dir else run_dir / "provoke"
    stamp = time.strftime("%Y%m%d-%H%M%S")
    if not answer.done:
        verdict["outcome"] = "no-answer"
        code = EXIT_TIMEOUT
        print(f"provoke: the module did not answer {name} in {args.timeout:.0f} s (lines so far: {answer.lines or 'none'}); is the automation "
              "module in the run's profile and the game's pump running?", file=sys.stderr)
    elif answer.word != AL.CALLED:
        verdict["outcome"] = f"refused:{answer.category}"
        code = CATEGORY_EXIT[answer.category]
        print(f"provoke: the module refused {name}: {answer.lines[-1]}", file=sys.stderr)
    else:
        marker = answer.lines[-1]
        print(f"provoke: the module called it: {marker}")
        fills, since = wait_fill(env, tail, name, answer.seq, args.fill_timeout, args.poll)
        out_dir.mkdir(parents=True, exist_ok=True)
        snap = out_dir / f"provoke-{args.what}-{stamp}.log"
        with open(tail.path, "rb") as src, open(snap, "xb") as dst:
            shutil.copyfileobj(src, dst)
        verdict["snapshot"] = str(snap)
        if not fills:
            verdict["outcome"] = "no-direct-fill"
            code = EXIT_NOT_EXERCISED
            print(f"provoke: no fill with in-create=0 was logged within {args.fill_timeout:.0f} s after the call (the fill trace is the minimap "
                  "TEST build's: is the run's profile on `stage-test`?)", file=sys.stderr)
        else:
            text = snap.read_text(errors="replace")
            shade = sc.trace_shade_check(text)
            direct = sc.trace_direct_check(sc.command_slice(since, name, answer.seq) or "")
            verdict["fill"] = fills[0]
            verdict["checks"] = {"trace-shade": {"code": shade[0], "why": shade[1]}, "trace-direct": {"code": direct[0], "why": direct[1]}}
            ok = shade[0] == sc.PASS and direct[0] == sc.PASS
            verdict["outcome"] = "pass" if ok else "fail"
            code = EXIT_OK if ok else EXIT_FAILED
            for label, (c, why) in (("trace-shade", shade), ("trace-direct", direct)):
                print(f"provoke: {label}: " + ("PASS" if c == sc.PASS else "FAIL" if c == sc.FAIL else "NOT EXERCISED") + f": {why}")
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"provoke-{args.what}-{stamp}.json"
    with open(path, "x", encoding="utf-8") as fh:
        fh.write(json.dumps(verdict, indent=2, sort_keys=True) + "\n")
    print(f"provoke: {verdict['outcome']} -> {path}")
    return code


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="civ4-test fix001 provoke", description=__doc__.split("\n\n")[0])
    p.add_argument("--run-dir", required=True, help="the profile run whose game is loaded (its run lock and run-game.json)")
    p.add_argument("--what", required=True, choices=sorted(AL.FILL_COMMANDS), help="light: fill-light (one direct fill); rebuild: fill-rebuild "
                                                                                    "(a terrain rebuild, then one direct fill)")
    p.add_argument("--out-dir", help="where the log snapshot and the verdict go (default <run>/provoke)")
    p.add_argument("--timeout", type=float, default=60.0, help="seconds for the module's answer (default 60)")
    p.add_argument("--fill-timeout", type=float, default=120.0, help="seconds for the direct fill line after the call (default 120)")
    p.add_argument("--poll", type=float, default=0.5, help="seconds between log reads (default 0.5)")
    p.add_argument("--repl-timeout", type=float, default=30.0, help="seconds for the staging request (default 30)")
    p.add_argument("--debug-tools", default=None, help=f"the civ4-debug-tools checkout (default: {config.ENV_DEBUG_TOOLS} or [paths] debug_tools)")
    p.add_argument("--mod-root", help=f"the installed mod (default: {config.ENV_MOD_ROOT} or [paths] mod_root)")
    return p


def main(argv: list[str] | None = None, env=None) -> int:
    try:
        return run(build_parser().parse_args(argv), env)
    except AL.AutomationError as exc:
        print(f"provoke: {exc}", file=sys.stderr)
        return exc.code
    except (HarnessError, ConfigError) as exc:
        print(f"provoke: {exc}", file=sys.stderr)
        return exc.code
    except OSError as exc:
        print(f"provoke: a file operation failed: {exc}", file=sys.stderr)
        return EXIT_IO


if __name__ == "__main__":
    raise SystemExit(main())

"""``civ4-test auto status|menu|quit|load --run-dir DIR [SAVE]``: the automation module and the console load, one command each.

``status``  (read only, never needs write mode) AgentRepl's status of the run's game: context, ``game_epoch``, ``game_fp``, the last
            ``auto_taken`` receipt, the process's taint record (AUT-002 Decision 6), and the module's last command lines from the loader log.
            It stages nothing. Exit 0 the console answered, 12 it did not.
``menu``    stage the module's ``menu`` over channel P (one ``#@ write`` request ``automationStage('menu')``, ``automation_log.stage``), wait
            for AgentRepl's ``auto_taken: <seq> menu`` receipt in the status and for the module's ``accepted command=menu`` and result
            lines in the loader log (matched by order: the module's ``seq`` is its own counter, not AgentRepl's, so the counts are
            compared instead), then for ``context: menu``. Not sent at the menu (AUT-002 Decision 6: the harness does not send it there).
``quit``    the module's ``quit`` through ``hung_quit.quit_game`` and nothing else: this command has no way to signal a process; only that
            module's bounded ladder (CEF-005 item 15) ever does, after a requested quit failed to complete.
``load``    ``auto load --run-dir DIR SAVE --expect MAPDUMP.json``: the console route of AUT-002 Decision 2 (``console_load``): ONE fixed
            ``#@ write`` request that refuses ``not-in-game``, ``gate-kind`` and ``not-run-save`` before it calls
            ``CyInterface().exitingToMainMenu(<path>, False)``, then the load verdict (``await_load``, ``waits.CONSOLE_LOAD_VERDICT``, 30 s) against a map dump of the save.
            ``called`` and ``auto_taken`` are never the result. There is NO ``load`` over channel P: this command never calls
            ``automationStage('load')`` (AgentRepl refuses it; code 3 is retired). It sets no ``SAVES_DIR`` or ``ALTROOT``.

Every command that stages anything (``menu``, ``quit``, ``load``) refuses first, with the reason word ``write-mode-off``, when AgentRepl's
``ENABLE_WRITE`` is absent. The word is reported and nothing is created: write mode is the owner's switch (``civ4-test repl on --write``),
and no command here, no start of a run and no module turns it on. The game must be the run's own (the run lock and the pid in
``run-game.json``, ``map_shot.run_game_ident``), as for ``fix001 provoke``.

Exit codes: 0 done (menu: ``called`` and the context reached ``menu``; quit: the game ended; load: ``loaded``); 1 failed (a result word that
is not ``called``, a count that disagrees, ``unknown-reply``; quit: a hung quit, meaning the ladder ran, whether it ended the game or
refused or lost to it, after the OPERATOR Exit Game block where the game might still be up, never a relaunch); 2 usage; 4 refused (no go-ahead, the template's
``not-in-game``, ``gate-kind`` or ``not-run-save``, a tainted process, the module's state refusal; quit: the module is absent or refused, no ladder ran, and the operator must exit the game: the block is shown and waited on for ``--exit-timeout`` seconds, default 900); 5 a file
could not be read or written; 6 no answer from the module; 12 the console is not ready, write mode is off (``write-mode-off``) or AgentRepl is
too old; 14 the module could not locate its routine; 21 ``wrong-game``; 22 ``not-loaded``; 23 ``unverified`` (these three are ``await-load``'s;
the loader's map-event line and the module's map line are each a load witness, and two that disagree make the verdict ``unverified``); 24
``no-witness`` (``load`` only, refused before anything is sent: neither the loader's ``phase=map-watch interposing`` nor the module's map watch
is on in the newest loader log, so a same-turn reload could not be seen; nothing is waited for).
Standard library only.
"""

from __future__ import annotations

import argparse
import pathlib
import re
import sys
import time

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))  # python3 -I does not add the script folder
import automation_log as AL  # noqa: E402
import common  # noqa: E402
import config  # noqa: E402
import console_load as CL  # noqa: E402
import load_witness as LW  # noqa: E402
import own_game  # noqa: E402
import waits  # noqa: E402
import map_dump as md  # noqa: E402
import row_census as rc  # noqa: E402
from common import EXIT_IO, HarnessError  # noqa: E402
from config import ConfigError  # noqa: E402

EXIT_OK, EXIT_FAILED, EXIT_USAGE, EXIT_REFUSED, EXIT_TIMEOUT, EXIT_REPL, EXIT_NOT_LOCATED = 0, 1, 2, 4, 6, 12, 14
NO_WITNESS = LW.NO_WITNESS
EXIT_NO_WITNESS = LW.EXIT_NO_WITNESS  # `auto load` refused up front: neither the loader's map watch nor the automation module's watch is armed
CATEGORY_EXIT = {"state": EXIT_REFUSED, "location": EXIT_NOT_LOCATED, "interface": EXIT_NOT_LOCATED, "code": EXIT_FAILED,
                 "python": EXIT_FAILED, "unknown": EXIT_FAILED}
REFUSAL_EXIT = {CL.NOT_IN_GAME: EXIT_REFUSED, CL.GATE_KIND: EXIT_REFUSED, CL.NOT_RUN_SAVE: EXIT_REFUSED, CL.TAINTED: EXIT_REFUSED,
                CL.WRITE_OFF: EXIT_REPL, CL.NO_ANSWER: EXIT_REPL, CL.OLD_AGENTREPL: EXIT_REPL, CL.UNKNOWN_REPLY: EXIT_FAILED}
SUBCOMMANDS = ("status", "menu", "quit", "load")
RECEIPT = re.compile(r"^(\d+) (\S+)$")


class Env:
    """What the commands talk to; a test passes a fake with the same methods."""

    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args

    def go_ahead(self, run_dir: pathlib.Path) -> dict:
        import map_shot  # noqa: PLC0415

        try:
            return map_shot.run_game_ident(run_dir)
        except map_shot.ShotStop as exc:
            raise HarnessError(str(exc), exc.code) from None

    def run(self, run_dir: pathlib.Path):
        import profile_run  # noqa: PLC0415

        try:
            return profile_run.Run.load(run_dir)
        except profile_run.RunError as exc:
            raise HarnessError(str(exc), exc.code) from None

    def repl(self):
        import repl_client  # noqa: PLC0415

        return repl_client.make_repl(self.args)

    def tail(self, game_dir: pathlib.Path) -> AL.LogTail:
        return AL.LogTail(game_dir)

    def witness(self, game_dir: pathlib.Path):
        import load_witness  # noqa: PLC0415

        return load_witness.LoadWitness(game_dir)

    def profile(self) -> pathlib.Path:
        import quick_slot  # noqa: PLC0415

        try:
            return quick_slot.resolve_profile(self.args.profile_dir)
        except quick_slot.QuickError as exc:
            raise HarnessError(str(exc), exc.code) from None

    def work(self) -> pathlib.Path:
        return config.work_dir(self.args.work_dir)

    def to_windows(self, run) -> object:
        """host path -> the game's path (``C:\\`` inside the run's prefix), None for a save anywhere else: ``auto load`` loads only a save of
        the run's own profile folder, and the game's container does not share the output root."""
        import launch as L  # noqa: PLC0415

        compat = None
        if run.prefix:
            prefix = pathlib.Path(run.prefix)
            compat = prefix.parent if prefix.name == "pfx" else prefix

        def convert(path: pathlib.Path) -> str | None:
            return L.windows_path_for_game(path, compat or pathlib.Path("/nonexistent-prefix"), [])

        return convert

    def dump(self, repl):
        a = self.args

        def take() -> dict:
            doc, _timings = md.take_dump(repl, label="auto-load", seed=None, timeout=a.dump_timeout, budget=a.budget, rows_per_request=a.rows_per_request)
            return doc

        return take

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)

    def clock(self) -> float:
        return time.monotonic()


def parse_receipt(fields: dict[str, str]) -> tuple[int, str] | None:
    """AgentRepl's ``auto_taken: <seq> <command>`` as (seq, command), None when the status has none."""
    m = RECEIPT.match(fields.get("auto_taken", "").strip())
    return (int(m.group(1)), m.group(2)) if m else None


def accepted_count(text: str, name: str) -> int:
    """How many ``accepted command=<name>`` lines the loader log text holds."""
    n = 0
    for raw in text.splitlines():
        cl = AL.parse_command_line(raw)
        if cl is not None and cl.name == name and cl.accepted:
            n += 1
    return n


def write_gate(repl, what: str) -> dict[str, str]:
    """AgentRepl's status fields when it can take a write request; else HarnessError with the reason word (exit 12). Sends nothing and
    never creates ENABLE or ENABLE_WRITE."""
    rc_, fields = repl.status_fields()
    problem = CL.write_mode_problem(fields) if fields else None
    if problem:
        raise HarnessError(f"{CL.WRITE_OFF}: {problem}; `auto {what}` staged nothing", EXIT_REPL)
    if rc_ != 0 or not fields:
        raise HarnessError(f"{CL.NO_ANSWER}: AgentRepl's status is stale or missing (exit {rc_}); `auto {what}` staged nothing", EXIT_REPL)
    return fields


# ------------------------------------------------------------------------------------------------ status

def cmd_status(args: argparse.Namespace, env) -> int:
    run_dir = pathlib.Path(args.run_dir).resolve()
    repl = env.repl()
    rc_, fields = repl.status_fields()
    if rc_ != 0 or not fields:
        print(f"auto: {CL.NO_ANSWER}: AgentRepl's status is stale, missing or the console is off (exit {rc_})", file=sys.stderr)
        return EXIT_REPL
    for key in ("session", "context", "game_epoch", "game_fp", "enabled", "write_enabled", "auto_taken"):
        print(f"auto: {key}: {fields.get(key, '-')}")
    import run_record  # noqa: PLC0415

    try:
        taint = run_record.read_taint(run_dir, fields.get("session"))
    except run_record.RunRecordError as exc:
        print(f"auto: taint: UNREADABLE ({exc})")
        return EXIT_FAILED
    print("auto: taint: " + ("none" if taint is None else f"TAINTED ({taint['reason']})"))
    try:
        tail = env.tail(env.run(run_dir).target.game_dir)
        lines = [ln for ln in tail.whole().splitlines() if AL.parse_command_line(ln) is not None][-6:]
    except HarnessError:
        lines = []
    for ln in lines:
        print("auto: module: " + ln.strip())
    return EXIT_OK


# ------------------------------------------------------------------------------------------------ menu and quit

def cmd_menu(args: argparse.Namespace, env) -> int:
    run_dir = pathlib.Path(args.run_dir).resolve()
    env.go_ahead(run_dir)
    repl = env.repl()
    fields = write_gate(repl, "menu")
    if fields.get("context") != "game":
        print(f"auto: menu: {CL.NOT_IN_GAME}: the console context is {fields.get('context')!r}, not 'game'; nothing was staged (the harness sends `menu` only "
              "in a game: not at the main menu, in WorldBuilder or when the context is unknown, AUT-002 Decision 6)", file=sys.stderr)
        return EXIT_REFUSED
    tail = env.tail(env.run(run_dir).target.game_dir)
    if tail.mark() is None:
        raise HarnessError(f"no loader session log in {tail.game_dir / 'civ4ml'}: the module's answer could not be read; nothing was staged", EXIT_IO)
    seq = AL.stage(repl, "menu", timeout=args.repl_timeout)
    print(f"auto: menu staged (AgentRepl seq {seq}); reading {tail.path}")
    deadline = env.clock() + args.timeout
    taken = None
    while True:
        _rc, now = repl.status_fields()
        got = parse_receipt(now)
        if got == (seq, "menu"):
            taken = got
            break
        if env.clock() >= deadline:
            break
        env.sleep(args.poll)
    if taken is None:
        print(f"auto: AgentRepl's receipt `auto_taken: {seq} menu` did not appear in {args.timeout:.0f} s (last: {now.get('auto_taken', 'none')}); "
              "the module's pump is not taking commands (is it installed, enabled and the game's pump running?)", file=sys.stderr)
        return EXIT_TIMEOUT
    print(f"auto: AgentRepl handed the command over (auto_taken: {taken[0]} {taken[1]}); that is a receipt, not a result")
    answer = AL.wait_answer(tail, "menu", args.timeout, poll=args.poll, sleep=env.sleep, clock=env.clock)
    if not answer.done:
        print(f"auto: the module did not answer `menu` in {args.timeout:.0f} s (lines so far: {answer.lines or 'none'})", file=sys.stderr)
        return EXIT_TIMEOUT
    if answer.word != AL.CALLED:
        print(f"auto: the module refused `menu`: {answer.lines[-1]}", file=sys.stderr)
        return CATEGORY_EXIT[answer.category]
    count = accepted_count(tail.since_mark(), "menu")
    if count != 1:
        print(f"auto: the counts disagree: AgentRepl staged one `menu`, the loader log holds {count} `accepted command=menu` lines since the stage",
              file=sys.stderr)
        return EXIT_FAILED
    print(f"auto: the module called it: {answer.lines[-1]} (counts agree: 1 staged, 1 accepted)")
    settle = env.clock() + args.settle
    while True:
        _rc, now = repl.status_fields()
        if now.get("context") == "menu":
            print(f"auto: context: menu (game_epoch {now.get('game_epoch', '-')})")
            return EXIT_OK
        if env.clock() >= settle:
            break
        env.sleep(args.poll)
    print(f"auto: the module called `menu` but the context is {now.get('context')!r} {args.settle:.0f} s later: menu-not-observed", file=sys.stderr)
    return EXIT_FAILED


def cmd_quit(args: argparse.Namespace, env) -> int:
    import hung_quit as hq  # noqa: PLC0415
    from guided import lifecycle  # noqa: PLC0415

    run_dir = pathlib.Path(args.run_dir).resolve()
    run = env.run(run_dir)
    if common.game_running():
        env.go_ahead(run_dir)   # a game that is up must be the run's own; no game up is `gone`, which quit_game reports
    repl = env.repl()
    write_gate(repl, "quit")
    tail = env.tail(run.target.game_dir)
    out = None

    def state() -> str:
        own_game.require(run_dir)   # the operator is asked to exit the run's own game only, and only that one is waited for
        return common.game_state().state

    try:
        out = hq.quit_game(repl, tail, run, repl_timeout=args.repl_timeout, accept_timeout=args.quit_accept_timeout, poll=args.poll, say=print,
                           step="auto quit", clock=env.clock, sleep=env.sleep)
        print(f"auto: quit route: {out.route}" + (f" ({out.why})" if out.why else ""))
        if out.called_to_exit is not None:
            print(f"auto: quit called-to-exit: {out.called_to_exit:.1f} s")
        # the shared decision (hung_quit.settle_quit): the Exit Game block and a wait on the status check whenever the game may still be up
        sq = hq.settle_quit(out, print, "auto quit", lambda: bool(state()) and lifecycle.operator_exit(
            print, "auto quit", state, args.exit_timeout, env.clock, env.sleep))
    except own_game.NotOwnGame as exc:
        done = out or getattr(exc, "quit_outcome", None)
        if done is None or (done.ladder is None and done.route != hq.REASON):
            raise
        print(f"auto: FAIL {hq.REASON}: the quit hung ({done.why}); {exc}", file=sys.stderr)   # the hung quit stays a FAIL
        return EXIT_FAILED
    if sq.failed:
        tail_note = "" if sq.exited else "; the game was STILL UP after the Exit Game block"
        print(f"auto: FAIL {hq.REASON}: the quit hung ({sq.why}){tail_note}", file=sys.stderr)
        return EXIT_FAILED
    if out.route in ("gone", "module"):
        return EXIT_OK
    if out.route == "unattributed":
        print(f"auto: the game ended, but its end is not attributable to the module quit ({out.why}); nothing was signalled", file=sys.stderr)
        return EXIT_REFUSED
    print("auto: the module did not end the game: the OPERATOR exits it (Exit Game); nothing was signalled"
          + ("" if sq.exited else "; the game was STILL UP after the Exit Game block"), file=sys.stderr)
    return EXIT_REFUSED


# ------------------------------------------------------------------------------------------------ load

def cmd_load(args: argparse.Namespace, env) -> int:
    if not args.save:
        raise HarnessError("auto load needs SAVE", EXIT_USAGE)
    if not args.expect:
        raise HarnessError("auto load needs --expect MAPDUMP.json: the load verdict compares a fresh map dump with a dump of the save "
                           "(`civ4-test spike mapdump`); without one nothing could say whether it loaded", EXIT_USAGE)
    expect = md.load_dump(args.expect)
    run_dir = pathlib.Path(args.run_dir).resolve()
    env.go_ahead(run_dir)
    run = env.run(run_dir)
    repl = env.repl()
    saved: list[dict] = []
    witness = env.witness(run.target.game_dir)
    witness.mark()   # before the request: a same-turn reload moves no game_epoch, a map line of the loader or the module is its proof
    if not witness.snapshot().capable:
        print(LW.no_witness_refusal("auto: load", "nothing was sent"), file=sys.stderr)
        return EXIT_NO_WITNESS
    attempt, verdict = CL.load_and_verify(
        repl, pathlib.Path(args.save).resolve(), expect, profile=env.profile(), run_dir=run_dir, work=env.work(), to_windows=env.to_windows(run),
        dump=env.dump(repl), timeout=args.load_timeout, poll=args.verdict_poll, request_timeout=args.repl_timeout, clock=env.clock, sleep=env.sleep,
        say=print, after_dump=saved.append, witness=witness)
    if verdict is None:
        print(f"auto: load: {attempt.word}: {attempt.detail}", file=sys.stderr)
        return REFUSAL_EXIT.get(attempt.word, EXIT_FAILED)
    print(f"auto: load: verdict={verdict.word}")
    print(f"auto: load: {verdict.detail}")
    print(f"auto: load: game_epoch {verdict.epoch} (baseline {verdict.baseline}), game_fp {verdict.fingerprint} (informative only)")
    if verdict.diff_text:
        print(verdict.diff_text, end="")
    return verdict.code


# ------------------------------------------------------------------------------------------------ the command

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="civ4-test auto", description=__doc__.split("\n\n")[0])
    p.add_argument("subcommand", choices=SUBCOMMANDS)
    p.add_argument("save", nargs="?", help="load: the save to load (a regular file this run made and recorded)")
    p.add_argument("--run-dir", required=True, help="the profile run whose game this is (its run lock and run-game.json)")
    p.add_argument("--expect", metavar="MAPDUMP.json", help="load: a map dump of the save (`civ4-test spike mapdump`), for the load verdict")
    p.add_argument("--timeout", type=float, default=60.0, help="menu: seconds for the receipt and for the module's answer (default 60)")
    p.add_argument("--settle", type=float, default=30.0, help="menu: seconds for the context to reach `menu` (default 30)")
    p.add_argument("--load-timeout", type=float, default=waits.CONSOLE_LOAD_VERDICT, help="load: seconds for the load verdict (default %(default)g)")
    p.add_argument("--poll", type=float, default=0.5, help="seconds between reads (default 0.5)")
    p.add_argument("--verdict-poll", type=float, default=waits.VERDICT_POLL, help="load: seconds between the verdict's status reads (default %(default)g)")
    p.add_argument("--repl-timeout", type=float, default=30.0, help="seconds for a staging or load request (default 30)")
    p.add_argument("--quit-accept-timeout", type=float, default=waits.MODULE_ACCEPT_TIMEOUT, help="quit: seconds before a module that gave no answer is judged absent (default %(default)g)")
    p.add_argument("--exit-timeout", type=float, default=900.0, help="quit: seconds to wait for the operator's Exit Game when the game may still be up (default 900)")
    p.add_argument("--dump-timeout", type=float, default=waits.DUMP_REQUEST_TIMEOUT, help="load: seconds for each dump request (default %(default)g)")
    p.add_argument("--budget", type=float, default=8.0, help="load: in-game execution budget per dump request, <= 10 (default 8)")
    p.add_argument("--rows-per-request", type=int, default=4, help="load: rows asked per dump request (default 4)")
    p.add_argument("--profile-dir", default=None, help="load: the profile folder (My Games/Beyond the Sword); default: the Steam copy's")
    p.add_argument("--work-dir", default=None, help="the output root (the make-save records are under <work>/spike-saves)")
    p.add_argument("--debug-tools", default=None, help=f"the civ4-debug-tools checkout (default: {config.ENV_DEBUG_TOOLS} or [paths] debug_tools)")
    p.add_argument("--mod-root", help=f"the installed mod (default: {config.ENV_MOD_ROOT} or [paths] mod_root)")
    return p


def run_command(args: argparse.Namespace, env=None) -> int:
    env = env or Env(args)
    if args.subcommand != "load" and (args.save or args.expect):
        raise HarnessError(f"auto {args.subcommand} takes neither SAVE nor --expect", EXIT_USAGE)
    if args.subcommand == "load" and not 0 < args.budget <= 10:
        raise HarnessError("--budget must be in (0, 10]", EXIT_USAGE)
    handler = {"status": cmd_status, "menu": cmd_menu, "quit": cmd_quit, "load": cmd_load}[args.subcommand]
    return handler(args, env)


def main(argv: list[str] | None = None, env=None) -> int:
    try:
        return run_command(build_parser().parse_args(argv), env)
    except AL.AutomationError as exc:
        print(f"auto: {exc}", file=sys.stderr)
        return exc.code
    except (HarnessError, ConfigError) as exc:
        print(f"auto: {exc}", file=sys.stderr)
        return exc.code
    except CL.rr.RunRecordError as exc:   # an unreadable run record (game or taint): refused, with its message, never a traceback
        print(f"auto: {exc}", file=sys.stderr)
        return exc.code
    except (rc.CensusError, CL.AW.OldAgentRepl) as exc:
        print(f"auto: {exc}", file=sys.stderr)
        return getattr(exc, "code", EXIT_REPL)
    except OSError as exc:
        print(f"auto: a file operation failed: {exc}", file=sys.stderr)
        return EXIT_IO


if __name__ == "__main__":
    raise SystemExit(main())

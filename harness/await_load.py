"""The load verdict (owner decision 2026-12-08, "success by observed state"): did the game really load the save a run asked for?

``civ4-test spike await-load --expect DUMP.json [--since-epoch N] [--timeout 60] [--poll 0.5]``

An automation command's own result word (``result=called``, ``auto_taken``) says only that a call returned, never that a
game loaded. This command decides from what the game shows. It reads AgentRepl's status file (read only, the same reader
as every other console step: ``spike.Repl.status_fields``) and waits for all three of:

* ``game_epoch`` (AgentRepl: 0 for each game process, +1 each time a game becomes active) above its baseline, or a load that the loader's own map-event line
  or the automation module's map line records in the loader log (either source suffices),
* ``context: game``,
* a fresh whole-map dump (``map_dump.take_dump``, read only) that ``map_diff.compare`` finds equal to ``--expect`` (a dump
  of the save the run meant to load, made by ``spike mapdump``).

A same-turn reload of the same map does not move ``game_epoch`` (run s5-20261215: it rises only on a context change, a map-shape change
or a lower turn). The load proof is a line of the loader's map watch (``load_witness``; AUT-002 Decision 5, owner decisions 2026-12-15 and
2026-12-18): the watch closes every map with a ``ready`` event, which the loader logs itself (``phase=map-event event=ready origin=...
loads=<n>``, with or without the automation module) and the module repeats as ``automation: map-ready origin=... loads=<n> missed=<n>``;
a ``loads`` counter above the mark in either counts as a new game. When both are armed and their counts differ for good, the verdict is
``unverified`` (the module writes at its tick, after the loader, so a short difference is only waited out). An epoch rise stays an independent proof (it needs no module and
catches a new game the watch did not close as a load). When the module's line is absent or the watch is not ON, a same-turn reload is
invisible, and a ``not-loaded`` verdict says it cannot see a load rather than claiming nothing loaded. A ``missed`` counter above the
mark (a map call the watch could not place) makes the verdict ``unverified``. ``--since-loads N`` is the module's ``loads`` counter before
the load command, as ``--since-epoch`` is the epoch.

``game_fp`` (the game's fingerprint, ``-`` when no game) is printed for the run record only; it decides nothing.

Verdicts and exit codes (a line ``await-load: verdict=<word>`` is always printed first, so a script can read it):

  0   ``loaded``       the epoch rose, the context is game, and the fresh dump equals ``--expect``
  21  ``wrong-game``   the epoch rose and the context is game, but the fresh dump differs from ``--expect`` (or has another size)
  22  ``not-loaded``   the timeout ran out and neither ``game_epoch`` rose above the baseline nor the module's ``loads`` counter
  23  ``unverified``   a new game was seen but the check could not finish (the context never became ``game``, no dump could be
                       taken, or the epoch or the loads counter moved again while the dump was read), or the map watch missed a
                       map call since the mark, or the loader's line and the module's line disagree on the loads since the mark:
                       neither a pass nor a wrong game
  24  ``no-witness``   refused up front, before the first status read, when neither the loader's map watch nor the automation module's
                       watch is on in the newest loader log: nothing could see a same-turn reload, so the wait could only run out (the
                       same word and exit code as ``auto load``; shared code ``load_witness.no_witness_refusal``)
  12  AgentRepl is too old: its status has no ``game_epoch`` (or it is not an integer); nothing is guessed
  2   usage error: ``--expect`` unreadable or not a map dump, an existing ``--dump-out``, bad options
  5   a file could not be written

The baseline is ``--since-epoch N`` when given, else the first ``game_epoch`` read. Give ``--since-epoch`` when the load
may already be under way before the first read (the epoch of the status read just before the command that loads). A game
process that restarts (its session token changes) restarts the count at 0, so the baseline becomes 0 for the new process.

Nothing here writes to the game, launches it, signals it or touches a profile; the dump is written only under the output
root (or the absolute ``--dump-out``), never inside a git work tree and never over an existing file.
"""

from __future__ import annotations

import argparse
import dataclasses
import datetime
import pathlib
import sys
import time
from collections.abc import Callable
from typing import Any

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))  # python3 -I does not add the script folder

import config  # noqa: E402
import map_diff  # noqa: E402
import map_dump as md  # noqa: E402
import load_witness  # noqa: E402
import row_census as rc  # noqa: E402
import waits  # noqa: E402

LOAD_VERDICT_TIMEOUT = waits.LAUNCH_LOAD_VERDICT   # the `await-load` default: covers a load at launch (data basis in waits.py)
VERDICT_POLL = waits.VERDICT_POLL
EXIT_LOADED, EXIT_USAGE, EXIT_IO, EXIT_OLD_REPL = 0, 2, 5, 12
EXIT_WRONG_GAME, EXIT_NOT_LOADED, EXIT_UNVERIFIED = 21, 22, 23
EXIT_NO_WITNESS = load_witness.EXIT_NO_WITNESS   # 24: refused up front, as `auto load` does
VERDICT_CODES = {"loaded": EXIT_LOADED, "wrong-game": EXIT_WRONG_GAME, "not-loaded": EXIT_NOT_LOADED,
                 "unverified": EXIT_UNVERIFIED}


class OldAgentRepl(Exception):
    """The game's status has no usable `game_epoch`: AgentRepl predates it."""


@dataclasses.dataclass
class Verdict:
    word: str
    detail: str
    epoch: int | None = None
    baseline: int | None = None
    fingerprint: str = "-"
    diff_text: str = ""

    @property
    def code(self) -> int:
        return VERDICT_CODES[self.word]


def read_epoch(fields: dict[str, str]) -> int:
    """`game_epoch` as an integer, or OldAgentRepl when it is missing or not a non-negative integer."""
    raw = fields.get("game_epoch")
    if raw is None:
        raise OldAgentRepl("the game's AgentRepl status has no `game_epoch` key: it is older than the load verdict needs; "
                           "reinstall AgentRepl from civ4-debug-tools (agentrepl_install.py install --mod-dir <mod>)")
    if not (raw.isascii() and raw.isdigit()):   # str.isdigit() also accepts digits int() rejects (a superscript two)
        raise OldAgentRepl(f"the game's AgentRepl status has `game_epoch: {raw}`, which is not a whole number; refusing to guess")
    return int(raw)


def await_load(repl: Any, expect: dict[str, Any], *, since_epoch: int | None, timeout: float, poll: float,
               dump: Callable[[], dict[str, Any]], clock: Callable[[], float] = time.monotonic,
               sleep: Callable[[float], None] = time.sleep, say: Callable[[str], None] = print,
               after_dump: Callable[[dict[str, Any]], None] | None = None, witness: Any = None) -> Verdict:
    """Poll the status until the load is proven, shown wrong, or the time is up. `dump` takes the fresh whole-map dump and
    raises `rc.CensusError` when the game does not answer. `after_dump` (the caller's) publishes the dump it was given.
    `witness` (a `load_witness.LoadWitness`, marked before the load command) reads the automation module's map counters: a load it
    records is a new game (the epoch cannot rise on a same-turn reload of the same map), and a missed map call since the mark makes the
    verdict `unverified`. Raises OldAgentRepl when a fresh status lacks the epoch."""
    deadline = clock() + timeout
    baseline = since_epoch
    session: str | None = None
    seen_epoch: int | None = None
    risen = False
    last_note = "no status read"
    last_capable = True
    last_state = "-"
    last_loader_state = "pending"
    last_disagree = False
    last_counts = ""
    missed = 0
    fp = "-"
    while True:
        rc_, fields = repl.status_fields()
        if rc_ == 0 and fields:      # a stale heartbeat or a switched-off console is not a reading
            epoch = read_epoch(fields)
            token = fields.get("session")
            fp = fields.get("game_fp", "-")
            if session is not None and token is not None and token != session and baseline is not None:
                baseline = 0   # a new game process counts from 0 again
                say(f"await-load: the game process restarted (session {session} -> {token}); baseline is now 0")
            session = token or session
            if baseline is None:
                baseline = epoch
                say(f"await-load: baseline game_epoch={baseline} (context {fields.get('context')}, game_fp {fp})")
            seen_epoch = epoch
            context = fields.get("context")
            reading = witness.snapshot() if witness is not None else None
            seen_loads = reading.loads if reading is not None else None
            logged = bool(seen_loads) and not (reading is not None and reading.disagree)   # two witnesses that differ prove nothing
            if reading is not None:
                last_capable, last_state, missed = reading.capable, reading.state, reading.missed
                last_loader_state = reading.loader_state
                last_disagree = reading.disagree
                last_counts = f"{reading.loads} load(s) by the lower of the two"
            if epoch > baseline or logged:
                risen = True
                how = f"game_epoch rose to {epoch}" if epoch > baseline else f"{witness_words(reading.via)} {seen_loads} new load(s)"
                if missed > 0:
                    last_note = (f"{how}, but the loader's map watch missed {missed} map call(s) since the mark, so it cannot say which map "
                                 "it closed")
                elif context != "game":
                    last_note = f"{how} but the context is {context!r}, not 'game'"
                else:
                    try:
                        doc = dump()
                    except rc.CensusError as exc:
                        last_note = f"{how}, context game, but the map dump failed: {exc}"
                    else:
                        _rc2, after = repl.status_fields()
                        reading_after = witness.snapshot() if witness is not None else None
                        loads_after = reading_after.loads if reading_after is not None else None
                        missed_after = reading_after.missed if reading_after is not None else 0
                        if missed_after > missed:
                            missed = missed_after
                        if _rc2 == 0 and after and after.get("game_epoch") != str(epoch):
                            last_note = (f"game_epoch moved from {epoch} to {after.get('game_epoch')} while the map was read; "
                                         "the dump is not of one game")
                            say(f"await-load: {last_note}")
                        elif missed_after > 0:
                            last_note = (f"the loader's map watch missed {missed_after} map call(s) while the map was read; the dump may not be of "
                                         "one game")
                            say(f"await-load: {last_note}")
                        elif loads_after != seen_loads or (reading_after is not None and reading_after.disagree and epoch <= baseline):
                            last_note = (f"the loads counter moved or the two witnesses differed ({seen_loads} -> {loads_after}) while the map was read; "
                                         "the dump is not of one game")
                            say(f"await-load: {last_note}")
                        else:
                            if after_dump is not None:
                                after_dump(doc)
                            return judge(expect, doc, epoch, baseline, fp, "game_epoch rose" if epoch > baseline else witness_words(reading.via, "a load"))
            else:
                last_note = f"game_epoch is {epoch}, baseline {baseline}: no new game yet (context {context})"
        elif rc_ != 0:
            last_note = "AgentRepl's status is stale, missing or the console is off"
        if clock() >= deadline:
            break
        sleep(poll)
    if risen:
        return Verdict("unverified", last_note, seen_epoch, baseline, fp)
    if missed > 0:
        return Verdict("unverified", f"no new game seen within {timeout:g} s, but the loader's map watch missed {missed} map call(s) since the "
                       "mark, so a load may have gone unseen; " + last_note, seen_epoch, baseline, fp)
    if last_disagree:
        return Verdict("unverified", f"no load could be confirmed within {timeout:g} s: the loader's map-event line and the automation "
                       f"module's map line disagree on the loads since the mark ({last_counts}); neither is trusted; " + last_note,
                       seen_epoch, baseline, fp)
    blind = ""
    if witness is not None and not last_capable:
        why = (f"the loader's own map watch is {last_loader_state} (no map-event line) and the automation module wrote no map line in this "
               "session's loader log (absent, disabled or without the map watch)"
               if last_state == "absent" else f"the automation module reports the loader's map watch {last_state}, not on, and the loader's own "
               f"map watch is {last_loader_state}")
        blind = (f"; {why}, so it cannot see a load and a same-turn reload of the same map cannot be seen at all: this is not proof that "
                 "nothing loaded")
    return Verdict("not-loaded", f"no new game within {timeout:g} s; {last_note}{blind}", seen_epoch, baseline, fp)


def witness_words(via: tuple[str, ...], what: str = "") -> str:
    """Which witness proved a load, in the verdict's words. ``what`` is appended after the verb (``a load``)."""
    if "loader" in via and "module" in via:
        head = "the loader's map-event line and the automation module's map line agree and record"
    elif "loader" in via:
        head = "the loader's map-event line records"
    else:
        head = "the automation module's map line records"
    return f"{head} {what}".strip()


def judge(expect: dict[str, Any], doc: dict[str, Any], epoch: int, baseline: int, fp: str, proof: str = "game_epoch rose") -> Verdict:
    """loaded when the fresh dump equals `expect` plot by plot and in its header, else wrong-game."""
    try:
        result = map_diff.compare(expect, doc, md.FIELDS)
    except rc.CensusError as exc:   # a grid of another size
        return Verdict("wrong-game", str(exc), epoch, baseline, fp)
    text = map_diff.counts_text(result)
    if result["header_diffs"] or result["plots_differing"]:
        return Verdict("wrong-game", "the fresh map dump differs from --expect", epoch, baseline, fp, text)
    return Verdict("loaded", f"{proof}, context game, and the fresh map dump equals --expect", epoch, baseline, fp, text)


def default_witness(args: argparse.Namespace) -> load_witness.LoadWitness | None:
    """The loader-log witness of the installed mod's game folder (`<game>/Mods/<mod>/../..`), or None when no mod is configured."""
    import repl_client  # noqa: PLC0415

    try:
        return load_witness.LoadWitness(repl_client.mod_root(args).parent.parent)
    except config.ConfigError:
        return None


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="await-load", description="Decide from the game's own state whether a save loaded "
                                "(read only). Exit 0 loaded, 21 wrong-game, 22 not-loaded, 23 unverified, 12 AgentRepl too old, "
                                "2 usage, 5 file error.")
    p.add_argument("--expect", required=True, metavar="MAPDUMP.json", help="a map dump (spike mapdump) of the save the run meant to load")
    p.add_argument("--since-epoch", type=int, default=None, metavar="N",
                   help="the game_epoch before the load command (default: the first one read here)")
    p.add_argument("--since-loads", type=int, default=None, metavar="N",
                   help="the automation module's `loads=` counter (its map lines in the loader log) before the load command (default: the one it holds now)")
    p.add_argument("--timeout", type=float, default=LOAD_VERDICT_TIMEOUT, help="seconds to wait for a new game (default %(default)g)")
    p.add_argument("--poll", type=float, default=VERDICT_POLL, help="seconds between status reads (default %(default)g)")
    p.add_argument("--dump-out", default=None, help="where the fresh dump goes (default await-load-<UTC time>.json under "
                                                      "<output root>/map-dump/; never overwritten)")
    p.add_argument("--name", default="await-load", help="a label recorded in the fresh dump")
    p.add_argument("--repl-timeout", type=float, default=waits.DUMP_REQUEST_TIMEOUT, help="seconds to wait for each AgentRepl reply (default %(default)g)")
    p.add_argument("--budget", type=float, default=8.0, help="in-game execution budget per request, <= 10 (default 8)")
    p.add_argument("--rows-per-request", type=int, default=4, help="rows asked per request (default 4)")
    p.add_argument("--debug-tools", default=None, help="civ4-debug-tools checkout (else CIV4DBG_REPO / local.ini)")
    p.add_argument("--mod-root", default=None, help="installed mod folder (else CIV4_MOD_ROOT / local.ini)")
    p.add_argument("--mod-name", default=None)
    p.add_argument("--work-dir", default=None, help="the driver's output root")
    return p


def main(argv: list[str] | None = None, repl_factory: Callable[[argparse.Namespace], Any] | None = None,
         clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
         now: Callable[[], datetime.datetime] = lambda: datetime.datetime.now(datetime.timezone.utc),
         witness_factory: Callable[[argparse.Namespace], Any] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if (not 0 < args.budget <= 10 or args.repl_timeout <= args.budget + 0.5 or args.rows_per_request < 1
                or args.timeout <= 0 or args.poll <= 0 or (args.since_epoch is not None and args.since_epoch < 0) or (args.since_loads is not None and args.since_loads < 0)):
            raise rc.CensusError("--budget must be in (0, 10], --repl-timeout above the budget by more than 0.5 s, "
                                 "--rows-per-request >= 1, --timeout and --poll above 0, --since-epoch and --since-loads >= 0", EXIT_USAGE)
        expect = md.load_dump(args.expect)
        name = args.dump_out or f"await-load-{now().strftime('%Y%m%dT%H%M%S%fZ')}.json"
        path = rc.output_path(name, args.work_dir, md.FOLDER, "map dump")
        for p in (path, md.timings_path(path)):
            if p.exists():
                raise rc.CensusError(f"{p} exists; a map dump is never overwritten (name another file)", EXIT_USAGE)
        repl = (repl_factory or rc.make_repl)(args)
        witness = (witness_factory or default_witness)(args)
        if witness is not None:
            witness.mark(args.since_loads)
            if not witness.snapshot().capable:   # blind: the wait could only run out (AUT-002 Decision 5, same word and code as `auto load`)
                print(load_witness.no_witness_refusal("await-load", "nothing was waited for"), file=sys.stderr)
                return EXIT_NO_WITNESS

        def dump() -> dict[str, Any]:
            doc, timings = md.take_dump(repl, label=args.name, seed=None, timeout=args.repl_timeout, budget=args.budget,
                                        rows_per_request=args.rows_per_request)
            timings_box.append(timings)
            return doc

        timings_box: list[dict[str, Any]] = []

        def publish(doc: dict[str, Any]) -> None:
            md.write_dump(doc, path)
            md.write_timings(timings_box[-1], path)
            print(f"await-load: wrote the fresh dump {path}")

        verdict = await_load(repl, expect, since_epoch=args.since_epoch, timeout=args.timeout, poll=args.poll, dump=dump,
                             clock=clock, sleep=sleep, after_dump=publish,
                             witness=witness)
    except OldAgentRepl as exc:
        print(f"await-load: {exc}", file=sys.stderr)
        return EXIT_OLD_REPL
    except rc.CensusError as exc:
        print(f"await-load: {exc}", file=sys.stderr)
        return exc.code
    except config.ConfigError as exc:
        print(f"await-load: {exc}", file=sys.stderr)
        return EXIT_USAGE
    print(f"await-load: verdict={verdict.word}")
    print(f"await-load: {verdict.detail}")
    print(f"await-load: game_epoch {verdict.epoch} (baseline {verdict.baseline}), game_fp {verdict.fingerprint} (informative only)")
    if verdict.diff_text:
        print(verdict.diff_text, end="")
    return verdict.code


if __name__ == "__main__":
    sys.exit(main())

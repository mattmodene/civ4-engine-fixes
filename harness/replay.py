"""The deterministic two-run replay (AUT-006): ``civ4-test replay run|compare``.

``run --save FILE --commands FILE [SPEC...]`` performs two complete runs, ``<out>/a`` and ``<out>/b``. Each is a profile run of its own
(CEF-007): SPEC (the options of ``profile apply``) is applied, the game is launched from clean with the save loaded at launch, the command
list is played, the game is ended through the automation module's quit (the operator's Exit Game block as the fallback) and the profile
applied before is restored. For the loaded save and after every turn the run reads the state through AgentRepl and records the four
digests of ``digest-format`` 2 (``replay_digest``), with the canonical texts and the whole-map dump of the turn. The two recordings are then
compared; the first turn that differs is named with its digests, its plots (``mapdiff``, from the kept dumps; a project table that differs
alone has no plot list) and the first differing unit or city line.

The command list is one command a line (``#`` starts a comment): ``turns N`` ends the turn N times (one turn of AI autoplay each, so it
needs AgentRepl write mode and a single-player game), ``exec FILE`` runs that file (relative to the list's folder) in the game as a write
request, for example to push a module's data. The files are read once, so both runs get the same bytes. A state is recorded for the
loaded save and after each turn, so a list that ends with an ``exec``, whose effect nothing would compare, is refused.

The loader refuses a module service call made while it is itself calling Python, as when the automation module's tick serves the request; the
refused call runs nothing and may be made again (SDK-005 in civ4-mod-loader). So an ``exec`` that ended well and whose whole output is the one
line ``answer=NAME:-2147483645`` is sent again, a bounded number of times; still refused then, the run is incomplete. No other outcome is
sent again. The harness sees only the output: a file that changes anything before its service call must print to standard output that it did, and a file with
more than one call must print every answer. Each recording keeps what was sent again (``repeats.json``), and it is said beside the verdict.

No write request reaches a hotseat, play-by-email or network game: each pass asks the game its kind first, and ``repl_client`` asks again
before every write, the module's quit included (the operator is asked to exit such a game); a missed answer is asked again for a bounded time. From the apply to the verified restore SIGTERM,
SIGHUP and Ctrl-C are held (``signal_hold``): the run is ended and restored, or the commands that restore it are named, in order (``recovery``).

A verdict needs both games to have ended by their quit with the loader's clean-exit line, so the profile needs the loader (``--loader``, or a module, which implies it); each recording
keeps how its game ended (``ended.json``), and ``compare`` gives no verdict on one that does not say ``clean``. Beside the
verdict, never in it, stands which modules of the profile were active in each pass by the loader log (``module_state``).

The record's controls (Decision item 4): ``--control reload`` is one run that, after its commands, loads the same save again inside the
running game (a copy beside the launch's, by the console route of ``console_load``), plays the commands again and compares the two passes,
which must be equal. ``--control planted`` is two runs, the second with one plot's terrain changed after its first turn; the comparison
must report a difference in ``plots`` at that turn, at the planted plot (exit 1), and anything else is exit 19.
``--control planted-project`` is the same with the project table: after the second run's first turn one project under construction gets work
in its pool (``replay_dump.PLANT_PROJECT``); the comparison must report a difference in ``projects`` at that turn, in that project and no
other (exit 1), and anything else is exit 19. A game with no such project, or without the framework, makes the run incomplete (exit 2); where
the first run already shows no project under construction after its first turn, the second is not made.

``compare A B`` compares two recordings again, offline (a recording folder, or a run folder that holds ``replay/``); a recording is not
compared with itself. A recording of ``digest-format`` 1 is still read; it is compared with another of version 1 only.

A project that differs is named with its first line (``pool progress state``); in version 2 also each differing part of its second line (the
type's numbers, a canal's by name; each contribution by player and source) and both sides' lines whole.

No verdict (no EQUAL or DIFFERS line, no verdict file, exit 2), under ``run``, both controls and ``compare`` alike: a module named by
``--under-test`` was not ``active`` in both passes; or the stages' ``MANIFEST.sha256`` files changed during a run or between the two
runs; or the project framework answered in one pass and not in the other; or, with
``--expect-projects`` and every digest equal, the last turn of a pass holds no project (a difference is still reported). A name that is not
a module of the profile is refused before anything starts (exit 2). A game that takes a new random seed on reload is refused (exit 4)
before its first turn.

Lines a caller may match (interface, held by ``tests/harness/test_replay.py``; civ4-great-projects' M3 driver reads them). One line start,
``replay: no verdict: ``, on standard output, means: the runs ended cleanly, and nothing may be compared. Exit 2 alone does not say that.

These print it (exit 2): a module under test not active in both passes; ``--expect-projects`` with no project; the stages' manifests changed
between the two runs, or during a run (also when a manifest cannot be read again after the recording); the project framework answered in one
pass only; and, under ``compare``, two clean recordings of different inputs or of different digest formats, the same recording twice, or a recording of an earlier format
that lacks the stages' manifests or the project-table record. ``run`` also prints ``replay: recordings in DIR; no verdict file`` when both of
its runs finished.

These do not print it: a run that did not finish (a stop, an interrupt, a failed read), a game that did not end cleanly (a hung quit among
them), a recording with no record of its end, a file that cannot be read or is damaged, two recordings that cover different turns, a usage
error, and every refusal (exit 4, the new random seed among them).

No digest is compared, and nothing is launched to record one, until both subsections of AUT-006 that fix the digest forms are accepted
(``replay_digest.comparison_problem``; exit 4).

Exit codes: 0 equal, 1 differs, 2 usage, or an unreadable or incomplete run, 3 a game is running (also when it stopped a run before its launch), 4 refused, 5 a file error (also a ``Saves``
folder or an ini that was not put back), 12 AgentRepl write mode off, 19 a planted control did not behave, 130 interrupted.
"""

from __future__ import annotations

import argparse
import copy
import dataclasses
import hashlib
import json
import os
import pathlib
import re
import sys
import time
import traceback
from collections.abc import Callable
from typing import NoReturn

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))  # python3 -I does not add the script folder
import automation_log as AL  # noqa: E402
import await_load as AW  # noqa: E402
import common  # noqa: E402
import config  # noqa: E402
import console_load as CL  # noqa: E402
import hung_quit as HQ  # noqa: E402
import launch as L  # noqa: E402
import launch_hold as LH  # noqa: E402
import load_witness as LW  # noqa: E402
import loader_logs  # noqa: E402
import map_diff  # noqa: E402
import map_dump as md  # noqa: E402
import module_state  # noqa: E402
import new_game as ng  # noqa: E402
import own_game  # noqa: E402
import profile_run as pr  # noqa: E402
import quick_slot as qs  # noqa: E402
import recovery  # noqa: E402
import repl_client  # noqa: E402
import replay_digest as rd  # noqa: E402
import replay_dump as dp  # noqa: E402
import row_census as rc  # noqa: E402
import run_record  # noqa: E402
import save_runs as sr  # noqa: E402
import saves  # noqa: E402
import saves_guard as SG  # noqa: E402
import signal_hold  # noqa: E402
import waits  # noqa: E402
from common import EXIT_IO, EXIT_OK, EXIT_RUNNING, HarnessError  # noqa: E402
from config import ConfigError  # noqa: E402

EXIT_DIFFERS, EXIT_UNREADABLE, EXIT_REFUSED, EXIT_CONTROL, EXIT_INTERRUPTED = 1, 2, 4, 19, 130
EXIT_CRASHED = 70   # an error nothing here expected: Python's own code for it is 1, which says `differs`
EXIT_USAGE = EXIT_UNREADABLE   # AUT-005's convention: the same code
KEPT_CODES = (EXIT_RUNNING, EXIT_REFUSED, EXIT_IO, repl_client.EXIT_REPL)   # a stop inside a run that keeps its own code; else incomplete
STEP = "replay"
PASS_DIR, RELOAD_DIR = "replay", "replay-reload"
DIGESTS, META, VERDICT = "digests.txt", "replay.json", "replay-verdict.json"
MODULES, PLANTED, ENDED, REPEATS = "modules.json", "planted.json", "ended.json", "repeats.json"
PROJECTS, PROJECT_IDS, STAGE_MANIFEST = "projects.json", "project-ids.txt", "MANIFEST.sha256"
CLEAN = "clean"   # loader_logs.session_end's word
META_SCHEMA, VERDICT_SCHEMA = "civ4-replay-recording", "civ4-replay-verdict"
CONTROLS = ("planted", "planted-project", "reload")
STAGES_CHANGED = "stages-changed"   # the word in ``ended.json``
PLANT_STEP = 1   # a planted control perturbs the second run after its first turn
MAX_TURNS = 1000
# The whole output of an `exec` whose service call the loader refused before anything ran: CIVML_SERVICE_ERR_PHASE (SDK-005 in civ4-mod-loader).
REFUSED_ANSWER = re.compile(r"answer=[A-Za-z_][A-Za-z0-9_.]*:-2147483645\n?")
EXEC_TRIES, EXEC_PAUSE = 40, 0.5   # how often such an `exec` is sent at most, and the seconds between two tries

# The planted perturbation (write mode, Python 2.4): the first plain land plot takes the terrain of the next plain land plot that differs.
PLANT = """m = gc.getMap()
first = None
done = 0
for y in range(m.getGridHeight()):
    for x in range(m.getGridWidth()):
        p = m.plot(x, y)
        if done == 0 and p.getPlotType() == PlotTypes.PLOT_LAND and p.getFeatureType() == -1 and p.getImprovementType() == -1 and p.getOwner() == -1:
            if first is None:
                first = (x, y, p.getTerrainType())
            elif p.getTerrainType() != first[2]:
                q = m.plot(first[0], first[1])
                q.setTerrainType(p.getTerrainType(), True, True)
                print('planted %d %d %d %d' % (first[0], first[1], first[2], q.getTerrainType()))
                done = 1
"""


class Incomplete(Exception):
    """A run that cannot give a verdict."""


class NoVerdict(Exception):
    """Two complete recordings that may not be judged; why has been said."""


# ------------------------------------------------------------------------------------------------------------ the command list

@dataclasses.dataclass(frozen=True)
class Command:
    word: str            # "turns" or "exec"
    turns: int = 0
    code: str = ""
    name: str = ""


@dataclasses.dataclass(frozen=True)
class Commands:
    items: tuple[Command, ...]
    sha256: str

    @property
    def turns(self) -> int:
        return sum(c.turns for c in self.items)


def load_commands(path: pathlib.Path) -> Commands:
    """The command list and the files it names, read once. HarnessError (exit 2) on anything else than the two commands."""
    def bad(why: str) -> HarnessError:
        return HarnessError(f"{path}: {why}", EXIT_USAGE)

    try:
        text = path.read_bytes().decode("ascii")
    except (OSError, UnicodeDecodeError) as exc:
        raise bad(f"the command list cannot be read as ASCII ({exc})") from None
    items: list[Command] = []
    digest = hashlib.sha256()
    for number, raw in enumerate(text.splitlines(), 1):
        words = raw.split("#", 1)[0].split(None, 1)
        if not words:
            continue
        word, rest = words[0], words[1].strip() if len(words) > 1 else ""
        if word == "turns" and rest.isdigit() and 0 < int(rest) <= MAX_TURNS:
            items.append(Command("turns", turns=int(rest)))
            digest.update(f"turns {int(rest)}\n".encode("ascii"))
        elif word == "exec" and rest:
            try:
                code = (path.parent / rest).read_bytes().decode("ascii")
            except (OSError, UnicodeDecodeError) as exc:
                raise bad(f"line {number}: {rest} cannot be read as ASCII ({exc})") from None
            items.append(Command("exec", code=code, name=rest))
            digest.update(f"exec {hashlib.sha256(code.encode('ascii')).hexdigest()}\n".encode("ascii"))
        else:
            raise bad(f"line {number}: {raw.strip()!r} is not `turns N` (1 to {MAX_TURNS}) or `exec FILE`")
    if not any(c.word == "turns" for c in items):
        raise bad("no `turns N`: a replay ends at least one turn")
    if items[-1].word == "exec":
        raise bad(f"`exec {items[-1].name}` comes after the last `turns`: a state is recorded after each turn, so what it does would not be "
                  "compared; end the list with `turns N`")
    return Commands(tuple(items), digest.hexdigest())


# ------------------------------------------------------------------------------------------------------------ recording one pass

def turn_dir(recording: pathlib.Path, turn: int) -> pathlib.Path:
    return recording / f"turn-{turn}"


def play_exec(repl, command: Command, timeout: float) -> int:
    """Send one ``exec`` and return how often it was sent: again only while REFUSED_ANSWER is all it says. Raises Incomplete when it failed or
    was refused EXEC_TRIES times."""
    for tries in range(1, EXEC_TRIES + 1):
        status, stdout, stderr = repl.request(command.code, write=True, timeout=timeout)
        if status != 0:
            raise Incomplete(f"exec {command.name} failed at try {tries} (civ4dbg exit {status}: {(stderr or stdout).strip()[-300:]})")
        if not REFUSED_ANSWER.fullmatch(stdout):
            if tries > 1:
                print(f"{STEP}: {command.name} was refused by the loader (the service call did not run) and sent again: {tries} tries")
            print(f"{STEP}: exec {command.name}: {stdout.strip()[-300:]}")
            return tries
        if tries < EXEC_TRIES:
            time.sleep(EXEC_PAUSE)
    raise Incomplete(f"exec {command.name}: the loader refused its service call at each of {EXEC_TRIES} tries (the service call did not run)")


def record_pass(repl, args: argparse.Namespace, recording: pathlib.Path, commands: Commands, meta: dict, plant: bool) -> pathlib.Path:
    """Record the loaded game and then each turn of the command list into ``recording`` (new). ``digests.txt`` grows turn by turn and is
    closed by its ``end`` line only when every command was played. Returns the map dump of the loaded state."""
    kind = repl.settled_kind()
    if kind != "single":
        raise Incomplete(f"the game is not a single-player game (kind {kind}): nothing is played and no write request is sent")
    if dp.read_new_seed_option(repl, timeout=args.dump_timeout, budget=args.budget):
        raise HarnessError("the game takes a new random seed on each reload (its game option), so two loads of one save differ and no verdict "
                           "could mean anything: use a save with the option off", EXIT_REFUSED)
    recording.mkdir(parents=True)
    rc.publish_new(recording / META, (json.dumps(meta, indent=1, sort_keys=True) + "\n").encode("utf-8"), "recording")
    with open(recording / DIGESTS, "x", encoding="ascii", newline="\n") as out:
        taken = 0
        framework: bool | None = None

        def take() -> int:
            nonlocal taken, framework
            state = dp.read_state(repl, timeout=args.dump_timeout, budget=args.budget, rows_per_request=args.rows_per_request)
            if framework not in (None, state.framework):
                raise Incomplete(f"the project framework answered at one turn and not at another (turn {state.turn})")
            framework = state.framework
            folder = turn_dir(recording, state.turn)
            folder.mkdir()
            md.write_dump(state.dump, folder / "map.json")
            for kind, text in state.texts.items():
                (folder / f"{kind}.txt").write_bytes(text.encode("ascii"))
            (folder / PROJECT_IDS).write_bytes("".join(f"{n}\n" for n in state.project_ids).encode("ascii"))
            out.write(rd.turn_block(rd.turn_of(state.turn, state.texts)))
            out.flush()
            taken += 1
            print(f"{STEP}: recorded turn {state.turn}")
            return state.turn

        turn = take()
        first = turn_dir(recording, turn) / "map.json"
        step = 0
        repeated = []
        for number, command in enumerate(commands.items, 1):
            if command.word == "exec":
                tries = play_exec(repl, command, args.repl_timeout)
                if tries > 1:
                    repeated.append(f"command {number} {command.name}: {tries} tries")
                continue
            for _ in range(command.turns):
                turn = repl_client.play_one_turn(repl, turn, args.turn_timeout, args.poll, time.monotonic, time.sleep, common.game_running)
                step += 1
                if plant and step == PLANT_STEP:
                    rc.publish_new(recording / PLANTED, (json.dumps(plant_difference(repl, args)) + "\n").encode("ascii"), "planted difference")
                got = take()
                if got != turn:
                    raise Incomplete(f"the game is at turn {got}, {turn} was expected after ending the turn")
                # the first run of a planted control: stop here when the second, which plays the same turn, would find nothing to plant in
                if not plant and step == PLANT_STEP and args.control in PLANTS:
                    why = PLANTS[args.control].unready(turn_dir(recording, got), bool(framework))
                    if why:
                        raise Incomplete(why)
        rc.publish_new(recording / REPEATS, (json.dumps({"repeated": repeated}, indent=1) + "\n").encode("utf-8"), "repeated steps")
        rc.publish_new(recording / PROJECTS, (json.dumps({"compared": framework}) + "\n").encode("ascii"), "project table state")
        out.write(rd.end_line(taken))
    return first


def plant_difference(repl, args: argparse.Namespace) -> dict:
    """Make the difference of the run's planted control in the game; returns what ``planted.json`` keeps, ``before`` and ``after`` among it."""
    plant = PLANTS[args.control]
    status, stdout, stderr = repl.request(plant.request(), write=True, timeout=args.repl_timeout)
    # the reply holds every print of the request, the framework's event lines and a mod's among them: the answer is the one line of its form
    answers = [m for line in stdout.splitlines() if (m := plant.reply.fullmatch(line.rstrip()))]
    made = plant.read(answers[0]) if status == 0 and len(answers) == 1 else None
    if made is None or made["before"] == made["after"]:
        raise Incomplete(f"the planted perturbation was not made (civ4dbg exit {status}: {(stderr or stdout).strip()[-300:]})")
    print(f"{STEP}: planted: {plant.say.format(**made)}")
    return made


def planted_plot_differs(a: pathlib.Path, b: pathlib.Path, turn: int) -> bool:
    """Whether the plot the planted run ``b`` changed holds, at ``turn``, the terrain it was given there and the earlier one in ``a``."""
    try:
        planted = json.loads((b / PLANTED).read_text(encoding="ascii"))
        terrain = [md.load_dump(turn_dir(r, turn) / "map.json")["rows"][planted["y"]][planted["x"]][md.FIELDS.index("terrain")] for r in (a, b)]
        return terrain == [planted["before"], planted["after"]]
    except (OSError, ValueError, LookupError, TypeError, md.CensusError):
        return False


def planted_project_differs(a: pathlib.Path, b: pathlib.Path, turn: int) -> bool:
    """Whether, at ``turn``, the project the planted run ``b`` changed is the one project whose line differs, with the line it was given there
    and the earlier one in ``a``."""
    try:
        planted = json.loads((b / PLANTED).read_text(encoding="ascii"))
        ident = planted["project"]
        first, second = (project_table(turn_dir(r, turn)) for r in (a, b))
        return (differing_projects(first, second) == [ident]
                and [first[ident][0], second[ident][0]] == [planted["before"], planted["after"]])
    except (OSError, ValueError, LookupError, TypeError):
        return False


@dataclasses.dataclass(frozen=True)
class Plant:
    """One planted control: what it changes in the second run and what the comparison must then say."""

    kind: str                            # the digest that must report the difference
    target: str                          # what is changed, for the verdict line
    request: Callable[[], str]           # the write request (Python 2.4)
    reply: re.Pattern[str]               # the answer line of a request that made the change
    read: Callable[[re.Match], dict]     # the answer line -> planted.json
    say: str                             # filled from planted.json
    differs: Callable[[pathlib.Path, pathlib.Path, int], bool]
    # why the first run's turn PLANT_STEP (the turn folder, whether the project framework answered) shows the second could not be planted in
    unready: Callable[[pathlib.Path, bool], str] = lambda turn, framework: ""


def no_project_to_plant_in(turn: pathlib.Path, framework: bool) -> str:
    """Why the recorded turn holds nothing the planted project control could change, or "". Only the state is in a project's first line:
    whether the project still needs work is seen by the plant itself."""
    if not framework:
        return (f"the planted project control cannot run: the project framework is not in the game ({dp.PROJECT_MODULE} cannot be imported), "
                "so there is no project table (the second run not made)")
    if any(lines[0].split()[-1] == dp.UNDER_CONSTRUCTION for lines in project_table(turn).values()):
        return ""
    return "the save cannot serve the planted project control: no project is under construction after the first turn (the second run not made)"


PLANTS = {
    "planted": Plant("plots", "plot", lambda: PLANT, re.compile(r"planted (\d+) (\d+) (-?\d+) (-?\d+)"),
                     lambda m: dict(zip(("x", "y", "before", "after"), map(int, m.groups()), strict=True)),
                     "plot x={x} y={y} terrain {before} -> {after}", planted_plot_differs),
    "planted-project": Plant("projects", "project", lambda: dp.PLANT_PROJECT, dp.PLANTED_PROJECT,
                             lambda m: {"project": int(m.group(1)), "before": m.group(2), "after": m.group(6)},
                             "project {project} (pool progress state) {before!r} -> {after!r}", planted_project_differs, no_project_to_plant_in),
}


def record_modules(args: argparse.Namespace, recording: pathlib.Path, game_dir: pathlib.Path, launched: float, again: bool = False) -> None:
    """What the loader log of this launch says of each module of the profile, kept with the recording. It decides nothing. ``again`` replaces
    it with what the log says now: a module can fault while the game ends."""
    names = [m.name for m in pr.spec_from(args).modules]
    doc = module_state.states(module_state.launch_log(game_dir, launched), names)
    data = (json.dumps(doc, indent=1, sort_keys=True) + "\n").encode("utf-8")
    if again:
        common.atomic_write(recording / MODULES, data)
    else:
        rc.publish_new(recording / MODULES, data, "module states")


def stage_manifests(args: argparse.Namespace) -> dict[str, str]:
    """The sha256 of the manifest of each stage the profile lists, kept with the recording and read again after it: a stage rebuilt
    during a run or between two runs changes it."""
    spec = pr.spec_from(args)
    found = {}
    for stage in sorted({*spec.stages, *(m.stage for m in spec.modules if m.stage)}):
        try:
            found[stage] = saves.sha256_file(pathlib.Path(stage) / STAGE_MANIFEST)
        except OSError as exc:
            raise Incomplete(f"the {STAGE_MANIFEST} of stage {stage} cannot be read ({exc.strerror or exc}), so whether the stages change "
                             "between the runs could not be told") from exc
    return found


def reload_name(run_id: str) -> str:
    return f"replay-{run_id}"


def reload_copy(run: pr.Run, load: LH.LoadPlan) -> pathlib.Path:
    """The save the reload control loads: a copy of its own beside the launch's. The game opened a file of that folder at this very launch;
    it does not see the run folder, which its container does not share."""
    return load.copy.parent / (reload_name(run.run_id) + saves.SAVE_EXT)


def left_reload_copies(run_dir: pathlib.Path, work: pathlib.Path) -> list[pathlib.Path]:
    """What is on disk of the save copy the run's reload control recorded: the copy, or the part of one that was cut short."""
    run_id = qs.run_id_of(run_dir)
    record = None if run_id is None else saves.read_record(work, reload_name(run_id))
    if record is None:
        return []
    copy_ = pathlib.Path(record["path"])
    return [p for p in (copy_, copy_.with_name(copy_.name + saves.PART_SUFFIX)) if os.path.lexists(p)]


def drop_reload_copy(run_dir: pathlib.Path, work: pathlib.Path) -> list[str]:
    """Remove the reload control's save copy when it is provably this run's own (its name, and the record's path, sha256 and run id) and no
    game is up. Anything else is kept; returns a line for each file kept. Never raises for a file it cannot judge or remove."""
    kept = []
    for path in left_reload_copies(run_dir, work):
        why = common.game_up()
        if why is None:
            try:
                qs.check_source(path, path.parent, run_dir, work)
                if path.name != reload_name(qs.run_id_of(run_dir) or "") + saves.SAVE_EXT:
                    raise qs.QuickError("it does not have the name of this run's copy")
                path.unlink()
                continue
            except (qs.QuickError, OSError) as exc:
                why = str(exc)
        kept.append(f"the reload control's save copy {path} is left, not removed: {why}")
    return kept


def reload_same_save(repl, args: argparse.Namespace, run: pr.Run, ready: LH.Ready, load: LH.LoadPlan, first: pathlib.Path) -> None:
    """Load the save again inside the running game, from ``reload_copy``, recorded as this run's own save (``console_load`` loads nothing
    else), and hold the game to the map it showed at the first load."""
    work, sha = pathlib.Path(args.work_dir), load.sha
    target = reload_copy(run, load)
    if qs.inside(target, qs.quick_dir(ready.ini.parent)):
        raise HarnessError(f"the reload control's save copy {target} would lie in the quick-save slot; not written", EXIT_REFUSED)
    saves.write_record(work, target.stem, target, sha, run_id=run.run_id, kind="replay-reload")   # first, so that no copy is without one
    saves.prepare_save_copy(load.src, sha, target.parent, print, name=target.name)
    compat = ready.compatdata() or pathlib.Path("/nonexistent-prefix")
    witness = LW.LoadWitness(run.target.game_dir)
    witness.mark()

    def dump() -> dict:
        return md.take_dump(repl, label="replay reload", seed=None, timeout=args.dump_timeout, budget=args.budget,
                            rows_per_request=args.rows_per_request)[0]

    attempt, verdict = CL.load_and_verify(
        repl, target, md.load_dump(first), profile=target.parent, run_dir=run.run_dir, work=work,   # the save's own folder is the anchor
        to_windows=lambda p: L.windows_path_for_game(p, compat, [target.parent]), dump=dump, timeout=args.verdict_timeout,
        request_timeout=args.repl_timeout, witness=witness if witness.snapshot().capable else None)
    if verdict is None:
        raise Incomplete(f"the reload was not made: {attempt.word}: {attempt.detail}")
    if verdict.code != EXIT_OK:
        raise Incomplete(f"the reload did not load the save: {verdict.word}: {verdict.detail}")


# ------------------------------------------------------------------------------------------------------------ one run

def say_hung_quit(ended: HQ.QuitOutcome | None, run_dir: pathlib.Path) -> None:
    """A quit that hung is a FAIL, whoever ended the game afterwards and also when nobody did."""
    if ended is not None and ended.ladder is not None:
        print(f"{STEP}: {HQ.VERDICT} {HQ.REASON}: the quit hung (the record is hung-quit-*.json in {run_dir})", file=sys.stderr)


def game_end(ended: HQ.QuitOutcome | None, game_dir: pathlib.Path, launched: float) -> tuple[str, str]:
    """(CLEAN or the word for how the game of a run ended, why that gives no verdict)."""
    if ended is None or ended.ladder is not None or ended.route in ("unattributed", "gone"):
        word = "unknown" if ended is None else HQ.REASON if ended.ladder is not None else ended.route
        return word, f"the game did not end cleanly ({word}): the run is a FAIL and gives no verdict"
    word, why = loader_logs.session_end(game_dir, launched)   # a game may die after the last recorded turn, before or during the quit
    return word, f"the game's end is {word} by the loader log ({why}): the run gives no verdict"


def record_end(run_dir: pathlib.Path, word: str) -> None:
    """How the game ended, kept in each recording of the run: ``compare`` gives no verdict on one without CLEAN."""
    for name in (PASS_DIR, RELOAD_DIR):
        if (run_dir / name).is_dir():
            rc.publish_new(run_dir / name / ENDED, (json.dumps({"end": word}) + "\n").encode("utf-8"), "game end")


def play(args: argparse.Namespace, run_dir: pathlib.Path, commands: Commands, control: str | None, plant: bool, held: signal_hold.Hold) -> int:
    """The game of one applied profile run: launch with the save, record (twice with a reload control), end, restore the ini and the
    ``Saves`` folder. Returns 0 when the recording is complete and the game ended by itself, cleanly. Signals are noted (``held``) except
    while the game is loaded and played: there the first one ends the recording, and the game it launched is ended as at any other end."""
    run, client, ready = sr._start(args, STEP)
    load = LH.plan_load(args.save, args.save_copy_dir, run, pathlib.Path(args.work_dir))
    if load.sha != args.save_sha:
        raise HarnessError(f"{load.src} changed since the replay started (sha256)", EXIT_REFUSED)
    meta = {"schema": META_SCHEMA, "version": 1, "format": rd.FORMAT, "save_sha256": load.sha, "commands_sha256": commands.sha256,
            "control": control, "run": run.run_id, "stages": stage_manifests(args)}
    text, _changed = LH.edit_run_ini(ready.ini.read_bytes(), [])
    repl = sr.make_repl(args)
    repl.single_player_only, repl.menu_write = True, AL.stage_code("quit")
    tail = AL.LogTail(run.target.game_dir)
    copied = saves.prepare_save_copy(load.src, load.sha, load.copy.parent, print)
    saves_guard: SG.SavesGuard | None = None
    guard: L.IniGuard | None = None
    ended: HQ.QuitOutcome | None = None
    if held.asked() is not None:
        raise KeyboardInterrupt
    try:
        saves_guard = SG.SavesGuard(ready.ini.parent / "Saves", run.run_dir, lambda m: print(f"{STEP}: {m}"))
        with saves_guard, L.IniGuard(ready.ini, run_dir=run.run_dir, tag=LH.BACKUP_TAG, log=lambda m: print(f"{STEP}: {m}"), keep_backup=saves_guard.unseen,
                                     foreign=saves_guard.foreign) as guard:
            guard.write(text.encode("latin-1"))
            _status, token_before = repl.status()
            if held.asked() is not None:   # a signal during the Saves backup, which can take a while
                raise KeyboardInterrupt
            launched = time.time()
            proc = sr._launch(run, client, ready, args, copied, guard)   # never cut short: a game that is starting must be seen
            try:
                try:
                    held.let_through()
                    L.wait_until(lambda: repl_client.in_loaded_game(repl, token_before), args.load_timeout, proc,
                                 "the save loaded at launch (a new AgentRepl session with context: game)", poll=args.poll, sleep=time.sleep)
                    first = record_pass(repl, args, run_dir / PASS_DIR, commands, {**meta, "pass": PASS_DIR}, plant)
                    record_modules(args, run_dir / PASS_DIR, run.target.game_dir, launched)
                    if control == "reload":
                        reload_same_save(repl, args, run, ready, load, first)
                        record_pass(repl, args, run_dir / RELOAD_DIR, commands, {**meta, "pass": RELOAD_DIR}, False)
                        record_modules(args, run_dir / RELOAD_DIR, run.target.game_dir, launched)
                finally:
                    held.arm()   # a first signal here still raises, armed: the outer finally ends the game either way
            finally:
                try:
                    ended = ng.end_game(repl, tail, args, STEP, print, run, ready.ini.parent / "Logs" / "PythonErr.log")
                except (own_game.NotOwnGame, L.RunError) as exc:
                    guard.leave()
                    say_hung_quit(getattr(exc, "quit_outcome", None), run.run_dir)   # still up after the Exit Game block: a FAIL all the same
                    raise
        say_hung_quit(ended, run.run_dir)
        end, why = game_end(ended, run.target.game_dir, launched)
        for name in (PASS_DIR, RELOAD_DIR):
            if (run_dir / name / MODULES).is_file():
                record_modules(args, run_dir / name, run.target.game_dir, launched, again=True)
        copy_changed = not copied.is_file() or saves.sha256_file(copied) != load.sha
        # the launch installs the stage as it is then, which may be after the manifest was read: it must still be that one
        try:
            rebuilt = stage_manifests(args) != meta["stages"]
        except Incomplete:   # read before the launch, and not now: the stage is being rebuilt, or is gone
            rebuilt = True
        record_end(run_dir, end if end != CLEAN else "save-copy-changed" if copy_changed else STAGES_CHANGED if rebuilt else end)
        if saves_guard.failed or guard.failed:
            return EXIT_IO
        if end != CLEAN:
            raise Incomplete(why)
        if copy_changed:
            raise HarnessError(f"the save copy {copied} changed during the run (the game must only read it)", EXIT_REFUSED)
        if rebuilt:
            print(f"{STEP}: no verdict: the stages' manifests changed during the run (a stage was rebuilt): which build the game ran is not known")
            raise Incomplete("the recording names another build than the stage holds now")
        return EXIT_OK
    except KeyboardInterrupt:
        left, code = sr.after_interrupt(saves_guard, guard, ended is not None)
        print(f"{STEP}: interrupted; {left}", file=sys.stderr)
        return code
    except Exception as exc:
        if not sr.hides_failed_restore(STEP, exc, saves_guard, guard, ended is not None):
            raise
        return EXIT_IO


def asked_for_a_game(run_dir: pathlib.Path) -> bool:
    """Whether the run may have started a game: its record of launches is there, and is not just launches the manager refused. A record that
    cannot be read counts as one."""
    made = run_record.launches(run_dir)
    return os.path.lexists(run_record.game_path(run_dir)) and not (made and all(e.get("state") == "refused" for e in made))


def run_once(args: argparse.Namespace, run_dir: pathlib.Path, commands: Commands, control: str | None, plant: bool) -> int:
    """One whole run in its own run folder: apply the profile, play, restore the profile applied before. 0 when the recording is complete. From
    the apply to the verified restore a signal is never an end without a word (``signal_hold``): 130, restored, or with the command that does."""
    with signal_hold.hold() as held:
        code = _run_once(args, run_dir, commands, control, plant, held)
        return EXIT_INTERRUPTED if held.asked() is not None and code == EXIT_OK else code


def _run_once(args: argparse.Namespace, run_dir: pathlib.Path, commands: Commands, control: str | None, plant: bool, held: signal_hold.Hold) -> int:
    opts = copy.copy(args)
    opts.run_dir, opts.restage = str(run_dir), False
    code = EXIT_UNREADABLE
    try:
        code = pr.cmd_apply(opts)
        if code == EXIT_OK:
            code = play(opts, run_dir, commands, control, plant, held)
    except KeyboardInterrupt:
        print(f"{STEP}: {run_dir.name}: interrupted", file=sys.stderr)
        code = EXIT_INTERRUPTED
    except (Incomplete, dp.ReadFailed, repl_client.TurnNotPlayed, md.CensusError, L.RunError, LH.Stop, HarnessError, own_game.NotOwnGame,
            pr.RunError, SG.SavesError, AW.OldAgentRepl) as exc:
        code = getattr(exc, "code", EXIT_UNREADABLE)
        if common.game_running():
            code = EXIT_RUNNING
        elif code not in KEPT_CODES or (code == EXIT_RUNNING and asked_for_a_game(run_dir)):   # no game is up now: a wait's code 3 is a game that ended early
            code = EXIT_UNREADABLE
        print(f"{STEP}: {run_dir.name}: STOP (exit {code}): {exc}", file=sys.stderr)
    finally:
        held.arm()
        try:
            if (run_dir / pr.RUN_FILE).exists() and not (run_dir / pr.RESTORED_FILE).exists():
                if common.game_running():
                    pr.Log(run_dir, lambda m: print(f"{STEP}: {m}", file=sys.stderr))(   # to the run folder's log too: the terminal may be gone
                        f"a game is running; the run is not restored. End it {recovery.steps(run_dir)}")
                    code = code or EXIT_RUNNING
                else:
                    restored = pr.cmd_restore(opts)
                    if restored != EXIT_OK:
                        print(f"{STEP}: the profile was not restored (exit {restored}). End the run {recovery.steps(run_dir)}", file=sys.stderr)
                        code = restored
        finally:
            for line in drop_reload_copy(run_dir, pathlib.Path(args.work_dir)):   # however the run ended; it changes no exit code
                print(f"{STEP}: WARNING: {line}", file=sys.stderr)
    return code


# ------------------------------------------------------------------------------------------------------------ comparing

def recording_of(folder: pathlib.Path) -> pathlib.Path:
    return folder / PASS_DIR if not (folder / DIGESTS).is_file() and (folder / PASS_DIR).is_dir() else folder


def _meta(recording: pathlib.Path) -> dict:
    try:
        meta = json.loads((recording / META).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise rd.Unreadable(f"{recording / META}: {exc}") from exc
    if (not isinstance(meta, dict) or meta.get("schema") != META_SCHEMA or not all(k in meta for k in ("save_sha256", "commands_sha256"))
            or not isinstance(meta.get("stages", {}), dict)):
        raise rd.Unreadable(f"{recording / META}: not a {META_SCHEMA} file")
    return meta


def _first_line(a: pathlib.Path, b: pathlib.Path) -> str:
    try:
        left, right = a.read_text(encoding="ascii").splitlines(), b.read_text(encoding="ascii").splitlines()
    except (OSError, UnicodeDecodeError) as exc:
        raise rd.Unreadable(f"{a} or {b}: {exc}") from exc
    for number, (x, y) in enumerate(zip(left, right, strict=False), 1):
        if x != y:
            return f"first at line {number}: {x!r} against {y!r}"
    return f"{len(left)} records against {len(right)}"


def report_difference(a: pathlib.Path, b: pathlib.Path, diff: rd.Difference, out_dir: pathlib.Path | None) -> None:
    print(f"{STEP}: DIFFERS at turn {diff.turn} (step {diff.step}) in: {', '.join(diff.kinds)}")
    if "projects" in diff.kinds:
        try:
            for line in _first_project(turn_dir(a, diff.turn), turn_dir(b, diff.turn), diff.version):
                print(f"{STEP}: projects: {line}")
        except (OSError, ValueError) as exc:
            print(f"{STEP}: projects: the project table differs; which project cannot be shown ({exc})")
    if diff.kinds == ("projects",):
        return
    try:
        _report_detail(turn_dir(a, diff.turn), turn_dir(b, diff.turn), diff, out_dir)
    except (rd.Unreadable, md.CensusError, OSError) as exc:   # the digests decided: a detail that cannot be shown takes nothing back
        print(f"{STEP}: the detail of the difference cannot be shown ({exc}); the verdict stands", file=sys.stderr)


def project_table(turn: pathlib.Path, version: int = rd.FORMAT) -> dict[int, tuple[str, ...]]:
    """{project id: its lines} of a recorded turn of digest format ``version``: one line a project in version 1, two since."""
    each = 1 if version == 1 else 2
    ids = [int(n) for n in (turn / PROJECT_IDS).read_text(encoding="ascii").split()]
    lines = (turn / "projects.txt").read_text(encoding="ascii").splitlines()
    if len(lines) != each * len(ids):
        raise ValueError(f"{turn}: {len(lines)} project lines for {len(ids)} projects of digest format {version}")
    return {ident: tuple(lines[each * i:each * (i + 1)]) for i, ident in enumerate(ids)}


def differing_projects(a: dict[int, tuple[str, ...]], b: dict[int, tuple[str, ...]]) -> list[int]:
    return [ident for ident in sorted({*a, *b}) if a.get(ident) != b.get(ident)]


def _first_project(ta: pathlib.Path, tb: pathlib.Path, version: int) -> list[str]:
    """The first project (by id) whose text differs between the two turns. Version 1: one line, with both lines (``pool progress state``).
    Since version 2 then each differing part of its second line, and both sides' lines whole."""
    a, b = project_table(ta, version), project_table(tb, version)
    for ident in differing_projects(a, b):
        x, y = a.get(ident), b.get(ident)
        said = [f"project {ident} differs"]
        if x is None or y is None or x[0] != y[0]:
            said = [f"project {ident} differs (pool progress state): {x[0] if x else 'absent'!r} against {y[0] if y else 'absent'!r}"]
        if version == 1:
            return said
        if x and y:
            said += [f"project {ident}, {part}" for part in _detail_parts(x[1], y[1])]
        for name, lines in (("first", x), ("second", y)):
            said.append(f"project {ident}, {name} recording: " + (" / ".join(map(repr, lines)) if lines else "absent"))
        return said
    raise ValueError("the two tables hold the same lines under the same ids")


def _detail_parts(x: str, y: str) -> list[str]:
    """Each part in which two second lines differ, named: the type's numbers, then each contribution by player and source."""
    (nx, cx), (ny, cy) = rd.parse_detail(x), rd.parse_detail(y)
    parts = []
    if len(nx) != len(ny):
        parts.append(f"count of numbers: {len(nx)} against {len(ny)}")
    canal = len(nx) == len(ny) == len(rd.CANAL_NUMBERS)
    for k in range(max(len(nx), len(ny))):
        u, v = (n[k] if k < len(n) else "absent" for n in (nx, ny))
        if u != v:
            name = rd.CANAL_NUMBERS[k] if canal else f"number {k + 1}" + (f" of {len(nx)}" if len(nx) == len(ny) else "")
            parts.append(f"{name}: {u} against {v}")
    for player in sorted({*cx, *cy}):
        for i, source in enumerate(rd.SOURCES):
            u, v = (c[player][i] if player in c else "absent" for c in (cx, cy))
            if u != v:
                parts.append(f"contribution of player {player}, {source}: {u} against {v}")
    return parts


def _report_detail(ta: pathlib.Path, tb: pathlib.Path, diff: rd.Difference, out_dir: pathlib.Path | None) -> None:
    for kind in ("units", "cities"):
        if kind in diff.kinds:
            print(f"{STEP}: {kind}: {_first_line(ta / f'{kind}.txt', tb / f'{kind}.txt')}")
    map_a, map_b = md.load_dump(ta / "map.json"), md.load_dump(tb / "map.json")
    result = map_diff.compare(map_a, map_b, md.FIELDS)
    print(map_diff.counts_text(result), end="")
    if out_dir is not None:
        rc.publish_new(out_dir / f"diff-turn-{diff.turn}.json", map_diff.counts_json(result).encode("utf-8"), "map diff")
        rc.publish_new(out_dir / f"diff-turn-{diff.turn}.png", map_diff.render_diff_png(map_a, result), "map diff")


def _json_or(path: pathlib.Path, default):
    """The JSON of ``path``; ``default`` when it cannot be read or is of another type."""
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default
    return doc if isinstance(doc, type(default)) else default


def report_modules(a: pathlib.Path, b: pathlib.Path) -> dict:
    """Say, beside the verdict, which modules of the profile were active in each pass, as the loader logs state it, and return it. It never
    changes the verdict: two passes in which a module stood down can be equal and say nothing about that module."""
    first, second = (_json_or(r / MODULES, {}) for r in (a, b))
    unsaid = {"state": module_state.UNKNOWN, "why": "the recording holds no state of it"}
    for name in sorted({*first, *second}):
        said = [r.get(name) if isinstance(r.get(name), dict) else unsaid for r in (first, second)]
        states = [str(s.get("state")) for s in said]
        words = f"{states[0]} in both passes" if states[0] == states[1] else f"{states[0]} in the first pass, {states[1]} in the second"
        why = "; ".join(dict.fromkeys(str(s.get("why")) for s in said))
        note = "" if states == [module_state.ACTIVE] * 2 else " -- the verdict does not show that this module replays"
        print(f"{STEP}: module {name}: {words} ({why}){note}")
    if not first and not second:
        print(f"{STEP}: modules: which were active cannot be told (no module in the profile, or no state recorded)")
    flags = [f for r in (a, b) for f in _json_or(r.parent / "profile.json", {}).get("flags") or []]
    for flag in dict.fromkeys(flags):
        print(f"{STEP}: FLAG: {flag}")
    return {"first": first, "second": second}


def report_repeats(a: pathlib.Path, b: pathlib.Path) -> None:
    """Say, beside the verdict, which ``exec`` steps each pass sent more than once (``play_exec``). It never changes the verdict."""
    for word, recording in (("first", a), ("second", b)):
        repeated = _json_or(recording / REPEATS, {}).get("repeated")
        said = ("; ".join(map(str, repeated)) or "none") if isinstance(repeated, list) else "not recorded"
        print(f"{STEP}: steps sent again in the {word} pass: {said}")


def modules_not_active(a: pathlib.Path, b: pathlib.Path, under_test: list[str]) -> list[str]:
    """A line for each module under test that was not ``active`` in both passes, by the recordings' module states (no state is ``unknown``).
    A name that neither recording holds, when both hold states, is not a module of their profile (HarnessError, exit 2)."""
    first, second = (_json_or(r / MODULES, {}) for r in (a, b))
    names = list(dict.fromkeys(under_test))
    strangers = [n for n in names if first and second and n not in first and n not in second]
    if strangers:
        raise HarnessError(f"--under-test {', '.join(strangers)}: not a module of the recordings' profile", EXIT_USAGE)
    lines = []
    for name in names:
        states = [str(r[name].get("state")) if isinstance(r.get(name), dict) else module_state.UNKNOWN for r in (first, second)]
        if states != [module_state.ACTIVE] * 2:
            lines.append(f"module {name} was {states[0]} in the first pass, {states[1]} in the second")
    return lines


def withheld(why: str) -> NoReturn:
    """Say that the runs ended cleanly and nothing may be compared (the one line start a caller matches), and raise NoVerdict."""
    print(f"{STEP}: no verdict: {why}")
    raise NoVerdict


def projects_compared(a: pathlib.Path, b: pathlib.Path) -> bool:
    """Whether both passes read the project framework's table; a framework that answered in one of them only is no verdict."""
    for r in (a, b):
        if not (r / PROJECTS).exists():
            withheld(f"{r} has no record of whether the project table was read ({PROJECTS}): an earlier recording")
    said = [_json_or(r / PROJECTS, {}).get("compared") for r in (a, b)]
    if not all(isinstance(s, bool) for s in said):
        raise rd.Unreadable(f"{a} or {b}: no record of whether the project table was read ({PROJECTS})")
    if said[0] != said[1]:
        withheld("the project framework answered in one pass and not in the other")
    return said[0]


def compare_recordings(a: pathlib.Path, b: pathlib.Path, out_dir: pathlib.Path | None, under_test: list[str] = [],   # noqa: B006 - read only
                       expect_projects: bool = False) -> tuple[int, rd.Difference | None]:
    """(0 equal or 1 differs, the first difference). Raises NoVerdict (said here, a ``replay: no verdict: `` line) where a rule withholds the
    verdict, and rd.Unreadable for recordings that cannot be compared."""
    ma, mb = _meta(a), _meta(b)
    # first, how both games ended: the no-verdict line says that they ended cleanly
    ends = [_json_or(r / ENDED, {}).get("end") for r in (a, b)]
    for recording, end in zip((a, b), ends, strict=True):
        if end not in (CLEAN, STAGES_CHANGED):   # STAGES_CHANGED: a clean end, under a stage that was rebuilt meanwhile
            raise rd.Unreadable(f"{recording}: " + (f"its game did not end cleanly ({end})" if end else f"no record of how its game ended ({ENDED})")
                                + ": no verdict")
    for recording, end in zip((a, b), ends, strict=True):
        if end == STAGES_CHANGED:
            withheld(f"the stages' manifests changed during the run of {recording}")
    for key in ("save_sha256", "commands_sha256"):
        if ma[key] != mb[key]:
            withheld(f"the two recordings are not of the same inputs ({key} differs)")
    for recording, meta in ((a, ma), (b, mb)):
        if "stages" not in meta:
            withheld(f"{recording} holds no stage manifests: an earlier recording")
    if sorted(ma["stages"].values()) != sorted(mb["stages"].values()):
        withheld("the stages' manifests changed between the two runs (a stage was rebuilt, or another one listed): "
                 f"{ma['stages']} against {mb['stages']}")
    same_pass = ma.get("run") is not None and (ma["run"], ma.get("pass")) == (mb.get("run"), mb.get("pass"))
    if os.path.realpath(a) == os.path.realpath(b) or same_pass:
        withheld("both are the same recording: it is always equal to itself")
    lacking = modules_not_active(a, b, under_test)
    if lacking:
        report_modules(a, b)
        for line in lacking:
            print(f"{STEP}: no verdict: {line}")
        raise NoVerdict
    compared = projects_compared(a, b)
    first, second = rd.read_dump(a / DIGESTS), rd.read_dump(b / DIGESTS)
    if first[0].version != second[0].version:
        withheld(f"the two recordings are of different digest formats ({first[0].version} and {second[0].version})")
    diff = rd.first_difference(first, second)
    if diff is None:
        held = first[-1].digests["projects"][0]   # equal digests: the other pass holds as many
        if expect_projects and not held:
            print(f"{STEP}: no verdict: --expect-projects, and the last turn holds no project"
                  + ("" if compared else " (no project framework answered in the game)"))
            raise NoVerdict
        said = ("plots, units and cities; projects NOT compared: no project framework answered in the game" if not compared
                else f"plots, units, cities and projects; {held} project(s) at the last turn")
        if compared and first[0].version == 1:
            said += "; digest-format 1: a project's mode, direction, holders and contributions NOT compared"
        print(f"{STEP}: EQUAL: every digest of every turn matches ({said})")
        return EXIT_OK, None
    report_difference(a, b, diff, out_dir)
    return EXIT_DIFFERS, diff


def write_verdict(out_dir: pathlib.Path, control: str | None, code: int, diff: rd.Difference | None, modules: dict,
                  runs: list[str | None], under_test: list[str], projects: bool) -> None:
    """``runs``: the ids of the profile runs the two compared passes belong to, so that a reader can tell whose verdict it is."""
    doc = {"schema": VERDICT_SCHEMA, "version": 1, "control": control, "exit": code, "runs": runs, "modules": modules, "under_test": under_test,
           "projects_compared": projects,
           "first_difference": None if diff is None else {"step": diff.step, "turn": diff.turn, "kinds": diff.kinds}}
    rc.publish_new(out_dir / VERDICT, (json.dumps(doc, indent=1, sort_keys=True) + "\n").encode("utf-8"), "verdict")


# ------------------------------------------------------------------------------------------------------------ the verb

def out_folder(args: argparse.Namespace) -> pathlib.Path:
    """``--out-dir``, else a new folder under ``<output root>/replay``. It lies under the output root and holds no earlier run."""
    work = pathlib.Path(args.work_dir)
    out = pathlib.Path(os.path.abspath(args.out_dir)) if args.out_dir else work / STEP / pr.new_run_id()
    if not pathlib.Path(os.path.realpath(out)).is_relative_to(os.path.realpath(work)):
        raise HarnessError(f"--out-dir {out} is not under the output root {work}", EXIT_USAGE)
    taken = [n for n in ("a", "b", VERDICT) if os.path.lexists(out / n)]
    if taken:
        raise HarnessError(f"{out} already holds {', '.join(taken)}: each replay has its own folder", EXIT_USAGE)
    return out


def cmd_run(args: argparse.Namespace) -> int:
    commands = load_commands(pathlib.Path(args.commands))
    save = pathlib.Path(os.path.abspath(args.save))
    if not save.is_file():
        raise HarnessError(f"--save: not found: {save}", EXIT_IO)
    args.save, args.save_sha = str(save), saves.sha256_file(save)
    if saves.expected_save_sha(save, pathlib.Path(args.work_dir)) != args.save_sha:
        raise HarnessError(f"{save} does not match its make-save record (sha256); not used", EXIT_REFUSED)
    try:
        spec = pr.spec_from(args)
    except ValueError as exc:
        raise HarnessError(str(exc), EXIT_USAGE) from None
    if not (spec.loader or spec.modules):   # a module pulls the loader in (CMM-014 item 12)
        raise HarnessError("the profile has no --loader and no --module: without the loader's log nothing shows how the game ended, so no verdict could be given",
                           EXIT_USAGE)
    strangers = [n for n in args.under_test if n not in {m.name for m in spec.modules}]
    if strangers:
        raise HarnessError(f"--under-test {', '.join(strangers)}: not a module of the profile (--module)", EXIT_USAGE)
    up = common.game_up()
    if up:
        raise HarnessError(f"{up}; not starting", EXIT_RUNNING)
    out = out_folder(args)
    names = ["a"] if args.control == "reload" else ["a", "b"]
    probs = repl_client.repl_problems(repl_client.parse_repl_status(sr.repl_status_text(args)), need_write=True)
    if args.dry_run:
        print(f"{STEP}: DRY RUN -- nothing is applied, launched or changed.")
        print(f"runs: {', '.join(str(out / n) for n in names)}; {commands.turns} turns; save sha256 {args.save_sha[:12]}...; "
              f"control: {args.control or 'none'}")
        print("preflight: " + ("ok" if not probs else "a real run would STOP: " + "; ".join(probs)))
        return EXIT_OK
    if probs:
        for p in probs:
            print(f"{STEP}: {p}", file=sys.stderr)
        return repl_client.EXIT_REPL
    for name in names:
        code = run_once(args, out / name, commands, args.control, args.control in PLANTS and name == "b")
        if code != EXIT_OK:
            print(f"{STEP}: run {name} did not finish: no verdict", file=sys.stderr)
            return code
    first = out / "a" / PASS_DIR
    second = out / "a" / RELOAD_DIR if args.control == "reload" else out / "b" / PASS_DIR
    try:
        code, diff = compare_recordings(first, second, out, args.under_test, args.expect_projects)
    except NoVerdict:
        report_repeats(first, second)
        print(f"{STEP}: recordings in {out}; no verdict file")
        return EXIT_UNREADABLE
    modules = report_modules(first, second)
    report_repeats(first, second)
    plant = PLANTS.get(args.control)
    if plant is not None:
        if diff is not None and diff.step == PLANT_STEP and plant.kind in diff.kinds and plant.differs(first, second, diff.turn):
            print(f"{STEP}: CONTROL {args.control}: the planted difference was reported")
        else:
            print(f"{STEP}: CONTROL {args.control}: did NOT behave (the planted {plant.target} was not reported as the first difference): "
                  "no replay verdict made with this harness holds", file=sys.stderr)
            code = EXIT_CONTROL
    elif args.control == "reload":
        print(f"{STEP}: CONTROL reload: " + ("the run equals itself reloaded" if code == EXIT_OK else "did NOT behave: the run differs from "
                                             "itself reloaded"))
    write_verdict(out, args.control, code, diff, modules, [qs.run_id_of(r.parent) for r in (first, second)], args.under_test,
                  projects_compared(first, second))
    print(f"{STEP}: recordings and verdict in {out}")
    return code


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="civ4-test replay", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="command", required=True)
    r = sub.add_parser("run", help="two runs from one save and one command list, compared")
    r.add_argument("--save", required=True, help="the save both runs load at launch (never written)")
    r.add_argument("--commands", required=True, help="the command list: `turns N` and `exec FILE` lines")
    r.add_argument("--control", choices=CONTROLS, help="a control of the check instead of a plain replay: `reload` (one run against itself loaded "
                   "again), `planted` (one plot's terrain changed in the second run) or `planted-project` (one project under construction changed "
                   "in the second run; needs the project framework)")
    r.add_argument("--out-dir", help="a folder under the output root for the run folders a and b (default: a new one under replay/)")
    pr.add_target_arguments(r)
    pr.add_spec_arguments(r)
    r.add_argument("--launch-anyway", action="store_true", help="as `profile apply --launch-anyway`, for both runs")
    r.add_argument("--save-copy-dir", help=f"where the save copy loaded at launch goes (default: {config.ENV_SAVE_COPY} or [paths] save_copy_dir)")
    r.add_argument("--mod", help="the mod folder to launch (default: the mod target's own)")
    r.add_argument("--no-mod", action="store_true", help="no mod argument: the unmodded game")
    r.add_argument("--debug-tools", help=f"the civ4-debug-tools checkout (default: {config.ENV_DEBUG_TOOLS} or [paths] debug_tools)")
    r.add_argument("--mod-root", help=f"the installed mod (default: {config.ENV_MOD_ROOT} or [paths] mod_root)")
    r.add_argument("--load-timeout", type=float, default=waits.LOAD_AT_LAUNCH, help="seconds for the save to be loaded (default %(default)g)")
    r.add_argument("--turn-timeout", type=float, default=waits.TURN_WAIT_PER_TURN, help="seconds for one turn (default %(default)g)")
    r.add_argument("--verdict-timeout", type=float, default=waits.CONSOLE_LOAD_VERDICT,
                   help="seconds for the reload control's load verdict (default %(default)g)")
    r.add_argument("--poll", type=float, default=waits.VERDICT_POLL, help="seconds between polls (default %(default)g)")
    r.add_argument("--repl-timeout", type=float, default=30.0, help="seconds per AgentRepl request (default %(default)g)")
    r.add_argument("--dump-timeout", type=float, default=waits.DUMP_REQUEST_TIMEOUT, help="seconds per state read (default %(default)g)")
    r.add_argument("--budget", type=float, default=8.0, help="in-game execution budget per state read (default %(default)g)")
    r.add_argument("--rows-per-request", type=int, default=4, help="map rows asked per request (default %(default)s)")
    r.add_argument("--exit-timeout", type=float, default=900.0, help="seconds to wait for the operator to exit the game, if asked")
    r.add_argument("--quit-notice", type=float, default=HQ.QUIT_NOTICE_SECONDS, help="seconds between announcing the quit and quitting")
    r.add_argument("--quit-accept-timeout", type=float, default=waits.MODULE_ACCEPT_TIMEOUT,
                   help="seconds for the module to accept the quit before the operator is asked")
    r.add_argument("--dry-run", action="store_true", help="check the inputs and print the plan; apply and launch nothing")
    c = sub.add_parser("compare", help="compare two recordings again (offline)")
    c.add_argument("a", type=pathlib.Path)
    c.add_argument("b", type=pathlib.Path)
    for p in (r, c):
        p.add_argument("--under-test", action="append", default=[], metavar="NAME",
                       help="a module of the profile under test (repeatable): no verdict unless it was active in both passes")
        p.add_argument("--expect-projects", action="store_true",
                       help="no pass unless the project table was read and holds a project at the last turn")
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        problem = rd.comparison_problem()
        if problem:
            print(f"{STEP}: refused: {problem}", file=sys.stderr)
            return EXIT_REFUSED
        if args.command == "compare":
            a, b = recording_of(args.a), recording_of(args.b)
            try:
                code, _diff = compare_recordings(a, b, None, args.under_test, args.expect_projects)
            except NoVerdict:
                report_repeats(a, b)
                return EXIT_UNREADABLE
            report_modules(a, b)
            report_repeats(a, b)
            return code
        args.work_dir = str(config.work_dir(args.work_dir))
        return cmd_run(args)
    except rd.Unreadable as exc:
        print(f"{STEP}: unreadable or incomplete: {exc}", file=sys.stderr)
        return EXIT_UNREADABLE
    except (HarnessError, md.CensusError, ConfigError, L.RunError) as exc:
        print(f"{STEP}: {exc}", file=sys.stderr)
        return getattr(exc, "code", EXIT_USAGE)
    except OSError as exc:
        print(f"{STEP}: a file operation failed: {exc}", file=sys.stderr)
        return EXIT_IO
    except KeyboardInterrupt:   # between the runs or while comparing: no profile of a run is in place (run_once ends its own run)
        print(f"{STEP}: interrupted: no verdict", file=sys.stderr)
        return EXIT_INTERRUPTED
    except Exception:  # noqa: BLE001 - said in full; its exit code must not read as a verdict
        traceback.print_exc()
        print(f"{STEP}: an unexpected error: no verdict", file=sys.stderr)
        return EXIT_CRASHED


if __name__ == "__main__":
    raise SystemExit(main())

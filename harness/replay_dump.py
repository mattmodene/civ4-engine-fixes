"""The state the two-run replay digests, read from the loaded game through AgentRepl (read only: every request passes civ4-debug-tools'
``check_readonly``). Plots come from the whole-map dump (``map_dump.take_dump``, AUT-005), which is also what is kept for ``mapdiff``;
units and cities are read here, player by player, a page at a time (halved when a request overruns the game's budget or its reply is cut),
and every page is checked against the counts the game gave.

The project table is read from the project framework's own text functions, ``civgp_c2c_replaytext.project_lines()`` and
``project_detail_lines()`` of civ4-great-projects (a project's first and second line), live and not from the stored text, in one request. It
is the one request here sent in write mode: read-only mode refuses ``import``. It changes nothing and
draws no random number. In a game without the framework the table is empty and said not to be compared; a framework that cannot give its
table (not wired, not started, degraded, a record of an unknown type), or offers no ``project_detail_lines``, makes the run incomplete,
never an empty table.

The requests are Python 2.4 syntax (the game's Python).
"""

from __future__ import annotations

import dataclasses
import pathlib
import re
import sys
from typing import Any

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))  # python3 -I does not add the script folder
import common  # noqa: E402
import map_dump as md  # noqa: E402
import replay_digest as rd  # noqa: E402
import waits  # noqa: E402

PAGE = 500   # units or cities asked per request at first
HEADER = ("g = gc.getGame()\nm = gc.getMap()\nprint('turn=%d' % g.getGameTurn())\nprint('width=%d' % m.getGridWidth())\n"
          "for p in range(gc.getMAX_PLAYERS()):\n    pl = gc.getPlayer(p)\n    if pl.isEverAlive():\n"
          "        print('player %d %d %d' % (p, pl.getNumUnits(), pl.getNumCities()))\n")
TURN = "print('turn=%d' % gc.getGame().getGameTurn())\n"
# Whether the game reseeds its random numbers on each load, which makes two loads of one save differ. Caveman2Cosmos's name first, then
# the unmodded game's; a game with neither answers nothing.
SEED_OPTION = """g = gc.getGame()
for name in ('GAMEOPTION_COMBAT_NEW_RANDOM_SEED', 'GAMEOPTION_NEW_RANDOM_SEED'):
    i = gc.getInfoTypeForString(name)
    if i >= 0:
        print('seedoption %d' % g.isOption(i))
        break
"""
PROJECT_MODULE = "civgp_c2c_replaytext"
PROJECTS = """try:
    import civgp_c2c_replaytext
except ImportError:
    import sys
    if 'civgp_c2c_replaytext' not in str(sys.exc_info()[1]):
        raise
    print('projects absent')
else:
    if not hasattr(civgp_c2c_replaytext, 'project_detail_lines'):
        print('projects without project_detail_lines')
    else:
        n = 0
        for ident, lines in civgp_c2c_replaytext.project_lines():
            for line in lines:
                print('project %d %s' % (ident, line))
            n = n + 1
        print('end projects %d' % n)
        n = 0
        for ident, lines in civgp_c2c_replaytext.project_detail_lines():
            for line in lines:
                print('detail %d %s' % (ident, line))
            n = n + 1
        print('end details %d' % n)
"""
PROJECT_BODY = r"(-?\d+) (-|\d+(?:,\d+)*) (-?\d+)"   # pool, progress, state
PROJECT_LINE = re.compile(r"project (\d+) " + PROJECT_BODY)
DETAIL_LINE = re.compile(r"detail (\d+) (.+)")        # the second line, whose form is replay_digest.DETAIL
# The planted project difference (write mode): the first project (by id) under construction that still needs work gets up to one hammer of its
# sponsor's production in its pool, by the framework's own add_work and update, which check the record and keep the contributions equal to
# the pool and the progress (a pool changed alone is refused). The next turn's step moves the pool into a segment, or leaves it in the pool
# while the project is paused (a dig plot that is neither the sponsor's nor a partner's); nothing takes it back. It prints the project's line
# before and after, and `noplant ...` where there is nothing to plant in.
PLANT_PROJECT = """import civgp_c2c_replaytext
import civgp_c2c_storage
import civgp_core_progress
import civgp_core_records
before = dict(civgp_c2c_replaytext.project_lines())
framework = civgp_c2c_storage.live_session().framework
chosen = None
for ident in framework.table.ids():
    record = framework.table.projects[ident]
    if record.state == civgp_core_records.STATE_UNDER_CONSTRUCTION and civgp_core_progress.work_needed(record) > 0:
        chosen = record
        break
if len(before) == 0:
    print('noplant the project table is empty')
elif chosen is None:
    print('noplant no project under construction still needs work, of %d' % len(before))
else:
    changed = chosen.copy()
    work = min(100, civgp_core_progress.work_needed(changed))
    civgp_core_progress.add_work(changed, changed.sponsor, 'production', work, framework.clock.turn(), [])
    if framework.update(changed):
        after = dict(civgp_c2c_replaytext.project_lines())
        print('planted project %d before %s after %s' % (changed.id, before[changed.id][0], after[changed.id][0]))
    else:
        print('noplant the framework did not take the change')
"""
PLANTED_PROJECT = re.compile(rf"planted project (\d+) before ({PROJECT_BODY}) after ({PROJECT_BODY})")   # one line of the reply
UNDER_CONSTRUCTION = "1"   # the state field of a project's line (the framework's STATE_UNDER_CONSTRUCTION)

# (first, next, the line) of each kind a player owns
WALKS = {
    "units": ("firstUnit", "nextUnit",
              "print('units %d %d %d %d %d %d' % (o.getOwner(), o.getID(), o.getUnitType(), o.getY() * W + o.getX(), o.getMoves(), o.getDamage()))"),
    "cities": ("firstCity", "nextCity",
               "print('cities %d %d %d %d %d' % (o.getOwner(), o.getID(), o.getY() * W + o.getX(), o.getPopulation(), o.getProductionProgress()))"),
}
WIDTHS = {"units": 6, "cities": 5}


class ReadFailed(Exception):
    """The game's state could not be read whole: the run is incomplete."""


def page_request(kind: str, player: int, skip: int, take: int) -> str:
    """One page of ``player``'s units or cities (``skip`` passed over, at most ``take`` printed), closed by ``end <kind> <walked>``."""
    first, nxt, line = WALKS[kind]
    return (f"W = gc.getMap().getGridWidth()\npl = gc.getPlayer({int(player)})\nn = 0\no, it = pl.{first}(False)\nwhile o:\n"
            f"    if n >= {int(skip)} and n < {int(skip) + int(take)}:\n        {line}\n    n = n + 1\n    o, it = pl.{nxt}(it, False)\n"
            f"print('end {kind} %d' % n)\n")


def _ask(repl: Any, code: str, timeout: float, budget: float) -> tuple[int, str, str]:
    return repl.request(code, timeout=timeout, budget=budget)


def _walk(repl: Any, kind: str, player: int, expected: int, timeout: float, budget: float) -> list[tuple[int, ...]]:
    got: list[tuple[int, ...]] = []
    take = PAGE
    while len(got) < expected:
        rc, out, err = _ask(repl, page_request(kind, player, len(got), take), timeout, budget)
        rows = [tuple(int(v) for v in m.split()) for m in re.findall(rf"^{kind} ((?:-?\d+ ?)+)$", out, re.M)]
        end = re.search(rf"^end {kind} (\d+)$", out, re.M)
        want = min(take, expected - len(got))
        if rc == 0 and end is not None and int(end.group(1)) == expected and len(rows) == want and all(len(r) == WIDTHS[kind] for r in rows):
            got += rows
            continue
        if rc == 0 and end is not None and int(end.group(1)) != expected:
            raise ReadFailed(f"player {player} has {end.group(1)} {kind}, the game counted {expected} just before (the state is moving)")
        if take == 1 or rc == common.RAISED:
            raise ReadFailed(f"the {kind} of player {player} could not be read (civ4dbg exit {rc}: {(err or out).strip()[-300:]})")
        take = max(1, take // 2)
    return got


def read_new_seed_option(repl: Any, *, timeout: float, budget: float) -> bool:
    """Whether the loaded game takes a new random seed on each load. Raises ReadFailed when that cannot be told."""
    rc, out, err = _ask(repl, SEED_OPTION, timeout, budget)
    answer = re.fullmatch(r"seedoption ([01])\s*", out)
    if rc != 0 or answer is None:
        raise ReadFailed(f"whether the game takes a new random seed on reload could not be read (civ4dbg exit {rc}: {(err or out).strip()[-300:]})")
    return answer.group(1) == "1"


def read_projects(repl: Any, *, timeout: float, budget: float) -> tuple[bool, list[tuple[int, int, tuple[int, ...], int, str]]]:
    """(whether the framework is there, its project records as ``rd.projects_text`` takes them). Raises ReadFailed when the framework is there
    and its table cannot be read whole, both lines of every project, or it offers no second lines."""
    rc, out, err = repl.request(PROJECTS, write=True, timeout=timeout, budget=budget)
    if rc == 0 and out.strip() == "projects absent":
        return False, []
    if rc == 0 and re.search(r"^projects without project_detail_lines$", out, re.M):
        raise ReadFailed(f"the framework in the game offers no {PROJECT_MODULE}.project_detail_lines, which digest-format {rd.FORMAT} needs "
                         "for a project's second line")
    failed = ReadFailed(f"the framework's project table could not be read (civ4dbg exit {rc}: {(err or out).strip()[-300:]})")

    def lines_of(word: str, end_word: str, form: re.Pattern[str]) -> list[re.Match[str]]:
        end = re.search(rf"^end {end_word} (\d+)$", out, re.M)
        rows = [form.fullmatch(line) for line in out.splitlines() if line.startswith(word + " ")]
        found = [m for m in rows if m]
        ids = [int(m.group(1)) for m in found]
        if rc != 0 or end is None or len(found) != len(rows) or len(ids) != int(end.group(1)) or ids != sorted(set(ids)):
            raise failed
        return found

    firsts, details = lines_of("project", "projects", PROJECT_LINE), lines_of("detail", "details", DETAIL_LINE)
    if [m.group(1) for m in firsts] != [m.group(1) for m in details]:
        raise failed
    try:
        for m in details:
            rd.parse_detail(m.group(2))
    except ValueError:
        raise failed from None
    return True, [(int(m.group(1)), int(m.group(2)), () if m.group(3) == "-" else tuple(int(v) for v in m.group(3).split(",")), int(m.group(4)),
                   d.group(2)) for m, d in zip(firsts, details, strict=True)]


@dataclasses.dataclass
class State:
    """One turn's state as read: the game's turn, the map dump, the four canonical texts, whether the project framework answered and the ids of
    its projects in the order of their lines (the lines hold none)."""

    turn: int
    dump: dict
    texts: dict[str, str]
    framework: bool
    project_ids: list[int]


def read_state(repl: Any, *, timeout: float = waits.DUMP_REQUEST_TIMEOUT, budget: float = 8.0, rows_per_request: int = 4) -> State:
    """Read the whole state of one turn. Raises ReadFailed when any part cannot be read whole, or the turn moved during the read."""
    rc, out, err = _ask(repl, HEADER, timeout, budget)
    head = dict(re.findall(r"^(turn|width)=(\d+)$", out, re.M))
    if rc != 0 or set(head) != {"turn", "width"}:
        raise ReadFailed(f"no game answers the state header (civ4dbg exit {rc}: {(err or out).strip()[:200]})")
    players = [(int(p), int(u), int(c)) for p, u, c in re.findall(r"^player (\d+) (\d+) (\d+)$", out, re.M)]
    if not players:
        raise ReadFailed("the game lists no player")
    try:
        dump, _timings = md.take_dump(repl, label=f"replay turn {head['turn']}", seed=None, timeout=timeout, budget=budget,
                                      rows_per_request=rows_per_request)
    except md.CensusError as exc:
        raise ReadFailed(f"the map dump failed: {exc}") from exc
    units: list[tuple[int, ...]] = []
    cities: list[tuple[int, ...]] = []
    for player, n_units, n_cities in players:
        units += _walk(repl, "units", player, n_units, timeout, budget)
        cities += _walk(repl, "cities", player, n_cities, timeout, budget)
    framework, projects = read_projects(repl, timeout=timeout, budget=budget)
    rc, out, err = _ask(repl, TURN, timeout, budget)
    after = re.search(r"^turn=(\d+)$", out, re.M)
    if rc != 0 or after is None or after.group(1) != head["turn"]:
        raise ReadFailed(f"the turn moved or could not be read while the state was read (before {head['turn']}, civ4dbg exit {rc})")
    texts = {"plots": rd.plots_text(dump), "units": rd.units_text(units),   # type: ignore[arg-type]  # widths checked in _walk
             "cities": rd.cities_text(cities), "projects": rd.projects_text(projects)}   # type: ignore[arg-type]
    return State(int(head["turn"]), dump, texts, framework, [p[0] for p in projects])

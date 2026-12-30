"""Whether the game that is up is the run's own: the one rule every step that touches a game goes through.

A run never drives, sends a request to, asks to quit or signals a game that is not PROVEN to be its own. Such a game may be the player's own
session, so the run stops, names its pid and the reason, leaves it running and the ``Saves`` backup open, and says what to do.

``standing`` judges it from two sources only: the run's record (``run_record``: the recorded game and what ``saves_guard.judge_game`` decided
about it) and the process table (``common.games_up``). Four answers:

* ``OWN``: the recorded game is proven, alive with its recorded start time, and the only game up.
* ``WAITING``: a launch of the run is on its way and nothing is decided yet (the manager was called, or the game is being judged). It ends by an
  event: the record changes, or the launching process ends.
* ``NO_GAME``: no game process is up.
* ``FOREIGN``: anything else that is up: a game of an unproven launch, one no launch recorded, a second one beside the run's own, an
  unreadable process table.

Where it is enforced, so that no caller can miss it: ``run_record.read_game`` (it never hands out an unproven game), ``launch_hold.start_game``
(it raises when the game that came up is not proven), ``repl_client.Repl`` (``drive_gate`` before every request to the game) and ``hung_quit``
(``quit_game`` before it stages the quit, ``scope_problem`` before a signal).

A game its developer started and named (``civ4-test attach``) has its own go-ahead and no run: attach is refused while a run holds the lock,
and no run launches without the lock, so ``drive_gate`` tells the two apart by the lock alone. Without a lock it lets the request through.

Standard library only. Nothing here starts, stops, signals or writes anything.
"""

from __future__ import annotations

import dataclasses
import os
import pathlib
import sys
from collections.abc import Callable

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))  # python3 -I does not add the script folder
import common  # noqa: E402
import profile_run  # noqa: E402
import recovery  # noqa: E402
import run_lock  # noqa: E402
import run_record  # noqa: E402

OWN, WAITING, NO_GAME, FOREIGN = "own", "waiting", "no-game", "foreign"
EXIT_NOT_OWN = run_record.EXIT_REFUSED


def next_steps(run_dir: str | os.PathLike[str]) -> str:
    """What the owner does after a run stopped at a game that is not proven to be its own."""
    return f"if it is your own game, play on: nothing of the run touches it. The run is ended {recovery.steps(run_dir)}"


class NotOwnGame(common.HarnessError):
    """A game that is not proven to be the run's is up: the run stops. ``why`` names the pid and the reason, ``next_steps`` what to do."""

    def __init__(self, why: str, run_dir: str | os.PathLike[str]) -> None:
        self.why = (f"{why}. It is left running: nothing is sent to it, it is not asked to quit and not signalled, and the Saves backup of the "
                    "run stays open")
        self.next_steps = next_steps(run_dir)
        super().__init__(f"{self.why}. NEXT: {self.next_steps}", EXIT_NOT_OWN)


@dataclasses.dataclass(frozen=True)
class Standing:
    word: str
    why: str = ""
    record: dict | None = None   # the run's game record, for OWN only


def _pids(games: list[tuple[int, str | None]]) -> str:
    return "pid " + ", ".join(str(pid) for pid, _start in games)


def _launcher_gone(entry: dict) -> bool:
    return entry.get("launcher_start") is not None and run_lock.pid_start(entry.get("launcher_pid")) != entry["launcher_start"]


def standing(run_dir: str | os.PathLike[str], state_fn: Callable[[], common.GameState] | None = None) -> Standing:
    """See the module text. A record that is there and cannot be read makes every game that is up FOREIGN."""
    run_dir = pathlib.Path(run_dir)
    games = common.games_up(state_fn)
    if not games:
        return Standing(NO_GAME, "no game is running")
    if any(pid == 0 for pid, _start in games):
        return Standing(FOREIGN, "the process table cannot be read, so which game is running is not known")
    entries = run_record.launches(run_dir)
    try:
        record = run_record.read_game(run_dir)
    except run_record.UnprovenGame as exc:
        beside = [g for g in games if g != (exc.pid, exc.pid_start)]
        if len(beside) == len(games):
            return Standing(FOREIGN, f"{_pids(games)}: a game is running that no launch of this run recorded as its own")
        return Standing(FOREIGN, str(exc) + (f"; also running: {_pids(beside)}" if beside else ""))
    except run_record.RunRecordError as exc:
        return Standing(FOREIGN, f"{_pids(games)}: a game is running and the run's record of its own cannot be read ({exc})")
    if record is None:
        newest = entries[-1] if entries else None
        if newest is not None and newest.get("state") in ("announced", "asked", "seen") and not _launcher_gone(newest):
            return Standing(WAITING, "a launch of this run is not finished: its game is not recorded and judged yet")
        return Standing(FOREIGN, f"{_pids(games)}: a game is running that no launch of this run recorded as its own")
    others = [g for g in games if g != (record["pid"], record["pid_start"])]
    if others:
        return Standing(FOREIGN, f"{_pids(others)}: a game is running that is not the one this run launched (pid {record['pid']}"
                        + (", which has ended)" if len(others) == len(games) else ", also running)"))
    return Standing(OWN, "", record)


def require(run_dir: str | os.PathLike[str], state_fn: Callable[[], common.GameState] | None = None) -> Standing:
    """``standing``, raising ``NotOwnGame`` for FOREIGN."""
    found = standing(run_dir, state_fn)
    if found.word == FOREIGN:
        raise NotOwnGame(found.why, run_dir)
    return found


def drive_gate(run_dir: str | os.PathLike[str] | None = None) -> str | None:
    """Asked before every request to the game. None: go on (the run's own game, or no run at all: an attached game, the owner's own tool). A
    text: nothing can be asked yet or any more (no game, a launch not finished), which the caller treats as "no answer". Raises
    ``NotOwnGame`` when the game that is up is not proven to be the run's. The run is ``run_dir``, else the one that holds the run lock."""
    if run_dir is None:
        root = profile_run.run_root()
        present, fields = run_lock.read_lock(root)
        if not present:
            return None
        if fields is None:
            if not common.games_up():
                return "no game is running"
            raise common.HarnessError(f"a game is running and {run_lock.lock_path(root)} is not a readable run lock, so whose game it is cannot be "
                                      "told; nothing is sent to it. NEXT: find the run the lock belongs to, or ask the owner", EXIT_NOT_OWN)
        run_dir = fields["run_dir"]
    found = require(run_dir)
    return None if found.word == OWN else found.why

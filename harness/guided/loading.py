"""What ``Flow.load_named`` needs from the run (``LoadContext``) and what it reports (``LoadResult``).

AUT-002 (2026-12-13) decides the routes; ``Flow.load_named`` in ``flow.py`` follows them. This module only carries the data, so a test can
give the flow its seams (the relaunch, the dump, the status reader) without touching the real run:

* ``repl``: AgentRepl's client (``status_fields``, ``request``); ``tail``: the loader-log tail (``automation_log.LogTail``);
* ``run`` / ``client``: the profile run and its manager client, for the relaunch (``lifecycle.quit_and_relaunch``);
* ``dump``: takes a fresh whole-map dump (the verdict's evidence); ``to_windows``: host path -> the game's path;
* ``relaunch``: ``lifecycle.quit_and_relaunch`` by default; ``agent_launched``: whether the run launched this game (its
  ``run-game.json`` holds one), which is what lets the harness quit and relaunch it. An attached game is never relaunched.
"""

from __future__ import annotations

import dataclasses
import pathlib
from collections.abc import Callable
from typing import Any

import load_witness
import run_record as rr
import waits

ROUTE_CONSOLE, ROUTE_RELAUNCH, ROUTE_OPERATOR = "console", "relaunch", "operator"
VERDICT_FAIL = "FAIL"      # a hung quit ended by the ladder (`hung-quit`): recorded, and nothing goes on


@dataclasses.dataclass
class LoadContext:
    repl: Any
    tail: Any
    run_dir: pathlib.Path
    profile: pathlib.Path
    work: pathlib.Path
    to_windows: Callable[[pathlib.Path], str | None]
    dump: Callable[[], dict[str, Any]]
    run: Any = None
    client: Any = None
    save_copy_dir: str | None = None
    mod: str | None = None
    no_mod: bool = False
    err_log: pathlib.Path | None = None
    timeout: float = waits.LAUNCH_LOAD_VERDICT   # the load verdict's window (AUT-002 Decision 5): covers a relaunch with the save loaded at launch (waits.py)
    poll: float = waits.VERDICT_POLL
    relaunch: Callable[..., Any] | None = None
    witness: Any = None              # a `load_witness.LoadWitness`; built from the tail's game folder when not given (see __post_init__)

    def __post_init__(self) -> None:
        """The automation module's map line proves a same-turn reload, which `game_epoch` cannot (run s5-20261215; owner ruling 2026-12-15:
        the only witness): every context over a tail that names its game folder carries a witness of it. A tail with none (a fake, or no log reader) gives no witness."""
        game_dir = getattr(self.tail, "game_dir", None)
        if self.witness is None and game_dir is not None:
            self.witness = load_witness.LoadWitness(game_dir)

    def agent_launched(self) -> bool:
        """The run launched this game: its ``run-game.json`` holds one. A game with no such record is an attached one (or none)."""
        return rr.read_game(self.run_dir) is not None


@dataclasses.dataclass
class LoadResult:
    """How a named load went. ``route`` is ``console``, ``relaunch`` or ``operator``; ``word`` is the verdict word (``loaded``,
    ``wrong-game``, ``not-loaded``, ``unverified``), or ``FAIL`` (a hung quit), or the console's own word when no verdict was run
    (``unknown-reply``). Only ``loaded`` is a success; ``called`` is never a result. ``why_route`` says what chose the route."""

    route: str
    word: str
    detail: str = ""
    why_route: str = ""
    refusal: str | None = None       # the console template's or the harness's refusal word that sent the load to the operator
    tainted: bool = False

    @property
    def ok(self) -> bool:
        return self.word == "loaded"

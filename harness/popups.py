"""The popup policy of a test run (AUT-003 decision 11): a run's own game gets past its popups by itself.

Opt-in and off by default: nothing happens until a driver builds a ``PopupPolicy`` for its run folder and calls ``prepare``. Every send is refused
unless that run holds the run lock AND the game that is up is proven to be the run's own (``own_game``), so it never acts on a game a person is
playing, an attached developer's game included. In the game the policy lives for ``lease`` seconds after the last ``prepare`` and is then put back
by itself; ``disarm`` puts it back at once. Loading a save or starting a game ends it there, and nothing of the earlier game's options
or cities is written into the new one.

First prevent, then answer in advance; an engine popup already on screen cannot be answered through the game's Python (``name_left`` names what is
left for the operator). The in-game half is ``popup_policy_ingame.py``, sent as one write request. Kinds (``KINDS``) can be kept by a run that
studies them or answers them itself.

A driver calls ``prepare`` once the game is up, after every load (a save carries its own game options) and before every turn it ends.

Standard library only.
"""

from __future__ import annotations

import dataclasses
import pathlib
import re
import sys
from collections.abc import Callable, Iterable

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))  # python3 -I does not add the script folder
import common  # noqa: E402
import own_game  # noqa: E402
import profile_run  # noqa: E402
import run_lock  # noqa: E402

SNIPPET = pathlib.Path(__file__).resolve().parent / "popup_policy_ingame.py"
KINDS = ("events", "city_names", "city_capture", "python_popups", "screens", "great_person", "research", "production", "diplomacy")
LEASE_SECONDS = 1800.0
EXIT_FAILED = 1


class PopupError(common.HarnessError):
    """The game did not take the policy (the request failed, or the game refused it)."""


class PopupsRefused(PopupError):
    """Not the game of a running test run: nothing was sent."""


@dataclasses.dataclass(frozen=True)
class Report:
    kinds: dict[str, str]                        # kind -> "on", "kept" or "failed: <why>"
    log: list[tuple[str, str, str]]              # (kind, choice, detail) of every popup prevented or answered since the last report
    blockers: list[str]                          # what still asks for a choice or covers the screen, by name


def require_run(run_dir: pathlib.Path) -> None:
    """Raises ``PopupsRefused`` unless ``run_dir`` holds the run lock and the game that is up is proven to be that run's."""
    present, fields = run_lock.read_lock(profile_run.run_root())
    if not present or fields is None or pathlib.Path(fields["run_dir"]).resolve() != pathlib.Path(run_dir).resolve():
        raise PopupsRefused(f"popups: refused, {run_dir} does not hold the run lock: the popup policy is for a running test run only",
                            own_game.EXIT_NOT_OWN)
    found = own_game.standing(run_dir)
    if found.word != own_game.OWN:
        raise PopupsRefused(f"popups: refused, the game is not proven to be this run's own ({found.why}); nothing was sent", own_game.EXIT_NOT_OWN)


def snippet(action: str, run: str, keep: Iterable[str], lease: float) -> str:
    params = {"action": action, "run": run, "keep": sorted(keep), "lease": float(lease)}
    return f"# snippet: popup_policy\nPARAMS = {params!r}\n" + SNIPPET.read_text(encoding="utf-8")


def parse(text: str) -> Report:
    kinds = dict(re.findall(r"^popups_kind=(\w+) (.*?)\s*$", text, re.M))
    log = [(k, c, d) for k, c, d in re.findall(r"^popups_log=([^|\n]*)\|([^|\n]*)\|(.*?)\s*$", text, re.M)]
    return Report(kinds, log, [b.strip() for b in re.findall(r"^popups_blocker=(.*)$", text, re.M)])


class PopupPolicy:
    """One run's popup policy. ``env`` needs ``request(code, write=..., timeout=...)`` (a guided env or ``repl_client.Repl``)."""

    def __init__(self, run_dir: pathlib.Path, env, say: Callable[[str], None], keep: Iterable[str] = (), lease: float = LEASE_SECONDS,
                 gate: Callable[[pathlib.Path], None] = require_run):
        unknown = sorted(set(keep) - set(KINDS))
        if unknown:
            raise ValueError(f"popups: unknown kind(s) to keep: {', '.join(unknown)} (kinds: {', '.join(KINDS)})")
        self.run_dir, self.env, self.say = pathlib.Path(run_dir), env, say
        self.keep, self.lease, self.gate = tuple(keep), lease, gate
        self.armed = False
        self.kinds: dict[str, str] = {}
        self.blockers: list[str] = []
        self.handled: list[tuple[str, str, str]] = []   # every popup prevented or answered in this run, for the run's report

    def _send(self, action: str, step: str, timeout: float) -> Report:
        self.gate(self.run_dir)
        rc, out, err = self.env.request(snippet(action, self.run_dir.name, self.keep, self.lease), write=True, timeout=timeout)
        refused = re.search(r"^popups_refused=(.*)$", out, re.M)
        if refused:
            raise PopupsRefused(f"popups: the game refused the policy: {refused[1].strip()}", own_game.EXIT_NOT_OWN)
        if rc != 0 or not re.search(r"^popups_ok=1\s*$", out, re.M):
            raise PopupError(f"popups: the request did not complete (console exit {rc}): {(out + err).strip()[-300:]}", EXIT_FAILED)
        report = parse(out)
        prefix = f"{step}: " if step else ""
        for kind, state in report.kinds.items():
            if self.kinds.get(kind) != state:
                self.say(f"{prefix}popups: {kind} {state}")
        self.kinds.update(report.kinds)
        for kind, choice, detail in report.log:
            self.say(f"{prefix}popups: {kind}: {choice} ({detail})")
        self.handled.extend(report.log)
        self.blockers = report.blockers
        return report

    def prepare(self, step: str = "", timeout: float = 60.0) -> Report:
        """Arm or renew the policy and answer in advance what the game would ask (research, production). Idempotent."""
        report = self._send("apply", step, timeout)
        self.armed = True
        return report

    def disarm(self, step: str = "", timeout: float = 60.0) -> Report | None:
        """Put back everything the policy changed. Does nothing when it was never armed or no game is up (the change died with the game)."""
        if not self.armed or not common.game_running():
            self.armed = False
            return None
        report = self._send("disarm", step, timeout)
        self.armed = False
        return report

    def name_left(self, left: int | None) -> list[str]:
        """What is left up, by name: the state's blockers of the last ``prepare`` and, for a count they do not explain, the engine popup
        whose type the game's Python cannot read. Empty when nothing is left."""
        out = list(self.blockers)
        screens = sum(1 for b in out if b.startswith("screen up:"))
        if left is not None and left > screens:
            kept = [k for k, v in self.kinds.items() if v != "on"]
            out.append(f"{left - screens} popup(s) the game's Python cannot name (an engine popup already on screen; a choice such as "
                       "disband or keep a city, a vote or a trait, or one of a kind this run does not prevent"
                       + (f": {', '.join(kept)}" if kept else "") + ")")
        return out

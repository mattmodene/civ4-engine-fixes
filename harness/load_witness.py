"""Load evidence from the loader's session log: two sources, either one suffices (owner decision 2026-12-18; the automation
module's line is not the only witness). The first is the loader's own ``phase=map-event event=ready ...
loads=<n>`` line (`loader_map_line`, shared with the guided flow; written while the loader's map watch is armed, with or without the
automation module: a content package arms it too). The second is the automation module's line, below. Both carry the loader's own
counters, so they agree except that the module writes at its tick, after the loader: a difference that lasts is ``unverified``.

``game_epoch`` (AgentRepl ``_track_game``) rises only when the context goes to ``game``, the map shape changes or the turn falls, so a
quick-load of the same save at the same turn in a running game never moves it (run s5-20261215). What does see every load is the
loader's map watch (SDK ABI 1.3): it classifies the exe's map calls and closes each map with a ``ready`` event, which the automation
module (``modules/automation/core/map_report.h``, AUT-002 Decision 5) writes as one line, through the loader's log as
``... mod: level=info module=automation automation: <text>``:

    automation: map-ready origin=<new-map|load|none|unknown> game=<n> new-maps=<n> loads=<n> resets=<n> missed=<n>
    automation: map-watch state=<on|pending|unavailable> game=<n> loads=<n> missed=<n>     (its first tick, then on each change)
    automation: map-watch state=unknown status=<n>
    automation: map-watch off reason=register-refused status=<n>

The counters are the loader's own, for the whole game process: ``loads`` counts the maps closed as loads, ``missed`` the map calls the
watch could not place. So the witness reads the newest counters, not a count of lines: the loads since the mark are ``loads`` now minus
``loads`` at the mark, and a ``missed`` that rose since the mark means the watch lost track of a map call, so no verdict can rest on it.

It can see a load only while the watch is ON: a ``map-ready`` line, or a newest ``map-watch state=on`` line. A watch that is pending,
unavailable or refused, or a log with no automation map line at all (the module absent, disabled, or too old for the watch), sees
nothing, and ``capable`` says so, so that a verdict can say it cannot see a load rather than that nothing loaded. No other module's line
counts (owner ruling 2026-12-15). Read only; standard library only.
"""

from __future__ import annotations

import dataclasses
import pathlib
import re
import sys
from collections.abc import Callable

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))  # python3 -I does not add the script folder
import automation_log as AL  # noqa: E402
import loader_logs  # noqa: E402
import loader_map_line as LM  # noqa: E402

NO_WITNESS = "no-witness"   # the word of the up-front refusal, shared by `auto load` and `spike await-load`
EXIT_NO_WITNESS = 24        # its exit code: neither the loader's map watch nor the automation module's watch is armed, so nothing is waited for


def no_witness_refusal(command: str, consequence: str) -> str:
    """The one refusal text of a command that would wait for a load no armed witness could see (AUT-002 Decision 5).
    ``command`` is the line prefix (``auto: load``, ``await-load``); ``consequence`` says what was not done (``nothing was sent``)."""
    return (f"{command}: {NO_WITNESS}: neither the loader's map watch (`phase=map-watch interposing`) nor the automation module's map watch "
            f"is on in the newest loader log, so a same-turn reload could not be seen and `game_epoch` alone may not move; {consequence} "
            "(arm a watch: a loaded module or content package registers one)")


_PREFIX = r"\bmodule=" + AL.MODULE_ID + r" automation: "
READY_LINE = re.compile(_PREFIX + r"map-ready origin=(?P<origin>[a-z-]+) game=(?P<game>\d+) new-maps=(?P<new_maps>\d+) "
                        r"loads=(?P<loads>\d+) resets=(?P<resets>\d+) missed=(?P<missed>\d+)\b")
STATE_LINE = re.compile(_PREFIX + r"map-watch (?:state=(?P<state>on|pending|unavailable|unknown)"
                        r"(?: game=\d+ loads=(?P<loads>\d+) missed=(?P<missed>\d+))?|(?P<off>off)\b)")


@dataclasses.dataclass(frozen=True)
class Reading:
    """What the newest session log says now, against the mark. ``loads`` is None when there is no log, and 0 before any ``mark()``."""
    loads: int | None   # maps closed as loads since the mark
    missed: int         # map calls the watch could not place, since the mark
    capable: bool       # the watch is ON, so a load would have been seen
    state: str          # "on" when either source is armed; else the module's newest watch word (pending, unavailable, unknown, off, "absent")
    disagree: bool = False      # both sources are armed and count a different number of loads since the mark (``loads`` is the lower)
    via: tuple[str, ...] = ()   # the sources that counted a load since the mark: "loader", "module"
    loader_state: str = "pending"   # the loader's own map-watch word: on, unavailable or pending


def counters(text: str) -> tuple[int, int, str]:
    """(loads, missed, watch word) from the newest automation map lines of one session log's text. The counters are the newest a line
    gave (they only grow within one process); the word is the newest state line's, ``on`` after a ``map-ready`` line, else ``absent``."""
    loads = missed = 0
    state = "absent"
    lines = sorted([(m.start(), True, m) for m in READY_LINE.finditer(text)] + [(m.start(), False, m) for m in STATE_LINE.finditer(text)],
                   key=lambda e: e[0])
    for _at, ready, m in lines:   # in log order: the newest line of either kind has the last word
        if ready:
            loads, missed, state = int(m["loads"]), int(m["missed"]), "on"   # a map closed: the watch was on
            continue
        if m["loads"] is not None:
            loads, missed = int(m["loads"]), int(m["missed"])
        state = "off" if m["off"] else m["state"]
    return loads, missed, state


class LoadWitness:
    """Reads the automation module's map counters in the newest loader session log against ``mark()``. Before any ``mark()`` it counts
    nothing (there is no baseline, and a dead session's counters must never read as new loads). A newer log than the marked one (a new
    game process) counts from 0. One scan of the log serves a whole poll (``snapshot``)."""

    def __init__(self, game_dir: pathlib.Path, newest: Callable[[pathlib.Path], pathlib.Path | None] = loader_logs.newest_log) -> None:
        self.game_dir = pathlib.Path(game_dir)
        self._tail = AL.LogTail(self.game_dir, newest)
        self._newest = newest
        self._marked = False
        self._path: pathlib.Path | None = None
        self._base_loads = 0
        self._base_missed = 0
        self._base_ldr_loads = 0
        self._base_ldr_missed = 0

    def _read(self) -> tuple[pathlib.Path | None, str]:
        return self._newest(self.game_dir), self._tail.whole()

    def mark(self, since: int | None = None) -> None:
        """Take the baseline: each source's ``loads`` counter in the newest log now (the module's line and the loader's own map-event line;
        they are the same loader counter), or ``since`` (the counter the caller read before the load began). A ``since`` above what the
        newest log holds can only have been read from an older process (the counter only grows within one), so it is dropped and the
        baseline is 0: the game restarted before the mark. ``missed`` is always taken now."""
        path, text = self._read()
        loads, missed, _state = counters(text)
        ldr_loads, ldr_missed, _lstate = LM.counters(text)
        self._path = path
        self._base_loads = loads if since is None else (since if since <= loads else 0)
        self._base_ldr_loads = ldr_loads if since is None else (since if since <= ldr_loads else 0)
        self._base_missed = missed
        self._base_ldr_missed = ldr_missed
        self._marked = True

    def snapshot(self) -> Reading:
        """Both sources (the automation module's map line and the loader's own ``phase=map-event event=ready`` line) against the mark.
        Either one that is armed suffices. When both are armed and count a different number of loads, ``disagree`` is set and ``loads``
        is the lower count (the module writes at its tick, after the loader, so a difference may be only a lag: the caller keeps polling
        and a difference that lasts is reported as ``unverified``, never ``loaded``)."""
        path, text = self._read()
        loads, missed, state = counters(text)
        ldr_loads, ldr_missed, ldr_state = LM.counters(text)
        mod_on, ldr_on = state == "on", ldr_state == "on"
        capable = mod_on or ldr_on
        shown = "on" if capable else state
        if path is None:
            return Reading(None, 0, capable, shown, loader_state=ldr_state)
        if not self._marked:
            return Reading(0, 0, capable, shown, loader_state=ldr_state)
        same = path == self._path   # another session log: a new process, counted from its start
        d_mod = max(0, loads - (self._base_loads if same else 0))
        d_ldr = max(0, ldr_loads - (self._base_ldr_loads if same else 0))
        d_missed = max(max(0, missed - (self._base_missed if same else 0)), max(0, ldr_missed - (self._base_ldr_missed if same else 0)))
        if mod_on and ldr_on:
            counted, disagree = min(d_mod, d_ldr), d_mod != d_ldr
        elif ldr_on:
            counted, disagree = d_ldr, False
        else:
            counted, disagree = d_mod, False
        via = tuple(name for name, n in (("loader", d_ldr if ldr_on else 0), ("module", d_mod if mod_on or not ldr_on else 0)) if n > 0)
        return Reading(counted, d_missed, capable, shown, disagree, via, ldr_state)

    def new_loads(self) -> int | None:
        return self.snapshot().loads

    def capable(self) -> bool:
        """True when the watch is ON in the newest log (so a load would have been seen)."""
        return self.snapshot().capable

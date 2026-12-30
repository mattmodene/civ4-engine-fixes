"""The loader's own map-watch lines in its session log: one parser, shared by the guided flow (`guided/flow.py`, `guided/logsig.py`) and
the load witness (`load_witness.py`). Standard library only; read only.

The loader (`core/modhost.cpp` `map_head`/`deliver_map_event`, `arm_map_watch`) writes, while its map watch is armed (a running module
registered a map watcher, a content package included):

    phase=map-watch interposing exports=<n> path=<..> writes=<..>                      (armed)
    phase=map-watch unavailable reason=<..>                                            (could not arm)
    phase=map-event event=ready origin=<new-map|load> init_data=<0|1> game=<n> new_maps=<n> loads=<n> resets=<n> missed=<n> handlers=<n>

`loads` and `missed` are the loader's counters for the whole game process (they only grow). The WARN line of an event the host could not
deliver has no `new_maps=` after `game=` and never matches. No module's own line is read here (that is `load_witness`'s second source).
"""

from __future__ import annotations

import re

# The head of a map-closed line, with the origin as group `origin`. `guided.flow.DECISION_LINE` and `guided.logsig.ORIGIN` are built from
# it, and READY below extends it: one definition of the line.
READY_HEAD = r"\bcore module: phase=map-event event=ready origin=(?P<origin>new-map|load) init_data=\d+ game=\d+ new_maps="
READY = re.compile(READY_HEAD + r"(?P<new_maps>\d+) loads=(?P<loads>\d+) resets=(?P<resets>\d+) missed=(?P<missed>\d+)\b")

# `phase=map-watch interposing` when armed; `phase=map-watch unavailable reason=..` when it could not be. With no line at all the watch is
# pending: no running module registered a watcher, and no map-event line will ever exist.
ARMED = re.compile(r"\bcore module: phase=map-watch interposing\b")
UNAVAILABLE = re.compile(r"\bcore module: (?:level=\w+ )?phase=map-watch unavailable\b")


def map_watch_state(log: str | None) -> str:
    """`on` (armed; map-event lines follow each map), `unavailable` (the loader could not arm it) or `pending` (no armed line). The newest
    of the armed and unavailable lines wins."""
    state = "pending"
    for ln in (log or "").splitlines():
        if UNAVAILABLE.search(ln):
            state = "unavailable"
        elif ARMED.search(ln):
            state = "on"
    return state


def counters(text: str | None) -> tuple[int, int, str]:
    """(loads, missed, watch word) from one session log's text: the newest counters of a map-closed line (0, 0 before any); the word is
    `on` when the watch is armed or a map was closed (a closed map means it was armed even if the arming line was lost), else
    `unavailable` or `pending`."""
    loads = missed = 0
    seen = False
    for m in READY.finditer(text or ""):
        loads, missed, seen = int(m["loads"]), int(m["missed"]), True
    state = map_watch_state(text)
    if seen and state != "unavailable":
        state = "on"
    return loads, missed, state

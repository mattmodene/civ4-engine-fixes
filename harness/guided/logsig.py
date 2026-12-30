"""Detecting the operator's in-game actions from the game's LOGS, for a game that has no console.

Stock Beyond the Sword has no AgentRepl (it is installed only in the C2C mod), so a launch of the unmodded game can never wait
for, or ask, the console. What it does have: the loader's own log (every decision the loader makes, with a `seq` that only
grows) and the map script's `print` lines in `PythonDbg.log` (the probe map's `[LatitudeRowsProbe] ...` lines, with
`LoggingEnabled = 1` in CivilizationIV.ini). A transition is proven the way `guided/flow.py` `Transition` proves one, from
what appeared AFTER the prompt: a loader decision line with a `seq` above the highest one at the prompt, or a probe generation
line beyond the count at the prompt. Nothing here touches the game, the console or any file but to read it.
"""

from __future__ import annotations

import re

import loader_map_line as LM

from .flow import DECISION_LINE, decision_seq, no_map_event_evidence

PROBE_PREFIX = "[LatitudeRowsProbe] "
# one per generation, written by the probe's afterGeneration after the per-row lines
PROBE_GENERATION = re.compile(r"^\[LatitudeRowsProbe\] afterGeneration: (\d+) rows", re.M)
# The loader's own map-event line (modhost.cpp `map_head`/`deliver_map_event`), written once per map the host's watch closes and only
# while the watch is armed (a running module registered a map watcher). No module's line counts (owner decision 2026-12-15).
ORIGIN = re.compile(LM.READY_HEAD)   # the one definition of the line, shared with the load witness (`loader_map_line`)


def probe_generations(pydbg: str | None) -> int:
    """How many generations of the probe map the PythonDbg text shows (its `afterGeneration: N rows` lines)."""
    return len(PROBE_GENERATION.findall(pydbg or ""))


def decisions_after(log: str | None, base: int) -> list[tuple[int, str]]:
    """The loader decision lines (session-kind ask, gate verdict, map-event ready, the interposed `?setupGraphical`) with a
    `seq` above `base`, as (seq, the line, cut at 240 characters)."""
    out = []
    for ln in (log or "").splitlines():
        m = DECISION_LINE.match(ln)
        if m and int(m.group(1)) > base:
            out.append((int(m.group(1)), ln.strip()[:240]))
    return out


def origin_of(line: str) -> str:
    m = ORIGIN.search(line)
    return m.group(1) if m else ""


def ini_value(text: str | None, key: str) -> str | None:
    """The value of `key` in an ini text (any section, the key without regard to case); None when absent."""
    for ln in (text or "").splitlines():
        m = re.match(r"^\s*([A-Za-z0-9_]+)\s*=\s*(.*?)\s*$", ln)
        if m and m.group(1).lower() == key.lower():
            return m.group(2)
    return None


class LogWatch:
    """What the logs showed at the moment an operator instruction was printed (the baseline), and what has appeared since.

    `env` gives `log_text()` (the loader log of this launch) and `pydbg_text()` (the live PythonDbg.log of this launch)."""

    def __init__(self, env):
        self.env = env
        self.log_base = decision_seq(env.log_text())
        self.gen_base = probe_generations(env.pydbg_text())

    def new_game(self) -> str | None:
        """A new game was generated after the prompt: the probe map's own generation line beyond the count at the prompt, or the
        loader's `phase=map-event event=ready origin=new-map` line with a higher `seq`. The evidence names every signal; with the map
        watch not armed only the probe's line can show it, and the evidence says there is no map-event evidence."""
        why = []
        gens = probe_generations(self.env.pydbg_text())
        if gens > self.gen_base:
            why.append(f"PythonDbg.log shows the probe map's generation (afterGeneration, {gens} so far, {self.gen_base} at the prompt)")
        news = [x for x in decisions_after(self.env.log_text(), self.log_base) if origin_of(x[1]) == "new-map"]
        if news:
            why.append(f"the loader logged a new-map decision after the prompt (seq {news[0][0]}, was {self.log_base}): {news[0][1][:120]}")
        elif why:
            gap = no_map_event_evidence(self.env.log_text())
            if gap:
                why.append(gap)
        return "; ".join(why) if why else None

    def map_event_gap(self) -> str:
        """"" when the loader's map watch is armed; else the words saying there is no map-event evidence (never that nothing loaded)."""
        return no_map_event_evidence(self.env.log_text())

    def load(self) -> tuple[str | None, str | None]:
        """(evidence, wrong): a load after the prompt is the loader's map-event `origin=load` line. Without map-event evidence (the
        watch is pending or unavailable: no module registered a watcher) the remaining loader signals are used, and they cannot tell a
        load from a new game: any new decision line (a gate verdict, a session-kind ask, the interposed setupGraphical) counts, said
        so in the evidence, unless the probe map generated again after the prompt (then `wrong`: a new game). `wrong` says a new game
        was started instead (only new-map map-events appeared, or the probe generated). Nothing new: (None, None)."""
        log = self.env.log_text()
        news = decisions_after(log, self.log_base)
        loads = [x for x in news if origin_of(x[1]) == "load"]
        if loads:
            return f"the loader logged a load decision after the prompt (seq {loads[0][0]}, was {self.log_base}): {loads[0][1][:120]}", None
        others = [x for x in news if origin_of(x[1]) != "new-map"]
        if others:
            gap = no_map_event_evidence(log)
            if gap and probe_generations(self.env.pydbg_text()) > self.gen_base:
                return None, "a new game was generated (the probe map's afterGeneration line appeared after the prompt), not a load of the save"
            return (f"the loader decided anew after the prompt (seq {others[0][0]}, was {self.log_base}): {others[0][1][:120]}"
                    + (f" ({gap}; this cannot tell a load from a new game)" if gap else ""), None)
        if news:
            return None, "a new game was generated (the loader logged a map-event origin=new-map), not a load of the save"
        return None, None

"""What the loader's session log says about whether a module was active in a launch, for the two-run replay's report. Read only; it decides nothing.

The words are the loader's (civ4-mod-loader ``core/modhost.cpp``, ``core/phases.cpp``) and the module kit's, on lines that carry ``module=NAME``:

* off, for the whole session: ``not-loaded``, ``held-impossible``, ``refused``, ``disabled target=``, ``disabled reason=`` (a phase missed, late or refused), ``disabling reason=``, ``reverted``;
* a part not applied, or no longer: ``not applied``, ``notice=fix-not-applied``, ``fault entry=`` (its code faulted), ``shutdown-fault`` (the
  same in ``module_shutdown``), ``mod-dll-hooks-dropped``;
* the session gate: ``gate verdict=active|inert``, the last one counts;
* on: ``applied plan=``, ``feature=F verified``, and the automation module's ``menu pump on`` and ``accepted command=``.

A module whose lines hold none of these is ``unknown``, never taken for active. Standard library only.
"""

from __future__ import annotations

import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))  # python3 -I does not add the script folder
import loader_logs  # noqa: E402

ACTIVE, INACTIVE, PARTLY, UNKNOWN = "active", "inactive", "partly", "unknown"
OFF = re.compile(r"^(?:not-loaded|held-impossible|refused|reverted|disabled (?:target|reason)=)|\bdisabling reason=")
PART_OFF = re.compile(r"^(?:fault|shutdown-fault|mod-dll-hooks-dropped)\b|\bnot applied\b|\bnotice=fix-not-applied\b")
GATE = re.compile(r"^gate verdict=(active|inert)\b")
ON = re.compile(r"^applied plan=|\bfeature=\S+ verified\b|\bmenu pump on\b|\baccepted command=")
WHY_CHARS = 200


def launch_log(game_dir: pathlib.Path, since: float) -> str:
    """The newest session log when it was written at or after ``since`` (epoch seconds); empty when there is none or it cannot be read."""
    log = loader_logs.newest_log(game_dir)
    try:
        if log is None or log.is_symlink() or log.stat().st_mtime < since - 1.0:
            return ""
        return log.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def state_of(log: str, name: str) -> dict[str, str]:
    """``{"state": active|inactive|partly|unknown, "why": the line that says so}`` of one module."""
    said = [m.group(1).strip() for m in re.finditer(rf"\bmodule={re.escape(name)} (.*)$", log, re.M)]
    off = next((s for s in said if OFF.search(s)), None)
    part_off = next((s for s in said if PART_OFF.search(s)), None)
    gate = next((s for s in reversed(said) if GATE.search(s)), None)
    on = next((s for s in said if ON.search(s)), None)
    if off is not None:
        state, why = INACTIVE, off
    elif gate is not None and "verdict=inert" in gate:
        state, why = INACTIVE, gate
    elif part_off is not None:
        state, why = (PARTLY if on is not None else INACTIVE), part_off
    elif on is not None or gate is not None:
        state, why = ACTIVE, on or gate or ""
    elif said:
        state, why = UNKNOWN, f"no line says whether it is active; its last line: {said[-1]}"
    else:
        state, why = UNKNOWN, "the loader log of the launch has no line of it" if log else "no loader log of the launch could be read"
    return {"state": state, "why": why[:WHY_CHARS]}


def states(log: str, names: list[str]) -> dict[str, dict[str, str]]:
    return {name: state_of(log, name) for name in names}

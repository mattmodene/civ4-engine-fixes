"""Read-only console reads that more than one guided script wants: the map's custom option values and the latitude the game reports at
three rows. Only `get*` names, so the console's read-only checker accepts the code (Python 2.4: no conditional expression)."""

from __future__ import annotations

import re

from . import game

# w, h, the option count and every option's stored value (`opts=`), option 1 alone (`opt=`, when the map has a second option: the
# hidden one of the pack stubs), and `CyPlot.getLatitude` at x = 0 for the first row, the middle row and the last row.
MAP_CODE = ("m = gc.getMap()\nh = m.getGridHeight()\nn = m.getNumCustomMapOptions()\n"
            "print('w=%d' % m.getGridWidth())\nprint('h=%d' % h)\nprint('nopt=%d' % n)\n"
            "print('opts=' + ','.join(['%d' % m.getCustomMapOption(i) for i in range(n)]))\n"
            "if n > 1:\n    print('opt=%d' % m.getCustomMapOption(1))\n"
            "for y in (0, h // 2, h - 1):\n    print('lat%d=%d' % (y, m.plot(0, y).getLatitude()))\n")

INT_LINE = re.compile(r"^(\w+)=(-?\d+)$", re.M)
OPTS_LINE = re.compile(r"^opts=([-\d,]*)$", re.M)


def parse_map(text: str) -> dict[str, int | str]:
    """The `key=value` lines of `MAP_CODE`'s answer: integers, and `opts` as its comma text. Empty when nothing parsed."""
    out: dict[str, int | str] = {k: int(v) for k, v in INT_LINE.findall(text or "")}
    m = OPTS_LINE.search(text or "")
    if m:
        out["opts"] = m.group(1)
    return out


def read_map(env) -> dict[str, int | str] | None:
    """The map reads of the game that is up now, through the console (read only); None when no game with a console answers (the console
    is silent at the main menu, and a game with no console never answers), or the answer holds no option line."""
    if env.look().obs is None:
        return None
    rc, out, _err = env.request(MAP_CODE)
    if rc != 0:
        return None
    kv = parse_map(out)
    return kv if ("opt" in kv or "nopt" in kv) else None


def show(kv: dict[str, int | str]) -> str:
    return ", ".join(f"{k}={v}" for k, v in kv.items())


def differences(now: dict[str, int | str], then: dict[str, int | str]) -> list[str]:
    """What differs between two reads, as `key: then -> now`; a key in one read only counts as a difference."""
    return [f"{k}: {then.get(k, '-')} -> {now.get(k, '-')}" for k in sorted(set(now) | set(then)) if now.get(k) != then.get(k)]


__all__ = ["MAP_CODE", "parse_map", "read_map", "show", "differences", "game"]

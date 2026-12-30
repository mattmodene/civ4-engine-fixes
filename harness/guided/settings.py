"""The settings of the game a session is about to accept, read through the read-only console, and their comparison with the plan.

A script that accepts any new game takes a census and a save of whatever the operator started (the first live run, 2026-12-03,
took a Giant space map for the planned Small SpaceStrip one). So before a game is taken, its settings are read and compared.

Every name below is published: CyMap.getMapScriptName, getWorldSize, getClimate, getSeaLevel, getNumCustomMapOptions and
getCustomMapOption (CyMapInterface.cpp), CyGlobalContext.getWorldInfo, getClimateInfo, getSeaLevelInfo and getMAX_PLAYERS,
CvInfoBase.getType, CyPlayer.isAlive, isHuman, isNPC and isMinorCiv (the mod's public Python and SDK sources under
upstream C2C Sources (via c2c-fork or upstream) and the installed mod's Assets/Python, read, never decompiled; `CyGame.countHumanPlayersAlive` is C++ only, not bound to Python,
so the humans are counted player by player). All are `get*` or `is*` reads: the request passes AgentRepl's read-only check.
Python 2.4 syntax.
"""

from __future__ import annotations

import dataclasses
import re

SETTINGS_CODE = (
    "m = gc.getMap()\n"
    "print('script=%s' % m.getMapScriptName())\n"
    "print('world=%s' % gc.getWorldInfo(m.getWorldSize()).getType())\n"
    "print('climate=%s' % gc.getClimateInfo(m.getClimate()).getType())\n"
    "print('sealevel=%s' % gc.getSeaLevelInfo(m.getSeaLevel()).getType())\n"
    "h = 0\n"
    "a = 0\n"
    "for i in range(gc.getMAX_PLAYERS()):\n"
    "    p = gc.getPlayer(i)\n"
    "    if p.isAlive() and not p.isNPC() and not p.isMinorCiv():\n"
    "        if p.isHuman():\n"
    "            h += 1\n"
    "        else:\n"
    "            a += 1\n"
    "print('humans=%d' % h)\n"
    "print('ai=%d' % a)\n"
    "o = []\n"
    "for i in range(m.getNumCustomMapOptions()):\n"
    "    o.append(m.getCustomMapOption(i))\n"
    "print('options=%s' % o)\n"
)


@dataclasses.dataclass(frozen=True)
class Seen:
    """What the console reports; a member is None when it could not be read."""

    script: str | None = None
    world: str | None = None
    climate: str | None = None
    sealevel: str | None = None
    humans: int | None = None
    ai: int | None = None
    options: tuple[int, ...] | None = None


def parse_seen(text: str) -> Seen:
    kv = dict(re.findall(r"^(\w+)=(.*)$", text, re.M))

    def s(k: str) -> str | None:
        v = kv.get(k, "").strip()
        return v or None

    def n(k: str) -> int | None:
        v = kv.get(k, "").strip()
        return int(v) if re.fullmatch(r"-?\d+", v) else None
    opts = None
    if "options" in kv and re.fullmatch(r"\[[\d,\s-]*\]", kv["options"].strip()):
        opts = tuple(int(x) for x in re.findall(r"-?\d+", kv["options"]))
    return Seen(s("script"), s("world"), s("climate"), s("sealevel"), n("humans"), n("ai"), opts)


@dataclasses.dataclass(frozen=True)
class Expected:
    """What the plan says the game must be. A member that is None is not checked. `options` None: the custom map options
    cannot be compared (their numbering is the map script's), so the operator confirms them with an ack."""

    script: str | None = None
    world: str | None = None
    climate: str | None = None
    sealevel: str | None = None
    humans: int | None = None
    ai: int | None = None
    options: tuple[int, ...] | None = None
    profile_note: str | None = None   # the owner's words for the custom options ("same inner profile as before")
    players_note: str | None = None   # shown instead of a players line when the plan names no player count (PBEM)
    labels: tuple[tuple[str, str], ...] = ()   # (setting, operator-facing word), for the instruction ("world size", "Small")

    def lines(self) -> list[str]:
        """The exact settings, one line each, for the operator block."""
        lab = dict(self.labels)
        out = []
        for key, name, val in (("script", "map script", self.script), ("world", "world size", self.world),
                               ("sealevel", "sea level", self.sealevel), ("climate", "climate", self.climate)):
            if val is not None:
                out.append(f"{name}: {lab.get(key, val)}")
        if self.humans is not None or self.ai is not None:
            out.append("players: " + ", ".join(x for x in (f"{self.humans} human" if self.humans is not None else "",
                                                           f"{self.ai} AI" if self.ai is not None else "") if x))
        elif self.players_note:
            out.append(f"players: {self.players_note}")
        if self.profile_note:
            out.append(f"custom map options: {self.profile_note}")
        return out


def _same(a: str | None, b: str | None) -> bool:
    """Equal ignoring case and a `.py` suffix; `b` may name alternatives, `X|Y` (one game, two names: an installed stub and its package)."""
    norm = lambda v: re.sub(r"\.py$", "", (v or "").strip(), flags=re.I).lower()  # noqa: E731
    return norm(a) in [norm(x) for x in (b or "").split("|")]


NAMES = (("script", "map script"), ("world", "world size"), ("climate", "climate"), ("sealevel", "sea level"),
         ("humans", "human players"), ("ai", "AI players"))


def compare(seen: Seen, want: Expected) -> tuple[list[str], list[str]]:
    """(differences, unreadable): a difference is `world size is X, wanted Y`; `unreadable` names every setting the plan asks for
    that the console did not give (to be confirmed by the operator with an ack). A readable setting that differs is always a
    difference, whatever else could not be read."""
    diffs: list[str] = []
    unread: list[str] = []
    for key, name in NAMES:
        w, g = getattr(want, key), getattr(seen, key)
        if w is None:
            continue
        if g is None:
            unread.append(name)
        elif (isinstance(w, int) and g != w) or (isinstance(w, str) and not _same(g, w)):
            diffs.append(f"{name} is {g}, wanted {w}")
    if want.options is not None:
        if seen.options is None:
            unread.append("custom map options")
        elif tuple(seen.options) != tuple(want.options):
            diffs.append(f"custom map options are {list(seen.options)}, wanted {list(want.options)}")
    return diffs, unread


def from_plan(base: Expected, plan_part: dict | None) -> Expected:
    """`base` with the members the plan's optional `game_settings` object names (script, world, climate, sealevel, humans, ai,
    options). The plan file is outside the repository: a settings change for one run is made there."""
    if not plan_part:
        return base
    fields = {f.name for f in dataclasses.fields(Expected)} - {"labels", "profile_note", "players_note"}
    kw = {k: (tuple(v) if k == "options" and v is not None else v) for k, v in plan_part.items() if k in fields}
    labels = tuple((k, v) for k, v in base.labels if k not in kw)   # an overridden member is shown as it is, not under the old label
    return dataclasses.replace(base, labels=labels, **kw)

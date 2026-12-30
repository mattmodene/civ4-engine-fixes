"""Mod targets: the few facts the harness needs about the mod a test launches, kept apart from the generic driver.

The harness drives the Beyond the Sword engine and is mod-agnostic except for what is listed here: the mod's folder
name (the launch argument), a type name that exists only in that mod's own XML (so a loaded game can be told to be
that mod, read only, through AgentRepl), the map script a make-save run asks for by default, and the words of the
main-menu banner the operator is told to look for. ``c2c`` (Caveman2Cosmos) is the default target; ``bts`` is the plain
game. A target is data: adding a mod is one entry. Which target is used comes from ``config.mod_target_name()``. (A mod target
is not a civ4ml-manager profile: a profile says what is installed, a mod target which mod a launch starts.)
Standard library only.
"""

from __future__ import annotations

import dataclasses


@dataclasses.dataclass(frozen=True)
class ModTarget:
    key: str                  # the target's name: `[mod] target = c2c`
    mod_name: str             # the mod's folder name under Mods/; "" launches the unmodded game
    display: str              # what the operator reads in a banner ("C2C")
    identity_type: str        # a type string only this mod defines ("" means: no identity check is possible)
    default_map_script: str   # the map script make-save asks the operator to pick by default
    new_game_banner: str      # the main-menu entry the operator is told to start a new game from


TARGETS: dict[str, ModTarget] = {
    "c2c": ModTarget("c2c", "Caveman2Cosmos", "C2C", "C2C_ERA_PREHISTORIC", "C2C_FlexibleSpace", "C2C: Custom Game"),
    "bts": ModTarget("bts", "", "Beyond the Sword", "", "", "Custom Game"),
}
DEFAULT_TARGET = "c2c"


def get(name: str | None = None) -> ModTarget:
    """The named mod target (default ``c2c``); an unknown name is a KeyError naming the known ones."""
    key = name or DEFAULT_TARGET
    if key not in TARGETS:
        raise KeyError(f"unknown mod target {key!r}; known: {', '.join(sorted(TARGETS))}")
    return TARGETS[key]


def current() -> ModTarget:
    """The mod target the configuration selects."""
    import config  # noqa: PLC0415 - config reads the environment; imported late so tests can set it first

    return get(config.mod_target_name())

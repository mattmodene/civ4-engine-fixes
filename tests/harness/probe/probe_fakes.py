"""A fake CvPythonExtensions with just the engine calls the size probe makes (CyMap, CyGlobalContext, CyPythonMgr,
PlotTypes). Our own test double: it holds no game data and copies no engine code."""

from __future__ import annotations

import types

PLOT_PEAK, PLOT_HILLS, PLOT_LAND, PLOT_OCEAN = 0, 1, 2, 3
TERRAINS = {"TERRAIN_OCEAN": 10, "TERRAIN_GRASSLAND": 11}


class FakePlot:
    def __init__(self) -> None:
        self.plot_type = PLOT_OCEAN

    def isWater(self) -> bool:
        return self.plot_type == PLOT_OCEAN


class FakeWorld:
    def __init__(self, width: int, height: int, options: dict | None = None) -> None:
        self.width, self.height = width, height
        self.options = dict(options or {})
        self.plots = [FakePlot() for _ in range(width * height)]
        self.allow_default_calls = 0

    def terrain_id(self, name: str) -> int:
        return TERRAINS.get(name, -1)


class Env:
    def __init__(self, world: FakeWorld, cpe: types.ModuleType) -> None:
        self.world, self.cpe = world, cpe


def build_module(world: FakeWorld) -> types.ModuleType:
    mod = types.ModuleType("CvPythonExtensions")

    class PlotTypes:
        PLOT_PEAK, PLOT_HILLS, PLOT_LAND, PLOT_OCEAN = PLOT_PEAK, PLOT_HILLS, PLOT_LAND, PLOT_OCEAN

    class CyMap:
        def getGridWidth(self):
            return world.width

        def getGridHeight(self):
            return world.height

        def numPlots(self):
            return world.width * world.height

        def plotByIndex(self, i):
            return world.plots[i]

        def getCustomMapOption(self, i):
            return world.options.get(i, 0)

    class CyGlobalContext:
        def getInfoTypeForString(self, name):
            return world.terrain_id(name)

    class CyPythonMgr:
        def allowDefaultImpl(self):
            world.allow_default_calls += 1

    for cls in (PlotTypes, CyMap, CyGlobalContext, CyPythonMgr):
        setattr(mod, cls.__name__, cls)
    return mod

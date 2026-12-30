"""Latitude-rows probe: a plain map script that declares one fixed row pair, for the stock-BTS latitude in-game check.

Test-only. It is installed by the harness for one in-game check and never released: nothing in the release
packaging names this folder (tools/stage-manifest.txt lists only built module DLLs and module configuration).

What it is for: FIX-002 reads the rows through getLatitudeBottomRow and getLatitudeTopRow after a new map's init and
after a load. The stock-BTS adapter can only be observed on a map whose script declares a valid pair, so this script
declares one. Everything else is a plain map.

The map (fixed, no custom options):
  - grid 24 x 34 cells, which is 96 x 136 PLOTS (a cell is 4 plots). The row functions speak in plot rows, and the
    grid height they are checked against is the plot height, 136.
  - wraps in X, not in Y.
  - ocean in plot rows 0 and 1, land in rows 2 to 133 across the whole width, ocean in the top two rows (134 and 135).
  - plain grassland on land, ocean on water; the engine's own rivers, lakes, features, bonuses and start placement.

The expected rows for this map (the pair is fixed, a pure function of nothing, so it answers the same at generation
and at load):
  - bottom row 0, top row 63 (Earth rows 0 to 63 of the 136 plot rows);
  - valid, because 0 <= 0 < 63 < 136.
  The pair is documented in harness/probe/INDEX.md as well; change both if the size changes.

Python 2.4 syntax (also valid Python 3): no `with`, no conditional expressions, no str.format, no decorators, no
class statements in the map code. Checked by civ4-debug-tools tools/check_py24.py (see INDEX.md) and by a Python 3
compile. Every line it writes to PythonDbg.log starts with "[LatitudeRowsProbe]".

Lines that tools parse (harness/row_census.py `probe-log`; keep the shapes):
  [LatitudeRowsProbe] beforeInit has=<1|0|absent>     the loader bridge's answer for latitude-rows/1 before the map exists
  [LatitudeRowsProbe] row <y> lat <L>                 one per plot row at x = 0, written after generation (rows 0 to 135)
"""

import CvPythonExtensions as cpe

PREFIX = "[LatitudeRowsProbe] "

# The capability the loader's latitude module announces while it runs (asked with the full id, never a bare name).
LATITUDE_ROWS_CAPABILITY = "latitude-rows/1"

CELLS_WIDE = 24
CELLS_HIGH = 34
PLOTS_PER_CELL = 4

# The expected rows for the 96 x 136 plot grid above. Both are plot rows, bottom row 0.
BOTTOM_ROW = 0
TOP_ROW = 63

OCEAN_ROWS_BELOW = 2
OCEAN_ROWS_ABOVE = 2


def _say(text):
    print(PREFIX + text)


def getDescription(*args):
    return "Latitude-rows probe: a plain 96 x 136 plot map declaring rows 0 to 63 (test only)"


def getNumCustomMapOptions(*args):
    return 0


def getNumHiddenCustomMapOptions(*args):
    return 0


def isAdvancedMap(*args):
    return 0


def beforeInit(*args):
    """Print what the loader bridge answers for the latitude-rows capability at this point (before the map is built).

    One line: "[LatitudeRowsProbe] beforeInit has=<1|0|absent>": 1 when civ4ml.has("latitude-rows/1") is True, 0 when it
    answers anything else, absent when civ4ml cannot be imported or any exception is raised. ASCII literals only. It
    reads nothing of the map (there is none yet) and changes nothing.
    """
    state = "absent"
    try:
        import civ4ml
        if civ4ml.has(LATITUDE_ROWS_CAPABILITY) is True:
            state = "1"
        else:
            state = "0"
    except Exception:
        state = "absent"
    _say("beforeInit has=" + state)


def afterGeneration(*args):
    """Print one line for each plot row at x = 0: "[LatitudeRowsProbe] row <y> lat <L>" with the latitude the game
    reports. Stock BTS has no AgentRepl, so this is its per-row census (harness/row_census.py probe-log reads it).
    Reads only; it does not call the engine's default (the hook has nothing to add to)."""
    gm = cpe.CyMap()
    height = gm.getGridHeight()
    for y in range(height):
        _say("row %d lat %d" % (y, gm.plot(0, y).getLatitude()))
    _say("afterGeneration: %d rows" % height)


def getGridSize(argsList):
    """The map size in cells; the engine multiplies by 4 for plots."""
    _say("getGridSize: %d x %d cells" % (CELLS_WIDE, CELLS_HIGH))
    return (CELLS_WIDE, CELLS_HIGH)


def getWrapX(*args):
    return True


def getWrapY(*args):
    return False


def getLatitudeBottomRow(*args):
    """The bottom plot row of the Earth band. A constant: the same at generation and at load."""
    return BOTTOM_ROW


def getLatitudeTopRow(*args):
    """The top plot row of the Earth band. A constant: the same at generation and at load."""
    return TOP_ROW


def generatePlotTypes(*args):
    gm = cpe.CyMap()
    width = gm.getGridWidth()
    height = gm.getGridHeight()
    first = OCEAN_ROWS_BELOW
    last = height - OCEAN_ROWS_ABOVE - 1
    land = cpe.PlotTypes.PLOT_LAND
    ocean = cpe.PlotTypes.PLOT_OCEAN
    plots = []
    for y in range(height):
        kind = ocean
        if first <= y <= last:
            kind = land
        for x in range(width):
            plots.append(kind)
    _say("generatePlotTypes: %d x %d plots, land rows %d to %d" % (width, height, first, last))
    return plots


def _terrain(names):
    gc = cpe.CyGlobalContext()
    for name in names:
        found = gc.getInfoTypeForString(name)
        if found is not None and found >= 0:
            return found
    return -1


def generateTerrainTypes(*args):
    gm = cpe.CyMap()
    grass = _terrain(["TERRAIN_GRASS", "TERRAIN_GRASSLAND"])
    sea = _terrain(["TERRAIN_OCEAN"])
    terrains = []
    for index in range(gm.numPlots()):
        if gm.plotByIndex(index).isWater():
            terrains.append(sea)
        else:
            terrains.append(grass)
    _say("generateTerrainTypes: %d plots" % len(terrains))
    return terrains


def _default(name):
    _say("%s (engine default)" % name)
    cpe.CyPythonMgr().allowDefaultImpl()


def addRivers(*args):
    _default("addRivers")


def addLakes(*args):
    _default("addLakes")


def addFeatures(*args):
    _default("addFeatures")


def addBonuses(*args):
    _default("addBonuses")

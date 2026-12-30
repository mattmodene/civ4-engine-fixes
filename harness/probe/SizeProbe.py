"""Size probe: a throwaway map script that asks where the executable's map size limit is.

In the game a map of 96 x 208 plots crashed the executable after generation (a write access violation
during scene setup, at any width), 192 x 204 works, and a World Builder scenario of 124 x 200 loads. This script makes a
trivial valid map of any size in a grid, so the size alone can be varied: nothing is painted, no other
script is loaded, no engine object is wrapped.

Two options: "Width (cells)" and "Height (cells)". A cell is 4 plots. Width is one of 16, 20, ..., 48, 56, 64, 80, 96, 112
or 128 cells (64..512 plots), height 16..64 cells (64..256 plots). Defaults 24 x 34 cells (96 x 136 plots, the size known to work).

The map: wrap in X, none in Y; ocean everywhere except one land block that spans the whole width, in the
rows just above the two bottom ocean rows (at least 12 rows, a quarter of the height), so start placement
has room for every player; plain grassland on land and ocean on water.

Only generatePlotTypes and generateTerrainTypes do work. beforeGeneration, addRivers, addLakes, addFeatures,
addBonuses and afterGeneration are defined only to be logged; the first four ask the engine for its default
implementation (CyPythonMgr().allowDefaultImpl()), so the engine adds rivers, lakes, features and bonuses
as it would for any script, and start placement is the engine's own (assignStartingPlots is not defined).

An exact size can also be set from outside the game, with the environment variable SIZEPROBE_PLOTS=<width>x<height>
in plots (for example 256x204), or, when that is unset, the FIXED_PLOTS line below (the harness places a copy of this
file with that line set, since a game started through civ4ml-manager inherits no variable from the harness): both
numbers a multiple of 4 and 16 to 512, which beats the two options (the owner then only picks this script). It reaches sizes the option lists cannot (a width of 232 plots, a height above 256). A value
that does not parse or does not fit is ignored, with a log line, and the options decide.

Python 2.4 syntax (also valid Python 3). The harness installs it into a mod's (or the game's) PrivateMaps folder for
one test, through its placement ledger, and removes it again. It uses only the game's own Python API (CvPythonExtensions),
so it runs under any Beyond the Sword install. Every line it writes to PythonDbg.log starts with "[SizeProbe]".
"""

import os
import time

import CvPythonExtensions as cpe

PREFIX = "[SizeProbe] "
PLOTS_PER_CELL = 4
WIDTHS = [16, 20, 24, 28, 32, 36, 40, 44, 48, 56, 64, 80, 96, 112, 128]
MIN_HEIGHT = 16
MAX_HEIGHT = 64
DEFAULT_WIDTH = 24
DEFAULT_HEIGHT = 34
OCEAN_ROWS_BELOW = 2
MIN_LAND_ROWS = 12

_START = [time.time()]


def _say(text):
    print(PREFIX + "[+%.3f s] %s" % (time.time() - _START[0], text))


def _label(cells):
    return "%d cells (%d plots)" % (cells, cells * PLOTS_PER_CELL)


def _option(index):
    """The option value (an index) the player picked, or the default when the engine cannot say."""
    default = DEFAULT_HEIGHT - MIN_HEIGHT
    if index == 0:
        default = _default_width_index()
    try:
        value = cpe.CyMap().getCustomMapOption(index)
    except Exception:
        return default
    if value is None or value < 0:
        return default
    return value


def _default_width_index():
    return WIDTHS.index(DEFAULT_WIDTH)


SIZE_ENV = "SIZEPROBE_PLOTS"
FIXED_PLOTS = ""  # "<w>x<h>" in the copy the harness places (probe_size.probe_text); empty in the source
ENV_MIN_PLOTS = 16
ENV_MAX_PLOTS = 512


def _ascii_digits(text):
    """True when text is one or more ASCII digits and nothing else. int() would also take a sign, underscores,
    spaces and non-ASCII digits, which the driver's <w>x<h> rule refuses."""
    if not text:
        return False
    for ch in text:
        if ch not in "0123456789":
            return False
    return True


def _env_cells():
    """(width, height) in cells from SIZEPROBE_PLOTS ("<w>x<h>" plots), else from FIXED_PLOTS, or None when unset or unusable."""
    text = os.environ.get(SIZE_ENV) or FIXED_PLOTS
    if not text:
        return None
    try:
        parts = text.strip().lower().split("x")
        if len(parts) != 2 or not _ascii_digits(parts[0]) or not _ascii_digits(parts[1]):
            raise ValueError(text)
        width = int(parts[0])
        height = int(parts[1])
    except ValueError:
        _say("%s=%r ignored: not <width>x<height>" % (SIZE_ENV, text))
        return None
    for value in (width, height):
        if value % PLOTS_PER_CELL or value < ENV_MIN_PLOTS or value > ENV_MAX_PLOTS:
            _say(
                "%s=%r ignored: each side must be a multiple of 4 from %d to %d plots"
                % (SIZE_ENV, text, ENV_MIN_PLOTS, ENV_MAX_PLOTS)
            )
            return None
    return width // PLOTS_PER_CELL, height // PLOTS_PER_CELL


def _width_cells():
    return WIDTHS[min(_option(0), len(WIDTHS) - 1)]


def _height_cells():
    return min(MIN_HEIGHT + _option(1), MAX_HEIGHT)


def _grid_text(width_cells, height_cells):
    return "grid %d x %d cells = %d x %d plots (%d plots)" % (
        width_cells,
        height_cells,
        width_cells * PLOTS_PER_CELL,
        height_cells * PLOTS_PER_CELL,
        width_cells * height_cells * PLOTS_PER_CELL * PLOTS_PER_CELL,
    )


def land_rows(height):
    """(first_row, last_row) of the land block of a map of this many plot rows (row 0 is the bottom)."""
    rows = max(MIN_LAND_ROWS, height // 4)
    first = OCEAN_ROWS_BELOW
    last = min(first + rows - 1, height - 3)
    return first, last


def getDescription(*args):
    return "Size probe: a trivial map of chosen size, to find the executable's limit (see PythonDbg.log)"


def getNumCustomMapOptions(*args):
    return 2


def getNumHiddenCustomMapOptions(*args):
    return 0


def getCustomMapOptionName(*args):
    index = (list(args[0]) + [0])[0]
    if index == 0:
        return "Width (cells)"
    if index == 1:
        return "Height (cells)"
    return ""


def getNumCustomMapOptionValues(*args):
    index = (list(args[0]) + [0])[0]
    if index == 0:
        return len(WIDTHS)
    if index == 1:
        return MAX_HEIGHT - MIN_HEIGHT + 1
    return 0


def getCustomMapOptionDescAt(*args):
    values = (list(args[0]) + [0, 0])[:2]
    index = values[0]
    value = values[1]
    if index == 0 and 0 <= value < len(WIDTHS):
        return _label(WIDTHS[value])
    if index == 1 and 0 <= value <= MAX_HEIGHT - MIN_HEIGHT:
        return _label(MIN_HEIGHT + value)
    return ""


def getCustomMapOptionDefault(*args):
    index = (list(args[0]) + [0])[0]
    if index == 0:
        return _default_width_index()
    if index == 1:
        return DEFAULT_HEIGHT - MIN_HEIGHT
    return 0


def isRandomCustomMapOption(*args):
    return False


def isAdvancedMap(*args):
    return 0


def getGridSize(argsList):
    """The map size in cells; the engine multiplies by 4 for plots."""
    forced = _env_cells()
    if forced is not None:
        width, height = forced
        _say("size set by %s" % SIZE_ENV)
    else:
        width = _width_cells()
        height = _height_cells()
    _say(_grid_text(width, height))
    return (width, height)


def getWrapX(*args):
    return True


def getWrapY(*args):
    return False


def beforeInit(*args):
    _say("beforeInit")


def beforeGeneration(*args):
    _say("beforeGeneration")


def generatePlotTypes(*args):
    began = time.time()
    gm = cpe.CyMap()
    width = gm.getGridWidth()
    height = gm.getGridHeight()
    first, last = land_rows(height)
    land = cpe.PlotTypes.PLOT_LAND
    ocean = cpe.PlotTypes.PLOT_OCEAN
    plots = []
    for y in range(height):
        kind = ocean
        if first <= y <= last:
            kind = land
        for x in range(width):
            plots.append(kind)
    _say(
        "generatePlotTypes: %d x %d plots (%d), land rows %d..%d, %.3f s"
        % (width, height, len(plots), first, last, time.time() - began)
    )
    return plots


def _terrain(names):
    gc = cpe.CyGlobalContext()
    for name in names:
        found = gc.getInfoTypeForString(name)
        if found is not None and found >= 0:
            return found
    return -1


def generateTerrainTypes(*args):
    began = time.time()
    gm = cpe.CyMap()
    grass = _terrain(["TERRAIN_GRASS", "TERRAIN_GRASSLAND"])
    sea = _terrain(["TERRAIN_OCEAN"])
    terrains = []
    for index in range(gm.numPlots()):
        if gm.plotByIndex(index).isWater():
            terrains.append(sea)
        else:
            terrains.append(grass)
    _say(
        "generateTerrainTypes: %d terrains (grass %d, ocean %d), %.3f s"
        % (len(terrains), grass, sea, time.time() - began)
    )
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


def afterGeneration(*args):
    _say("afterGeneration")

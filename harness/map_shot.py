"""The rendered whole-map capture, a second map picture (CEF-005 items 38 to 40): ``civ4-test spike mapshot``.

Run as ``python3 -I -B harness/map_shot.py <selfcheck|capture|restore|stitch|seams>``; the driver wires it as ``spike mapshot``
through ``map_shot.main(argv) -> int``. Standard library only; no native code and no picture code in the DLL, the module or the loader.

The picture is the engine's own rendering of the whole map, stitched from window grabs taken while the camera is stepped over the map
(orthographic, one zoom and a pitch that makes a plot square, interface hidden). It is evidence of how the engine drew the plots at that
moment, with the map revealed and no fog (a state this tool changes); it is not deterministic and not a data record: item 21's dump and
render remain the deterministic record. A mosaic is quoted only with its sidecar.

``selfcheck``  offline: a synthetic textured world cut into overlapping frames and stitched, with negative controls (exit 0 = pass).
               ``selfcheck --live ...`` runs the gates, the state change, the calibration and the restore against the attached
               game and prints the figures; it takes no capture.
``capture``    gates, calibration, then the stops; checkpoints ``manifest.json`` after every frame; ``--resume`` continues.
``restore``    puts back what a run changed, from the originals in its manifest (for a run that was cut short).
``stitch``     offline: the mosaic, its preview and its sidecar from a manifest.
``seams``      offline: per pair of neighbouring frames, the mean absolute difference over the predicted overlap, worst first.

State the live phases change, and what becomes of it, is the table in CEF-005 items 38 to 40: the interface is restored exactly; zoom, pitch and
turn are restored exactly after the settle; the orthographic camera and the look-at have no getter and are restored to stated values,
labelled ``assumed``; revealed plots and the fog of war are left in place and announced; the selection is cleared and not restored.
Every restore step is guarded on its own and a failure prints the manual fix. The tool never saves, changes the turn, a unit, the
active player or the profile, never turns on AgentRepl's ENABLE or ENABLE_WRITE (the owner's), and never ends, relaunches or
interrupts the game; if the game's process is gone the run stops and restores nothing.

Exit codes: 0 ok; 1 failed (selfcheck, a frame whose hash differs from the manifest); 2 usage, an output that exists or a limit;
4 no go-ahead (also: the go-ahead ended with the game); 5 a file error; 9 capture failed (grab error, blank frame); 10 calibration out
of band; 12 console not ready, write mode off, not a single-player game in a loaded game, or a request that timed out twice;
130 interrupted.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import operator
import os
import pathlib
import random
import re
import sys
import tempfile
import time
from collections import namedtuple
from collections.abc import Callable
from typing import Any

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))  # python3 -I does not add the script folder

import common  # noqa: E402
import config  # noqa: E402
import map_png  # noqa: E402
import row_census as rc  # noqa: E402

TOOL = "map_shot"
TOOL_VERSION = 1
SCHEMA = "civ4-map-shot"
SCHEMA_VERSION = 1
MANIFEST_NAME = "manifest.json"
FOLDER = "map-shot"            # under the output root

EXIT_OK, EXIT_FAILED, EXIT_USAGE, EXIT_REFUSED, EXIT_IO, EXIT_CAPTURE, EXIT_CALIBRATION, EXIT_REPL = 0, 1, 2, 4, 5, 9, 10, 12
EXIT_INTERRUPTED = 130

# ---- the parameters of CEF-005 items 38 to 40
DEFAULT_ZOOM = 0.487           # with the pitch below: 123 px per plot, square, in a 2048 x 1152 window
DEFAULT_PITCH = -48.2
DEFAULT_TURN = 0.0
QUICK_ZOOM = 0.70              # `--quick`: where the zoom search starts, the furthest zoom that drew the 84-wide test map in full detail (0.75 and beyond switched to the blurred
                               # far view with clouds and grid lines; 1.0 and beyond clamp); about 64 px per plot, about a quarter of the default's stops
QUICK_PITCH_START = 0.0        # where the pitch search starts (the pitch is searched at calibration, never taken from a table)
QUICK_SEARCH_STEPS = 3
QUICK_ZOOM_STEP = 0.85         # the zoom search moves closer by this factor until a plot is drawn sharp (live: the blur switch depends on pixels per
QUICK_ZOOM_TRIES = 6           # plot, about 60, and the pixels per plot at one zoom halve when the map is twice as wide)
QUICK_ZOOM_BISECT = 2
GLOBE_TRIES = 6                # how many times the start zoom is moved closer to leave the globe view (live, 2026-12-09: the globe view came up at zoom 0.55 and beyond on a
                               # 168 x 276 map, and `isGlobeviewUp()` says so)
CROP_FRACTION = 0.75           # the centre of the window is kept: it avoids the message list and the FPS counter
SANITY_PX_PER_PLOT = 123.0     # a sanity band only, at the window size below; calibration measures the real value
SANITY_WINDOW = (2048, 1152)
SANITY_TOLERANCE = 0.03
OFFSET_BAND_PLOTS = (1.1, 1.5)  # the looked-at plot sits about 1.3 plots above the centre of the frame
OFFSET_BAND_QUICK = (1.1, 1.7)  # `--quick`: the offset is a screen distance, so in plots it grows as the plot shrinks (live: 1.47 at 64 px, 1.21 at 123 px)
SQUARE_TOLERANCE = 0.03        # y over x within 3 percent
SETTLE_FLOOR = 0.8
SETTLE_FIRST_EXTRA = 2.0       # the first stop also waits for the pitch animation
SETTLE_MAX = 15.0
SETTLE_POLL = 0.5
ZOOM_TOLERANCE = 0.002
CALIB_SPAN = 4
CALIB_CONFIDENCE = 2.0
QUICK_SHARP_CONFIDENCE = 1.5     # the quick zoom search's sharpness probe (two plots, one reading): the blurred far view reads 1.03 to 1.2 (live), a sharp ocean view without
                               # plot-yield icons 1.9 (live, 2026-12-09, 60 px per plot); the calibration proper still needs CALIB_CONFIDENCE over a longer span
CALIB_CANDIDATES = 5
EDGE_READS = 5                 # the south-edge stop is read until two frames in a row agree (live, 2026-12-09: a single frame once read the edge 5 plots off)
EDGE_STABLE_PX = 2
EDGE_READ_GAP = 1.0
CONFIDENCE_CAP = 1e6
MAX_PIXELS = 200_000_000
PREVIEW_LONG = 2000
MAX_STOPS = 400
NEAR_BLACK_MAX = 16            # the same bound as capture.NEAR_BLACK_MAX (the harness's near-black option)
BLANK_DOMINANT = 0.99
FRAME_LEVEL = 6                # zlib level of a stored frame (the harness's own frames use 6)
HANG_TIMEOUT = 15.0            # the one best-effort restore request after a hang
SELECTION_SETTLE = 1.5         # seconds between clearing the selection and reading it back: the game re-selects within a frame (0.9 s at the first poll, live)
PROMPT_BAND_FRACTION = 0.118   # the "Press <ENTER> to end turn" text is drawn at the window's bottom centre: its rows were 1025 to 1042 in a 1152 px window (live, 2026-12-09),
                               # so the bottom 136 px (0.118 of the height) are never kept: the crop is limited to 1 - 2 * 0.118 = 0.764 of the window
UNIT_ID_RANGE = (0, 2**31 - 1)
REVEAL_LOOP_SECONDS = 0.6      # one reveal request stops starting new rows after this long in the game (its clock), so it ends well inside AgentRepl's 2 s budget
REVEAL_SLOW_MS = 1500          # a reveal request that took this long in the game came close to the budget: a handler of the plot-revealed event may have been cut off
REVEAL_READ_ROWS = 60          # rows per read-back request of the revealed count
SLOW_TOGGLE_TIMEOUT = 60.0     # a debug-mode or yield toggle with no in-game budget (7 s live); the wait is then the only bound

EVIDENCE = "[observed: rendered capture]"
ACCEPTANCE = ("not accepted: usable for the Earth-like half only until the owner judges the space band clean by eye and the seam report's "
              "worst space-band seam is no worse than the Earth half's worst (CEF-005 items 38 to 40)")

# The ranges a request may carry (everything else is refused before anything is sent).
ZOOM_RANGE, PITCH_RANGE, TURN_RANGE = (0.2, 1.5), (-90.0, 90.0), (-360.0, 360.0)
IFACE_RANGE = (0, 9)
TEAM_RANGE = (0, 63)

Grab = namedtuple("Grab", "width height rows method")  # one window grab: 8-bit RGB rows (3 * width bytes each)


class ShotStop(Exception):
    """The command stops here; ``code`` is its exit code and the text says what to do."""

    def __init__(self, message: str, code: int):
        super().__init__(message)
        self.code = code


class GameGone(ShotStop):
    """The game's process is gone (or is another one): the go-ahead ended with it; nothing is sent or restored."""

    def __init__(self, message: str):
        super().__init__(message, EXIT_REFUSED)


class ConsoleHang(ShotStop):
    """A console request timed out twice."""

    def __init__(self, message: str):
        super().__init__(message, EXIT_REPL)


class TemplateError(ShotStop):
    """A request template was given an argument outside its range; nothing was built."""

    def __init__(self, message: str):
        super().__init__(message, EXIT_USAGE)


class GrabError(Exception):
    """The window grab gave no usable picture."""


def say(msg: str) -> None:
    print(f"mapshot: {msg}", flush=True)


# ------------------------------------------------------------------------------------------------ request templates
# Every console request is built here from a fixed template. Plot arguments are integers range-checked against the map size; zoom, pitch
# and turn are range-checked floats; `True` is sent only to the named flags (`setOrthoCamera(True)`, `setRevealed(team, True, False, -1)`
# and, with --fog-back, `setFogOfWar(True)`). The code is Python 2.4 syntax (the game's). The first line is a tag naming the template.

def _int(value: object, name: str, lo: int, hi: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not lo <= value <= hi:
        raise TemplateError(f"{name} must be a whole number from {lo} to {hi}, not {value!r}")
    return value


def _flt(value: object, name: str, rng: tuple[float, float]) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not rng[0] <= value <= rng[1]:
        raise TemplateError(f"{name} must be a number from {rng[0]} to {rng[1]}, not {value!r}")
    return float(value)


def _plot(x: object, y: object, w: int, h: int) -> tuple[int, int]:
    if isinstance(w, bool) or isinstance(h, bool) or not isinstance(w, int) or not isinstance(h, int) or w < 1 or h < 1:
        raise TemplateError(f"the map size must be two positive whole numbers, not {w!r} x {h!r}")
    return _int(x, "plot x", 0, w - 1), _int(y, "plot y", 0, h - 1)


def _tag(name: str, body: str) -> str:
    return f"# mapshot:{name}\n{body}"


def t_read_state() -> str:
    """Read path (get* and is* names only): the map, the interface value, the active player and team, the kind of game, the capital."""
    return _tag("read-state",
                "m = gc.getMap()\ng = gc.getGame()\np = gc.getPlayer(g.getActivePlayer())\n"
                "print('grid_w=%d' % m.getGridWidth())\nprint('grid_h=%d' % m.getGridHeight())\n"
                "print('wrap_x=%d' % m.isWrapX())\nprint('wrap_y=%d' % m.isWrapY())\n"
                "print('mapscript=%s' % m.getMapScriptName())\n"
                "print('iface=%d' % CyInterface().getShowInterface())\nprint('debug=%d' % g.isDebugMode())\n"
                "print('active=%d' % g.getActivePlayer())\nprint('team=%d' % p.getTeam())\n"
                "print('network=%d' % g.isNetworkMultiPlayer())\nprint('hotseat=%d' % g.isHotSeat())\nprint('pbem=%d' % g.isPbem())\n"
                "c = p.getCapitalCity()\n"
                "if c is not None:\n    print('capital=%d,%d' % (c.getX(), c.getY()))\n"
                "if hasattr(CyInterface(), 'isYieldVisibleMode'):\n    print('yield=%d' % CyInterface().isYieldVisibleMode())\n")


def t_read_flags() -> str:
    """Read path: the debug mode and the plot-yield display, read back after a restore step (a step's own answer can be lost to the in-game budget).
    A build with no yield getter prints no `yield` line."""
    return _tag("read-flags",
                "i = CyInterface()\nprint('debug=%d' % gc.getGame().isDebugMode())\n"
                "if hasattr(i, 'isYieldVisibleMode'):\n    print('yield=%d' % i.isYieldVisibleMode())\n")


def t_yields_off() -> str:
    """The plot-yield display off for the capture (`toggleYieldVisibleMode` flips it, so it is toggled only when the getter says it is on). Sent with no
    in-game budget: the toggle rebuilds every plot's symbols and took 2.3 s live. A build without the getter or the toggle changes nothing."""
    return _tag("yields-off",
                "i = CyInterface()\nif hasattr(i, 'isYieldVisibleMode') and hasattr(i, 'toggleYieldVisibleMode'):\n"
                "    if i.isYieldVisibleMode():\n        i.toggleYieldVisibleMode()\n    print('yield_now=%d' % i.isYieldVisibleMode())\n"
                "else:\n    print('yield_now=missing')\n")


def t_read_camera() -> str:
    """Write path (the camera's getters are capitalised, so the read-only check refuses them): zoom, base pitch and base turn."""
    return _tag("read-camera",
                "c = CyCamera()\nprint('zoom=%r' % c.GetZoom())\nprint('pitch=%r' % c.GetBasePitch())\nprint('turn=%r' % c.GetBaseTurn())\n")


def t_read_first_unit() -> str:
    """Write path, only when there is no capital: the plot of the first unit of the active player (``firstUnit``; a failure prints ``unit_error=1``, which the caller reports)."""
    return _tag("read-first-unit",
                "g = gc.getGame()\np = gc.getPlayer(g.getActivePlayer())\n"
                "try:\n    r = p.firstUnit(False)\n    u = r[0]\n"
                "    if u is not None:\n        print('unit=%d,%d' % (u.getX(), u.getY()))\n"
                "except Exception:\n    print('unit_error=1')\n")


def t_clear_selection() -> str:
    return _tag("clear-selection",
                "i = CyInterface()\nif hasattr(i, 'clearSelectionList'):\n    i.clearSelectionList()\n    print('selection=cleared')\n"
                "    if i.getHeadSelectedUnit() is None:\n        print('still_selected=0')\n    else:\n        print('still_selected=1')\n"
                "else:\n    print('selection=missing')\n")


def t_read_selection() -> str:
    """Read path: how many units are selected now, and whether the head one can found a city (a selected settler makes the game draw the plot
    yields whatever the yield mode is)."""
    return _tag("read-selection",
                "i = CyInterface()\nprint('sel_len=%d' % i.getLengthSelectionList())\nu = i.getHeadSelectedUnit()\n"
                "if u is not None:\n    print('head_found=%d' % u.isFound())\n")


def t_read_head() -> str:
    """Read path: the head selected unit of the active player, before it is put to sleep: its id, type, activity, mission-queue length,
    fortify turns and the size of its group, and the game's own activity constants (so nothing is assumed about their values)."""
    return _tag("read-head",
                "i = CyInterface()\np = gc.getPlayer(gc.getGame().getActivePlayer())\nu = i.getHeadSelectedUnit()\n"
                "if u is None or u.getOwner() != p.getID():\n    print('head=none')\nelse:\n"
                "    g = u.getGroup()\n    print('head=%d' % u.getID())\n    print('unit_type=%d' % u.getUnitType())\n"
                "    print('activity=%d' % g.getActivityType())\n    print('queue=%d' % g.getLengthMissionQueue())\n"
                "    print('fortify=%d' % u.getFortifyTurns())\n    print('group_units=%d' % g.getNumUnits())\n"
                "    print('sleep_const=%d' % int(ActivityTypes.ACTIVITY_SLEEP))\n    print('awake_const=%d' % int(ActivityTypes.ACTIVITY_AWAKE))\n")


def t_sleep_unit(unit_id: int, unit_type: int) -> str:
    """Write path: put the unit the manifest records to sleep (Sleep when the game allows it for it, else Fortify), the owner's one order (2026-12-09).
    `canStartMission` takes five arguments with the mission as a plain integer (live). The unit is found by id, as the active player's, and its
    type is checked: any other unit is left alone."""
    uid, typ = _int(unit_id, "unit id", *UNIT_ID_RANGE), _int(unit_type, "unit type", 0, 100000)
    return _tag("sleep-unit",
                f"p = gc.getPlayer(gc.getGame().getActivePlayer())\nu = p.getUnit({uid})\n"
                f"if u is None or u.getUnitType() != {typ}:\n    print('pushed=gone')\nelse:\n"
                "    g = u.getGroup()\n    pl = u.plot()\n    pushed = 'none'\n    try:\n"
                "        if g.canStartMission(int(MissionTypes.MISSION_SLEEP), -1, -1, pl, False):\n"
                "            g.pushMission(MissionTypes.MISSION_SLEEP, -1, -1, 0, False, True, MissionAITypes.NO_MISSIONAI, pl, u)\n"
                "            pushed = 'sleep'\n"
                "        elif g.canStartMission(int(MissionTypes.MISSION_FORTIFY), -1, -1, pl, False):\n"
                "            g.pushMission(MissionTypes.MISSION_FORTIFY, -1, -1, 0, False, True, MissionAITypes.NO_MISSIONAI, pl, u)\n"
                "            pushed = 'fortify'\n"
                "    except Exception:\n        pushed = 'error'\n"
                "    print('pushed=%s' % pushed)\n")


def t_read_unit(unit_id: int) -> str:
    """Read path: a unit's activity and mission queue, and what is selected now (the selection stays empty while the unit sleeps; after the
    restore the head unit is the original one)."""
    uid = _int(unit_id, "unit id", *UNIT_ID_RANGE)
    return _tag("read-unit",
                f"p = gc.getPlayer(gc.getGame().getActivePlayer())\nu = p.getUnit({uid})\ni = CyInterface()\n"
                "if u is None:\n    print('unit=gone')\nelse:\n    g = u.getGroup()\n    print('unit=present')\n"
                "    print('activity=%d' % g.getActivityType())\n    print('queue=%d' % g.getLengthMissionQueue())\n"
                "print('sel_len=%d' % i.getLengthSelectionList())\nh = i.getHeadSelectedUnit()\n"
                "if h is not None:\n    print('head_id=%d' % h.getID())\n")


def restore_sleep_body(unit_id: int, unit_type: int) -> str:
    """Wake the unit the manifest records, only if it is still asleep or fortified (the activity the push made): its group's activity goes back
    to awake. There is no wake call in the Python API, and no way to clear a mission queue (`CySelectionGroup` has no such call; the queue
    stays empty after a Sleep or Fortify push, live)."""
    uid, typ = _int(unit_id, "unit id", *UNIT_ID_RANGE), _int(unit_type, "unit type", 0, 100000)
    return (f"p = gc.getPlayer(gc.getGame().getActivePlayer())\nu = p.getUnit({uid})\n"
            f"if u is None or u.getUnitType() != {typ}:\n    print('wake=gone')\nelse:\n"
            "    g = u.getGroup()\n    if g.getActivityType() == int(ActivityTypes.ACTIVITY_SLEEP):\n"
            "        g.setActivityType(ActivityTypes.ACTIVITY_AWAKE)\n        print('wake=done')\n"
            "    else:\n        print('wake=skipped')\n"
            "    print('activity_now=%d' % u.getGroup().getActivityType())\n    print('awake_const=%d' % int(ActivityTypes.ACTIVITY_AWAKE))")


RESTORE_SELECTION_BODY = "CyInterface().clearSelectionList()\nprint('selection_cleared=1')"


def restore_select_body(unit_id: int) -> str:
    """The fallback when the game did not select the woken unit again after the clear: select it (a selection, not an order)."""
    uid = _int(unit_id, "unit id", *UNIT_ID_RANGE)
    return (f"p = gc.getPlayer(gc.getGame().getActivePlayer())\nu = p.getUnit({uid})\n"
            "if u is not None:\n    CyInterface().selectUnit(u, True, False, False)\nprint('select_sent=1')")


def t_hide_interface() -> str:
    return _tag("hide-interface",
                "CyInterface().setShowInterface(InterfaceVisibility.INTERFACE_HIDE_ALL)\n"
                "print('iface_now=%d' % CyInterface().getShowInterface())\n")


def t_camera_setup(zoom: float, pitch: float, turn: float, ortho: bool) -> str:
    """Zoom, base pitch, base turn and (when ``ortho``) the orthographic camera; sent once per run, on the first stop only."""
    z, p, t = _flt(zoom, "zoom", ZOOM_RANGE), _flt(pitch, "pitch", PITCH_RANGE), _flt(turn, "turn", TURN_RANGE)
    body = f"c = CyCamera()\nc.SetZoom({z!r})\nc.SetBasePitch({p!r})\nc.SetBaseTurn({t!r})\n"
    if ortho:
        body += "c.setOrthoCamera(True)\n"
    return _tag("camera-setup", body + "print('camera_set=1')\n")


def t_set_zoom(zoom: float) -> str:
    """Only the zoom (the quick capture's zoom search)."""
    return _tag("camera-zoom", f"CyCamera().SetZoom({_flt(zoom, 'zoom', ZOOM_RANGE)!r})\nprint('zoom_set=1')\n")


def t_set_pitch(pitch: float) -> str:
    """Only the base pitch (the quick capture's pitch search)."""
    return _tag("camera-pitch", f"CyCamera().SetBasePitch({_flt(pitch, 'pitch', PITCH_RANGE)!r})\nprint('pitch_set=1')\n")


def t_reveal(team: int, first_row: int, w: int, h: int) -> str:
    """Reveal the map to a team from ``first_row`` on, row by row, and stop starting rows after REVEAL_LOOP_SECONDS (the game's clock); the answer's
    ``next_row`` is where the next request goes on (``h`` when the map is done) and ``ms`` is what this one took. Live, 2026-12-09: one
    `setRevealedPlots` over a 168 x 276 map took 2.2 s, because every plot fires the plotRevealed event into Python (BUG's EventSigns and others), and
    AgentRepl's 2 s budget then raised Timeout inside one of those handlers: BUG's event manager caught it and the game opened its Python error popup,
    while the request itself came back `ok`. Each plot is revealed as `setRevealedPlots` does it (`setRevealed(team, True, False, -1)`)."""
    t = _int(team, "team", *TEAM_RANGE)
    y0, w, h = _int(first_row, "first row", 0, 100000), _int(w, "width", 1, 100000), _int(h, "height", 1, 100000)
    return _tag("reveal", f"m = gc.getMap()\nt0 = clock()\ny = {y0}\nwhile y < {h} and clock() - t0 < {REVEAL_LOOP_SECONDS!r}:\n"
                          f"    for x in range({w}):\n        m.plot(x, y).setRevealed({t}, True, False, -1)\n    y = y + 1\n"
                          "print('next_row=%d' % y)\nprint('ms=%d' % int((clock() - t0) * 1000))\n")


def t_read_revealed(team: int, first_row: int, end_row: int, w: int) -> str:
    """Read path (`isRevealed` is a read): how many plots of rows ``first_row`` up to ``end_row`` the team has revealed."""
    t = _int(team, "team", *TEAM_RANGE)
    y0, y1, w = _int(first_row, "first row", 0, 100000), _int(end_row, "end row", 0, 100000), _int(w, "width", 1, 100000)
    return _tag("read-revealed", f"m = gc.getMap()\nn = 0\nfor y in range({y0}, {y1}):\n    for x in range({w}):\n"
                                 f"        if m.plot(x, y).isRevealed({t}, False):\n            n = n + 1\nprint('revealed=%d' % n)\n")


def t_sight_on() -> str:
    """Full line of sight for the capture: the game's debug mode, under which the renderer counts every plot as visible (`isVisible(team, 1)`
    is true for all of them; the plain `isVisible` count is unchanged). Idempotent (it turns the mode on only when it is off); the answer
    carries the mode and the count of plots visible to the renderer."""
    return _tag("sight-on",
                "g = gc.getGame()\nm = gc.getMap()\nt = gc.getPlayer(g.getActivePlayer()).getTeam()\n"
                "if not g.isDebugMode():\n    g.toggleDebugMode()\n"
                "n = 0\nfor y in range(m.getGridHeight()):\n    for x in range(m.getGridWidth()):\n"
                "        if m.plot(x, y).isVisible(t, 1):\n            n = n + 1\n"
                "print('debug_now=%d' % g.isDebugMode())\nprint('visible=%d' % n)\nprint('total=%d' % (m.getGridWidth() * m.getGridHeight()))\n")


def restore_sight_body(original: int) -> str:
    """Put the debug mode back to the value read at the first start (it is compared first, so a restore never toggles twice)."""
    v = _int(original, "debug mode", 0, 1)
    return f"g = gc.getGame()\nif g.isDebugMode() != {v}:\n    g.toggleDebugMode()\nprint('debug_now=%d' % g.isDebugMode())"


def t_fog_off() -> str:
    return _tag("fog-off", "CyEngine().setFogOfWar(False)\nprint('fog=off')\n")


def t_fog_on() -> str:
    return _tag("fog-on", "CyEngine().setFogOfWar(True)\nprint('fog=on')\n")


def t_look(x: int, y: int, w: int, h: int) -> str:
    """Look at plot (x, y): `JustLookAt(plot.getPoint())` (`JustLookAtPlot` raises in this game)."""
    x, y = _plot(x, y, w, h)
    return _tag("look", f"c = CyCamera()\nc.JustLookAt(gc.getMap().plot({x}, {y}).getPoint())\nprint('looked={x},{y}')\n")


def t_poll() -> str:
    """Write path (the camera's getters are capitalised): whether the camera moves, its zoom, and whether the globe view is up (`CyEngine().isGlobeviewUp()`:
    the game switches to the globe view by itself when the zoom is beyond the map view's limit; live, 2026-12-09, from zoom 0.55 on a 168 x 276 map)."""
    return _tag("poll", "c = CyCamera()\nprint('moving=%d' % c.isMoving())\nprint('zoom=%r' % c.GetZoom())\n"
                        "print('globe=%d' % CyEngine().isGlobeviewUp())\n")


def _guard(name: str, body: str) -> str:
    """One restore step that cannot stop the others: its own failure is printed, never raised."""
    inner = "".join("    " + ln + "\n" for ln in body.splitlines())
    return f"try:\n{inner}    print('step_ok={name}')\nexcept Exception:\n    print('step_failed={name}')\n"


def restore_yields_body(original: int) -> str:
    """Put the plot-yield display back to the value read at the first start (compared first, so a restore never toggles twice)."""
    v = _int(original, "yield display", 0, 1)
    return f"i = CyInterface()\nif i.isYieldVisibleMode() != {v}:\n    i.toggleYieldVisibleMode()\nprint('yield_now=%d' % i.isYieldVisibleMode())"


def restore_interface_body(value: int) -> str:
    v = _int(value, "interface value", *IFACE_RANGE)
    return ("i = CyInterface()\nfor n in dir(InterfaceVisibility):\n    if n[:10] == 'INTERFACE_':\n"
            f"        e = getattr(InterfaceVisibility, n)\n        if int(e) == {v}:\n            i.setShowInterface(e)\n"
            "print('iface_now=%d' % i.getShowInterface())")


def restore_camera_body(zoom: float | None, pitch: float | None, turn: float | None) -> str:
    lines = ["c = CyCamera()"]
    if zoom is not None:
        lines.append(f"c.SetZoom({_flt(zoom, 'zoom', ZOOM_RANGE)!r})")
    if pitch is not None:
        lines.append(f"c.SetBasePitch({_flt(pitch, 'pitch', PITCH_RANGE)!r})")
    if turn is not None:
        lines.append(f"c.SetBaseTurn({_flt(turn, 'turn', TURN_RANGE)!r})")
    return "\n".join(lines)


RESTORE_ORTHO_BODY = "CyCamera().setOrthoCamera(False)"


def restore_look_body(x: int, y: int, w: int, h: int) -> str:
    x, y = _plot(x, y, w, h)
    return f"c = CyCamera()\nc.JustLookAt(gc.getMap().plot({x}, {y}).getPoint())\nprint('look_restored={x},{y}')"


def t_restore_step(name: str, body: str) -> str:
    return _tag(f"restore-{name}", _guard(name, body))


def kv(text: str) -> dict[str, str]:
    return dict(re.findall(r"^(\w+)=(.*)$", text, re.M))


# ------------------------------------------------------------------------------------------------ pixels

Rows = list  # a picture is rows of 3 * width bytes, 8-bit RGB


def to_rgb_rows(w: int, bpp: int, rows: list[bytes]) -> Rows:
    """Normalise capture.read_png's rows (grey, grey+alpha, RGB, RGBA) to 8-bit RGB."""
    out = []
    for r in rows:
        if bpp == 3:
            out.append(bytes(r))
            continue
        b = bytearray(3 * w)
        if bpp == 4:
            b[0::3], b[1::3], b[2::3] = r[0::4], r[1::4], r[2::4]
        elif bpp == 1:
            b[0::3] = b[1::3] = b[2::3] = r
        else:
            b[0::3] = b[1::3] = b[2::3] = r[0::2]
        out.append(bytes(b))
    return out


def decode_rgb(data: bytes) -> tuple[int, int, Rows]:
    """(width, height, rows) of a PNG: map_png's own kind first, else the harness's general reader (filtered, grey, RGBA)."""
    try:
        return map_png.decode_png(data)
    except (ValueError, KeyError, OSError):
        import capture  # noqa: PLC0415 - only for a PNG that is not 8-bit RGB filter 0

        try:
            w, h, bpp, rows = capture.read_png(data)
        except capture.CaptureProblem as exc:
            raise ShotStop(f"not a readable PNG: {exc}", EXIT_FAILED) from None
        return w, h, to_rgb_rows(w, bpp, rows)


def encode_rgb(w: int, h: int, rows: Rows, level: int = FRAME_LEVEL) -> bytes:
    return map_png.encode_png(w, h, [bytearray(r) for r in rows], level)


def crop_rows(rows: Rows, x0: int, y0: int, w: int, h: int) -> Rows:
    return [bytes(rows[y0 + j][3 * x0:3 * (x0 + w)]) for j in range(h)]


def downscale(w: int, h: int, canvas: Rows, factor: int) -> tuple[int, int, Rows]:
    """Box-filter ``canvas`` down by an integer ``factor`` (the mean of each factor x factor block)."""
    ow, oh = w // factor, h // factor
    out: Rows = []
    area = factor * factor
    for oy in range(oh):
        acc = list(canvas[oy * factor])
        for k in range(1, factor):
            acc = list(map(operator.add, acc, canvas[oy * factor + k]))
        row = bytearray(3 * ow)
        for c in range(3):
            chan = acc[c::3]
            row[c::3] = bytes(sum(chan[i * factor:(i + 1) * factor]) // area for i in range(ow))
        out.append(bytes(row))
    return ow, oh, out


def sample_stats(rows: Rows, w: int, h: int) -> dict[str, Any]:
    """A grid of about 128 x 128 samples: the commonest colour, its share, and the share of near-black samples."""
    counts: dict[bytes, int] = {}
    black = total = 0
    step = max(1, w // 128)
    for r in rows[:: max(1, h // 128)]:
        for i in range(0, w, step):
            c = bytes(r[3 * i:3 * i + 3])
            counts[c] = counts.get(c, 0) + 1
            total += 1
            if max(c) <= NEAR_BLACK_MAX:
                black += 1
    top = max(counts, key=counts.__getitem__)
    return {"dominant": list(top), "share": counts[top] / total, "black_share": black / total}


def classify(rows: Rows, w: int, h: int) -> dict[str, Any]:
    """``kind``: ``ok``; ``flat`` (one colour fills 99 percent and it is not near black: a failed grab); ``near-black`` (one near-black
    colour fills 99 percent: space or deep ocean, accepted and listed); ``pure-black`` (every pixel is 0,0,0, accepted and listed)."""
    st = sample_stats(rows, w, h)
    kind = "ok"
    if st["share"] >= BLANK_DOMINANT:
        if max(st["dominant"]) <= NEAR_BLACK_MAX:
            zero = bytes(3 * w)
            kind = "pure-black" if all(bytes(r) == zero for r in rows) else "near-black"
        else:
            kind = "flat"
    return {"kind": kind, "share": round(st["share"], 4), "black_share": round(st["black_share"], 4)}


# ------------------------------------------------------------------------------------------------ geometry

def plan_axis(n: int, cover: float, shift: float) -> list[int]:
    """Stop coordinates along one axis of ``n`` plots. A stop at integer ``s`` keeps the plot interval ``s + shift +- cover/2`` (plot
    centres at integers, so the map is the interval -0.5 .. n - 0.5). Each stop overlaps the one before by at least one plot and the
    union covers the whole map; a stop is never outside the map's plots (the camera does not clamp, and a plot outside is refused)."""
    if cover < 2:
        raise ShotStop(f"the kept part of the window covers {cover:.2f} plots across: at least 2 are needed for a stop to overlap its "
                       "neighbour by a plot (raise --crop-fraction or the window size)", EXIT_USAGE)
    half, eps = cover / 2, 1e-9
    stops: list[int] = []
    s = max(0, min(n - 1, math.floor(-0.5 + half - shift + eps)))
    stops.append(s)
    right = s + shift + half
    while right < n - 0.5 - eps:
        nxt = min(n - 1, math.floor((right - 1) + half - shift + eps))
        if nxt <= s:
            raise ShotStop("the stops cannot cover the map with a one-plot overlap (the kept part of the window is too small)", EXIT_USAGE)
        s = nxt
        stops.append(s)
        right = s + shift + half
        if s == n - 1 and right < n - 0.5 - eps:
            raise ShotStop("the stops cannot reach the map's last plots (the kept part of the window is too small)", EXIT_USAGE)
    return stops


def prompt_band_top(win_h: int) -> int:
    """The first row of the window's bottom band that holds the end-turn prompt (1016 in a 1152 px window)."""
    return win_h - int(round(PROMPT_BAND_FRACTION * win_h))


def prompt_safe_fraction(win_h: int, fraction: float) -> float:
    """``fraction``, limited so that the kept crop (centred on the window) ends at or above the prompt band: (1 - 2 * band share)."""
    return min(fraction, 1.0 - 2 * PROMPT_BAND_FRACTION)


def crop_clears_prompt(win_w: int, win_h: int, fraction: float) -> bool:
    _x0, y0, _cw, ch = crop_box(win_w, win_h, fraction)
    return y0 + ch <= prompt_band_top(win_h)


def crop_box(win_w: int, win_h: int, fraction: float) -> tuple[int, int, int, int]:
    if not 0 < fraction <= 1:
        raise ShotStop("--crop-fraction must be in (0, 1]", EXIT_USAGE)
    cw, ch = max(1, int(win_w * fraction)), max(1, int(win_h * fraction))
    return (win_w - cw) // 2, (win_h - ch) // 2, cw, ch


def plan_stops(grid: tuple[int, int], window: tuple[int, int], ppx: float, ppy: float, offset: tuple[float, float],
               fraction: float = CROP_FRACTION) -> dict[str, Any]:
    """The stops that cover the map: ``offset`` is where the looked-at plot's centre sits relative to the frame's centre, in pixels
    (y negative = above). North row first, west to east."""
    gw, gh = grid
    _x0, _y0, cw, ch = crop_box(window[0], window[1], fraction)
    cover_x, cover_y = cw / ppx, ch / ppy
    xs = plan_axis(gw, cover_x, -offset[0] / ppx)
    ys = plan_axis(gh, cover_y, offset[1] / ppy)
    stops = [[x, y] for y in reversed(ys) for x in xs]
    return {"xs": xs, "ys": ys, "stops": stops, "cover": [round(cover_x, 3), round(cover_y, 3)]}


def check_limits(width: int, height: int, max_pixels: int) -> None:
    if width * height > max_pixels:
        need = int(-(-width * height // 50_000_000)) * 50_000_000
        raise ShotStop(f"the mosaic would be {width} x {height} = {width * height / 1e6:.0f} Mpx, over the limit of {max_pixels / 1e6:.0f} Mpx. "
                       f"Stitching it needs about {6 * width * height / 1e9:.1f} GB of memory (6 bytes per pixel: the canvas and the encoder); if "
                       f"that is fine here, raise the limit on purpose with --max-pixels {need}", EXIT_USAGE)


def preview_factor(width: int, height: int, long_edge: int) -> int:
    return max(1, -(-max(width, height) // long_edge)) if long_edge > 0 else 0


def canvas_size(grid: tuple[int, int], ppx: float, ppy: float) -> tuple[int, int]:
    return int(round(grid[0] * ppx)), int(round(grid[1] * ppy))


# ------------------------------------------------------------------------------------------------ placement and stitching

def place_frames(manifest: dict, fraction: float | None = None, ppx: float | None = None, ppy: float | None = None,
                 offset: tuple[float, float] | None = None) -> dict[str, Any]:
    """Where each stored frame goes on the mosaic. The mosaic is the map's plots exactly: plot (x, y)'s centre is at
    ``(x * ppx + ppx / 2, (H - 1 - y) * ppy + ppy / 2)`` (plot x grows east, plot y grows NORTH while image y grows down), and the
    looked-at plot's centre is at the frame's pixel ``(Fw // 2 + ox, Fh // 2 + oy)`` (the calibrated offset). A stored frame is either a
    crop of the window (its ``crop`` box says which part, in window pixels) or the whole window, of which the central ``fraction`` is
    used. The arguments after ``manifest`` override the manifest's calibration (the selfcheck's negative controls use them)."""
    cal = manifest["calibration"]
    ppx = cal["px_per_plot_x"] if ppx is None else ppx
    ppy = cal["px_per_plot_y"] if ppy is None else ppy
    ox, oy = offset if offset is not None else (cal["offset_x"], cal["offset_y"])
    fraction = manifest["params"].get("crop_fraction", CROP_FRACTION) if fraction is None else fraction
    gw, gh = manifest["map"]["w"], manifest["map"]["h"]
    fw, fh = manifest["window"]["width"], manifest["window"]["height"]
    width, height = canvas_size((gw, gh), ppx, ppy)
    placed = []
    for f in manifest["frames"]:
        x, y = f["plot"]
        if f.get("crop"):
            cx0, cy0, sw, sh = f["crop"]
            sx, sy = 0, 0
        else:
            cx0, cy0 = 0, 0
            sx, sy, sw, sh = crop_box(fw, fh, fraction)
        ax, ay = fw // 2 + int(round(ox)) - cx0, fh // 2 + int(round(oy)) - cy0   # the looked-at plot's centre, in stored-image pixels
        dx = int(round(x * ppx + ppx / 2)) - ax + sx
        dy = int(round((gh - 1 - y) * ppy + ppy / 2)) - ay + sy
        placed.append({"frame": f, "src": (sx, sy, sw, sh), "dst": (dx, dy)})
    return {"placed": placed, "width": width, "height": height, "ppx": ppx, "ppy": ppy}


def gap_warnings(plan: dict, manifest: dict) -> list[str]:
    """A kept part narrower than the distance between neighbouring stops leaves holes in the mosaic."""
    out = []
    frames = manifest["frames"]
    sizes = [p["src"] for p in plan["placed"]]
    if not frames or not sizes:
        return out
    kw, kh = min(s[2] for s in sizes), min(s[3] for s in sizes)
    for axis, scale, size, name in ((0, plan["ppx"], kw, "width"), (1, plan["ppy"], kh, "height")):
        vals = sorted({f["plot"][axis] for f in frames})
        if len(vals) > 1:
            pitch = max(b - a for a, b in zip(vals, vals[1:])) * scale
            if size < pitch:
                out.append(f"kept {name} {size}px < stop pitch {pitch:.1f}px: the mosaic will have gaps (raise --crop-fraction or take more stops)")
    return out


def stitch_canvas(plan: dict, load: Callable[[dict], tuple[int, int, Rows]]) -> tuple[int, int, Rows]:
    """Paste every kept part into one canvas (a later frame overwrites an earlier one where they overlap); only what is inside the canvas."""
    w, h = plan["width"], plan["height"]
    canvas = [bytearray(3 * w) for _ in range(h)]
    for p in plan["placed"]:
        _fw, _fh, rows = load(p["frame"])
        sx, sy, sw, sh = p["src"]
        dx, dy = p["dst"]
        x0, x1 = max(0, dx), min(w, dx + sw)
        if x1 <= x0:
            continue
        for j in range(sh):
            v = dy + j
            if 0 <= v < h:
                canvas[v][3 * x0:3 * x1] = rows[sy + j][3 * (sx + x0 - dx):3 * (sx + x1 - dx)]
    return w, h, canvas


class FrameStore:
    """Frames of a manifest's folder, decoded on demand, the last few kept (a row of stops is used together by the seams)."""

    def __init__(self, folder: pathlib.Path, keep: int = 24, verify: bool = True):
        self.folder, self.keep, self.verify = folder, keep, verify
        self.cache: dict[str, tuple[int, int, Rows]] = {}

    def path(self, frame: dict) -> pathlib.Path:
        name = frame["file"]
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9._-]+", name) or name.startswith("."):
            raise ShotStop(f"the manifest names a frame file that is not a plain file name: {name!r}", EXIT_FAILED)
        return self.folder / name

    def load(self, frame: dict) -> tuple[int, int, Rows]:
        name = frame["file"]
        if name not in self.cache:
            try:
                data = self.path(frame).read_bytes()
            except OSError as exc:
                raise ShotStop(f"cannot read frame {name}: {exc}", EXIT_IO) from None
            want = frame.get("sha256")
            if self.verify and want and hashlib.sha256(data).hexdigest() != want:
                raise ShotStop(f"frame {name} does not match the hash in the manifest (it was changed after the capture)", EXIT_FAILED)
            if len(self.cache) >= self.keep:
                self.cache.pop(next(iter(self.cache)))
            self.cache[name] = decode_rgb(data)
        return self.cache[name]


# ------------------------------------------------------------------------------------------------ seams

def _neighbours(frames: list[dict]) -> list[tuple[dict, dict, str]]:
    """Pairs of stops adjacent along one axis: the next stop east on the same row, the next stop north in the same column."""
    by_row: dict[int, list[dict]] = {}
    by_col: dict[int, list[dict]] = {}
    for f in frames:
        by_row.setdefault(f["plot"][1], []).append(f)
        by_col.setdefault(f["plot"][0], []).append(f)
    pairs = []
    for group, axis, key in ((by_row, "x", 0), (by_col, "y", 1)):
        for fs in group.values():
            fs.sort(key=lambda f: f["plot"][key])
            pairs += [(a, b, axis) for a, b in zip(fs, fs[1:])]
    return pairs


def seam_report(plan: dict, store: FrameStore, manifest: dict, row_step: int = 4, split_y: int | None = None) -> dict[str, Any]:
    """Per pair of neighbouring frames, the mean absolute difference (per channel, 0 to 255) over the predicted overlap, worst first. The
    overlap is where both kept parts land on the mosaic, inside the map. A pair that does not overlap by a pixel is listed without a value."""
    by_file = {p["frame"]["file"]: p for p in plan["placed"]}
    w, h = plan["width"], plan["height"]
    rows_out = []
    for a, b, axis in _neighbours(manifest["frames"]):
        pa, pb = by_file[a["file"]], by_file[b["file"]]
        (ax0, ay0), (bx0, by0) = pa["dst"], pb["dst"]
        (asx, asy, asw, ash), (bsx, bsy, bsw, bsh) = pa["src"], pb["src"]
        x0, x1 = max(ax0, bx0, 0), min(ax0 + asw, bx0 + bsw, w)
        y0, y1 = max(ay0, by0, 0), min(ay0 + ash, by0 + bsh, h)
        rec: dict[str, Any] = {"a": a["plot"], "b": b["plot"], "axis": axis, "overlap": [max(0, x1 - x0), max(0, y1 - y0)], "mad": None}
        if x1 > x0 and y1 > y0:
            _w, _h, ra = store.load(a)
            _w, _h, rb = store.load(b)
            total = n = 0
            for v in range(y0, y1, max(1, row_step)):
                sa = ra[asy + v - ay0][3 * (asx + x0 - ax0):3 * (asx + x1 - ax0)]
                sb = rb[bsy + v - by0][3 * (bsx + x0 - bx0):3 * (bsx + x1 - bx0)]
                total += sum(map(abs, map(operator.sub, sa, sb)))
                n += len(sa)
            rec["mad"] = round(total / n, 3)
            mid = (y0 + y1) // 2
            rec["plot_row"] = gh_row(mid, plan, manifest)
        rows_out.append(rec)
    rows_out.sort(key=lambda r: (-1.0 if r["mad"] is None else -r["mad"], r["a"], r["b"]))
    report: dict[str, Any] = {"pairs": rows_out, "row_step": row_step,
                              "worst": rows_out[0] if rows_out and rows_out[0]["mad"] is not None else None}
    if split_y is not None:
        lo = [r for r in rows_out if r["mad"] is not None and r["plot_row"] < split_y]
        hi = [r for r in rows_out if r["mad"] is not None and r["plot_row"] >= split_y]
        report["split_y"] = split_y
        report["worst_below_split"] = lo[0] if lo else None
        report["worst_at_or_above_split"] = hi[0] if hi else None
    return report


def gh_row(v: int, plan: dict, manifest: dict) -> int:
    """The plot row a mosaic pixel row belongs to."""
    gh = manifest["map"]["h"]
    return max(0, min(gh - 1, gh - 1 - int(v // plan["ppy"])))


# ------------------------------------------------------------------------------------------------ scale estimation (ported from the spike)

def lum_grid(rows: Rows, w: int, h: int, d: int) -> list[list[int]]:
    grid = []
    for y in range(0, h - d + 1, d):
        r = rows[y]
        lum = list(map(operator.add, map(operator.add, r[0::3], r[1::3]), r[2::3]))
        grid.append([sum(lum[i:i + d]) // d for i in range(0, w - d + 1, d)])
    return grid


def best_shift(a: list[list[int]], b: list[list[int]], cx: int, cy: int, rx: int, ry: int) -> tuple[int, int, float, float]:
    """Search dx in [cx-rx, cx+rx], dy in [cy-ry, cy+ry] for b[y][x] ~ a[y+dy][x+dx] over the central region (mean absolute difference).
    Returns (dx, dy, best score, second-best score at a different shift)."""
    h, w = len(a), len(a[0])
    mx, my = abs(cx) + rx, abs(cy) + ry
    x0, x1, y0, y1 = mx, w - mx, my, h - my
    if x1 - x0 < 4 or y1 - y0 < 4:
        raise ShotStop("the frames are too small for the shift search", EXIT_CALIBRATION)
    scores = []
    for dy in range(cy - ry, cy + ry + 1):
        for dx in range(cx - rx, cx + rx + 1):
            s = 0
            for y in range(y0, y1, 2):
                s += sum(map(abs, map(operator.sub, a[y + dy][x0 + dx:x1 + dx], b[y][x0:x1])))
            scores.append((s / ((x1 - x0) * len(range(y0, y1, 2))), dx, dy))
    scores.sort()
    best = scores[0]
    second = next((s for s in scores[1:] if abs(s[1] - best[1]) > 2 or abs(s[2] - best[2]) > 2), scores[1])
    return best[1], best[2], best[0], second[0]


def estimate_shift(fa: tuple[int, int, Rows], fb: tuple[int, int, Rows], axis: str) -> dict[str, Any]:
    """The image shift between two frames taken one camera move apart along ``axis``, in pixels: b(x, y) ~ a(x + dx, y + dy). Moving the
    camera east by n plots shifts the scene left (dx = +n * px per plot x); moving it north shifts the scene down (dy = -n * px per plot y)."""
    w, h, ra = fa
    d = max(2, w // 240)
    ga, gb = lum_grid(ra, w, h, d), lum_grid(fb[2], fb[0], fb[1], d)
    rx, ry = (int(len(ga[0]) * 0.3), 3) if axis == "x" else (3, int(len(ga) * 0.3))
    dx, dy, _score, _second = best_shift(ga, gb, 0, 0, rx, ry)
    d2 = max(1, d // 4)
    fa2, fb2 = lum_grid(ra, w, h, d2), lum_grid(fb[2], fb[0], fb[1], d2)
    k = d // d2
    dx2, dy2, score2, second2 = best_shift(fa2, fb2, dx * k, dy * k, k + 1, 2)
    conf = CONFIDENCE_CAP if score2 <= 0 else min(CONFIDENCE_CAP, second2 / score2)
    return {"dx": dx2 * d2, "dy": dy2 * d2, "score": round(score2, 3), "confidence": round(conf, 3)}


def max_shift(w: int, h: int, axis: str) -> int:
    """How far, in pixels, `estimate_shift` searches along ``axis`` (a share of 0.3 of the coarse grid): a shift beyond it is not found, and
    the estimate then lands on a wrong value with a confidence near 1 (live, 2048 x 1152: 608 px in x, 344 px in y)."""
    d = max(2, w // 240)
    return int(((w if axis == "x" else h) // d) * 0.3) * d


def span_for(px_per_plot: float, w: int, h: int, axis: str) -> int:
    """The largest calibration span, 1 to ``CALIB_SPAN`` plots, whose shift stays within four fifths of the search reach on ``axis``."""
    return max(1, min(CALIB_SPAN, int(0.8 * max_shift(w, h, axis) / max(px_per_plot, 1.0))))


def find_south_edge(rows: Rows, w: int, h: int, dark: int = 24) -> int | None:
    """The first row of the dark band at the bottom of a frame looking at the map's south edge (black below the last row of plots), or
    None when there is no such band (at least 5 percent of the height and 8 rows). A row is dark when at least 85 percent of the central
    three fifths of it is: the game draws a text line ("Press <ENTER> to end turn...") inside the black, which must not end the band."""
    x0, x1 = w // 5, w - w // 5
    first = None
    for y in range(h - 1, -1, -1):
        seg = rows[y][3 * x0:3 * x1]
        lit = sum(1 for v in seg if v > dark)
        if lit <= 0.15 * len(seg):
            first = y
        else:
            break
    if first is None or h - first < max(8, h // 20):
        return None
    return first


# ------------------------------------------------------------------------------------------------ manifest

def atomic_write_json(path: pathlib.Path, doc: dict) -> None:
    """The manifest is rewritten (replaced) after every frame: temp file in the same folder, fsync, rename."""
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(doc, indent=2) + "\n")
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def read_manifest(path: pathlib.Path) -> dict:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ShotStop(f"{path}: unreadable manifest ({exc})", EXIT_USAGE) from None
    if not isinstance(doc, dict) or doc.get("schema") != SCHEMA or doc.get("version") != SCHEMA_VERSION:
        raise ShotStop(f"{path}: not a {SCHEMA} version {SCHEMA_VERSION} manifest", EXIT_USAGE)
    return doc


def default_params() -> dict[str, Any]:
    return {"zoom": DEFAULT_ZOOM, "pitch": DEFAULT_PITCH, "turn": DEFAULT_TURN, "ortho": True, "interface": "hide",
            "crop_fraction": CROP_FRACTION, "reveal": True, "fog_back": False, "keep_uncropped": False, "stops": None,
            "settle_floor": SETTLE_FLOOR, "centre_offset_y": None, "sight": True, "quick": False, "sleep": True}


def check_resume(manifest: dict, params: dict, grid: tuple[int, int], window: tuple[int, int], fingerprint: str | None) -> None:
    """A resume continues the same capture: changed parameters, a different map or window, or a different game are refused."""
    if manifest["params"] != params:
        changed = sorted(k for k in set(params) | set(manifest["params"]) if params.get(k) != manifest["params"].get(k))
        raise ShotStop("--resume refuses changed parameters (" + ", ".join(changed) + "): the frames already taken were made with the "
                       "manifest's; start a new run folder", EXIT_USAGE)
    m = manifest["map"]
    if (m["w"], m["h"]) != tuple(grid):
        raise ShotStop(f"--resume: the map is {grid[0]} x {grid[1]} now, the manifest's is {m['w']} x {m['h']}", EXIT_USAGE)
    have = manifest.get("window")
    if have and (have["width"], have["height"]) != tuple(window):
        raise ShotStop(f"--resume: the window is {window[0]} x {window[1]} now, the manifest's is {have['width']} x {have['height']}", EXIT_USAGE)
    was = manifest.get("game", {}).get("game_fp")
    if was and fingerprint and was != fingerprint:
        raise ShotStop("--resume: the game's fingerprint differs from the manifest's (another game is loaded); start a new run folder", EXIT_USAGE)


# ------------------------------------------------------------------------------------------------ the synthetic world (selfcheck and tests)

def synth_world(w: int, h: int, seed: int) -> Rows:
    """A textured world picture (random 2 x 2 pixel blocks): matching it is unambiguous."""
    rnd = random.Random(seed)
    bw, bh = (w + 1) // 2 + 1, (h + 1) // 2 + 1
    rows = []
    for _by in range(bh):
        blocks = [bytes((rnd.randrange(256), rnd.randrange(256), rnd.randrange(256))) * 2 for _ in range(bw)]
        line = b"".join(blocks)[:3 * w]
        rows += [line, line]
    return rows[:h]


class SyntheticWorld:
    """A fake map picture of ``grid`` plots at ``ppx`` x ``ppy`` pixels per plot, with a black margin around it, and the camera's view of it:
    a frame whose pixel ``(Fw // 2 + ox, Fh // 2 + oy)`` is the centre of the looked-at plot (black where the view leaves the picture)."""

    def __init__(self, grid: tuple[int, int], ppx: int, ppy: int, window: tuple[int, int], offset: tuple[int, int] = (0, 0), seed: int = 7,
                 black_rows_from: int | None = None):
        self.grid, self.ppx, self.ppy, self.window, self.offset = grid, ppx, ppy, window, offset
        self.margin = max(window) + 8
        w, h = grid[0] * ppx, grid[1] * ppy
        self.map_rows = synth_world(w, h, seed)
        if black_rows_from is not None:   # plot rows from this one up are black (a stand-in for space)
            cut = h - black_rows_from * ppy
            self.map_rows = [bytes(3 * w) if v < cut else r for v, r in enumerate(self.map_rows)]
        self.width, self.height = w, h

    def pixel_rows(self, x0: int, y0: int, fw: int, fh: int) -> Rows:
        """The fw x fh window of the picture whose top-left is map pixel (x0, y0) (black outside the map)."""
        out = []
        for j in range(fh):
            v = y0 + j
            if 0 <= v < self.height:
                lo, hi = max(0, x0), min(self.width, x0 + fw)
                row = bytes(3 * max(0, min(fw, lo - x0))) + (self.map_rows[v][3 * lo:3 * hi] if hi > lo else b"")
                out.append(row + bytes(3 * fw - len(row)))
            else:
                out.append(bytes(3 * fw))
        return out

    def frame(self, x: int, y: int, shift: tuple[int, int] = (0, 0)) -> Rows:
        fw, fh = self.window
        cx = x * self.ppx + self.ppx // 2 + shift[0]
        cy = (self.grid[1] - 1 - y) * self.ppy + self.ppy // 2 + shift[1]
        return self.pixel_rows(cx - (fw // 2 + self.offset[0]), cy - (fh // 2 + self.offset[1]), fw, fh)


def synthetic_manifest(world: SyntheticWorld, frames: list[dict], fraction: float = CROP_FRACTION) -> dict:
    return {"schema": SCHEMA, "version": SCHEMA_VERSION, "map": {"w": world.grid[0], "h": world.grid[1]},
            "window": {"width": world.window[0], "height": world.window[1]},
            "calibration": {"px_per_plot_x": world.ppx, "px_per_plot_y": world.ppy, "offset_x": world.offset[0], "offset_y": world.offset[1]},
            "params": dict(default_params(), crop_fraction=fraction), "frames": frames}


def synthetic_capture(world: SyntheticWorld, tmp: pathlib.Path, fraction: float = CROP_FRACTION,
                      planted: tuple[int, int, int] | None = None) -> dict:
    """Write one full-window frame per planned stop into ``tmp`` and return the manifest. ``planted`` = (x, y, pixels) cuts that one stop
    that many pixels off its place (a misregistration)."""
    plan = plan_stops(world.grid, world.window, world.ppx, world.ppy, tuple(map(float, world.offset)), fraction)
    frames = []
    for x, y in plan["stops"]:
        shift = (planted[2], 0) if planted and (x, y) == (planted[0], planted[1]) else (0, 0)
        name = f"frame-{x:04d}_{y:04d}.png"
        data = encode_rgb(world.window[0], world.window[1], world.frame(x, y, shift))
        (tmp / name).write_bytes(data)
        frames.append({"plot": [x, y], "file": name, "size": list(world.window), "crop": None, "sha256": hashlib.sha256(data).hexdigest()})
    return synthetic_manifest(world, frames, fraction)


def mosaic_of(manifest: dict, store: FrameStore, **override: Any) -> tuple[int, int, Rows, dict]:
    plan = place_frames(manifest, **override)
    w, h, canvas = stitch_canvas(plan, store.load)
    return w, h, canvas, plan


def matches_world(world: SyntheticWorld, w: int, h: int, canvas: Rows) -> bool:
    return (w, h) == (world.width, world.height) and all(bytes(canvas[v]) == world.map_rows[v] for v in range(h))


def run_selfcheck(out: Callable[[str], None] = print) -> bool:
    """The offline check: True when every check passes. Positive checks first, then the negative controls, which must fail."""
    failures: list[str] = []

    def check(cond: bool, what: str) -> None:
        out(f"  {'ok  ' if cond else 'FAIL'} {what}")
        if not cond:
            failures.append(what)

    with tempfile.TemporaryDirectory(prefix="map-shot-selfcheck-") as td:
        tmp = pathlib.Path(td)
        world = SyntheticWorld((20, 14), 8, 8, (96, 64), offset=(0, -10))
        plan = plan_stops(world.grid, world.window, 8, 8, (0.0, -10.0), 0.75)
        check(len(plan["stops"]) > 4 and plan["xs"][0] >= 0 and plan["ys"][-1] <= 13, f"the planned {len(plan['stops'])} stops are inside the map")
        for frac in (0.5, 0.75, 1.0):
            sub = tmp / f"f{int(frac * 100)}"
            sub.mkdir()
            man = synthetic_capture(world, sub, frac)
            store = FrameStore(sub)
            w, h, canvas, mplan = mosaic_of(man, store)
            check(not gap_warnings(mplan, man), f"crop fraction {frac}: no gap warning")
            check(matches_world(world, w, h, canvas), f"crop fraction {frac}: the {w}x{h} mosaic equals the world pixel for pixel, north up")
            if frac == 0.75:
                base_man, base_store = man, store
        bad = place_frames(base_man, ppx=9)
        w, h, canvas = stitch_canvas(bad, base_store.load)
        check(not matches_world(world, w, h, canvas), "negative control: a scale off by one pixel does not reproduce the world")
        flipped = dict(base_man, frames=[dict(f, plot=[f["plot"][0], world.grid[1] - 1 - f["plot"][1]]) for f in base_man["frames"]])
        w, h, canvas = stitch_canvas(place_frames(flipped), base_store.load)
        check(not matches_world(world, w, h, canvas), "negative control: mirrored plot Y does not reproduce the world")
        narrow = dict(base_man, params=dict(base_man["params"]))
        plan_narrow = place_frames(narrow, fraction=0.3)
        w, h, canvas = stitch_canvas(plan_narrow, base_store.load)
        check(bool(gap_warnings(plan_narrow, narrow)) and not matches_world(world, w, h, canvas),
              "negative control: a crop narrower than the stop pitch warns and leaves holes")
        try:
            plan_axis(10, 1.5, 0.0)
            refused = False
        except ShotStop:
            refused = True
        check(refused, "negative control: a kept part under two plots across is refused by the planner")
        params = dict(base_man["params"])
        try:
            check_resume(dict(base_man, game={}), dict(params, zoom=0.7), world.grid, world.window, None)
            changed = False
        except ShotStop:
            changed = True
        check(changed, "negative control: a resume with a changed parameter is refused")
        last = base_man["frames"][-1]["plot"]
        sub = tmp / "plant"
        sub.mkdir()
        pm = synthetic_capture(world, sub, 0.75, planted=(last[0], last[1], 5))
        pstore = FrameStore(sub)
        rep = seam_report(place_frames(pm), pstore, pm, row_step=1)
        top = rep["pairs"][0]
        check(top["mad"] is not None and last in (top["a"], top["b"]) and top["mad"] > 20,
              f"seams: a planted 5 px misregistration at stop {last} ranks first (mad {top['mad']})")
        clean = seam_report(place_frames(base_man), base_store, base_man, row_step=1)
        check(clean["worst"] is not None and clean["worst"]["mad"] == 0.0, "seams: a registered capture has a worst seam of 0")
        # the scale estimator and the south-edge finder on a bigger synthetic world
        ew = SyntheticWorld((24, 16), 12, 12, (320, 200), offset=(0, -16), seed=11)
        a, b, c = (ew.window[0], ew.window[1], ew.frame(8, 8)), (ew.window[0], ew.window[1], ew.frame(12, 8)), (ew.window[0], ew.window[1], ew.frame(8, 12))
        sx, sy = estimate_shift(a, b, "x"), estimate_shift(a, c, "y")
        check(abs(sx["dx"]) == 4 * 12 and abs(sy["dy"]) == 4 * 12 and sx["dx"] > 0 and sy["dy"] < 0,
              f"the estimator recovers 12 px per plot ({sx['dx']}, {sy['dy']}), east shifts the scene left and north shifts it down")
        edge = ew.frame(10, 0)
        row = find_south_edge(edge, 320, 200)
        check(row is not None and row - 6 - 100 == -16, f"the south edge is found: the looked-at plot sits {100 - (row or 0) + 6} px above the frame centre")
        pw, ph, prow = downscale(8, 8, [bytes(range(24))] * 8, 4)
        check((pw, ph) == (2, 2) and len(prow[0]) == 6, "the box filter halves the size by an integer factor")
        chk = preview_factor(15712, 10311, 2000)
        check(chk == 8, "the preview of the 10311 x 15712 mosaic is box-filtered by 8")
    out("selfcheck: " + ("PASS" if not failures else f"FAIL ({len(failures)})"))
    return not failures


# ------------------------------------------------------------------------------------------------ the environment of a live phase

def run_game_ident(run_dir: pathlib.Path, state_fn: Callable[[], Any] | None = None, restore: bool = False) -> dict:
    """The game of a harness profile run (``--run-dir DIR``): the run folder's ``run.json`` and the game the run's launch recorded.
    No approval is read here. Accepted only when:

    * the run folder is a profile run and, except for ``restore``, the run is the live one: the run lock holds this run's id
      (``profile_run.check_lock_is_ours``, the rule ``launch_hold.start_game`` uses). ``restore`` may run after the run's lock is gone, because
      its only authority is the next point;
    * ``run-game.json`` (written by ``launch_hold.start_game``: the pid and /proc start time of the game that launch started) exists, and exactly one
      game is running now, with that pid and that start time. No record (the run launched nothing, or its launch is still starting), a
      different pid, the same pid with another start time (a reused pid), the owner's own later game and two games are all refused.

    The pid and start time are then pinned and re-read from /proc before every stop."""
    import profile_run  # noqa: PLC0415
    import run_lock  # noqa: PLC0415
    import run_record  # noqa: PLC0415

    try:
        run = profile_run.Run.load(run_dir)
        if not restore:
            profile_run.check_lock_is_ours(run)
        recorded = run_record.read_game(run_dir)
    except (profile_run.RunError, run_record.RunRecordError) as exc:
        raise ShotStop(f"NO GO-AHEAD: {exc}. Nothing was sent to the game", EXIT_REFUSED) from None
    if recorded is None:
        raise ShotStop(f"NO GO-AHEAD: {run_record.game_path(run_dir)} holds no game: this run's launch has not recorded one (the run launched no game, or "
                       "it is still starting). A game the run did not start is not the run's. Nothing was sent to the game", EXIT_REFUSED)
    if state_fn is None:
        from common import game_state as state_fn  # noqa: PLC0415
    state = state_fn()
    if state.state != "running" or len(state.pids) != 1:
        raise ShotStop(f"NO GO-AHEAD: `civ4-test status`'s detector reports the game {state.state} with pids {list(state.pids)}; exactly one running "
                       "game, the run's, is needed. Nothing was sent to the game", EXIT_REFUSED)
    pid = state.pids[0]
    start = run_lock.pid_start(pid)
    if pid != recorded["pid"]:
        raise ShotStop(f"NO GO-AHEAD: the game running now is pid {pid}, the run's launch recorded pid {recorded['pid']}: it is not the run's game. "
                       "Nothing was sent to the game", EXIT_REFUSED)
    if start is None or start != recorded["pid_start"]:
        raise ShotStop(f"NO GO-AHEAD: pid {pid} has start time {start}, the run's launch recorded {recorded['pid_start']}: the pid was reused by "
                       "another process. Nothing was sent to the game", EXIT_REFUSED)
    return {"record": str(run_record.game_path(run_dir)), "pid": pid, "pid_start": start, "game_dir": None, "session_header": None,
            "kind": "profile-run", "run_id": run.run_id, "game_record": str(run_record.game_path(run_dir))}


class RealEnv:
    """What a live phase talks to: the console client, the window grab, the go-ahead, the game's pid, the clock. Tests pass a fake."""

    def __init__(self, args: argparse.Namespace):
        self.args = args
        self.repl: Any = None
        self.window: tuple[str, dict, str] | None = None
        self.method: str | None = None
        self.ident: dict | None = None
        self.part: pathlib.Path | None = None

    # the go-ahead (attach record) and the game's process
    def go_ahead(self) -> dict:
        """The attach record of a developer-launched game AND the same four facts observed now (same pid and start time)."""
        import attach  # noqa: PLC0415
        import profile_run  # noqa: PLC0415
        import run_lock  # noqa: PLC0415

        path = self.args.attach_record
        profile_run_dir = getattr(self.args, "run_dir", None)
        if path and profile_run_dir:
            raise ShotStop("NO GO-AHEAD: give --attach-record (a developer-launched game) or --run-dir (a harness profile run), not both. "
                           "Nothing was sent to the game", EXIT_REFUSED)
        if profile_run_dir:
            self.ident = run_game_ident(pathlib.Path(profile_run_dir), restore=getattr(self.args, "command", None) == "restore")
            return self.ident
        if not path:
            path = self.current_attach_record(attach)
        p = pathlib.Path(path)
        if p.name != attach.RECORD_NAME or not p.is_file():
            raise ShotStop(f"NO GO-AHEAD: {path} is not an existing {attach.RECORD_NAME}. Ask the developer who launched the game (automation "
                           "module enabled) to run `civ4-test attach`, or run it while that game runs. Nothing was sent to the game", EXIT_REFUSED)
        record = attach.read_record(p.parent)
        if record is None:
            raise ShotStop(f"NO GO-AHEAD: {p} is not a started-by=user / go-ahead=user-launch attach record. Nothing was sent to the game", EXIT_REFUSED)
        game_dir = pathlib.Path(record["game_dir"])
        try:
            attach.refuse_during_a_harness_run(profile_run.run_root())
            now = attach.collect_evidence(game_dir)
        except run_lock.RunLockError as exc:
            raise ShotStop(f"NO GO-AHEAD: {exc}. Nothing was sent to the game", EXIT_REFUSED) from None
        except attach.AttachError as exc:
            raise ShotStop("NO GO-AHEAD: the evidence no longer holds: " + "; ".join(exc.problems) + ". The go-ahead ends with the game it was "
                           "recorded for; stop. Nothing was sent to the game", EXIT_REFUSED) from None
        was, is_ = record["evidence"]["game"], now["game"]
        if (was["pid"], was["pid_start"]) != (is_["pid"], is_["pid_start"]):
            raise ShotStop(f"NO GO-AHEAD: the record is for pid {was['pid']}, the game running now is pid {is_['pid']}: the go-ahead ended with "
                           "that game (run `civ4-test attach` for the game running now, or leave out --attach-record). Nothing was sent to the game", EXIT_REFUSED)
        self.ident = {"record": str(p), "pid": is_["pid"], "pid_start": is_["pid_start"], "game_dir": str(game_dir),
                      "session_header": now["session_header"].get("line")}
        return self.ident

    def current_attach_record(self, attach: Any) -> str:
        """With no --attach-record: the record, under the work folder (the one `civ4-test attach` writes to by default), whose game is the one
        running now (pid and start time read from /proc). None, or two, refuses. The full evidence check of `go_ahead` still follows."""
        try:
            work = config.work_dir(getattr(self.args, "work_dir", None))
            found = attach.live_record(work)
        except (config.ConfigError, attach.AttachRefused) as exc:
            raise ShotStop(f"NO GO-AHEAD: {exc}. Nothing was sent to the game", EXIT_REFUSED) from None
        if found is None:
            raise ShotStop("NO GO-AHEAD: this phase needs --attach-record (the attach-record.json `civ4-test attach --work-dir DIR` wrote for "
                           "the developer-launched game) or --run-dir (the run folder of a harness profile run), and no attach record under "
                           f"{work} names the game running now. Run `civ4-test attach` while that game runs (it opens a record for each game "
                           "by itself). Nothing was sent to the game", EXIT_REFUSED)
        return str(found)

    def game_alive(self, ident: dict) -> bool:
        """Read /proc for the recorded pid: it is still there and its start time is the recorded one."""
        import run_lock  # noqa: PLC0415

        return run_lock.pid_start(ident["pid"]) == ident["pid_start"]

    # the console
    def make_repl(self) -> Any:
        import repl_client  # noqa: PLC0415 - imported only once the go-ahead passed

        ns = argparse.Namespace(debug_tools=self.args.debug_tools, mod_root=self.args.mod_root, mod_name=None, repl_timeout=self.args.repl_timeout,
                                run_dir=getattr(self.args, "run_dir", None))
        try:
            self.repl = repl_client.make_repl(ns)
        except config.ConfigError as exc:
            raise ShotStop(f"{exc} (pass --debug-tools / --mod-root)", EXIT_USAGE) from None
        return self.repl

    @staticmethod
    def _capture() -> Any:
        import capture  # noqa: PLC0415 - imported only once the go-ahead passed

        return capture

    # the window
    def find_window(self) -> tuple[str, dict, str]:
        capture = self._capture()
        ns = argparse.Namespace(window_id=self.args.window_id, window_title=capture.DEFAULT_WINDOW_TITLE, expect_size=self.args.expect_size,
                                capture_timeout=self.args.capture_timeout)
        try:
            self.window = capture.find_window(ns)
        except capture.CaptureProblem as exc:
            raise ShotStop(f"the game window was not found: {exc}", EXIT_CAPTURE) from None
        return self.window

    def grab(self) -> Grab:
        """One grab of the game window through the harness's own code, normalised to 8-bit RGB rows. A black or nearly black frame is
        accepted (`near_black`); one flat colour that is not black is a grab error."""
        capture = self._capture()
        if self.window is None or self.part is None:
            raise GrabError("no window or no temporary file is set up")
        wid, geo, _name = self.window
        # `auto`: the method that worked first stays the first choice, but a frame it cannot grab falls through to the others (live, 2026-12-09: `import`
        # wrote a PNG the reader refuses for one stop twice, and the run stopped at frame 131 of 203; `xwd` takes that frame)
        methods = ([self.args.method] if self.args.method != "auto"
                   else ([self.method] if self.method else []) + [m for m in capture.CAPTURE_METHODS if m != self.method])
        last = "no method tried"
        for m in methods:
            try:
                capture.capture_with(m, wid, geo, self.part, self.args.capture_timeout, near_black=True)
                w, h, bpp, rows = capture.read_png(self.part.read_bytes())
                self.method = self.method or m
                return Grab(w, h, to_rgb_rows(w, bpp, rows), m)
            except capture.CaptureProblem as exc:
                last = f"{m}: {exc}"
            finally:
                self.part.unlink(missing_ok=True)   # our own temporary file
        raise GrabError(last)

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)

    def clock(self) -> float:
        return time.time()


# ------------------------------------------------------------------------------------------------ the live engine

def iso_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def parse_plot_list(text: str, grid: tuple[int, int]) -> list[list[int]]:
    """``--stops`` "x,y;x,y;...": every plot an integer inside the map."""
    out = []
    for part in re.split(r"[;\s]+", text.strip()):
        if not part:
            continue
        m = re.fullmatch(r"(\d+),(\d+)", part)
        if not m:
            raise ShotStop(f"--stops must look like 80,100;80,70 (plots), not {part!r}", EXIT_USAGE)
        x, y = _plot(int(m.group(1)), int(m.group(2)), *grid)
        out.append([x, y])
    if not out:
        raise ShotStop("--stops names no plot", EXIT_USAGE)
    return out


def build_params(args: argparse.Namespace) -> dict[str, Any]:
    """The run's parameters from the command line, range-checked (nothing is sent before they pass)."""
    p = default_params()
    p["zoom"] = _flt(DEFAULT_ZOOM if args.zoom is None else args.zoom, "--zoom", ZOOM_RANGE)
    if getattr(args, "quick", False):
        if args.zoom is not None or args.pitch is not None or args.perspective:
            raise ShotStop("--quick is a preset (zoom 0.70, the pitch searched at calibration): it takes no --zoom, --pitch or --perspective", EXIT_USAGE)
        p["quick"], p["zoom"], p["pitch"] = True, None, None          # both resolved at calibration (manifest `resolved_zoom`, `resolved_pitch`)
    else:
        p["pitch"] = _flt(DEFAULT_PITCH if args.pitch is None else args.pitch, "--pitch", PITCH_RANGE)
    p["crop_fraction"] = args.crop_fraction
    crop_box(100, 100, args.crop_fraction)
    p["interface"] = args.interface
    p["reveal"] = not args.no_reveal
    p["fog_back"] = bool(args.fog_back)
    p["sight"] = not args.no_sight
    p["sleep"] = not getattr(args, "no_sleep", False)
    p["keep_uncropped"] = bool(args.keep_uncropped)
    p["ortho"] = not args.perspective
    p["settle_floor"] = _flt(args.settle, "--settle", (0.0, 30.0))
    p["centre_offset_y"] = None if args.centre_offset_y is None else _flt(args.centre_offset_y, "--centre-offset-y", (-2000.0, 2000.0))
    p["stops"] = args.stops    # parsed against the map size once it is read
    if args.perspective and not args.stops:
        raise ShotStop("--perspective is an experiment (a perspective view cannot be stitched): it needs --stops", EXIT_USAGE)
    return p


def is_override(params: dict) -> bool:
    return bool(params.get("quick")) or (params["zoom"], params["pitch"]) != (DEFAULT_ZOOM, DEFAULT_PITCH)


def experiment_record(params: dict, label: str | None) -> dict[str, Any]:
    """What differs from the default run: the experiment's parameters, written to the manifest."""
    base = default_params()
    changed = sorted(k for k in base if params.get(k) != base[k])
    preset = {"quick", "zoom", "pitch"} if params.get("quick") else set()       # the quick preset sets its own zoom and pitch: not an experiment
    return {"experiment": bool(set(changed) - preset), "changed": changed, "label": label or "",
            "values": {k: params[k] for k in changed}}


class Shot:
    """One live phase over one run folder: it owns the manifest and every request, and restores what it changed."""

    def __init__(self, env: Any, args: argparse.Namespace, run_dir: pathlib.Path, manifest: dict, out: Callable[[str], None] = say):
        self.env, self.args, self.run_dir, self.manifest, self.out = env, args, run_dir, manifest, out
        self.ident: dict = {}
        self.touched = False
        self.first_look = True
        self.gone = False
        self.grid: tuple[int, int] = (0, 0)
        self.team = 0
        self.requests = 0
        self.pitch_now = 0.0
        self.zoom_now = QUICK_ZOOM
        self.zoom_seen: float | None = None                         # the zoom the camera showed at the last settle
        self.selection_stuck = False
        self.resumed = False                                        # a `--resume` run: its frames must match the calibration's zoom (see capture_stops)
        self.search_log: list[dict] = []                            # the zoom search's probes
        self.pitch_log: list[dict] = []                             # the pitch search's measurements

    # ---- plumbing
    def checkpoint(self) -> None:
        atomic_write_json(self.run_dir / MANIFEST_NAME, self.manifest)

    def guard_alive(self) -> None:
        if not self.env.game_alive(self.ident):
            self.gone = True
            raise GameGone(f"the game process (pid {self.ident.get('pid')}) is gone or is not the one recorded: the go-ahead ended with it. "
                           "Nothing more is sent and nothing is restored")

    def send(self, code: str, *, write: bool, what: str, timeout: float | None = None, retry: bool = True, no_budget: bool = False,
             expect: str | None = None) -> str:
        """One console request. No answer in time (civ4dbg exit 3) is retried once; a second one is a hang; any other failure stops the run.
        The game's own budget running out (civ4dbg exit 3 as well, with "execution budget exceeded" on stderr) is neither: the code was cut off part
        way and may have been cut off inside a game event handler (that opens the game's Python error popup), so it is never retried and never taken
        as applied: the run stops. `expect` is a line the answer must contain (the request's own confirmation, so an `ok` that confirms nothing is a failure).
        `no_budget` (write mode, with an explicit timeout) sends it with no in-game execution budget: the debug-mode and yield toggles rebuild
        every plot's symbols and take 2 to 7 s, and the 2 s budget interrupts the line after such a call (the request then fails or its own
        guard prints `step_failed`) although the toggle happened."""
        if no_budget:
            timeout = timeout if timeout is not None else SLOW_TOGGLE_TIMEOUT
        for attempt in (1, 2):
            if attempt == 2:
                self.guard_alive()
            self.requests += 1
            if no_budget:
                rc, out, err = self.env.repl.request(code, write=write, timeout=timeout, no_budget=True)
            else:
                rc, out, err = self.env.repl.request(code, write=write, timeout=timeout)
            if rc == 3 and "execution budget exceeded" in (err or ""):
                raise ShotStop(f"{what}: the game's execution budget ran out and the request was cut off part way: the game may show a Python error popup "
                               "that the owner has to dismiss by hand. Nothing more is sent but the restore", EXIT_REPL)
            if rc == 3:
                if attempt == 1 and retry:
                    self.out(f"{what}: no answer in time; retrying once")
                    continue
                raise ConsoleHang(f"{what}: the console did not answer in time, twice")
            if rc != 0:
                hint = " (write mode off? the owner runs `civ4-test repl on --write`)" if rc in (4, 5) and write else ""
                raise ShotStop(f"{what}: the console answered exit {rc}{hint}: {(err or out).strip()[:300]}", EXIT_REPL)
            if expect is not None and expect not in out:
                raise ShotStop(f"{what}: the console answered ok but not with {expect!r}, so the request is not taken as applied: {out.strip()[:200]!r}", EXIT_REPL)
            return out
        raise ConsoleHang(f"{what}: the console did not answer")

    # ---- gates
    def gates(self) -> dict[str, str]:
        """Write mode, the context and a single-player game; exit 12 with the owner's instruction otherwise. Sends nothing."""
        rc, fields = self.env.repl.status_fields()
        problems = []
        if fields.get("ENABLE") != "present":
            problems.append("AgentRepl is switched off (no ENABLE): the owner runs `civ4-test repl on`")
        if fields.get("context") not in (None, "game"):
            problems.append(f"the console context is {fields.get('context')!r}, not a loaded game")
        write_on = fields.get("ENABLE_WRITE") == "present" and fields.get("write_enabled", "true") == "true"
        if not write_on:
            raise ShotStop("AgentRepl WRITE MODE IS OFF, and every camera or interface change needs it. The owner turns it on (it needs a "
                           "terminal): `civ4-engine-fixes/harness/civ4-test repl on --write`. Nothing was changed", EXIT_REPL)
        if rc != 0 or problems:
            raise ShotStop(f"the console is not ready (status exit {rc}): " + ("; ".join(problems) or "the heartbeat is stale") + ". Nothing was changed",
                           EXIT_REPL)
        return fields

    def read_state(self) -> dict[str, Any]:
        raw = kv(self.send(t_read_state(), write=False, what="read the map and the interface"))
        try:
            state = {"grid": (int(raw["grid_w"]), int(raw["grid_h"])), "wrap": (raw["wrap_x"] == "1", raw["wrap_y"] == "1"),
                     "iface": int(raw["iface"]), "debug": raw.get("debug") == "1", "active": int(raw["active"]), "team": int(raw["team"]),
                     "mapscript": raw.get("mapscript", ""), "capital": None}
        except (KeyError, ValueError) as exc:
            raise ShotStop(f"the game's answer to the state request was incomplete ({exc!r})", EXIT_REPL) from None
        if raw.get("network") != "0" or raw.get("hotseat") != "0" or raw.get("pbem") != "0":
            raise ShotStop("this is not a single-player game (or its kind could not be read): the capture changes the camera and reveals the map, "
                           "which is only done in a single-player game. Nothing was changed", EXIT_REPL)
        if "capital" in raw:
            state["capital"] = [int(v) for v in raw["capital"].split(",")]
        state["yield"] = {"1": True, "0": False}.get(raw.get("yield", ""))        # None: this build has no getter
        _plot(0, 0, *state["grid"])
        _int(state["team"], "team", *TEAM_RANGE)
        return state

    # ---- originals: read once, at the first start of a run folder, and kept in the manifest
    def ensure_originals(self, state: dict[str, Any]) -> None:
        if self.manifest.get("originals"):
            return
        orig: dict[str, Any] = {"interface": {"value": state["iface"], "basis": "exact (getter)"}}
        cam = kv(self.send(t_read_camera(), write=True, what="read the camera (write path, changes nothing)"))
        try:
            for key in ("zoom", "pitch", "turn"):
                orig[key] = {"value": float(cam[key]), "basis": "exact (getter)"}
        except (KeyError, ValueError) as exc:
            raise ShotStop(f"the camera's zoom, pitch and turn could not be read ({exc!r}); nothing was changed, because they could not be "
                           "restored exactly", EXIT_REPL) from None
        orig["debug_mode"] = {"value": bool(state.get("debug")), "basis": "exact (getter)"}
        orig["yields"] = ({"value": state["yield"], "basis": "exact (getter)"} if state.get("yield") is not None
                          else {"value": None, "basis": "no getter in this build: left as it is"})
        orig["ortho"] = {"value": False, "basis": "assumed (no getter): restored with setOrthoCamera(False)"}
        plot, source, unit_failed = None, "none", False
        if self.args.restore_plot:
            plot, source = self.args.restore_plot, "--restore-plot"
        elif state["capital"]:
            plot, source = state["capital"], "the active player's capital"
        else:
            raw = kv(self.send(t_read_first_unit(), write=True, what="find the first unit's plot"))
            if "unit" in raw:
                plot, source = [int(v) for v in raw["unit"].split(",")], "the first unit's plot"
            elif raw.get("unit_error"):
                unit_failed = True
                self.out("WARNING the first unit's plot could not be read (firstUnit raised in the game); the look-at falls back to the map centre")
        if plot is None:
            plot, source = [state["grid"][0] // 2, state["grid"][1] // 2], "the map centre (no capital and no unit found)"
            if unit_failed:
                source = "the map centre (no capital, and reading the first unit failed)"
        _plot(plot[0], plot[1], *state["grid"])
        orig["look_at"] = {"plot": plot, "source": source, "basis": "assumed (no usable getter)"}
        orig["fog"] = {"value": True, "basis": "assumed (no getter); restored only with --fog-back"}
        self.manifest["originals"] = orig
        self.checkpoint()

    # ---- the state change
    def apply_state(self) -> None:
        p = self.manifest["params"]
        self.touched = True
        raw = kv(self.send(t_clear_selection(), write=True, what="clear the selection"))
        sel = raw.get("selection")
        if sel != "cleared":
            self.out("WARNING CyInterface().clearSelectionList is missing in this build (or failed): continuing with the selection as it is")
        self.selection_stuck = sel == "cleared" and raw.get("still_selected") == "1"
        if self.selection_stuck:
            self.out("WARNING the selection is still there after clearSelectionList (the game selects its active unit again): the unit and its "
                     "move-range box stay in the frames")
            sel = "cleared, but the unit is still selected (the game selects its active unit again)"
        elif sel == "cleared":
            self.env.sleep(SELECTION_SETTLE)
            back = kv(self.send(t_read_selection(), write=False, what="read the selection back"))
            if back.get("sel_len") not in (None, "0"):
                self.selection_stuck = True
                what = "a settler (it can found a city)" if back.get("head_found") == "1" else "a unit"
                self.out(f"WARNING the game re-selected its active unit {SELECTION_SETTLE} s after clearSelectionList ({what} is selected): while "
                         "nothing is selected the game selects a ready unit again on every frame, and while a settler or a worker is selected it "
                         "draws the plot yields whatever the yield mode is, so yield icons stay in the frames unless the unit is put to sleep next "
                         "(the default; not with --no-sleep or when that fails: then deselect it by hand before the capture)")
                sel = f"cleared, but the game re-selected its active unit within {SELECTION_SETTLE} s ({what})"
            elif back.get("sel_len") == "0":
                sel = f"cleared; read back after {SELECTION_SETTLE} s: none selected"
        self.manifest["selection_stuck"] = self.selection_stuck
        applied = [{"step": "selection", "result": sel or "no answer"}]
        if self.selection_stuck:
            applied.append(self.apply_sleep())
        if p["interface"] == "hide":
            raw = kv(self.send(t_hide_interface(), write=True, what="hide the interface"))
            applied.append({"step": "interface", "result": f"hidden (now {raw.get('iface_now')})"})
        applied.append(self.apply_yields())
        self.pitch_now = p["pitch"] if p["pitch"] is not None else self.manifest.get("resolved_pitch", QUICK_PITCH_START)
        self.zoom_now = p["zoom"] if p["zoom"] is not None else self.manifest.get("resolved_zoom", QUICK_ZOOM)
        self.send(t_camera_setup(self.zoom_now, self.pitch_now, p["turn"], p["ortho"]), write=True, what="set the camera (zoom, pitch, turn, ortho)",
                  expect="camera_set=1")
        search_start = p["zoom"] is None and "resolved_zoom" not in self.manifest
        applied.append({"step": "camera", "result": f"zoom {self.zoom_now}{' (start of the search)' if search_start else ''}, "
                                                    f"pitch {self.pitch_now}{' (start of the search)' if p['pitch'] is None and 'resolved_pitch' not in self.manifest else ''}, "
                                                    f"turn {p['turn']}, ortho {p['ortho']}"})
        if p["reveal"]:
            applied.append(self.reveal_all())
        self.send(t_fog_off(), write=True, what="turn the fog of war off", expect="fog=off")
        applied.append({"step": "fog", "result": "off (the game has no getter for it: not read back; the black-frame checks of the capture are its evidence)"})
        applied.append(self.verify_camera(search_start))
        self.manifest["applied"] = applied
        self.first_look = True
        self.checkpoint()

    def reveal_all(self) -> dict[str, str]:
        """Reveal the whole map in requests that each end well inside the game's budget, then read the revealed count back; a count short of the map is a stop."""
        w, h = self.grid
        row, n = 0, 0
        while row < h:
            n += 1
            raw = kv(self.send(t_reveal(self.team, row, w, h), write=True, what=f"reveal the plots (from row {row})", expect="next_row="))
            try:
                nxt, ms_ = int(raw["next_row"]), int(raw.get("ms", "0"))
            except (KeyError, ValueError):
                raise ShotStop(f"reveal the plots (from row {row}): the answer has no usable next_row: {raw}", EXIT_REPL) from None
            if ms_ >= REVEAL_SLOW_MS:
                raise ShotStop(f"reveal the plots (from row {row}): the request took {ms_} ms in the game, close to its 2 s budget: an event handler may have "
                               "been cut off (the game's Python error popup). Nothing more is sent but the restore", EXIT_REPL)
            if nxt <= row or nxt > h:
                raise ShotStop(f"reveal the plots (from row {row}): the game went on to row {nxt}, which is no progress", EXIT_REPL)
            row = nxt
        revealed = 0
        for y0 in range(0, h, REVEAL_READ_ROWS):
            y1 = min(h, y0 + REVEAL_READ_ROWS)
            back = kv(self.send(t_read_revealed(self.team, y0, y1, w), write=False, what=f"read the revealed plots back (rows {y0} to {y1 - 1})",
                                expect="revealed="))
            revealed += int(back.get("revealed", "0"))
        if revealed != w * h:
            raise ShotStop(f"only {revealed} of {w * h} plots read back as revealed after the reveal: fog and black plots would be in the frames. "
                           "Nothing more is captured; restore runs", EXIT_CALIBRATION)
        return {"step": "reveal", "result": f"setRevealed on every plot in {n} requests; read back: {revealed} of {w * h} revealed (left in place)"}

    def verify_camera(self, search_start: bool) -> dict[str, str]:
        """After the camera setup (and the reveal and fog, which give the camera time): the camera must be still, show the zoom asked and not be in the globe
        view. The globe view comes up by itself when the zoom is beyond the map view's limit (live, 2026-12-09, 168 x 276: from 0.55; the first run asked
        0.7 and probed the globe). The start of the quick zoom search is moved closer, step by step, until the globe is gone; any other ask that is
        not met is a stop. The orthographic camera has no getter, so that one is not read back."""
        if self.manifest["params"].get("quick") and "resolved_zoom" in self.manifest:
            return {"step": "camera-check", "result": "a resumed quick run: the calibrated zoom and the globe view are checked when the zoom is asked again"}
        z = self.zoom_now
        res = self.settle(True, z)
        tries = 0
        while res.get("globe") and search_start and tries < GLOBE_TRIES:
            tries += 1
            z = round(z * QUICK_ZOOM_STEP, 3)
            self.out(f"the globe view is up at zoom {self.zoom_now}: asking {z}")
            self.set_zoom(z)
            res = self.settle(True, z)
        if res.get("globe") is None:
            raise ShotStop("the camera poll did not say whether the globe view is up: the view is unverified. Nothing more is captured; restore runs", EXIT_CALIBRATION)
        if res["globe"]:
            raise ShotStop(f"the camera is in the globe view at zoom {res.get('zoom')} (asked {z}): the plots would not be drawn. Nothing more is captured; "
                           "restore runs", EXIT_CALIBRATION)
        seen = res.get("zoom")
        reached = seen is not None and abs(seen - z) <= ZOOM_TOLERANCE
        if not reached and not search_start:
            raise ShotStop(f"the camera shows zoom {seen}, not the {z} asked: the setup did not take effect. Nothing more is captured; restore runs",
                           EXIT_CALIBRATION)
        if search_start and seen is not None:
            self.zoom_now, self.zoom_seen = (z if reached else round(seen, 4)), seen     # a start the camera stops short of (its limit) is where the search begins
        return {"step": "camera-check", "result": f"read back: zoom {seen} (asked {z}), globe view off{'' if res['settled'] else ', still moving after the wait'}; "
                                                  "orthographic camera not read back (no getter)"}

    def apply_sleep(self) -> dict[str, str]:
        """The game keeps selecting its ready unit, and a selected settler or worker makes it draw the plot yields: put that unit to sleep (Fortify when
        Sleep cannot start) so nothing is selected. The owner's one unit order for this tool (2026-12-09). The unit's id, type, activity and
        queue are written to the manifest BEFORE the push, so a cut-off run can wake exactly that unit (`restore`)."""
        if not self.manifest["params"].get("sleep", True):
            self.out("WARNING --no-sleep: the unit the game keeps selecting is left selected: its plot yields stay in the frames")
            return {"step": "sleep", "result": "not done (--no-sleep)"}
        old = self.manifest.get("sleep")
        raw = kv(self.send(t_read_head(), write=False, what="read the selected unit"))
        if raw.get("head") in (None, "none"):
            self.out("WARNING no unit of the active player is selected, so none was put to sleep (the selection read back as stuck)")
            return {"step": "sleep", "result": "not done (no selected unit of the active player)"}
        try:
            rec = {"unit_id": int(raw["head"]), "unit_type": int(raw["unit_type"]), "activity_before": int(raw["activity"]),
                   "queue_before": int(raw["queue"]), "fortify_before": int(raw["fortify"]), "group_units": int(raw.get("group_units", "-1")),
                   "sleep_const": int(raw["sleep_const"]), "awake_const": int(raw["awake_const"]), "pushed": None, "status": "pending"}
        except (KeyError, ValueError) as exc:
            self.out(f"WARNING the selected unit could not be read ({exc!r}): it is left selected")
            return {"step": "sleep", "result": "not done (the unit could not be read)"}
        if old and old.get("status") in ("pending", "pushed") and old.get("unit_id") != rec["unit_id"]:
            self.out(f"WARNING a unit (id {old.get('unit_id')}) from an earlier start of this run is still recorded asleep; unit {rec['unit_id']} is "
                     "not put to sleep as well (restore first)")
            return {"step": "sleep", "result": "not done (another unit is already recorded asleep)"}
        if rec["activity_before"] == rec["sleep_const"]:
            self.out(f"WARNING the selected unit (id {rec['unit_id']}) is already asleep or fortified: it is left as it is, and not woken at restore")
            return {"step": "sleep", "result": "not done (the unit was already asleep or fortified)"}
        if old and old.get("unit_id") == rec["unit_id"] and old.get("status") in ("pending", "pushed"):
            rec = old                                              # a resumed run: the first record (the true originals) stands
            rec.pop("woken", None)                                 # an earlier restore woke it; this start puts it to sleep again
        else:
            self.manifest["sleep"] = rec
        self.checkpoint()                                          # recorded before the order is sent
        got = kv(self.send(t_sleep_unit(rec["unit_id"], rec["unit_type"]), write=True, what="put the selected unit to sleep"))
        rec["pushed"] = got.get("pushed", "unknown")
        if rec["pushed"] not in ("sleep", "fortify"):
            rec["status"] = "not pushed"
            self.checkpoint()
            self.out(f"WARNING the unit could not be put to sleep or fortified (answer {rec['pushed']!r}): it stays selected and its plot yields stay in the frames")
            return {"step": "sleep", "result": f"not done ({rec['pushed']})"}
        rec["status"] = "pushed"
        self.env.sleep(SELECTION_SETTLE)
        back = kv(self.send(t_read_unit(rec["unit_id"]), write=False, what="read the sleeping unit back"))
        rec["activity_after"] = int(back["activity"]) if back.get("activity", "").lstrip("-").isdigit() else None
        rec["queue_after"] = int(back["queue"]) if back.get("queue", "").lstrip("-").isdigit() else None
        rec["selection_after"] = back.get("sel_len")
        asleep = rec["activity_after"] == rec["sleep_const"]
        held = back.get("sel_len") == "0"
        rec["verified"] = bool(asleep and held)
        self.selection_stuck = not held
        self.manifest["selection_stuck"] = self.selection_stuck
        self.manifest["selection_stuck_before_sleep"] = True
        self.checkpoint()
        word = {"sleep": "put to sleep", "fortify": "fortified (Sleep cannot start for it)"}[rec["pushed"]]
        if not asleep:
            self.out(f"WARNING the unit was {word} but reads back activity {rec['activity_after']}, not asleep ({rec['sleep_const']})")
        if not held:
            self.out(f"WARNING the selection is not empty after the unit was {word} ({back.get('sel_len')} selected): its plot yields may stay in the frames")
        return {"step": "sleep", "result": f"unit {rec['unit_id']} {word}; read back activity {rec['activity_after']}, queue {rec['queue_after']}, "
                                           f"{back.get('sel_len')} selected; woken at restore"}

    def apply_yields(self) -> dict[str, str]:
        """The plot-yield display off for the capture, when it was on (idempotent; undone at restore). Interface hiding does not hide it. A build
        with no getter is left as it is, with a warning."""
        was = ((self.manifest.get("originals") or {}).get("yields") or {}).get("value", "absent")
        if was == "absent":
            return {"step": "yields", "result": "not changed (this manifest holds no original for it)"}
        if was is None:
            self.out("WARNING this build has no CyInterface().isYieldVisibleMode: the plot-yield display is left as it is (if it is on, the "
                     "yield icons are in the frames)")
            return {"step": "yields", "result": "not changed (no getter in this build)"}
        if not was:
            return {"step": "yields", "result": "already off: left as it is"}
        raw = kv(self.send(t_yields_off(), write=True, what="turn the plot-yield display off", no_budget=True))
        if raw.get("yield_now") != "0":
            self.out(f"WARNING the plot-yield display did not go off (read back {raw.get('yield_now')}): yield icons may be in the frames")
        return {"step": "yields", "result": f"turned off (was on; now {raw.get('yield_now')}); undone at restore"}

    def apply_sight(self) -> None:
        """Full line of sight for the capture (the game's debug mode), after the calibration: live, with it on the dark band below the map's
        south edge is not dark any more, so the centre offset would be measured wrong. Idempotent, recorded in the manifest."""
        if not self.manifest["params"].get("sight"):
            return
        applied = self.manifest.setdefault("applied", [])
        if (self.manifest.get("originals") or {}).get("debug_mode", {}).get("value"):
            applied.append({"step": "sight", "result": "the game's debug mode was already on: left as it is, not restored"})
        else:
            raw = kv(self.send(t_sight_on(), write=True, what="give the active team sight of the whole map (debug mode)", no_budget=True))
            vis, tot = raw.get("visible", "?"), raw.get("total", "?")
            applied.append({"step": "sight", "result": f"debug mode on: {vis} of {tot} plots ({self.grid[0]} x {self.grid[1]}) visible to the renderer; "
                                                       "undone at restore"})
            if vis != tot or raw.get("debug_now") != "1":
                self.out(f"WARNING full sight did not take effect everywhere ({vis} of {tot} plots visible, debug mode {raw.get('debug_now')})")
        self.checkpoint()

    # ---- settle, look, grab
    def settle(self, first: bool, zoom: float | None) -> dict[str, Any]:
        """A floor after the look-at, then poll until the camera is not moving and the zoom has reached the target (at most 15 s)."""
        floor = self.manifest["params"]["settle_floor"] + (SETTLE_FIRST_EXTRA if first else 0.0)
        self.env.sleep(floor)
        last: dict[str, str] = {}
        still = 0
        prev = None
        for n in range(int(SETTLE_MAX / SETTLE_POLL)):
            last = kv(self.send(t_poll(), write=True, what="poll the camera"))
            try:
                now = float(last["zoom"])
                reached = zoom is None or abs(now - zoom) <= ZOOM_TOLERANCE
            except (KeyError, ValueError):
                now, reached = None, False
            globe = None if "globe" not in last else last["globe"] == "1"
            if last.get("moving") == "0" and reached:
                return {"settled": True, "polls": n + 1, "zoom": now, "zoom_reached": True, "globe": globe}
            # live: a SetZoom beyond what the camera allows stops short (asked 0.55, stayed at 0.5138) and never reaches the target: a camera that
            # is not moving and whose zoom has not changed for three polls has settled where it can
            still = still + 1 if (last.get("moving") == "0" and now is not None and prev is not None and abs(now - prev) < 1e-6) else 0
            prev = now
            if still >= 3:
                return {"settled": True, "polls": n + 1, "zoom": now, "zoom_reached": False, "globe": globe}
            self.env.sleep(SETTLE_POLL)
        self.out(f"WARNING the camera did not settle in {SETTLE_MAX:.0f} s ({last}); the frame is flagged")
        return {"settled": False, "polls": int(SETTLE_MAX / SETTLE_POLL), "zoom": prev, "zoom_reached": False,
                "globe": None if "globe" not in last else last["globe"] == "1"}

    def look(self, x: int, y: int, allow_globe: bool = False) -> dict[str, Any]:
        self.send(t_look(x, y, *self.grid), write=True, what=f"look at plot {x},{y}")
        first, self.first_look = self.first_look, False
        res = self.settle(first, self.zoom_now)
        self.zoom_seen = res.get("zoom")
        if res.get("globe") and not allow_globe:
            raise ShotStop(f"the camera is in the globe view (zoom {res.get('zoom')}), not the orthographic map view: a frame taken now would show the world "
                           "globe, not the plots. Nothing more is captured; restore runs", EXIT_CALIBRATION)
        return res

    def window_size(self) -> tuple[int, int]:
        win = self.manifest["window"]
        return win["width"], win["height"]

    def grab_checked(self, plot: tuple[int, int], prev: dict | None, crop: tuple[int, int, int, int] | None) -> dict[str, Any]:
        """One stop's picture. A grab error, a flat frame that is not near black, or the same pixels as the previous stop's frame while the
        look-at moved (not for a black frame: two black frames are legitimately equal) is re-grabbed once, then fails the run."""
        why = ""
        for attempt in (1, 2):
            try:
                g = self.env.grab()
            except GrabError as exc:
                why = f"grab error: {exc}"
            else:
                if (g.width, g.height) != self.window_size():
                    raise ShotStop(f"stop {plot}: the frame is {g.width} x {g.height}, the window was {self.window_size()}: the window changed size", EXIT_CAPTURE)
                kept = crop_rows(g.rows, *crop) if crop else g.rows
                kw, kh = (crop[2], crop[3]) if crop else (g.width, g.height)
                info = classify(kept, kw, kh)
                data = encode_rgb(kw, kh, kept)
                digest = sha256_bytes(data)
                if info["kind"] == "flat":
                    why = f"one colour fills {info['share'] * 100:.1f}% of the frame and it is not near black"
                elif prev is not None and prev["sha256"] == digest and prev["plot"] != list(plot) and info["kind"] not in ("near-black", "pure-black"):
                    why = f"the same pixels as the previous stop's frame {prev['plot']} while the look-at moved"
                else:
                    return {"grab": g, "kept": kept, "data": data, "sha256": digest, "info": info, "regrabbed": attempt == 2,
                            "size": [kw, kh]}
            if attempt == 1:
                self.out(f"stop {list(plot)}: {why}; grabbing once more")
                self.env.sleep(self.manifest["params"]["settle_floor"])
        raise ShotStop(f"stop {list(plot)}: {why}, twice: a blank frame is a failure, never a pass", EXIT_CAPTURE)

    # ---- calibration
    def calibration_candidates(self) -> list[tuple[int, int]]:
        """Interior plots to measure at, up to five: first the plot the player's capital or unit stands on (the camera's home, land the player
        can see), then a spread over the map. A candidate is kept only where a span of four plots fits inside the map."""
        gw, gh = self.grid
        span = CALIB_SPAN
        m = span + 2

        def clamp(x: int, y: int) -> tuple[int, int]:
            return max(m, min(gw - m - 1, x)), max(m, min(gh - m - 1, y))

        home = ((self.manifest.get("originals") or {}).get("look_at") or {}).get("plot")
        raw = ([clamp(home[0], home[1])] if home else []) + [clamp(x, y) for x, y in zip(
            (gw // 2, gw // 3, 2 * gw // 3, gw // 4, 3 * gw // 4), (gh // 2, gh // 3, 2 * gh // 3, gh // 4, 3 * gh // 4))]
        out: list[tuple[int, int]] = []
        for c in raw:
            if c not in out and c[0] + span <= gw - 1 and c[1] + span <= gh - 1:
                out.append(c)
        return out[:CALIB_CANDIDATES]

    def measure_candidate(self, x: int, y: int, win: tuple[int, int]) -> dict[str, Any]:
        """The scale at one plot. A first pass moves one plot east and one north (always inside the search reach) for a rough scale; a second
        pass moves as many plots as the reach allows on each axis, for accuracy. A view that is black or one flat colour is skipped."""
        w, h = win
        seen = self.look(x, y, allow_globe=True)
        if seen.get("globe"):
            return {"zoom": zoom, "sharp": False, "globe": True}      # the game draws the globe at this zoom: nothing to measure, move closer
        fa = self.grab_plain()
        stats = sample_stats(fa[2], fa[0], fa[1])
        if stats["black_share"] >= 0.5 or stats["share"] >= 0.9:
            return {"plot": [x, y], "skipped": "black or flat view", "black_share": round(stats["black_share"], 3), "accepted": False}
        self.look(x + 1, y)
        rough_x = estimate_shift(fa, self.grab_plain(), "x")
        self.look(x, y + 1)
        rough_y = estimate_shift(fa, self.grab_plain(), "y")
        spans = [span_for(abs(rough_x["dx"]), w, h, "x"), span_for(abs(rough_y["dy"]), w, h, "y")]
        sx, sy = rough_x, rough_y
        if spans[0] > 1:
            self.look(x + spans[0], y)
            sx = estimate_shift(fa, self.grab_plain(), "x")
        if spans[1] > 1:
            self.look(x, y + spans[1])
            sy = estimate_shift(fa, self.grab_plain(), "y")
        ok = (min(rough_x["confidence"], rough_y["confidence"], sx["confidence"], sy["confidence"]) >= CALIB_CONFIDENCE
              and sx["dx"] > 0 and sy["dy"] < 0 and rough_x["dx"] > 0 and rough_y["dy"] < 0)
        return {"plot": [x, y], "spans": spans, "rough": [abs(rough_x["dx"]), abs(rough_y["dy"])], "shift_x": sx, "shift_y": sy, "accepted": ok,
                "px_per_plot": [abs(sx["dx"]) / spans[0], abs(sy["dy"]) / spans[1]]}

    def grab_plain(self) -> tuple[int, int, Rows]:
        try:
            g = self.env.grab()
        except GrabError as exc:
            raise ShotStop(f"calibration: grab failed: {exc}", EXIT_CAPTURE) from None
        return g.width, g.height, g.rows

    def set_zoom(self, zoom: float) -> None:
        self.send(t_set_zoom(zoom), write=True, what="set the zoom (zoom search)")
        self.zoom_now = zoom
        self.first_look = True                                      # a zoom change animates like the first setup

    def bring_to_calibrated_zoom(self) -> None:
        """A resumed quick run reuses the calibration, so nothing re-asks the zoom it was made at, and the camera setup's `SetZoom` comes before its
        `setOrthoCamera(True)`: live, 2026-12-09, asked 0.5138 that way the camera stayed at 0.5448 (perspective's limit) while the same ask with
        the orthographic camera already on reaches 0.5138. The frames of the resumed half were then 5 percent smaller than the first half's and
        did not stitch. So ask the zoom again with the orthographic camera on, wait for it, and stop when it is not reached (twice)."""
        z = self.manifest.get("resolved_zoom")
        if not self.manifest["params"].get("quick") or z is None:
            return
        seen = None
        for _attempt in (1, 2):
            self.set_zoom(z)
            res = self.settle(True, z)
            seen = res.get("zoom")
            self.zoom_seen = seen
            if res["settled"] and res["zoom_reached"] and not res.get("globe"):
                self.out(f"zoom: the calibrated {z} is on again (the camera shows {seen})")
                return
        raise ShotStop(f"the camera shows zoom {seen}, not the calibrated {z}, after the zoom was asked twice with the orthographic camera on: frames taken "
                       "now would not match the scale of the ones already taken. Nothing more is captured; restore runs", EXIT_CALIBRATION)

    def probe_sharp(self, x: int, y: int, zoom: float) -> dict[str, Any]:
        """Whether the plots are drawn sharp at the current zoom: two plots east and two north must shift the picture the right way with a
        confident reading on both axes (the blurred far view has no texture, so its confidence is about 1; live 1.03 to 1.2)."""
        seen = self.look(x, y, allow_globe=True)
        if seen.get("globe"):
            return {"zoom": zoom, "sharp": False, "globe": True}      # the game draws the globe at this zoom: nothing to measure, move closer
        fa = self.grab_plain()
        stats = sample_stats(fa[2], fa[0], fa[1])
        if stats["black_share"] >= 0.5 or stats["share"] >= 0.9:
            return {"zoom": zoom, "skipped": True, "sharp": False, "black_share": round(stats["black_share"], 3)}
        self.look(x + 2, y)
        sx = estimate_shift(fa, self.grab_plain(), "x")
        self.look(x, y + 2)
        sy = estimate_shift(fa, self.grab_plain(), "y")
        ok = min(sx["confidence"], sy["confidence"]) >= QUICK_SHARP_CONFIDENCE and sx["dx"] > 0 and sy["dy"] < 0
        return {"zoom": zoom, "sharp": ok, "confidence": [sx["confidence"], sy["confidence"]], "px_per_plot": [abs(sx["dx"]) / 2, abs(sy["dy"]) / 2]}

    def search_zoom(self, x: int, y: int) -> str:
        """The zoom for ``--quick``, found by measurement. The pixels per plot at one zoom depend on the map (live: 64 px at 0.70 on an 84-wide
        map, 32 px on a 168-wide one) and the renderer switches to a blurred, texture-free view when a plot is under about 60 px, so a fixed
        zoom fails on a bigger map. From the start zoom, move closer by ``QUICK_ZOOM_STEP`` until the probe reads confidently, then bisect
        back toward the last blurred zoom (``QUICK_ZOOM_BISECT`` steps) so the plots are no bigger than needed. Returns ``ok``, ``skipped`` (the
        view at this plot is black or flat: try another plot) or ``none`` (never sharp); the log goes to ``self.search_log``."""
        log = self.search_log
        z, bad, good = self.zoom_now, None, None
        for step in range(QUICK_ZOOM_TRIES):
            if step:
                self.set_zoom(z)
            res = self.probe_sharp(x, y, z)
            if self.zoom_seen is not None:
                res["asked"], res["zoom"] = res["zoom"], round(self.zoom_seen, 4)     # the zoom the camera reached, which may be short of the ask
            log.append(res)
            if res.get("globe"):
                self.out(f"zoom search at plot ({x},{y}): zoom {z}: the globe view is up, moving closer")
                z = round(z * QUICK_ZOOM_STEP, 3)
                if z < ZOOM_RANGE[0]:
                    break
                continue
            self.out(f"zoom search at plot ({x},{y}): zoom {z}: " + ("skipped, black or flat view" if res.get("skipped") else
                     f"x {res['px_per_plot'][0]:.1f} y {res['px_per_plot'][1]:.1f} px/plot, confidence {res['confidence']}, "
                     f"{'sharp' if res['sharp'] else 'blurred'}"))
            if res.get("skipped"):
                return "skipped"
            if res["sharp"]:
                good = res["zoom"]
                break
            bad = res["zoom"]
            z = round(res["zoom"] * QUICK_ZOOM_STEP, 3)
            if z < ZOOM_RANGE[0]:
                break
        if good is None:
            return "none"
        if bad is not None:
            lo, hi = good, bad
            for _ in range(QUICK_ZOOM_BISECT):
                mid = round((lo + hi) / 2, 4)
                self.set_zoom(mid)
                res = self.probe_sharp(x, y, mid)
                if self.zoom_seen is not None:
                    res["asked"], res["zoom"] = res["zoom"], round(self.zoom_seen, 4)
                log.append(res)
                self.out(f"zoom search at plot ({x},{y}): zoom {res['zoom']}: {'sharp' if res['sharp'] else 'blurred'}")
                if res["sharp"]:
                    lo = max(lo, res["zoom"])
                elif res["zoom"] < hi:
                    hi = res["zoom"]
                else:
                    break                                          # the camera stopped short of the ask and showed nothing new
            good = lo
        if self.zoom_seen is None or abs(self.zoom_seen - good) > ZOOM_TOLERANCE:
            self.set_zoom(good)                                    # a zoom the camera reached before, so it reaches it again
        self.zoom_now = good
        self.manifest["resolved_zoom"] = good
        self.checkpoint()
        return "ok"

    def search_pitch(self, chosen: tuple[float, float], plot: tuple[int, int], attempts: list[dict]) -> tuple[tuple[float, float], list[dict]] | None:
        """The pitch that makes a plot square at this zoom, found by measurement, never from a table. In the orthographic view the y over x
        ratio is sin(tilt - pitch) (the tilt is the zoom's default view angle), so one measurement at the current pitch gives the tilt and
        the pitch that makes the ratio 1 is tilt - 90 degrees; the result is measured again and the search repeats until the ratio is within
        the square tolerance (at most ``QUICK_SEARCH_STEPS`` measurements). Returns the accepted (x, y) scale and the log, or None."""
        log: list[dict] = []
        self.pitch_log = log
        for step in range(QUICK_SEARCH_STEPS):
            ratio = chosen[1] / chosen[0]
            log.append({"pitch": self.pitch_now, "ratio": round(ratio, 3), "px_per_plot": [round(chosen[0], 2), round(chosen[1], 2)]})
            if abs(ratio - 1) <= SQUARE_TOLERANCE:
                self.out(f"pitch search: pitch {self.pitch_now} gives a square plot (y over x {ratio:.3f})")
                return chosen, log
            if step == QUICK_SEARCH_STEPS - 1 or not 0.1 < ratio <= 1.0 + SQUARE_TOLERANCE * 4:
                return None
            tilt = math.degrees(math.asin(min(1.0, ratio))) + self.pitch_now
            nxt = round(max(PITCH_RANGE[0], min(0.0, tilt - 90.0)), 1)
            if nxt == self.pitch_now:
                return None
            self.out(f"pitch search: pitch {self.pitch_now} gives y over x {ratio:.3f}; trying {nxt}")
            self.send(t_set_pitch(nxt), write=True, what="set the base pitch (pitch search)")
            self.pitch_now = nxt
            self.first_look = True                                  # a pitch change animates like the first setup
            att = self.measure_candidate(plot[0], plot[1], self.window_size())
            attempts.append(att)
            if att.get("skipped") or not att["accepted"]:
                return None
            chosen = tuple(att["px_per_plot"])                      # type: ignore[assignment]
        return None

    def fail_calibration(self, why: str, attempts: list[dict], experiment: bool, scale: tuple[float, float] | None = None) -> dict[str, Any]:
        """A calibration that found no confident reading. A full capture stops (exit 10, nothing captured). An experiment (--stops) records it
        as not stitchable, with the scale it did measure (or none), and continues: its frames are not stitched."""
        if not experiment:
            raise ShotStop(f"calibration: {why}; nothing was captured", EXIT_CALIBRATION)
        win_w, win_h = self.window_size()
        notes = [why, "this is an experiment (--stops): the result is recorded and the run continues; the frames are not stitchable unless the plot is square"]
        cal = {"px_per_plot_x": None if scale is None else round(scale[0], 3), "px_per_plot_y": None if scale is None else round(scale[1], 3),
               "offset_x": None, "offset_y": None, "offset_y_source": "not measured", "offset_x_source": "not measured", "square": False,
               "sanity_band_applied": False, "window": [win_w, win_h], "max_span": CALIB_SPAN, "attempts": attempts, "notes": notes, "stitchable": False}
        self.manifest["calibration"] = cal
        self.checkpoint()
        for n in notes:
            self.out("CALIBRATION " + n)
        return cal

    def calibrate(self, experiment: bool) -> dict[str, Any]:
        """Per run, never copied from a table: the scale in px per plot (a span-4 measurement at an interior textured plot, confidence at
        least 2, up to five candidates) and the centre offset (at a south-edge stop). The sanity bands stop the run before the capture."""
        cal = self.manifest.get("calibration")
        if cal:
            self.out(f"calibration: reused from the manifest ({cal['px_per_plot_x']} x {cal['px_per_plot_y']} px per plot)")
            self.bring_to_calibrated_zoom()
            return cal
        gw, gh = self.grid
        attempts: list[dict] = []
        chosen = None
        chosen_plot = (0, 0)
        for (x, y) in self.calibration_candidates():
            if self.manifest["params"].get("quick") and "resolved_zoom" not in self.manifest:
                state = self.search_zoom(x, y)
                if state == "skipped":
                    attempts.append({"plot": [x, y], "skipped": "black or flat view", "black_share": self.search_log[-1].get("black_share", 1.0), "accepted": False})
                    continue
                if state == "none":
                    return self.fail_calibration(f"the plots were not drawn sharp at any zoom from {QUICK_ZOOM} to {self.zoom_now} in {len(self.search_log)} probes "
                                                 "(the renderer shows a blurred, texture-free view when a plot is under about 60 px)", attempts, experiment)
            att = self.measure_candidate(x, y, self.window_size())
            attempts.append(att)
            if att.get("skipped"):
                self.out(f"calibration at plot ({x},{y}): skipped, {att['skipped']} ({att['black_share']} of it near black)")
                continue
            px, py = att["px_per_plot"]
            self.out(f"calibration at plot ({x},{y}): x {px:.2f} px/plot (span {att['spans'][0]}, confidence {att['shift_x']['confidence']}), "
                     f"y {py:.2f} px/plot (span {att['spans'][1]}, confidence {att['shift_y']['confidence']}) "
                     f"{'accepted' if att['accepted'] else 'rejected'}")
            if att["accepted"]:
                chosen, chosen_plot = (px, py), (x, y)
                break
        if chosen is None:
            return self.fail_calibration(f"no interior plot gave a confident scale in {len(attempts)} candidates (confidence at least "
                                         f"{CALIB_CONFIDENCE})", attempts, experiment)
        pitch_search = None
        if self.manifest["params"].get("quick"):
            found = self.search_pitch(chosen, chosen_plot, attempts)
            if found is None:
                return self.fail_calibration(f"no square pitch was found for zoom {self.zoom_now} in {QUICK_SEARCH_STEPS} steps "
                                             f"(searched {self.pitch_log})", attempts, experiment)
            chosen, pitch_search = found
            self.manifest["resolved_pitch"] = self.pitch_now
        ppx, ppy = chosen
        win_w, win_h = self.window_size()
        # the centre offset, at a south-edge stop (the looked-at plot is row 0, so the dark band below it starts half a plot lower)
        offset_y, source = None, "measured at a south-edge stop"
        supplied = self.manifest["params"].get("centre_offset_y")
        if supplied is not None:
            offset_y, source = float(supplied), "supplied with --centre-offset-y"
        else:
            self.look(gw // 2, 0)
            edge, readings = self.stable_south_edge()
            if edge is None and not readings:
                return self.fail_calibration("no dark band below the map's south edge was found in the frame at the south-edge stop, so the "
                                             "centre offset cannot be measured (give it with --centre-offset-y)", attempts, experiment,
                                             scale=(ppx, ppy))
            if edge is None:
                return self.fail_calibration(f"the south edge did not hold still at the south-edge stop (edge rows read {readings} one second apart, "
                                             f"never two within {EDGE_STABLE_PX} px of each other), so the centre offset cannot be trusted "
                                             "(give it with --centre-offset-y)", attempts, experiment, scale=(ppx, ppy))
            offset_y = round(edge - ppy / 2 - win_h // 2, 1)
        notes: list[str] = []
        square = abs(ppy / ppx - 1) <= SQUARE_TOLERANCE
        if not square:
            notes.append(f"the plot is not square: y over x is {ppy / ppx:.3f} (more than {SQUARE_TOLERANCE * 100:.0f} percent from 1)")
        in_sanity = (win_w, win_h) == SANITY_WINDOW and not is_override(self.manifest["params"])
        if in_sanity:
            for name, v in (("x", ppx), ("y", ppy)):
                if abs(v / SANITY_PX_PER_PLOT - 1) > SANITY_TOLERANCE:
                    notes.append(f"the scale in {name} is {v:.2f} px per plot, more than {SANITY_TOLERANCE * 100:.0f} percent from the expected "
                                 f"{SANITY_PX_PER_PLOT:.0f} at {win_w} x {win_h}")
        off_plots = -offset_y / ppy
        band = OFFSET_BAND_QUICK if self.manifest["params"].get("quick") else OFFSET_BAND_PLOTS
        if not band[0] <= off_plots <= band[1]:
            notes.append(f"the looked-at plot sits {off_plots:.2f} plots above the frame centre, outside {band[0]} to {band[1]}")
        if notes and experiment:
            notes.append("this is an experiment (--stops): the result is recorded and the run continues; the frames are not stitchable unless the plot is square")
        cal = {"px_per_plot_x": round(ppx, 3), "px_per_plot_y": round(ppy, 3), "offset_x": 0.0, "offset_y": offset_y,
               "offset_y_source": source, "offset_x_source": "assumed 0 (not measurable at a south edge)", "square": square,
               "sanity_band_applied": in_sanity, "window": [win_w, win_h], "max_span": CALIB_SPAN, "attempts": attempts, "notes": notes,
               "stitchable": square, "pitch": self.pitch_now}
        cal["zoom"] = self.zoom_now
        if self.manifest["params"].get("quick"):
            cal["zoom_search"] = self.search_log
        if pitch_search is not None:
            cal["pitch_search"] = pitch_search
        self.manifest["calibration"] = cal
        self.checkpoint()
        for n in notes:
            self.out("CALIBRATION " + n)
        if notes and not experiment:
            raise ShotStop("calibration is out of band: " + "; ".join(notes) + ". Nothing was captured", EXIT_CALIBRATION)
        self.out(f"calibration: {cal['px_per_plot_x']} x {cal['px_per_plot_y']} px per plot, centre offset y {offset_y} px ({source})")
        return cal

    def stable_south_edge(self) -> tuple[int | None, list[int]]:
        """The south edge's row at the stop that has just been looked at, read until two readings one second apart agree within ``EDGE_STABLE_PX``
        (at most ``EDGE_READS``). Live, 2026-12-09, 144 x 168 map: one run read the edge at row 957 (the looked-at plot 5 plots below the centre) where
        the same stop read 506 or 507 in every other run, at both pitches, and `isMoving()` had reported the camera still: the one frame
        taken after the settle was not trusted. Returns (edge, readings): the edge is None when no row was found at all (readings empty) or the
        readings never agreed."""
        readings: list[int] = []
        for n in range(EDGE_READS):
            w, h, rows = self.grab_plain()
            edge = find_south_edge(rows, w, h)
            if edge is None:
                if n == 0:
                    return None, []                                 # no dark band: nothing to wait for (the caller reports it)
                readings.append(-1)
            else:
                if readings and readings[-1] >= 0 and abs(edge - readings[-1]) <= EDGE_STABLE_PX:
                    return edge, readings + [edge]
                readings.append(edge)
            self.env.sleep(EDGE_READ_GAP)
        return None, readings

    # ---- the capture
    def refuse_orphans(self) -> None:
        """A frame file of this run's naming (`frame-X_Y.png`, `full-X_Y.png`) that the manifest does not list is an orphan: the earlier run was
        cut off between writing the file and recording it. It is never overwritten and never adopted unread: the resume stops, naming the files."""
        listed = {f["file"] for f in self.manifest.get("frames", [])} | {f["full_file"] for f in self.manifest.get("frames", []) if f.get("full_file")}
        orphans = sorted(q.name for q in self.run_dir.iterdir() if re.fullmatch(r"(frame|full)-\d{4}_\d{4}\.png", q.name) and q.name not in listed)
        if orphans:
            raise ShotStop("--resume: " + ", ".join(orphans) + f" in {self.run_dir} {'is a frame' if len(orphans) == 1 else 'are frames'} of this capture "
                           "that the manifest does not list (the earlier run was cut off between writing a frame and recording it). They are not "
                           "overwritten. Move or delete them by hand, then run --resume again: those stops are taken again. Nothing was changed", EXIT_USAGE)

    def adopt_or_prepare(self) -> list[dict]:
        """The frames already in the manifest that are still on disk with the recorded hash (a resume skips them)."""
        kept = []
        for f in self.manifest["frames"]:
            path = self.run_dir / f["file"]
            if not path.is_file():
                continue
            if sha256_bytes(path.read_bytes()) != f["sha256"]:
                raise ShotStop(f"--resume: {path.name} differs from the hash in the manifest; it is not overwritten (move it away by hand)", EXIT_USAGE)
            kept.append(f)
        return kept

    def capture_stops(self, stops: list[list[int]]) -> None:
        p = self.manifest["params"]
        fw, fh = self.window_size()
        crop = None if p["crop_fraction"] >= 1 else crop_box(fw, fh, p["crop_fraction"])
        frames = self.manifest["frames"] = self.adopt_or_prepare()
        done = {tuple(f["plot"]) for f in frames}
        todo = [tuple(s) for s in stops if tuple(s) not in done]
        self.out(f"{len(stops)} stops ({len(todo)} to take), run folder {self.run_dir}")
        t0 = self.env.clock()
        for i, (x, y) in enumerate(todo):
            self.guard_alive()
            flags: list[str] = []
            seen = self.look(x, y)
            if not seen["settled"]:
                flags.append("settle-timeout")
            elif not seen.get("zoom_reached", True):
                flags.append("zoom-differs")
                if self.resumed or p.get("quick"):                 # a quick run's zoom is the one the camera reached at calibration: a frame at another zoom does not stitch
                    raise ShotStop(f"{'--resume: ' if self.resumed else ''}at stop ({x},{y}) the camera shows zoom {seen.get('zoom')}, not the calibrated "
                                   f"{self.zoom_now}: this frame would not match the scale of the ones already taken. Nothing more is captured; restore "
                                   "runs, then check the zoom", EXIT_CALIBRATION)
            prev = frames[-1] if frames else None
            res = self.grab_checked((x, y), prev, crop)
            name = f"frame-{x:04d}_{y:04d}.png"
            self.publish(name, res["data"])
            rec: dict[str, Any] = {"plot": [x, y], "file": name, "sha256": res["sha256"], "size": res["size"],
                                   "crop": list(crop) if crop else None, "kind": res["info"]["kind"], "share": res["info"]["share"],
                                   "black_share": res["info"]["black_share"], "method": res["grab"].method, "time": iso_now()}
            if res["regrabbed"]:
                flags.append("regrabbed")
            if p["keep_uncropped"] and crop:
                full = f"full-{x:04d}_{y:04d}.png"
                fdata = encode_rgb(res["grab"].width, res["grab"].height, res["grab"].rows)
                self.publish(full, fdata)
                rec["full_file"], rec["full_sha256"] = full, sha256_bytes(fdata)
            rec["flags"] = flags
            frames.append(rec)
            self.checkpoint()
            per = (self.env.clock() - t0) / (i + 1)
            self.out(f"frame {i + 1}/{len(todo)} plot ({x},{y}) {res['info']['kind']}{' ' + ','.join(flags) if flags else ''}; "
                     f"{per:.1f} s per stop, about {per * (len(todo) - i - 1) / 60:.1f} min left")

    def publish(self, name: str, data: bytes) -> None:
        try:
            rc.publish_new(self.run_dir / name, data, "frame")
        except rc.CensusError as exc:
            raise ShotStop(str(exc), exc.code) from None

    # ---- restore
    def restore_steps(self) -> list[tuple[str, str, str]]:
        """(name, body, basis) in the order they run: interface, zoom/pitch/turn, orthographic off, look-at, fog back. Nothing for a state
        the run did not change."""
        orig, p = self.manifest.get("originals") or {}, self.manifest["params"]
        steps: list[tuple[str, str, str]] = []
        if p["interface"] == "hide" and "interface" in orig:
            steps.append(("interface", restore_interface_body(orig["interface"]["value"]), "exact"))
        cam = [orig.get(k, {}).get("value") for k in ("zoom", "pitch", "turn")]
        if any(v is not None for v in cam):
            steps.append(("camera", restore_camera_body(*cam), "exact after the settle"))
        if p["ortho"]:
            steps.append(("ortho", RESTORE_ORTHO_BODY, "assumed"))
        look = orig.get("look_at") or {}
        if look.get("plot"):
            steps.append(("look-at", restore_look_body(look["plot"][0], look["plot"][1], *self.grid), "assumed"))
        if p["fog_back"]:
            steps.append(("fog", "CyEngine().setFogOfWar(True)", "assumed"))
        if p.get("sight") and orig.get("debug_mode", {}).get("value") is False:
            steps.append(("sight", restore_sight_body(0), "exact"))
        if (orig.get("yields") or {}).get("value") is True:
            steps.append(("yields", restore_yields_body(1), "exact"))
        sl = self.manifest.get("sleep")
        if sl and sl.get("woken") not in ("yes", "gone", "not asleep") and (sl.get("status") == "pending" or sl.get("pushed") in ("sleep", "fortify")):
            steps.append(("sleep", restore_sleep_body(sl["unit_id"], sl["unit_type"]), "exact (activity read back)"))
            steps.append(("selection", RESTORE_SELECTION_BODY, "the game re-selects the unit; read back"))
        return steps

    def left_in_place(self) -> list[str]:
        p = self.manifest["params"]
        stuck = self.selection_stuck or bool(self.manifest.get("selection_stuck"))
        slept = self.manifest.get("sleep")
        if slept and slept.get("status") != "not pushed" and not stuck:
            out = ["the selection was cleared and the unit put to sleep (id %s); restore wakes it and selects it again (see the sleep and selection rows)"
                   % slept.get("unit_id")]
        else:
            out = ["the selection was cleared and is not restored" if not stuck
               else "the game re-selected its active unit by itself, so the selection is as it was (and the unit, its move-range box and, for a "
                    "settler or worker, the plot yields are in the frames)"]
        if p["reveal"]:
            out.append("the plots stay revealed (setRevealed on every plot)")
        if not p["fog_back"]:
            out.append("the fog of war stays off (no getter for the original; --fog-back sets it True)")
        return out

    def restore(self, single_request: bool = False) -> dict[str, Any]:
        """Put the changed state back. Each step is guarded on its own and a failure prints the manual fix. Never raises."""
        record: dict[str, Any] = {"time": iso_now(), "single_request": single_request, "steps": [], "left_in_place": self.left_in_place()}
        if not self.gone and self.touched:
            try:
                self.guard_alive()
            except GameGone:
                pass
        if self.gone:
            record["note"] = "the game process is gone: nothing was restored"
            self.out("the game process is gone: nothing was restored")
        elif not self.touched:
            record["note"] = "the run changed nothing, so nothing is restored"
        else:
            try:
                steps = self.restore_steps()
            except ShotStop as exc:
                steps = []
                record["note"] = f"no restore step could be built: {exc}"
            if single_request and steps:
                code = _tag("restore-all", "".join(_guard(n, b) for n, b, _ in steps))
                try:
                    out = self.send(code, write=True, what="restore (one best-effort request)", timeout=HANG_TIMEOUT, retry=False,
                                    no_budget=any(n in ("sight", "yields") for n, _b, _x in steps))
                    ok = set(re.findall(r"^step_ok=(\S+)$", out, re.M))
                except ShotStop as exc:
                    ok = set()
                    self.out(f"WARNING the best-effort restore request failed: {exc}")
                for name, _body, basis in steps:
                    record["steps"].append({"step": name, "basis": basis, "status": "sent, answered ok" if name in ok else "not confirmed"})
            else:
                names = [n for n, _b, _x in steps]
                camera_rec = None
                for name, body, basis in steps:
                    rec = self.restore_one(name, body, basis)
                    record["steps"].append(rec)
                    if name == "camera":
                        camera_rec = rec
                    if camera_rec is not None and name == ("ortho" if "ortho" in names else "camera"):
                        self.finish_camera(camera_rec)
        self.manifest.setdefault("restores", []).append(record)
        self.report_restore(record)
        try:
            self.checkpoint()
        except OSError as exc:
            self.out(f"WARNING the manifest could not be written: {exc}")
        return record

    def restore_one(self, name: str, body: str, basis: str) -> dict[str, Any]:
        rec: dict[str, Any] = {"step": name, "basis": basis, "status": "failed"}
        if self.gone:
            rec["status"] = "skipped (the game is gone)"
            return rec
        try:
            slow = name in FLAG_STEPS
            out = self.send(t_restore_step(name, body), write=True, what=f"restore {name}", timeout=30, retry=False, no_budget=slow)
        except GameGone:
            rec["status"] = "skipped (the game is gone)"
            return rec
        except ShotStop as exc:
            rec["error"] = str(exc)[:200]
            return rec
        reply = kv(out)
        if f"step_ok={name}" in out:
            rec["status"] = "restored"
            if name == "sight":
                rec["readback"] = reply.get("debug_now")
                if reply.get("debug_now") != "0":
                    rec["status"] = "sent, read-back differs"
            if name == "interface":
                want = (self.manifest.get("originals") or {}).get("interface", {}).get("value")
                rec["readback"] = reply.get("iface_now")
                if str(want) != reply.get("iface_now"):
                    rec["status"] = "sent, read-back differs"
            if name == "yields":
                rec["readback"] = reply.get("yield_now")
                if reply.get("yield_now") != "1":
                    rec["status"] = "sent, read-back differs"
            if name == "sleep":
                self.finish_sleep(rec, reply)
            if name == "selection":
                self.finish_selection(rec)
        if name in FLAG_STEPS:
            self.verify_flag(name, rec)
        return rec

    def finish_sleep(self, rec: dict[str, Any], reply: dict[str, str]) -> None:
        """The wake is judged by its read-back: the unit's activity is the game's awake value (or the unit was not asleep, or is gone)."""
        wake, sl = reply.get("wake"), self.manifest.get("sleep") or {}
        rec["readback"] = {"wake": wake, "activity": reply.get("activity_now")}
        if wake == "gone":
            rec["status"] = "skipped (the unit is no longer there)"
            sl["woken"] = "gone"
        elif wake == "skipped":
            rec["status"] = "skipped (the unit was no longer asleep: left as it is)"
            sl["woken"] = "not asleep"
        elif reply.get("activity_now") == reply.get("awake_const") and wake == "done":
            sl["woken"] = "yes"
        else:
            rec["status"] = "sent, read-back differs"
            sl["woken"] = "no"

    def finish_selection(self, rec: dict[str, Any]) -> None:
        """After the clear the game selects its ready unit again within a frame (live). Wait, read the head unit back; when it is not the woken
        unit, select it (a selection, not an order) and read again."""
        sl = self.manifest.get("sleep") or {}
        uid = str(sl.get("unit_id"))
        if sl.get("woken") == "gone":
            rec["status"] = "skipped (the unit is gone)"
            return
        try:
            self.env.sleep(SELECTION_SETTLE)
            back = kv(self.send(t_read_unit(sl["unit_id"]), write=False, what="read the selection back", retry=False))
            rec["readback"] = {"head": back.get("head_id"), "sel_len": back.get("sel_len")}
            if back.get("head_id") == uid:
                return
            self.send(t_restore_step("selection-fallback", restore_select_body(sl["unit_id"])), write=True, what="restore selection (select the unit)",
                      timeout=30, retry=False)
            self.env.sleep(SELECTION_SETTLE)
            back = kv(self.send(t_read_unit(sl["unit_id"]), write=False, what="read the selection back", retry=False))
            rec["readback"] = {"head": back.get("head_id"), "sel_len": back.get("sel_len"), "by": "selectUnit"}
            if back.get("head_id") != uid:
                rec["status"] = "sent, read-back differs"
        except GameGone:
            rec["status"] = "skipped (the game is gone)"
        except ShotStop as exc:
            rec["status"] = "sent, read-back not read"
            rec["error"] = str(exc)[:200]

    def verify_flag(self, name: str, rec: dict[str, Any]) -> None:
        """The debug-mode and yield steps are judged by a read of the game, not by the step's own answer: the step can toggle and still print
        `step_failed` (the in-game budget cuts the line after a slow toggle). Live, 2026-12-08: the sight step reported "failed" and a separate
        restore found the debug mode already off."""
        key, want = ("debug", "0") if name == "sight" else ("yield", "1")
        try:
            got = kv(self.send(t_read_flags(), write=False, what=f"read back {name}", retry=False)).get(key)
        except ShotStop:
            return                                           # the step's own answer stands
        if got is None:
            return
        rec["readback"] = got
        if got == want:
            if rec["status"] != "restored":
                rec["note"] = "the step's own answer was not ok, but the read-back is the original value"
            rec["status"] = "restored"
        elif rec["status"] == "restored":
            rec["status"] = "sent, read-back differs"

    def finish_camera(self, rec: dict[str, Any]) -> None:
        """Settle and read the restored zoom, pitch and turn back, and call the step "restored" only when they equal the originals. Run after
        the orthographic camera is off: live, `isMoving()` stays 1 for as long as ortho is on with the base pitch back at 0."""
        if rec["status"] != "restored":
            return
        rec.update(self.camera_readback())
        if rec.get("readback_equals_originals") is not True:
            rec["status"] = "sent, read-back differs" if "readback_equals_originals" in rec else "sent, read-back not read"

    def camera_readback(self) -> dict[str, Any]:
        """Wait for the restored zoom and pitch to settle, then read them back and compare with the originals."""
        orig = self.manifest.get("originals") or {}
        try:
            self.settle(False, orig.get("zoom", {}).get("value"))
            raw = kv(self.send(t_read_camera(), write=True, what="read the camera back", retry=False))
        except ShotStop as exc:
            return {"readback": f"not read ({exc})"[:120]}
        back = {}
        exact = True
        for k in ("zoom", "pitch", "turn"):
            if k in orig:
                try:
                    v = float(raw[k])
                except (KeyError, ValueError):
                    exact = False
                    continue
                back[k] = v
                if abs(v - orig[k]["value"]) > ZOOM_TOLERANCE:
                    exact = False
        return {"readback": back, "readback_equals_originals": exact}

    def report_restore(self, record: dict) -> None:
        if record.get("note"):
            self.out("restore: " + record["note"])
        for s in record["steps"]:
            extra = f" ({s['basis']})"
            self.out(f"restore {s['step']}: {s['status']}{extra}" + (f"; read-back {s['readback']}" if "readback" in s else ""))
            if s["status"].startswith(RESTORE_BAD):
                self.out(f"  MANUAL FIX for {s['step']}: " + MANUAL_FIX.get(s["step"], "set it back by hand in the game"))
        for line in record["left_in_place"]:
            self.out("left in place: " + line)


FLAG_STEPS = ("sight", "yields")    # the steps that toggle (slow, so sent with no in-game budget) and are verified by a read-back

RESTORE_BAD = ("failed", "not confirmed", "sent, read-back")   # a restore step whose result is not shown to be the original


MANUAL_FIX = {
    "interface": "press the interface hotkey in the game (or set the interface back to shown)",
    "camera": "zoom with the mouse wheel; pitch and turn return with the camera's reset (the original values are in the manifest)",
    "ortho": "the orthographic camera is toggled in the game's camera options (original assumed perspective)",
    "look-at": "centre the view on your own units by hand",
    "fog": "the fog of war is a game option; it was assumed to be on",
    "sight": "turn the game's debug mode off (it was off before the capture)",
    "sleep": "wake the unit by hand (select it and press the wake or Escape key; its id is in the manifest under `sleep`)",
    "selection": "click the unit to select it (the game normally selects it by itself)",
    "yields": "press the Yields button (Y) to show the plot yields again (they were on before the capture)",
}


# ------------------------------------------------------------------------------------------------ the live phases

def resolve_out_dir(args: argparse.Namespace, make: bool) -> pathlib.Path:
    """A relative --out-dir is under <output root>/map-shot/; an absolute one as given. Never inside a git work tree. With no --out-dir
    a new timestamped folder."""
    name = args.out_dir or f"run-{time.strftime('%Y%m%d-%H%M%S')}"
    try:
        path = rc.output_path(name, getattr(args, "work_dir", None), FOLDER, "rendered map capture")
    except rc.CensusError as exc:
        raise ShotStop(str(exc), exc.code) from None
    except config.ConfigError as exc:
        raise ShotStop(str(exc), EXIT_USAGE) from None
    if make:
        path.mkdir(parents=True, exist_ok=True)
    return path


def run_live(args: argparse.Namespace, env: Any, mode: str) -> int:
    """``mode``: ``capture`` (calibrate then capture), ``calibrate`` (selfcheck --live: calibrate, no capture)."""
    params = build_params(args)
    run_dir = resolve_out_dir(args, make=False)
    manifest_path = run_dir / MANIFEST_NAME
    resuming = bool(args.resume)
    if manifest_path.exists() and not resuming:
        raise ShotStop(f"{manifest_path} exists: pass --resume to continue that capture, or choose another --out-dir (an output folder is never reused)", EXIT_USAGE)
    if resuming and not manifest_path.exists():
        raise ShotStop(f"--resume: {manifest_path} does not exist", EXIT_USAGE)
    if mode == "calibrate" and resuming:
        raise ShotStop("selfcheck --live starts a new run folder (use `capture --resume` to continue one)", EXIT_USAGE)
    ident = env.go_ahead()                                  # exit 4, nothing sent
    run_dir.mkdir(parents=True, exist_ok=True)
    say(f"go-ahead holds: developer-launched game pid {ident['pid']}; evidence re-observed now")
    repl = env.make_repl() if hasattr(env, "make_repl") else env.repl
    env.repl = repl
    manifest = read_manifest(manifest_path) if resuming else None
    shot = Shot(env, args, run_dir, manifest or {"params": params}, say)
    shot.ident = ident
    shot.resumed = resuming
    fields = shot.gates()
    window = env.find_window()
    win_w, win_h = window[1]["width"], window[1]["height"]
    state = shot.read_state()
    shot.grid = state["grid"]
    shot.team = state["team"]
    safe = prompt_safe_fraction(win_h, params["crop_fraction"])
    if safe < params["crop_fraction"]:
        say(f"the kept crop {params['crop_fraction']} would include the end-turn prompt at the window's bottom (rows from {prompt_band_top(win_h)} of "
            f"{win_h}): it is trimmed to {safe:.3f} of the window")
        params["crop_fraction"] = safe
    if params["stops"] is not None:
        params["stops"] = parse_plot_list(params["stops"], shot.grid)
    fingerprint = fields.get("game_fp")
    if resuming:
        check_resume(shot.manifest, params, shot.grid, (win_w, win_h), fingerprint)
        shot.refuse_orphans()
        shot.manifest["attach"] = ident
        shot.manifest.setdefault("attach_history", []).append(ident)
    else:
        shot.manifest = {"schema": SCHEMA, "version": SCHEMA_VERSION, "tool": TOOL, "tool_version": TOOL_VERSION, "created": iso_now(),
                         "evidence": EVIDENCE, "acceptance": ACCEPTANCE, "params": params,
                         "experiment": experiment_record(params, args.label),
                         "map": {"w": state["grid"][0], "h": state["grid"][1], "wrap_x": state["wrap"][0], "wrap_y": state["wrap"][1],
                                 "mapscript": state["mapscript"]},
                         "game": {"game_epoch": fields.get("game_epoch"), "game_fp": fingerprint, "active_player": state["active"],
                                  "team": state["team"], "loader_header": ident.get("session_header")},
                         "window": {"id": window[0], "width": win_w, "height": win_h, "x": window[1].get("x"), "y": window[1].get("y")},
                         "attach": ident, "originals": None, "calibration": None, "stops": None, "frames": []}
    shot.checkpoint()
    shot.ensure_originals(state)
    # a grab before anything is changed: a failing capture stops here, with the game as it was
    if hasattr(env, "part"):
        env.part = run_dir / ".grab.part.png"
    pre = run_dir / "preflight.png"
    if not pre.exists():
        try:
            g = env.grab()
        except GrabError as exc:
            raise ShotStop(f"preflight capture failed: {exc}; nothing was changed", EXIT_CAPTURE) from None
        shot.publish("preflight.png", encode_rgb(g.width, g.height, g.rows))
        say(f"preflight capture ok via {g.method} {g.width}x{g.height}")
    experiment = shot.manifest["experiment"]["experiment"] and params["stops"] is not None
    failure = None
    started = env.clock()
    try:
        shot.apply_state()
        cal = shot.calibrate(experiment)
        if mode == "capture":
            shot.apply_sight()
            if params["stops"] is not None:
                stops = params["stops"]
            else:
                plan = plan_stops(shot.grid, (win_w, win_h), cal["px_per_plot_x"], cal["px_per_plot_y"], (cal["offset_x"], cal["offset_y"]),
                                  params["crop_fraction"])
                stops = plan["stops"]
            if len(stops) > args.max_stops:
                raise ShotStop(f"{len(stops)} stops exceed --max-stops {args.max_stops} (raise it on purpose)", EXIT_USAGE)
            if cal["px_per_plot_x"] is not None and cal["px_per_plot_y"] is not None:
                cw, chh = canvas_size(shot.grid, cal["px_per_plot_x"], cal["px_per_plot_y"])
                check_limits(cw, chh, args.max_pixels)
            shot.manifest["stops"] = stops
            shot.checkpoint()
            shot.capture_stops(stops)
    except GameGone:
        failure = "gone"
        raise
    except ConsoleHang:
        failure = "hang"
        raise
    finally:
        shot.restore(single_request=(failure == "hang"))
        shot.manifest["finished"] = iso_now()
        shot.manifest["elapsed_s"] = round(env.clock() - started, 1)
        try:
            shot.checkpoint()
        except OSError:
            pass
    report_live(shot, mode)
    return EXIT_OK


def report_live(shot: Shot, mode: str) -> None:
    m = shot.manifest
    cal = m.get("calibration") or {}
    say(f"calibration: {cal.get('px_per_plot_x')} x {cal.get('px_per_plot_y')} px per plot, centre offset y {cal.get('offset_y')}, "
        f"square {cal.get('square')}")
    if mode == "capture":
        frames = m["frames"]
        black = [f["plot"] for f in frames if f.get("kind") in ("near-black", "pure-black")]
        flagged = [(f["plot"], f["flags"]) for f in frames if f.get("flags")]
        say(f"{len(frames)} of {len(m['stops'] or [])} frames, {m.get('elapsed_s')} s, black frames {len(black)}: {black}; flagged {flagged}")
        say(f"manifest {shot.run_dir / MANIFEST_NAME}; next: `stitch --out-dir {shot.run_dir}` then judge the picture by eye ({ACCEPTANCE})")


def run_restore(args: argparse.Namespace, env: Any) -> int:
    run_dir = resolve_out_dir(args, make=False)
    manifest = read_manifest(run_dir / MANIFEST_NAME)
    if not manifest.get("originals"):
        raise ShotStop(f"{run_dir / MANIFEST_NAME} holds no originals: that run changed nothing, so there is nothing to restore", EXIT_USAGE)
    ident = env.go_ahead()
    repl = env.make_repl() if hasattr(env, "make_repl") else env.repl
    env.repl = repl
    shot = Shot(env, args, run_dir, manifest, say)
    shot.ident = ident
    shot.gates()
    state = shot.read_state()
    shot.grid = state["grid"]
    shot.touched = True
    if args.restore_plot:
        manifest["originals"]["look_at"] = {"plot": args.restore_plot, "source": "--restore-plot", "basis": "assumed (no usable getter)"}
    rec = shot.restore()
    bad = [s for s in rec["steps"] if s["status"].startswith(RESTORE_BAD)]
    return EXIT_REPL if bad else EXIT_OK


# ------------------------------------------------------------------------------------------------ the offline phases

def load_run(args: argparse.Namespace) -> tuple[dict, pathlib.Path]:
    if bool(args.out_dir) == bool(args.manifest):
        raise ShotStop("give exactly one of --out-dir and --manifest", EXIT_USAGE)
    if args.manifest:
        mpath = pathlib.Path(args.manifest)
    else:
        mpath = resolve_out_dir(args, make=False) / MANIFEST_NAME
    manifest = read_manifest(mpath)
    if not manifest.get("calibration") or not manifest.get("frames"):
        raise ShotStop(f"{mpath} has no calibration or no frames yet: capture first", EXIT_USAGE)
    if manifest["calibration"].get("px_per_plot_x") is None or manifest["calibration"].get("offset_y") is None:
        raise ShotStop(f"{mpath} has no usable calibration (an experiment's calibration found no confident scale or offset): its frames are not "
                       "stitched and have no seam report", EXIT_USAGE)
    return manifest, mpath.parent


def output_file(args_out: str | None, default: pathlib.Path, work_dir: str | None) -> pathlib.Path:
    try:
        return rc.output_path(args_out, work_dir, FOLDER, "rendered map capture") if args_out else rc.output_path(str(default), None, FOLDER, "rendered map capture")
    except rc.CensusError as exc:
        raise ShotStop(str(exc), exc.code) from None


def run_stitch(args: argparse.Namespace) -> int:
    manifest, folder = load_run(args)
    cal = manifest["calibration"]
    if not cal.get("stitchable", True):
        raise ShotStop("this run's calibration is not stitchable (the plot is not square: an experiment's frames are not stitched)", EXIT_USAGE)
    out = output_file(args.out, folder / "mosaic.png", args.work_dir)
    side = out.with_suffix(".json")
    prev_png = out.with_name(out.stem + "-preview.png")
    for p in (out, side, prev_png):
        if p.exists():
            raise ShotStop(f"{p} exists; a mosaic is never overwritten (name another --out)", EXIT_USAGE)
    plan = place_frames(manifest, fraction=args.crop_fraction)
    check_limits(plan["width"], plan["height"], args.max_pixels)
    for warn in gap_warnings(plan, manifest):
        say("WARNING " + warn)
    store = FrameStore(folder)
    say(f"stitching {len(manifest['frames'])} frames into {plan['width']}x{plan['height']} px ...")
    w, h, canvas = stitch_canvas(plan, store.load)
    dump_hash = None
    if args.map_dump:
        try:
            dump_hash = sha256_bytes(pathlib.Path(args.map_dump).read_bytes())
        except OSError as exc:
            raise ShotStop(f"--map-dump: {exc}", EXIT_IO) from None
    seams = None
    if not args.no_seams:
        seams = seam_report(plan, store, manifest, args.seam_row_step, args.split_y)
    factor = preview_factor(w, h, args.preview_long)
    try:
        if factor > 1:
            pw, ph, prow = downscale(w, h, canvas, factor)
            rc.publish_new(prev_png, encode_rgb(pw, ph, prow, map_png.ZLIB_LEVEL), "mosaic preview")
            say(f"preview {pw}x{ph} (box filter /{factor}) -> {prev_png}")
        rc.publish_new(out, lambda fh: fh.write(map_png.encode_png(w, h, canvas)), "mosaic")
        sidecar = sidecar_of(manifest, plan, w, h, factor, seams, dump_hash, out.name)
        rc.publish_new(side, (json.dumps(sidecar, indent=2, sort_keys=True) + "\n").encode(), "mosaic sidecar")
    except rc.CensusError as exc:
        raise ShotStop(str(exc), exc.code) from None
    say(f"mosaic {w}x{h} -> {out} ({out.stat().st_size / 1e6:.0f} MB); sidecar {side}")
    if seams and seams["worst"]:
        wst = seams["worst"]
        say(f"worst seam {wst['a']} / {wst['b']} ({wst['axis']}): mean absolute difference {wst['mad']}")
    say(f"{EVIDENCE} {ACCEPTANCE}")
    return EXIT_OK


def sidecar_of(manifest: dict, plan: dict, w: int, h: int, factor: int, seams: dict | None, dump_hash: str | None, name: str) -> dict:
    """What a mosaic is quoted with (deterministic: no time)."""
    frames = manifest["frames"]
    cal = manifest["calibration"]
    p = manifest["params"]
    return {"schema": "civ4-map-shot-sidecar", "version": 1, "tool": TOOL, "tool_version": TOOL_VERSION, "mosaic": name, "size": [w, h],
            "preview_factor": factor, "evidence": EVIDENCE, "acceptance": ACCEPTANCE, "game": manifest.get("game"), "map": manifest["map"],
            "zoom": manifest.get("resolved_zoom", p["zoom"]), "pitch": manifest.get("resolved_pitch", p["pitch"]), "quick": bool(p.get("quick")), "crop_fraction": p["crop_fraction"], "window": manifest["window"],
            "scale": [cal["px_per_plot_x"], cal["px_per_plot_y"]], "offset": [cal["offset_x"], cal["offset_y"]],
            "stops": [f["plot"] for f in frames], "frame_hashes": {f["file"]: f["sha256"] for f in frames},
            "black_frames": [{"plot": f["plot"], "kind": f["kind"]} for f in frames if f.get("kind") in ("near-black", "pure-black")],
            "seam_report": None if seams is None else {"worst": seams["worst"], "pairs": seams["pairs"][:20], "row_step": seams["row_step"],
                                                       **{k: v for k, v in seams.items() if k.startswith(("split", "worst_"))}},
            "map_dump_sha256": dump_hash, "experiment": manifest.get("experiment")}


def run_seams(args: argparse.Namespace) -> int:
    manifest, folder = load_run(args)
    plan = place_frames(manifest)
    report = seam_report(plan, FrameStore(folder), manifest, args.row_step, args.split_y)
    pairs = report["pairs"]
    say(f"{len(pairs)} neighbouring pairs, worst first (mean absolute difference over the predicted overlap, 0 to 255, row step {args.row_step}):")
    for r in pairs[:args.top]:
        say(f"  {r['a']} / {r['b']} {r['axis']}: overlap {r['overlap'][0]}x{r['overlap'][1]} px, mad {r['mad']}" + (f", plot row {r['plot_row']}" if "plot_row" in r else ""))
    if args.split_y is not None:
        say(f"worst below row {args.split_y}: {report['worst_below_split']}")
        say(f"worst at or above row {args.split_y}: {report['worst_at_or_above_split']}")
    if args.json:
        out = output_file(args.json, folder / "seams.json", args.work_dir)
        try:
            rc.publish_new(out, (json.dumps(report, indent=2) + "\n").encode(), "seam report")
        except rc.CensusError as exc:
            raise ShotStop(str(exc), exc.code) from None
        say(f"seam report -> {out}")
    return EXIT_OK


# ------------------------------------------------------------------------------------------------ the command line

def _plot_arg(text: str) -> list[int]:
    m = re.fullmatch(r"\s*(\d+)\s*,\s*(\d+)\s*", text)
    if not m:
        raise argparse.ArgumentTypeError(f"must look like 12,34: {text!r}")
    return [int(m.group(1)), int(m.group(2))]


def _live_options(sp: argparse.ArgumentParser) -> None:
    sp.add_argument("--run-dir", default=None, metavar="DIR", help="the run folder of a harness profile run (`civ4-test profile apply "
                                                                       "--run-dir`; this tool's own output folder is --out-dir): "
                                                                       "accepted only while the run lock holds that run's id, and only while the "
                                                                       "running game is the pid and start time the run's launch recorded in "
                                                                       "run-game.json (`restore` needs only that game): an alternative to "
                                                                       "--attach-record; give one of the two")
    sp.add_argument("--attach-record", default=None, help="the attach-record.json `civ4-test attach --work-dir DIR` wrote for the running "
                                                          "developer-launched game (default: the record under --work-dir whose game is the one running now; "
                                                          "without a go-ahead nothing is sent)")
    sp.add_argument("--out-dir", default=None, help="the output folder (relative: under <output root>/map-shot/; absolute as given; never inside "
                                                     "a git work tree; a new folder unless --resume)")
    sp.add_argument("--work-dir", default=None, help="the driver's output root")
    sp.add_argument("--debug-tools", default=None, help="civ4-debug-tools checkout (else CIV4DBG_REPO / local.ini)")
    sp.add_argument("--mod-root", default=None, help="installed mod folder (else CIV4_MOD_ROOT / local.ini)")
    sp.add_argument("--repl-timeout", type=float, default=30.0, help="seconds per console request (default 30)")
    sp.add_argument("--window-id", default=None, help="the game window's X id (default: found with xwininfo by title)")
    sp.add_argument("--expect-size", default=None, metavar="WxH", help="the window size to require")
    sp.add_argument("--capture-timeout", type=float, default=30.0, help="seconds per capture tool call (default 30)")
    sp.add_argument("--method", choices=("auto", "import", "xwd", "ffmpeg"), default="auto", help="capture method (default auto: the harness's order)")
    sp.add_argument("--restore-plot", type=_plot_arg, default=None, metavar="X,Y", help="plot to look at when restoring (default: the active "
                                                                                       "player's capital, else the first unit's plot)")
    sp.add_argument("--max-stops", type=int, default=MAX_STOPS, help=f"refuse more stops than this (default {MAX_STOPS})")
    sp.add_argument("--max-pixels", type=int, default=MAX_PIXELS, help=f"refuse a mosaic over this many pixels (default {MAX_PIXELS}); stitching needs about "
                                                                       "6 bytes of memory per pixel (a 168 x 372 map at 64 px per plot is 256 Mpx, about 1.5 GB)")
    g = sp.add_argument_group("the picture (defaults are CEF-005 items 38 to 40: zoom 0.487, pitch -48.2, the central 0.75 kept)")
    g.add_argument("--crop-fraction", type=float, default=CROP_FRACTION, help="share of the window kept around its centre (default 0.75)")
    g.add_argument("--settle", type=float, default=SETTLE_FLOOR, help="seconds waited after each look-at before polling (default 0.8)")
    g.add_argument("--centre-offset-y", type=float, default=None, help="the looked-at plot's centre relative to the frame centre, in px "
                                                                      "(negative = above); default: measured by calibration")
    g.add_argument("--quick", action="store_true", help=f"a fast, far-out capture for sampling map generators: the zoom is searched at calibration (from {QUICK_ZOOM}, closer until "
                                                        "the plots are drawn sharp, about 60 px per plot or more) and so is the square pitch, so the "
                                                        "result is about 64 px per plot on any map size and about a quarter of the default's stops; "
                                                        "takes no --zoom or --pitch")
    e = sp.add_argument_group("the diagnosis flags (MS3): each one is an experiment, recorded in the manifest")
    e.add_argument("--stops", default=None, metavar="X,Y;X,Y", help="take exactly these stops, not the planned ones. This makes the run an "
                                                                  "experiment: a calibration out of band (for example a --zoom/--pitch pair that is "
                                                                  "not square) is recorded as not stitchable and the run continues. Without --stops "
                                                                  "such a pair is refused (exit 10)")
    e.add_argument("--zoom", type=float, default=None, help=f"override the zoom ({DEFAULT_ZOOM}); without --stops accepted only when calibration reports a square plot "
                                                                       "(with --stops a non-square result is recorded as not stitchable)")
    e.add_argument("--pitch", type=float, default=None, help=f"override the base pitch ({DEFAULT_PITCH}); the same square-plot rule as --zoom; no interpolation from the zoom")
    e.add_argument("--keep-uncropped", action="store_true", help="also keep every full window frame (full-X_Y.png), not only the kept part")
    e.add_argument("--interface", choices=("show", "hide"), default="hide", help="hide the interface (default) or leave it shown")
    e.add_argument("--no-reveal", action="store_true", help="skip the reveal (setRevealed on every plot; the fog of war is still turned off)")
    e.add_argument("--no-sight", action="store_true", help="do not give the active team sight of the whole map (the default turns the game's debug "
                                                           "mode on for the capture so every plot is lit, and puts it back exactly at the end)")
    e.add_argument("--no-sleep", action="store_true", help="do not put the selected unit to sleep when the game keeps selecting it (the default does, "
                                                           "so the selected settler's plot yields are not drawn; the unit is woken again at the end, owner "
                                                           "approval 2026-12-09)")
    e.add_argument("--fog-back", action="store_true", help="at the end set the fog of war back on (the original is assumed True: no getter)")
    e.add_argument("--perspective", action="store_true", help="leave the orthographic camera off (needs --stops: a perspective view is not stitched)")
    e.add_argument("--label", default=None, help="a note recorded with the experiment")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="map_shot", description="The rendered whole-map capture (CEF-005 items 38 to 40).")
    sub = p.add_subparsers(dest="command", required=True)
    s = sub.add_parser("selfcheck", help="offline synthetic check (exit 0 = pass); with --live: gates, calibration and restore on the attached game")
    s.add_argument("--live", action="store_true", help="also run the live selfcheck (needs --attach-record); takes no capture")
    s.add_argument("--resume", action="store_true", help=argparse.SUPPRESS)
    _live_options(s)
    c = sub.add_parser("capture", help="gates, calibration, then the stops; checkpoints after every frame")
    c.add_argument("--resume", action="store_true", help="continue the run folder: frames already in its manifest are kept; changed parameters are refused")
    _live_options(c)
    r = sub.add_parser("restore", help="put back what a run changed, from the originals in its manifest")
    r.add_argument("--resume", action="store_true", help=argparse.SUPPRESS)
    _live_options(r)
    t = sub.add_parser("stitch", help="offline: the mosaic, its preview and its sidecar from a manifest")
    t.add_argument("--out-dir", default=None)
    t.add_argument("--manifest", default=None)
    t.add_argument("--work-dir", default=None)
    t.add_argument("--out", default=None, help="mosaic PNG (default: mosaic.png in the run folder; never overwritten)")
    t.add_argument("--crop-fraction", type=float, default=None, help="for frames stored whole: the share of the window kept (default: the manifest's)")
    t.add_argument("--preview-long", type=int, default=PREVIEW_LONG, help=f"the preview's long edge in px, box-filtered by an integer factor (default {PREVIEW_LONG}; 0 = none)")
    t.add_argument("--max-pixels", type=int, default=MAX_PIXELS, help=f"refuse a mosaic over this many pixels (default {MAX_PIXELS}); stitching needs about "
                                                                      "6 bytes of memory per pixel")
    t.add_argument("--map-dump", default=None, help="the map dump (spike mapdump) of the same game: its hash goes in the sidecar")
    t.add_argument("--no-seams", action="store_true", help="leave the seam report out of the sidecar")
    t.add_argument("--seam-row-step", type=int, default=4, help="rows compared per seam: every Nth (default 4)")
    t.add_argument("--split-y", type=int, default=None, help="report the worst seam below and at or above this plot row separately")
    q = sub.add_parser("seams", help="offline: the seam report (worst first)")
    q.add_argument("--out-dir", default=None)
    q.add_argument("--manifest", default=None)
    q.add_argument("--work-dir", default=None)
    q.add_argument("--row-step", type=int, default=4, help="rows compared per seam: every Nth (default 4)")
    q.add_argument("--top", type=int, default=15, help="pairs printed (default 15)")
    q.add_argument("--split-y", type=int, default=None, help="report the worst seam below and at or above this plot row separately")
    q.add_argument("--json", default=None, help="also write the report here (never overwritten)")
    return p


def main(argv: list[str] | None = None, env_factory: Callable[[argparse.Namespace], Any] | None = None) -> int:
    """Entry point for the driver. selfcheck 0/1, capture and restore as the exit codes above, stitch 0/1/2/5, seams 0/2. An argparse usage error exits 2."""
    args = build_parser().parse_args(argv)
    make_env = env_factory or RealEnv
    try:
        if args.command == "selfcheck":
            ok = run_selfcheck()
            if not ok:
                return EXIT_FAILED
            if args.live:
                args.resume = False
                return run_live(args, make_env(args), "calibrate")
            return EXIT_OK
        if args.command == "capture":
            return run_live(args, make_env(args), "capture")
        if args.command == "restore":
            return run_restore(args, make_env(args))
        if args.command == "stitch":
            return run_stitch(args)
        return run_seams(args)
    except ShotStop as exc:
        print(f"map_shot {args.command}: STOP: {exc}", file=sys.stderr)
        return exc.code
    except common.HarnessError as exc:
        print(f"map_shot {args.command}: STOP: {exc}", file=sys.stderr)
        return exc.code
    except config.ConfigError as exc:
        print(f"map_shot {args.command}: {exc}", file=sys.stderr)
        return EXIT_USAGE
    except KeyboardInterrupt:
        print("map_shot: interrupted (a live phase restored what it changed)", file=sys.stderr)
        return EXIT_INTERRUPTED
    except OSError as exc:
        print(f"map_shot {args.command}: a file operation failed: {exc}", file=sys.stderr)
        return EXIT_IO


if __name__ == "__main__":
    sys.exit(main())

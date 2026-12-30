"""Session driver: one command per phase of the saves session. It applies the phase's test profile in a profile run (CEF-007:
`civ4-test profile apply`, the manager installs it) and checks it is in place, launches the game through launch_hold.py (every gate
of that helper stays; the manager starts the game), then WATCHES the game through the AgentRepl console and the
loader log: it recognises each load the operator makes, flags a wrong save at once, runs the log checks, takes the captures
and runs the picture checks, and prints one line per step ("PASS ... NEXT: load X"). Everything goes to run/driver.log and
run/verdicts.md. When the game exits it restores the profile that was applied before (`civ4-test profile restore`).

Phases (the module is ON in A, B and D; OFF in C0 and C):
  A    make the 8 maps. A+ first (--multi: one launch, the probe's size switched through the console; unproven), else
       one launch per map through `civ4-test spike make-save` in the phase's run (the fallback).
  C0   stock control, no loader at all (an empty test profile): place markers on three maps, the overlay control.
  C    module off by not listing it in the profile (a module has no `enabled` key in a profile): the same saves, byte-for-byte 204-row comparison.
  B    module on: tall, wide, 204-row, 52k, five overlay pairs, the world view, the fill-log cap.
  D    test build (oracle, the test stage): the oracle re-run first, then the 52k timing.
  F    test build (the test stage) with the fill and texture trace, on ONE save (`--save NAME [--size WxH]`, or `--load-save FILE`): no
       operator action after the load. FIX-001 ledger row 15 is `civ4-test fix001 provoke` (the automation module's `fill-light` and
       `fill-rebuild`, the shade word read from the trace) and row 24 is `civ4-test spike device-reset` on both routes (a resolution
       change and an anti-aliasing change, there and back, anti-aliasing first, because a resolution change leaves the window behind the getter, the minimap compared before and after with a view derived from the before
       capture), each followed by a provoked fill whose texture state is read (`trace-tex`). The minimap is OFF by its DLL being absent
       (CEF-002, owner decision 2026-12-14): there is no OFF leg of this phase. The start popup (the Dawn of Man) is closed and the map revealed by
       the automation module's dismiss-popups and reveal-map commands, which device-reset stages itself before its before capture.

What can and cannot be driven (the Python API has no call that loads a named save or starts a game, so the operator clicks
every load and every new game; the driver watches and confirms) is in `guided/game.py`, with the watching, the verdicts
table and the lifecycle edges this driver shares with `latitude_session.py` (the `guided` package, harness/INDEX.md).

Usage:  python3 -I session_driver.py PHASE [--dry-run] [--multi] [--view-file run/view.json] [--only SAVE ...] [--save NAME --size WxH]
Exit:   0 every step passed, 1 a step failed, 3 something was not exercised, 4 refused before any change, 2 usage.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import pathlib
import re
import subprocess
import sys
import time
from collections.abc import Callable

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))  # python3 -I does not add the script folder: the harness folder, then this one
sys.path.insert(0, str(HERE))

import config  # noqa: E402

import compare_captures as cc  # noqa: E402
import launch_hold as lh  # noqa: E402
import own_game  # noqa: E402
import probe_size  # noqa: E402
import recovery  # noqa: E402
import session_checks as sc  # noqa: E402
import signal_hold  # noqa: E402
from guided import status as gstatus  # noqa: E402
from guided.game import DISPATCHER, FAIL, NOTEX, PASS, UNREAD, Env, Obs, RealEnv  # noqa: E402
from guided.lifecycle import DriverSignals, gated_uninstall, run_step  # noqa: E402
from guided.prompts import is_not_offered  # noqa: E402
from guided.report import EXIT_CLEANUP, EXIT_INTERRUPTED, Row, exit_for, result_lines, worst_status, write_verdicts  # noqa: E402
from guided.runner import Stop, own_game_now  # noqa: E402
from guided.watch import POLL, Watcher  # noqa: E402

RUN = config.saves_run_dir()
LOG = RUN / "driver.log"
VERDICTS = RUN / "verdicts.md"
VIEW_FILE = RUN / "view.json"
CAPTURES = config.captures_dir()
# The test build's manifest (written by `make build TEST_BUILD=1`): the one place the expected sha256 is read from. A run
# may pin the build it intends with --expect-sha, so no digest is kept in this file.
T_MANIFEST = config.engine_fixes_root() / "stage" / "test" / "MANIFEST.sha256"   # `make stage-test` writes it
MIN_PX_PER_PLOT = 0.25         # below this the overlay check cannot judge a marker: NOT EXERCISED
SMALL_SCALE_PX_PER_PLOT = 1.5  # below this a failed default run is repeated with a one-pixel blob minimum
OVERLAY_TOOL = config.engine_fixes_root() / "tools" / "check-overlay-alignment.py"
RECORDS = RUN / "spike-saves"   # the records multi_maps.py writes for each saved map
MARKER_LISTS = config.spike_saves_dir()   # where `civ4-test spike place-markers` writes the lists by default
PROBE_VARIANT = config.saves_run_dir().parent / "probe" / "SizeProbe.py"   # make_landfull_probe.py writes it here
# ------------------------------------------------------------------------------------------------ steps

@dataclasses.dataclass(frozen=True)
class Step:
    id: str
    save: str
    size: tuple[int, int] | None = None
    role: str = "plain"                   # plain | empty | baseline | markers | menu | act (an action in the game now up, no load) | auto (the harness's own tool acts: no operator)
    base: str | None = None               # the marker base name (empty / baseline / markers)
    probe: str | None = None              # stock | landfull | None (not ours)
    checks: tuple[str, ...] = ()          # a trailing "?" makes "not exercised" an information, not a flag
    captures: tuple[str, ...] = ()
    actions: tuple[str, ...] = ()
    operator_asks: tuple[tuple[str, str], ...] = ()   # (verdict key, question)
    gate: bool = False                    # a FAIL here stops the phase
    reload: bool = False                  # the same save again: the log's create counter tells the load
    min_wait: float = 8.0
    max_wait: float = 20.0
    ask: str = ""                         # the operator's instruction when it is not just "load <save>"
    note: str = ""                        # a line added to the step's row (why the step is here, what an earlier answer lacked)
    prep: tuple[str, ...] = ()            # actions run BEFORE the pictures (a reveal, so the minimap image has content)
    ack: str = ""                         # act steps: the game cannot show that the action is done; the operator answers this prompt on the terminal
    skip_if_passed: str = ""              # act steps: not run when the step of this id passed (a fallback trigger)
    detail: tuple[str, ...] = ()          # act steps: the exact settings, one indented line each in the OPERATOR block


def _size(name: str) -> tuple[int, int]:
    m = re.search(r"(\d+)x(\d+)", name)
    assert m, name
    return int(m.group(1)), int(m.group(2))


def route_checks(w: int, h: int) -> tuple[str, ...]:
    """A grid of 208 rows or more MUST be taken over (the stock game cannot draw it); smaller ones are reported."""
    return ("route-direct", "textures", "no-warn") if h >= 208 else ("route-report", "textures?", "no-warn")


def marker_trio(base: str, w: int, h: int, pic: str, checks_on: bool, overlay: bool, extra_checks=()) -> list[Step]:
    """empty save (place-markers), then the baseline and markers loads with their pictures and the overlay check."""
    chk = route_checks(w, h) if checks_on else ()
    return [
        Step(f"{pic}-empty", base, (w, h), "empty", base, "landfull", chk, actions=("place",)),
        Step(f"{pic}-baseline", f"{base}-baseline", (w, h), "baseline", base, "landfull", chk + tuple(extra_checks),
             captures=(f"{pic}-{w}x{h}-baseline",), prep=("reveal",)),
        Step(f"{pic}-markers", f"{base}-markers", (w, h), "markers", base, "landfull", chk + tuple(extra_checks),
             captures=(f"{pic}-{w}x{h}-markers",), actions=(f"overlay:{pic}-{w}x{h}",) if overlay else (), gate=overlay and pic == "c0",   # only the C0 132x88 control gates
             prep=("reveal",)),
    ]


# Phase F. Rows 15 and 24 are driven by the harness's own tools, never by the operator (owner decisions of 2026-12-14: the direct fill is
# the automation module's commands, the device reset is the console's setResolution / setAntiAliasing there and back; no debug menu, no
# cheat code, no Alt+Tab, no Options menu). An `auto` step runs `civ4-test` commands against the run's game and judges their exit codes.
PROVOKE_EXIT = {0: "pass", 3: "not-exercised", 4: "not-exercised"}   # fix001 provoke: 3 no direct fill logged, 4 refused (nothing staged)
RESET_EXIT = {0: "pass", 4: "not-exercised"}                          # spike device-reset: 4 refused or the screen not ready (nothing changed)


def phase_f_steps(save: str, size: tuple[int, int] | None, autoload: bool = False) -> list[Step]:
    """Rows 15 and 24 on the one save. An `auto` step runs its actions (`provoke:light|rebuild`, `reset:resolution|antialiasing`) against the
    run's own game and then the log checks over the lines written since it began; nothing in it asks the operator anything."""
    read = ("trace-direct", "trace-shade", "trace-tex", "no-warn")
    head = [
        Step("f-menu", "(main menu)", None, "menu", checks=("init",), min_wait=0, max_wait=60, ask="wait at the main menu"),
        Step("f-load", save, size, "plain", checks=(*(route_checks(*size) if size else ("route-report",)), "trace-shade"), min_wait=5,
             actions=("shot:f-loaded",),
             note="the load's own fills: every create fill carries shade 0x00000000 (row 15, the create path); with a grid of 208 rows or "
                  "more the module must take over, so that row 24 tests the module's own texture"),
    ]
    if autoload:   # the launch loads the save by itself (/FXSLOAD): there is no main menu to wait at and nothing to click
        head = [dataclasses.replace(head[1], ask=f"the game loads {save} by itself (/FXSLOAD): do nothing until the next block")]
    return head + [
        Step("f-r15-light", save, None, "auto", actions=("provoke:light",), note="row 15: the direct light rebuild (`fill-light`)"),
        Step("f-r15-rebuild", save, None, "auto", actions=("provoke:rebuild",), note="row 15: the direct full rebuild (`fill-rebuild`)"),
        Step("f-r24-antialiasing", save, None, "auto", actions=("reset:antialiasing",),
             note="row 24, first: a device reset by an anti-aliasing change there and back (the window keeps its size, so the picture compare is "
                  "this route's); the window is checked and the minimap compared"),
        Step("f-r24-antialiasing-read", save, None, "auto", actions=("provoke:light",), checks=read,
             note="row 24: the texture state read at the fill's entry, after the anti-aliasing reset"),
        Step("f-r24-resolution", save, None, "auto", actions=("reset:resolution",),
             note="row 24, last: a device reset by a resolution change there and back. The window follows only the previous change (run 5), so "
                  "this route can leave the window behind the getter until the game is restarted: nothing runs after it that needs the window"),
        Step("f-r24-resolution-read", save, None, "auto", actions=("provoke:light",), checks=read,
             note="row 24: the texture state read at the fill's entry, after the resolution reset"),
    ]


def phase_steps(phase: str, save: str | None = None, size: tuple[int, int] | None = None, autoload: bool = False) -> list[Step]:
    steps: list[Step] = []
    if phase == "F":
        if not save:
            raise ValueError("phase F loads one save: pass --save NAME (the operator loads it) or --load-save FILE (the launch loads it)")
        return phase_f_steps(save, size, autoload)
    if phase == "C0":
        steps += marker_trio("civml-mk-132x88", 132, 88, "c0", False, True)
        steps += [Step("c0-256-empty", "civml-mk-256x204", (256, 204), "empty", "civml-mk-256x204", "landfull",
                       actions=("place",)),
                  Step("c0-256-baseline", "civml-mk-256x204-baseline", (256, 204), "baseline", "civml-mk-256x204",
                       "landfull", captures=("c0-256x204-baseline",), prep=("reveal",),
                       operator_asks=(("stock-52k-look", "What does stock show at 52k wide: whole grid and clean? (clean / corrupted / unsure)"),)),
                  Step("c0-400-empty", "civml-mk-400x128", (400, 128), "empty", "civml-mk-400x128", "landfull",
                       actions=("place",)),
                  Step("c0-400-markers", "civml-mk-400x128-markers", (400, 128), "markers", "civml-mk-400x128",
                       "landfull"),
                  Step("c0-204", "civml-spike-204rows-128x204", (128, 204), "plain", captures=("stock-204",),
                       actions=("comm",),
                       ask="load it, then show the whole-grid minimap (the view the module runs will use)")]
    elif phase == "C":
        steps += [Step("c-menu", "(main menu)", None, "menu", checks=("disabled",), min_wait=0, max_wait=60,
                       ask="wait at the main menu")]
        steps += marker_trio("civml-mk-132x88", 132, 88, "c", False, True)[1:]
        steps += [Step("c-204", "civml-spike-204rows-128x204", (128, 204), "plain", checks=("stock-path", "no-warn"),
                       captures=("off-204",), actions=("compare:stock-204:off-204",),
                       operator_asks=(("same-view", "Same zoom and same world-view toggle as the stock picture? (yes / no)"),)),
                  Step("c-256", "civml-mk-256x204-baseline", (256, 204), "baseline", "civml-mk-256x204", "landfull",
                       checks=("stock-path", "no-warn"), captures=("off-256x204-baseline",), prep=("reveal",),
                       operator_asks=(("stock-52k-look", "What does stock show at 52k wide (the map is revealed): whole grid and "
                                    "clean? (clean / corrupted / unsure)"),),
                       note="stock 52k look verdict for b2c3a60a. The C0 answer was 'unsure' because of fog: the "
                            "c0-256x204-baseline capture was a fully black minimap (no reveal), so it is not evidence and is "
                            "no longer compared against")]
    elif phase == "B":
        steps += [Step("b-menu", "(main menu)", None, "menu", checks=("init",), min_wait=0, max_wait=60,
                       ask="wait at the main menu")]
        # The release log keeps the first four fills only: the 52k pair comes first so that its fills (1 and 2 on Steam, which
        # logs one create per big load) are the ones the cap still logs. Every step after the cap line has no path check.
        steps += [Step("b-52k-1", "civml-spike-52k", (256, 204), "plain",
                       checks=("route-direct", "fill-first", "textures", "no-warn"), actions=("rss",)),
                  Step("b-52k-2", "civml-spike-52k", (256, 204), "plain",
                       checks=("route-direct", "fill-again", "textures", "no-warn"), actions=("rss",), reload=True)]
        for base, w, h in (("civml-mk-232x224", 232, 224), ("civml-mk-128x400", 128, 400)):
            steps += marker_trio(base, w, h, "b", True, True)
        for base, w, h in (("civml-mk-132x88", 132, 88), ("civml-mk-256x204", 256, 204), ("civml-mk-400x128", 400, 128)):
            chk = route_checks(w, h)
            steps += [Step(f"b-{w}-baseline", f"{base}-baseline", (w, h), "baseline", base, "landfull", chk,
                           captures=(f"b-{w}x{h}-baseline",), prep=("reveal",)),
                      Step(f"b-{w}-markers", f"{base}-markers", (w, h), "markers", base, "landfull", chk,
                           captures=(f"b-{w}x{h}-markers",), actions=(f"overlay:b-{w}x{h}",), prep=("reveal",))]
        for save in ("civml-mk-256x204-markers", "civml-mk-232x224-markers"):
            w, h = _size(save)
            steps.append(Step(f"b-world-{w}", save, (w, h), "markers", save[:-8], "landfull",
                              captures=(f"b-world-{w}x{h}",), reload=True, prep=("reveal",),
                              operator_asks=(("world-view", "Switch the minimap to the world view. Lit terrain like stock? "
                                           "(yes / no / unsure)"),),
                              ask=f"load {save} again, switch the minimap to the world view"))
        for save, probe in (("civml-tall-232x208", "stock"), ("civml-tall-128x300", "stock"),
                            ("civml-tall-128x400", "stock"), ("civml-spike-wide-232x204", None)):
            w, h = _size(save)
            steps.append(Step(f"b-{save}", save, (w, h), "plain", probe=probe,
                              checks=route_checks(w, h), prep=("reveal",),
                              operator_asks=(("renders", "Renders cleanly, whole grid, true aspect, orientation as expected? "
                                           "(yes / no: say what)"),)))
        steps.append(Step("b-204", "civml-spike-204rows-128x204", (128, 204), "plain",
                          checks=("stock-path", "no-warn"), captures=("on-204",),
                          actions=("compare:stock-204:on-204",),
                          operator_asks=(("same-view", "Same zoom and same world-view toggle as the stock picture? (yes / no)"),)))
        steps += [Step("b-cap", "(any more saves until five fills)", None, "menu", checks=("cap",), min_wait=0, max_wait=1,
                       ask="no load needed if five fills already happened; otherwise load any save again until the driver "
                           "says the cap line is there")]
    elif phase == "D":
        steps += [Step("d-oracle", "civml-spike-208x128-terrain", (208, 128), "plain", checks=("oracle", "timing-first", "no-warn"),
                       min_wait=20, max_wait=120),
                  Step("d-52k-1", "civml-spike-52k", (256, 204), "plain", checks=("timing-first", "timing", "textures"),
                       actions=("rss",)),
                  Step("d-52k-2", "civml-spike-52k", (256, 204), "plain", checks=("timing-again", "timing"),
                       actions=("rss",), reload=True),
                  Step("d-52k-3", "civml-spike-52k", (256, 204), "plain", checks=("timing-again", "timing"),
                       actions=("rss", "reveal"), reload=True,
                       ask="load it a third time and leave it up; the driver then reveals the map in memory by itself "
                           "(write mode, never saved, no question) and watches the log for per-update fills")]
    else:
        raise ValueError(f"unknown phase {phase!r}")
    return steps


# ------------------------------------------------------------------------------------------------ log checks

@dataclasses.dataclass
class Ctx:
    step: Step
    delta: str      # the log since the previous step finished
    full: str       # the whole log of this launch


def _creates(text: str) -> list[dict[str, str]]:
    return [dict(re.findall(r"(\w+)=(\S+)", ln)) for ln in text.splitlines() if "create takes over" in ln]


WARN_RE = re.compile(r"level=(warn|error)|^seq=\d+ \S+ \S+ (WARN|ERROR) ")


def check_no_warn(c: Ctx) -> tuple[int, str]:
    bad = [ln for ln in c.delta.splitlines() if WARN_RE.search(ln)]
    return (FAIL, f"{len(bad)} warn/error line(s): {bad[0][:180]}") if bad else (PASS, "no warn or error line")


def check_route_direct(c: Ctx) -> tuple[int, str]:
    got = _creates(c.delta)
    if not got:
        return NOTEX, "no `create takes over` line yet"
    w, h = c.step.size or (0, 0)
    for g in got:
        if g.get("grid") != f"{w}x{h}":
            return FAIL, f"create line for grid {g.get('grid')}, expected {w}x{h}"
        if g.get("route") != "direct":
            return FAIL, f"route={g.get('route')}, expected direct"
    return PASS, f"create takes over grid={w}x{h} route=direct (n={got[-1].get('n')})"


def check_route_report(c: Ctx) -> tuple[int, str]:
    got = _creates(c.delta)
    if not got:
        return PASS, "stock path (no create line)"
    w, h = c.step.size or (0, 0)
    bad = [g for g in got if g.get("grid") != f"{w}x{h}"] if c.step.size else []   # no planned size: the line is reported, not compared
    if bad:
        return FAIL, f"create line for grid {bad[0].get('grid')}, expected {w}x{h}"
    return PASS, f"module took over: route={got[-1].get('route')} texture={got[-1].get('texture')}"


def check_stock_path(c: Ctx) -> tuple[int, str]:
    got = _creates(c.delta)
    return (FAIL, f"a `create takes over` line appeared: {got[0].get('grid')}") if got else (PASS, "no takeover (stock path)")


def check_init(c: Ctx) -> tuple[int, str]:
    if "optional=6/6" not in c.full or "code-ready" not in c.full:
        return NOTEX, "no `code-ready ... verified optional=6/6` line yet"
    if any(WARN_RE.search(ln) for ln in c.full.splitlines()):
        return FAIL, "a warn or error line is already in the log"
    return PASS, "code-ready, optional=6/6, no warn"


FIRST_PATH, AGAIN_PATHS = ("rendered",), ("copied", "partial")


def _paths(text: str, source: str) -> list[str]:
    """The fill paths in `text`: from `fill drawn path=` (the release log: the first four fills of the process only) or from
    `CIV4CEF-TEST-FILL n= path=` (the test build: the first 64)."""
    if source == "fill":
        return re.findall(r"fill drawn path=(\w+)", text)
    return re.findall(r"CIV4CEF-TEST-FILL n=\d+ path=(\w+)", text)


def _fill(source: str, want: tuple[str, ...], label: str) -> Callable[[Ctx], tuple[int, str]]:
    """The first load of a size draws `rendered`; an unchanged reload is `copied` or `partial` (both seen in real logs)."""
    def run(c: Ctx) -> tuple[int, str]:
        # Only what follows this load's own (last) create line counts: a stray fill line of the previous load that landed
        # late sits before it and must not be borrowed (L2).
        marks = [m.end() for m in re.finditer(r"create takes over[^\n]*\n?", c.delta)]
        if not marks:
            return NOTEX, f"no create line for this load yet, so no {label} line can be attributed to it"
        got = _paths(c.delta[marks[-1]:], source)
        if not got:
            return NOTEX, f"no {label} line after this load's create line yet"
        if any(g in want for g in got):
            return PASS, f"{label}: path={'/'.join(got)}"
        return NOTEX, f"{label} shows path={'/'.join(got)}, expected one of {'/'.join(want)}"
    return run


def check_timing(c: Ctx) -> tuple[int, str]:
    rows = sc.timing_rows(c.delta)
    if not rows:
        return NOTEX, "no CIV4CEF-TEST-FILL line"
    return PASS, "; ".join(f"n={r['n']} path={r['path']} us={r['us']}" for r in rows)


CHECKS: dict[str, Callable[[Ctx], tuple[int, str]]] = {
    "trace-shade": lambda c: sc.trace_shade_check(c.delta), "trace-direct": lambda c: sc.trace_direct_check(c.delta),
    "trace-tex": lambda c: sc.trace_tex_check(c.delta),
    "no-warn": check_no_warn, "route-direct": check_route_direct, "route-report": check_route_report,
    "stock-path": check_stock_path, "init": check_init,
    "fill-first": _fill("fill", FIRST_PATH, "fill drawn"), "fill-again": _fill("fill", AGAIN_PATHS, "fill drawn"),
    "timing-first": _fill("test", FIRST_PATH, "CIV4CEF-TEST-FILL"), "timing-again": _fill("test", AGAIN_PATHS, "CIV4CEF-TEST-FILL"),
    "timing": check_timing,
    "disabled": lambda c: (NOTEX, "no loader config line in the log yet") if "config: found=" not in c.full
    else sc.disabled_check(c.full), "textures": lambda c: sc.texture_check(c.delta),
    "oracle": lambda c: sc.oracle_check(c.full), "cap": lambda c: sc.cap_check(c.full),
}


def run_checks(env: Env, step: Step, delta_from: Callable[[], str]) -> list[tuple[str, int, str]]:
    """Run the step's log checks, polling until all pass and `min_wait` has gone by, or `max_wait`."""
    t0 = env.now()
    while True:
        full = env.log_text()
        c = Ctx(step, delta_from(), full)
        out = []
        for name in step.checks:
            optional = name.endswith("?")
            rc, msg = CHECKS[name.rstrip("?")](c)
            if optional and rc == NOTEX:
                rc, msg = PASS, msg + " (not applicable here)"
            out.append((name.rstrip("?"), rc, msg))
        waited = env.now() - t0
        failed = any(rc in (FAIL, UNREAD) for _n, rc, _m in out)
        done = all(rc == PASS for _n, rc, _m in out) and waited >= step.min_wait
        if failed or done or waited >= step.max_wait:
            return out
        env.sleep(POLL)


# ------------------------------------------------------------------------------------------------ the engine

class View:
    """The search area and background colour read once from a calibration picture (run/view.json). An optional `reference`
    names that in-game picture (a PNG, a bare file name is looked up in the captures folder): the ring of panel frame around the search area is read from it, and a later frame
    counts as in-game only when it shows the same ring (a loading screen does not)."""

    def __init__(self, search: tuple[int, int, int, int], background: tuple[int, int, int], reference: str | None = None,
                 panel: tuple[int, int, int, int] | None = None):
        self.search, self.background, self.reference = search, background, reference
        self.panel = panel           # the whole minimap panel interior: the image lies inside it and may fill it
        self._ring: list | None = None

    @property
    def panel_rect(self) -> tuple[int, int, int, int]:
        """The area the overlay measures the image in: the panel when view.json names one, else the search area. It must hold
        the whole image: the search area is kept a few pixels inside the panel for the in-game test, which would clip it."""
        return self.panel or self.search

    @classmethod
    def load(cls, path: pathlib.Path) -> "View":
        d = json.loads(path.read_text())
        if len(d["search"]) != 4 or len(d["background"]) != 3:
            raise ValueError("view.json wants search [x,y,w,h] and background [r,g,b]")
        ref = d.get("reference")
        panel = d.get("panel")
        if panel is not None and len(panel) != 4:
            raise ValueError("view.json panel wants [x,y,w,h]")
        return cls(tuple(d["search"]), tuple(d["background"]), str(ref) if ref else None,  # type: ignore[arg-type]
                   tuple(panel) if panel else None)  # type: ignore[arg-type]

    def ring(self) -> list:
        if self._ring is None:
            self._ring = []
            if self.reference:
                try:
                    ref = pathlib.Path(self.reference)
                    pic = cc.s.read_png((ref if ref.is_absolute() else CAPTURES / ref).read_bytes())   # a relative one is in the captures folder
                    self._ring = cc.ring_samples(pic, self.search)
                except (OSError, ValueError, cc.s.CaptureProblem):
                    self._ring = []
        return self._ring

    def ring_score(self, pic) -> "float | None":
        """The fraction of the reference panel frame this picture shows (None: there is no reference)."""
        ring = self.ring()
        return cc.ring_match(pic, ring) if ring else None

    def in_game(self, pic) -> bool:
        """An in-game frame: it shows the reference panel frame (when there is a reference), or else a search area that is
        mostly the background colour. Anything else (a loading screen, a menu) is not."""
        ring = self.ring()
        if ring:
            return cc.ring_match(pic, ring) >= 0.85
        return cc.background_fraction(pic, self.search, self.background) >= 0.5


_DEFAULT = object()


class Driver(Watcher):
    """The saves session's engine: the shared `Watcher` (say, log, pause, load recognition, console self-test) plus what is
    FIX-001's own: the identity of each save, the marker plots, the pictures and the overlay checks."""

    def __init__(self, env: Env, phase: str, steps: list[Step], cap_dir: pathlib.Path = CAPTURES,
                 view: View | None = None, view_file: pathlib.Path | None = None, only: set[str] | None = None, verdicts: "pathlib.Path | None | object" = _DEFAULT,
                 log_path: "pathlib.Path | None | object" = _DEFAULT, signals: "DriverSignals | None" = None,
                 earlier: "list[Row] | None" = None, run_dir: "pathlib.Path | str | None" = None):
        # read the module's paths at call time, so a test (or a caller) that moves VERDICTS and LOG is honoured
        super().__init__(env, LOG if log_path is _DEFAULT else log_path, signals)  # type: ignore[arg-type]
        self.phase, self.steps = phase, steps
        self.run_dir = run_dir           # the profile run whose game the `provoke:` and `reset:` actions name
        self.not_own: Stop | None = None   # another game was up when the operator was to exit the run's
        self.earlier = list(earlier or [])
        self.cap_dir, self.view, self.view_file, self.only = cap_dir, view, view_file, only
        self.verdicts = VERDICTS if verdicts is _DEFAULT else verdicts
        self.rows: list[Row] = list(self.earlier)   # steps done in an earlier run (--from) come first
        self.units0: dict[str, int] = {}
        self.rss: dict[str, int] = {}
        self.base_units: dict[str, int] = {}
        self.marker_plots: dict[str, list[tuple[int, int]]] = {}

    def get_view(self, wait: bool, pic: "pathlib.Path | None" = None) -> "View | None":
        """The view calibration (run/view.json). With `wait` the driver tells whoever reads pictures what to write, and
        polls for the file: the first overlay check of C0 needs it and nothing can know it before a picture exists."""
        if self.view is None and self.view_file is not None:
            announced = False
            for _ in range(720 if wait else 1):
                if self.view_file.is_file():
                    self.view = View.load(self.view_file)
                    break
                if not wait:
                    break
                if not announced:
                    shown = pic if pic is not None else f"{self.cap_dir}/*-baseline.png"
                    self.say(f"VIEW NEEDED: read {shown} (it must show the game, not a loading screen) and write {self.view_file} as "
                             '{"search": [x, y, w, h], "background": [r, g, b], "reference": "<that picture>", "panel": [x, y, w, h]} '
                             '(panel: the whole minimap panel interior, the image may fill it); the driver waits '
                             "for it (the operator may leave the game as it is)")
                    announced = True
                self.env.sleep(5)
        return self.view

    # ---- load recognition
    def signature(self, o: Obs) -> tuple:
        return (o.w, o.h, o.turn, o.units, o.top, o.marked, len(_creates(self.sync_log())))

    def plots_for(self, step: "Step | None") -> list[tuple[int, int]] | None:
        """The marker plots of a marker step (read from the list place-markers wrote), so every load is checked by what is ON
        those plots, with no reference save needed."""
        if step is None or step.role not in ("baseline", "markers") or not step.base:
            return None
        if step.base not in self.marker_plots:
            lst = MARKER_LISTS / f"{step.base}-markers.txt"
            plots: list[tuple[int, int]] = []
            if lst.is_file():
                for ln in lst.read_text().splitlines():
                    parts = ln.split("#")[0].split()
                    if len(parts) == 4 and parts[0] == "marker":
                        plots.append((int(parts[2]), int(parts[3])))
            self.marker_plots[step.base] = plots
        return self.marker_plots[step.base] or None

    def identity_problem(self, step: Step, o: Obs) -> str | None:
        if step.size and (o.w, o.h) != step.size:
            return f"the map is {o.w}x{o.h}, expected {step.size[0]}x{step.size[1]}"
        if step.probe == "landfull" and o.top == 0:
            return "this is the stock-probe map (no land at the top): not the land-to-the-top marker map"
        if step.probe == "stock" and o.top > 0:
            return "this is the land-to-the-top map, not the plain tall save of the same size"
        if step.role in ("empty", "newgame") and step.probe and o.script not in probe_size.PROBE_NAMES:
            return f"the map script is {o.script!r}, not the size probe"
        if o.marked >= 0 and step.role in ("baseline", "markers"):  # every such load, with no earlier step needed
            want = len(self.plots_for(step) or [])
            if step.role == "baseline" and o.marked != 0:
                return f"{o.marked} of the {want} marker plots hold a unit: this looks like the markers save, not the baseline"
            if step.role == "markers" and o.marked != want:
                return f"{o.marked} of the {want} marker plots hold a unit: this looks like the baseline, not the markers save"
            return None
        # no marker list: fall back on the unit counts seen earlier in this run (the baseline's, the markers' = +5)
        base0 = self.base_units.get(step.base or "")
        if step.role == "baseline" and base0 is not None and o.units != base0:
            return f"{o.units} units, the baseline has {base0} (this looks like the markers save)"
        if step.role == "markers" and base0 is not None and o.units != base0 + 5:
            return f"{o.units} units, the markers save has {base0 + 5} (this looks like the baseline)"
        return None

    def known_save(self, o: Obs, skip: str = "") -> str | None:
        """The name of an existing save of this size, from the saves recorded by multi_maps.py (run/spike-saves) and from the
        steps of this run: the likeliest thing a wrong new game on a size is."""
        names: list[str] = []
        for st in self.steps:
            if st.save != skip and st.size == (o.w, o.h) and st.role != "newgame":
                names.append(st.save)
        if self.records.is_dir():
            for f in sorted(self.records.glob("*.json")):
                try:
                    rec = json.loads(f.read_text())
                except (OSError, ValueError):
                    continue
                if isinstance(rec, dict) and (rec.get("grid_w"), rec.get("grid_h")) == (o.w, o.h) and rec.get("name") != skip:
                    names.append(str(rec.get("name")))
        return names[0] if names else None

    def wrong_text(self, step: "Step", o: Obs, why: str) -> str:
        """The operator's line for a wrong game: a new-game step is told to start a game, never to load one."""
        if step.role != "newgame":
            return f"WRONG SAVE: {why}. Load {step.save}."
        known = self.known_save(o, step.save)
        lead = (f"This looks like the existing save {known} was loaded ({why}). " if known else f"This is not the new game wanted ({why}). ")
        return ("WRONG GAME: " + lead + f"Exit to the main menu and start a new Custom Game: map {probe_size.PROBE_PROFILE}, change nothing, Start "
                f"(it becomes {step.save}).")

    # ---- one step
    marker_dir = MARKER_LISTS

    def reuse_problem(self, base: str, size: tuple[int, int] | None) -> str | None:
        """Why the marker saves of `base` cannot be reused (None: they can): both saves and the marker list are on disk, the
        records say the size the step wants, and each save's sha256 is the one recorded when place-markers made it."""
        import hashlib
        lst = self.marker_dir / f"{base}-markers.txt"
        if not lst.is_file():
            return f"no marker list {lst.name}"
        try:
            list_digest = hashlib.sha256(lst.read_bytes()).hexdigest()
        except OSError:
            return f"the marker list {lst.name} cannot be read"
        for kind, suffix in (("marker-baseline", "-baseline"), ("markers", "-markers")):
            rec_path = self.marker_dir / f"{base}{suffix}.json"
            try:
                rec = json.loads(rec_path.read_text())
                save = pathlib.Path(rec["path"])
                digest = hashlib.sha256(save.read_bytes()).hexdigest()
            except (OSError, ValueError, KeyError, TypeError):
                return f"no usable record or save for {base}{suffix}"
            if rec.get("kind") != kind or (size is not None and (rec.get("grid_w"), rec.get("grid_h")) != size):
                return f"the record of {base}{suffix} is not a {kind} of {size}"
            if digest != rec.get("sha256"):
                return f"{save.name} no longer has the sha256 recorded when it was made"
            if not rec.get("marker_list_sha256"):
                return f"the record of {base}{suffix} holds no marker list hash"
            if rec.get("marker_list_sha256") != list_digest:
                return f"{lst.name} no longer has the sha256 recorded with {base}{suffix}"
        return None

    def run_step(self, step: Step, prev: tuple | None) -> tuple | None:
        what = step.ask or f"load {step.save}"
        if step.role == "empty" and "place" in step.actions and step.base:
            why = self.reuse_problem(step.base, step.size)
            if why is None:
                self.say(f"{step.id}: the baseline and markers saves of {step.base} are already on disk (sha256 verified): "
                         "not asking for the empty save, not placing again")
                self.rows.append(Row(step.id, step.save, "PASS", ["place-markers: reused the existing saves and marker list "
                                                                  "[sha256 verified against the records]"]))
                return prev
        if step.role == "menu":
            self.operator(what, step.id, ("the driver reads the log; nothing to confirm",))
            res = run_checks(self.env, step, lambda: (self.sync_log(), self.env.log_text()[self.log_mark:])[1])
            return self.finish(step, res, [], prev)
        if step.role == "act":
            return self.run_act(step, prev)
        if step.role == "auto":
            return self.run_auto(step, prev)
        self.stale_sigs, self.stale_noted = frozenset(), False
        if self.env.game_running():
            cur = self.env.observe(self.plots_for(step))   # the map still loaded now is the previous step's: not a wrong load
            if cur is not None:
                self.stale_sigs = frozenset({self.signature(cur)})
        self.operator(what, step.id)
        while True:
            got = self.wait_for_load(step, prev)
            if got is None and self.console_failed:
                return prev
            if got is None:
                self.say(f"{step.id}: the game exited before this load")
                self.rows.append(Row(step.id, step.save, "MISSED", ["game exited first"]))
                return prev
            o, sig = got
            why = self.identity_problem(step, o)
            if why:
                self.sync_log()
                self.log_mark = len(self.env.log_text())   # the wrong load's lines must not judge the right one
                self.say(f"{step.id}: wrong game: {o.w}x{o.h}, units {o.units}, turn {o.turn}, map script {o.script!r}")
                self.operator(self.wrong_text(step, o, why), step.id)
                self.rows.append(Row(step.id, step.save, "WRONG", [why]))
                prev = sig
                self.stale_sigs = frozenset()   # a different map was loaded since: the previous one is no longer what lingers
                continue
            break
        if step.role in ("empty", "baseline") and step.base:
            self.base_units[step.base] = o.units
        self.say(f"{step.id}: {step.save} recognised ({o.w}x{o.h}, units {o.units})")
        self.sync_log()
        mark = self.log_mark
        res = run_checks(self.env, step, lambda: self.env.log_text()[mark:])
        self.log_mark = len(self.env.log_text())
        detail: list[str] = [step.note] if step.note else []
        for action in step.prep:
            res += self.do_action(action, step, o)
        pending_asks = list(step.operator_asks)
        for name in step.captures:
            rc = self.take(name)
            if rc == 8:
                res.append((f"capture {name}", NOTEX, "no in-game, settled frame appeared (a loading screen or a moving "
                            "picture); nothing was taken and nothing is compared against it. Without a \"reference\" picture in "
                            "view.json only a mostly-background search area counts as in-game"))
                continue
            res.append((f"capture {name}", PASS if rc == 0 else FAIL,
                        "taken as " + getattr(self, "cap_actual", {}).get(name, name) if rc == 0 else
                        "no minimap image in the picture; retaken as " + name + "-again.png (the "
                        "checks on this step did not use it; re-run the step)" if rc == 9 else f"capture failed rc={rc}"))
        self.ask_answers(dataclasses.replace(step, operator_asks=tuple(pending_asks)), res, detail)
        for action in step.actions:
            res += self.do_action(action, step, o)
        if not res:
            res.append(("load", PASS, f"recognised by identity only (by design, no capture or log check): {o.w}x{o.h}, "
                        f"{o.units} units" + (", every marker plot holds a unit" if step.role == "markers" else "")))
        return self.finish(step, res, detail, sig)

    def passed(self, step_id: str) -> bool:
        return any(r.step == step_id and r.status == "PASS" for r in self.rows)

    def ask_answers(self, step: Step, res: list[tuple[str, int, str]], detail: list[str]) -> None:
        """The operator's answers to the step's questions: only a yes passes (an empty or other answer fails), `not offered` is not exercised."""
        for q_key, q in step.operator_asks:
            self.operator(q, step.id)
            ans = self.env.ask("answer:")
            self.close_operator()
            detail.append(f"operator {q_key}: {ans!r} [observed: operator]")
            if q_key in ("same-view",) and ans.strip().lower() not in ("yes", "y"):
                res.append(("operator-same-view", FAIL, "the operator says the view is not the same"))
            if q_key == "renders" and ans.strip().lower() not in ("yes", "y"):  # an empty or negative answer is not a pass
                res.append(("operator-renders", FAIL, f"the operator did not confirm a clean render: {ans!r}"))
            if q_key == "survives":
                res.append(("operator-survives", PASS if ans.strip().lower() in ("yes", "y") else FAIL,
                            f"the operator answered {ans!r} to: {q} [observed: operator]"))

    def run_act(self, step: Step, prev: tuple | None) -> tuple | None:
        """An action in the game that is already up (no load): the prep actions (pictures before the action), the OPERATOR block, an
        acknowledgement only where the game cannot show the action, the log checks over the lines written from now on (polled until they
        pass or `max_wait`), the step's questions and actions. Nothing here touches the game."""
        if step.skip_if_passed and self.passed(step.skip_if_passed):
            self.say(f"{step.id}: not needed ({step.skip_if_passed} passed)")
            self.rows.append(Row(step.id, step.save, "PASS", [f"not run: {step.skip_if_passed} passed, so this fallback trigger was not needed"]))
            return prev
        if not self.env.game_running():
            self.say(f"{step.id}: the game exited before this step")
            self.rows.append(Row(step.id, step.save, "MISSED", ["game exited first"]))
            return prev
        res: list[tuple[str, int, str]] = []
        detail: list[str] = [step.note] if step.note else []
        o = self.env.observe()
        for action in step.prep:
            res += self.do_action(action, step, o)
        self.sync_log()
        mark = len(self.env.log_text())
        self.operator(step.ask, step.id, step.detail + ((f"then answer on this terminal: {step.ack}",) if step.ack else ()))
        if step.ack:
            ans = self.env.ask("answer:")
            detail.append(f"operator ack: {ans!r} [observed: operator; the game cannot show this action]")
            if is_not_offered(ans):
                res.append(("operator-action", NOTEX, f"the game does not offer this action (the operator said {ans!r}); recorded, not forced"))
                return self.finish(step, res, detail, prev)
        if step.checks:
            res += run_checks(self.env, step, lambda: (self.sync_log(), self.env.log_text()[mark:])[1])
        o = self.env.observe()
        for action in step.actions:
            res += self.do_action(action, step, o)
        self.ask_answers(step, res, detail)
        self.log_mark = len(self.env.log_text())
        if not res:
            res.append(("act", NOTEX, "nothing was checked in this step"))
        return self.finish(step, res, detail, prev)

    def run_auto(self, step: Step, prev: tuple | None) -> tuple | None:
        """A step the harness's own tools carry out against the run's game (``provoke:<what>``, ``reset:<via>``): no operator block and no
        question. The log checks (when the step has any) read the lines written since the step began, and only when every action passed
        (a refused action leaves nothing for them to judge)."""
        if not self.env.game_running():
            self.say(f"{step.id}: the game exited before this step")
            self.rows.append(Row(step.id, step.save, "MISSED", ["game exited first"]))
            return prev
        self.sync_log()
        mark = len(self.env.log_text())
        o = self.env.observe()
        res: list[tuple[str, int, str]] = []
        for action in (*step.prep, *step.actions):
            res += self.do_action(action, step, o)
        if step.checks and all(rc == PASS for _n, rc, _m in res):
            res += run_checks(self.env, step, lambda: (self.sync_log(), self.env.log_text()[mark:])[1])
        self.log_mark = len(self.env.log_text())
        if not res:
            res.append(("auto", NOTEX, "nothing was run in this step"))
        return self.finish(step, res, [step.note] if step.note else [], prev)

    def tool(self, label: str, argv: list[str], codes: dict[int, str]) -> list[tuple[str, int, str]]:
        """One `civ4-test` command on the run's game, its exit code judged by ``codes`` (0 pass, listed codes not exercised, any other a
        failure) and the last line of its output kept."""
        rc, out = self.env.run(argv)
        lines = [ln.strip() for ln in (out or "").splitlines() if ln.strip()]
        last = f"exit {rc}" + (f": {lines[-1][:160]}" if lines else "")
        kind = codes.get(rc, "fail")
        return [(label, {"pass": PASS, "not-exercised": NOTEX}.get(kind, FAIL), last)]

    # ---- pictures: a fresh name each time, a frame that is in the game and settled, never a loading screen
    MAX_FRAMES = 15

    def fresh_name(self, base: str) -> str:
        """`base` when no picture of this name exists, else `base-rN` with N one above the highest number in use (`base`
        itself counts as 1). A lower number that was freed is never reused, so the highest N is always the newest."""
        highest = 0
        if self.cap_dir.is_dir():
            if (self.cap_dir / f"{base}.png").exists():
                highest = 1
            for f in self.cap_dir.glob(f"{base}-r*.png"):
                m = re.fullmatch(re.escape(base) + r"-r(\d+)\.png", f.name)
                if m:
                    highest = max(highest, int(m.group(1)))
        return base if highest == 0 else f"{base}-r{highest + 1}"

    def resolve_cap(self, base: str) -> pathlib.Path:
        """The newest picture of this name: `base-rN.png` with the highest N, else `base.png`."""
        best, best_n = self.cap_dir / f"{base}.png", 1
        for f in (self.cap_dir.glob(f"{base}-r*.png") if self.cap_dir.is_dir() else []):
            m = re.fullmatch(re.escape(base) + r"-r(\d+)\.png", f.name)
            if m and int(m.group(1)) > best_n:
                best, best_n = f, int(m.group(1))
        return best

    def earlier_drawn_baseline(self, arg: str, view: "View") -> str | None:
        """The description of an earlier phase's baseline picture of the same save (`c0-` or `c-` for a `b-WxH` one, `c0-` for
        a `c-` one) when it is an in-game frame whose minimap was drawn (at least 10% of the search area is not background);
        None when there is none, or it is not."""
        m = re.fullmatch(r"([A-Za-z0-9]+)-(\d+x\d+)", arg)
        if not m:
            return None
        for prefix in ("c0", "c"):
            if prefix == m.group(1):
                continue
            path = self.resolve_cap(f"{prefix}-{m.group(2)}-baseline")
            try:
                pic = cc.s.read_png(path.read_bytes())
            except (OSError, ValueError, cc.s.CaptureProblem):
                continue
            if view.in_game(pic) and cc.image_fills(pic, view.panel_rect, view.background) is None:
                return path.name
        return None

    def read_frame(self, name: str):
        try:
            return cc.s.read_png((self.cap_dir / f"{name}.png").read_bytes())
        except (OSError, ValueError, cc.s.CaptureProblem):
            return None

    def settled_capture(self, final: str, view: "View") -> int:
        """Capture until a frame is in the game, then until two consecutive frames are the same screen; keep the last as
        `final`. 0 kept; 8 no in-game frame appeared (the step is NOT EXERCISED, never compared against a loading screen);
        any other value: the capture itself failed. Only the search area is compared between frames (the main view moves).
        The intermediate frames are removed when a frame was kept and left in place, and listed, when none was."""
        prev = None
        tries: list[str] = []
        kept = False
        try:
            for k in range(1, self.MAX_FRAMES + 1):
                tname = self.fresh_name(f"{final}-try{k}")
                tries.append(tname)
                rc = self.env.capture(tname)
                if rc != 0:
                    return rc
                pic = self.read_frame(tname)
                score = view.ring_score(pic) if pic is not None else None
                in_game = pic is not None and view.in_game(pic)
                change = cc.change_fraction(prev, pic, view.search) if (in_game and prev is not None) else None
                self.say(f"{final}: frame {k}: panel match {'n/a' if score is None else f'{score:.2f}'}, "
                         f"{'in the game' if in_game else 'not in the game'}"
                         + ("" if change is None else f", {change:.1%} of the search area changed"))
                if in_game and prev is not None and change is not None and change <= 0.02:
                    data = (self.cap_dir / f"{tname}.png").read_bytes()
                    with open(self.cap_dir / f"{final}.png", "xb") as fh:
                        fh.write(data)
                    kept = True
                    return 0
                prev = pic if in_game else None
                if k == 1 or k % 5 == 0:
                    why = ("the screen does not show the game panel yet" if not in_game else "the picture is still changing")
                    self.note(f"waiting for a settled in-game frame for {final} ({why}; panel match "
                               f"{'n/a' if score is None else f'{score:.2f}'}; attempt {k} of {self.MAX_FRAMES})")
                self.pause(POLL)
                if self.interrupted:
                    break
            return 8
        finally:
            if kept:
                for tname in tries:
                    (self.cap_dir / f"{tname}.png").unlink(missing_ok=True)
            elif tries:
                self.note(f"no settled in-game frame for {final}; the frames are kept for inspection: "
                           f"{self.cap_dir / (tries[0] + '.png')} to {self.cap_dir / (tries[-1] + '.png')}")

    cap_actual: "dict[str, str]"
    cap_bad: "set[str]"

    def take(self, name: str) -> int:
        """Capture `name` under a fresh name. 0 taken; 8 no in-game settled frame; 9 the frame has no minimap image (the
        retaken one is `<name>-again`); other: the capture failed."""
        if not hasattr(self, "cap_actual"):
            self.cap_actual, self.cap_bad = {}, set()
        actual = self.fresh_name(name)
        view = self.get_view(False)
        if view is None and self.view_file is not None:
            calib = self.fresh_name(actual + "-calib")   # nothing to judge a frame by yet: a picture for whoever calibrates
            rc = self.env.capture(calib)
            if rc != 0:
                self.cap_bad.add(name)
                return rc
            view = self.get_view(True, pic=self.cap_dir / f"{calib}.png")
        if view is not None:
            rc = self.settled_capture(actual, view)
        else:
            rc = self.env.capture(actual)
        if rc != 0:
            self.cap_bad.add(name)
            return rc
        self.cap_actual[name] = actual
        if view is not None:
            pic = self.cap_dir / f"{actual}.png"
            if pic.is_file():
                try:
                    found = cc.find_rect(cc.s.read_png(pic.read_bytes()), view.search, view.background)
                except (ValueError, OSError, cc.s.CaptureProblem) as exc:
                    self.say(f"{name}: picture not readable for the view check: {exc}")
                    return 0
                if found is None and not view.ring():
                    self.operator(f"Bring up the whole-grid minimap (no minimap image in {actual}.png); then press Enter in this terminal", name)
                    self.env.ask("Press Enter when the whole-grid minimap is up")
                    self.env.capture(actual + "-again")
                    self.cap_bad.add(name)
                    return 9  # the first picture has no minimap: the step fails; the retaken one is `<name>-again.png`
        return rc

    def do_action(self, action: str, step: Step, o: Obs) -> list[tuple[str, int, str]]:
        kind, _, arg = action.partition(":")
        if kind == "place":
            if self.reuse_problem(step.base or "", (o.w, o.h)) is None:
                return [("place-markers", PASS, "reused the existing saves and marker list [sha256 verified]")]
            self.operator("type PLACE on this terminal to let place-markers change the loaded game", step.id)
            # run on the operator's terminal (its stdin and stdout are the tty the PLACE prompt needs), nothing captured
            rc = self.env.run_tty([str(DISPATCHER), "spike", "place-markers", "--map", f"{o.w}x{o.h}", "--name", step.base or ""])
            return [("place-markers", PASS if rc == 0 else FAIL, f"exit {rc}" + ("" if rc == 0 else " (its own message is above)"))]
        if kind in ("msave", "setsize"):
            argv = [sys.executable, "-I", str(HERE / "multi_maps.py")]
            if kind == "msave":
                name, size = arg.split(":")
                argv += ["save", "--name", name, "--size", size]
            else:
                argv += ["set-size", arg]
            rc, out = self.env.run(argv)
            return [(("save " if kind == "msave" else "next size ") + arg, PASS if rc == 0 else FAIL,
                     (out.strip().splitlines() or [""])[-1][:200] + ("" if rc == 0 else f" (exit {rc}: fall back to the "
                      "per-launch path for the remaining maps)"))]
        if kind in ("provoke", "reset"):
            if self.run_dir is None:
                return [(action, FAIL, "the driver has no run folder to name (a test run of the driver, or a bug)")]
            if kind == "provoke":
                return self.tool(f"provoke {arg}", [str(DISPATCHER), "fix001", "provoke", "--run-dir", str(self.run_dir), "--what", arg],
                                 PROVOKE_EXIT)
            self.say(f"reset {arg}: device-reset first closes the start popup and reveals the map through the automation module "
                     "(dismiss-popups, reveal-map), then checks the screen is clear")
            return self.tool(f"reset {arg}", [str(DISPATCHER), "spike", "device-reset", "--run-dir", str(self.run_dir), "--via", arg,
                                              "--out-dir", str(pathlib.Path(self.run_dir) / f"device-reset-{arg}")], RESET_EXIT)
        if kind == "overlay":
            bad = [n for n in (f"{arg}-markers", f"{arg}-baseline") if n in getattr(self, "cap_bad", set())]
            if bad:
                return [("overlay", NOTEX, f"no in-game, settled picture for {', '.join(bad)} in this run: nothing is compared")]
            taken = getattr(self, "cap_actual", {})
            absent = [n for n in (f"{arg}-markers", f"{arg}-baseline") if n not in taken]
            if absent:   # a picture of an earlier run (a splash, an old view) is never paired with one of this run
                return [("overlay", NOTEX, f"{', '.join(absent)} was not captured in this run: a picture from an earlier run "
                         "is not paired with this run's; run the baseline and the markers steps together")]
            shot, base = self.cap_dir / f"{taken[f'{arg}-markers']}.png", self.cap_dir / f"{taken[f'{arg}-baseline']}.png"
            lst = self.marker_dir / f"{step.base}-markers.txt"
            view = self.get_view(True)
            if view is None:
                return [("overlay", UNREAD, "no view.json: the overlay check needs the search area and background")]
            sx, sy, sw, sh = view.panel_rect
            try:
                base_pic = cc.s.read_png(base.read_bytes())
                weak = cc.image_fills(base_pic, view.panel_rect, view.background)
            except (OSError, ValueError, cc.s.CaptureProblem) as exc:
                return [("overlay", UNREAD, f"the baseline picture {base.name} cannot be read: {exc}")]
            if weak:
                earlier = self.earlier_drawn_baseline(arg, view) if self.phase in ("B", "C") else None
                if earlier:
                    return [("overlay", FAIL, f"BLANK MINIMAP: {base.name} shows almost nothing ({weak}), but the same save's "
                             f"earlier baseline {earlier} was a drawn minimap; with the module on that is a blank minimap "
                             "(a module failure), not a weak control")]
                return [("overlay", NOTEX, f"the control cannot fail meaningfully on {base.name}: {weak}; reveal the map "
                         "(the reveal step) so the minimap image has content")]
            clipped = cc.clips_image(base_pic, view.panel_rect)
            if clipped:
                return [("overlay", UNREAD, f"the measuring area {view.panel_rect} clips the minimap image on its {clipped} edge "
                         f"(the picture {base.name} goes on past it), so the image rectangle would be too small and every marker "
                         'misplaced: write view.json "panel" as the whole minimap panel interior')]
            ppp = min(sw / step.size[0], sh / step.size[1]) if step.size else None   # pixels per plot, at most
            if ppp is not None and ppp < MIN_PX_PER_PLOT:
                return [("overlay", NOTEX, f"below minimap resolution ({ppp:.2f} px per plot): a marker is under a quarter of a "
                         "pixel wide, so its place cannot be judged")]
            argv = [sys.executable, "-I", str(OVERLAY_TOOL), str(shot), str(lst), "--rect", "auto",
                    "--search", f"{sx},{sy},{sw},{sh}", "--background",
                    ",".join(str(v) for v in view.background), "--baseline", str(base)]
            rc, out = self.env.run(argv)
            note = ""
            if rc != 0 and ppp is not None and ppp < SMALL_SCALE_PX_PER_PLOT:
                # a marker is one pixel (or two) at this scale: the default minimum blob of two pixels cannot see it. Retry with
                # a one-pixel minimum and the tightest slack the tool allows (one pixel of position error)
                rc1 = rc
                rc, out = self.env.run(argv + ["--min-area", "1", "--px-slack", "1"])
                note = f" [{ppp:.2f} px per plot: retried with min-area 1 and px-slack 1; the default run gave exit {rc1}]"
            tail = " | ".join(ln for ln in out.splitlines() if ln.strip())[-400:]
            return [("overlay", PASS if rc == 0 else FAIL, f"exit {rc}: {tail}{note}")]
        if kind == "compare":
            a_name, b_name = arg.split(":")
            view = self.get_view(True)
            if view is None:
                return [("compare", UNREAD, "no view.json")]
            sx, sy, sw, sh = view.search
            bad = [n for n in (a_name, b_name) if n in getattr(self, "cap_bad", set())]
            if bad:
                return [("compare " + arg, NOTEX, f"no in-game, settled picture for {', '.join(bad)} in this run: nothing is compared")]
            rc, out = self.env.run([sys.executable, "-I", str(HERE / "compare_captures.py"), str(self.resolve_cap(a_name)),
                                    str(self.resolve_cap(b_name)), "--rect", f"{sx},{sy},{sw},{sh}", "--search",
                                    f"{sx},{sy},{sw},{sh}", "--background", ",".join(str(v) for v in view.background)])
            text = out.strip().splitlines()[-1] if out.strip() else ""
            return [("compare " + arg, PASS if compare_passed(rc, text) else FAIL,
                     f"exit {rc}: {text[:300]}" + ("" if compare_passed(rc, text) else
                                                    "; INVESTIGATE as a possible real module difference"))]
        if kind == "shot":
            # a plain screen capture, kept in the captures folder (outside every repository): evidence for the owner's eye, never compared
            name = self.fresh_name(arg)
            rc = self.env.capture(name)
            return [(f"screenshot {arg}", PASS if rc == 0 else NOTEX,
                     f"taken as {name}.png in {self.cap_dir} [observed: screen capture]" if rc == 0 else f"the capture failed (exit {rc}); nothing was taken")]
        if kind == "rss":
            kb = self.env.rss_kb()
            self.rss[step.id] = kb or 0
            return [("rss", PASS if kb else NOTEX, f"VmRSS {kb // 1024} MiB [observed: /proc]" if kb else "not read")]
        if kind == "comm":
            comm = self.env.comm()
            return [("process comm", PASS if comm else NOTEX, f"/proc/<pid>/comm = {comm!r} [observed: /proc]" if comm else "not read")]
        if kind == "reveal":
            # Automatic (owner, 2026-12-02: "These are test saves, I don't care if changes are made to them for testing"):
            # in memory through write mode, never saved. It is logged, and the result is a row of the step.
            self.say(f"{step.id}: revealing all {o.w * o.h} plots in the running game, in memory (automatic; never saved)")
            msg = self.env.reveal_all(o.w, o.h)
            self.env.sleep(POLL * 2)
            fills = sc.timing_rows(self.env.log_text()[self.log_mark:])
            return [("reveal", PASS if msg.startswith("revealed") else FAIL, msg + " [automatic, in memory, never saved]"),
                    ("fills during reveal", PASS, f"{len(fills)} FILL line(s) during the reveal" if fills else
                     "none: no fill during the reveal (another trigger is for the owner to name)")]
        return [(action, UNREAD, "unknown action")]

    def finish(self, step: Step, res: list[tuple[str, int, str]], detail: list[str], sig: tuple | None) -> tuple | None:
        status = worst_status(res)
        self.rows.append(Row(step.id, step.save, status, result_lines(res) + detail))
        self.close_operator()
        self.say(f"{status} {step.id} {step.save}: " + "; ".join(f"{n} {'ok' if rc == 0 else m[:90]}" for n, rc, m in res))
        if status == "FAIL" and step.gate:
            self.stopped = True
            self.note(f"STOP: {step.id} is a control and it failed; later results could not be attributed to the module; the report has the lines")
            self.ask_exit("Exit Game (quit to the desktop): a control failed, the run is over", step.id)
        return sig

    def ask_exit(self, text: str, step: str, detail: tuple[str, ...] = ()) -> None:
        """The Exit Game block, for the run's own game only; with another one up `run` raises the Stop once the verdicts are written."""
        try:
            if self.run_dir is not None:
                own_game_now(self.env, pathlib.Path(self.run_dir))
        except Stop as exc:
            self.not_own = exc
            return
        self.operator(text, step, detail)

    records = RECORDS

    def run(self) -> int:
        self.sync_log()
        self.log_mark = 0   # this launch's log only (the env filters by launch epoch): a line written before the first poll counts
        if self.env.game_running():
            self.note("waiting for the game and its console...")
        prev: tuple | None = None
        todo = [s for s in self.steps if not self.only or s.save in self.only or s.role in ("menu", "act", "auto")]
        for step in todo:
            if self.stopped or not self.env.game_running():
                break
            prev = self.run_step(step, prev)
        if self.console_failed:
            self.rows.append(Row("console", "-", "FAIL", ["CONSOLE PROBE FAILED: see the driver log"]))
        done = {r.step for r in self.rows if r.status != "WRONG"}
        for step in todo:  # a step that never ran is not a pass: say so (exit 3), never an empty green run
            if step.id not in done and not (self.stopped and not self.interrupted):
                self.rows.append(Row(step.id, step.save, "NOT-EXERCISED", ["never reached: the game was not running or exited first"]))
        if self.stopped or not self.env.game_running():
            pass
        else:
            self.ask_exit("Exit Game (quit to the desktop)", "end", ("that was the last step; the driver then restores the profile that was applied before",))
        write_verdicts(self.verdicts, f"Phase {self.phase}", self.rows, resumed=bool(self.earlier))
        if self.not_own is not None:
            raise self.not_own
        if self.interrupted:
            return EXIT_INTERRUPTED
        return exit_for(self.rows)


def compare_passed(rc: int, text: str) -> bool:
    """The compare's verdict: exit 0, the word IDENTICAL first, and the same-view check done (the line says `view checked`). The
    line may carry a note between them (the blinking selected-unit square was tolerated), so it is not compared as a string."""
    return rc == 0 and text.startswith("IDENTICAL") and "(view checked)" in text.split(":", 1)[0]


def resume_steps(steps: list[Step], from_id: str) -> tuple[list[Step], list[Row]]:
    """The steps to run when the phase resumes at `from_id` in a fresh launch: the menu steps (a launch starts at the menu), then
    `from_id` and everything after it. The others are returned as EARLIER rows. Raises ValueError for an id that is not a step
    or names several (b-empty, b-baseline and b-markers occur twice in phase B)."""
    hits = [i for i, st in enumerate(steps) if st.id == from_id]
    if not hits:
        raise ValueError(f"--from {from_id}: no such step (the steps are " + ", ".join(dict.fromkeys(st.id for st in steps)) + ")")
    if len(hits) > 1:
        raise ValueError(f"--from {from_id}: the id names {len(hits)} steps; pick an id that occurs once")
    cut = hits[0]
    kept = [st for st in steps[:cut] if st.role == "menu"] + steps[cut:]
    earlier = [Row(st.id, st.save, "EARLIER", [f"done in the earlier run; not repeated (resumed at {from_id})"])
               for st in steps[:cut] if st.role != "menu"]
    return kept, earlier


# ------------------------------------------------------------------------------------------------ lifecycle

# The test profile of each phase (CEF-007: the manager installs it; `civ4-test profile apply` names it). `play` and `test` are this
# repository's stages (`make stage-play`, `make stage-test`), `loader` the loader's play stage; the harness resolves the words.
PHASE_PROFILES = {
    "C0": [],                                                                       # the stock control: nothing installed
    "C": ["--stage", "loader", "--stage", "play", "--loader"],                      # the module off: not listed (a module has no `enabled` key)
    "B": ["--stage", "loader", "--stage", "play", "--loader", "--module", "minimap@play"],
    # the test stage: the minimap's test build and the test-only reset-trace module (the renderer's device reset, row 24)
    "D": [],        # set below: D and F list the owner's play profile plus the test modules (TEST_ON)
    "F": [],
}
# D and F run on a machine whose play profile holds packs and c2c-latitude, so the test profile lists all of that too and changes only
# what the test needs (wpf-prep § 3): without it the manager removes and reinstalls the play files around the run. The pack stages are
# the civ4-map-scripts checkout's build/stage/<id>, resolved by profile_run (`--stage pack:<id>`; CIV4_MAP_SCRIPTS_REPO).
PACKS = ("flexible_space", "rapid_rotator")
# The owner's play profile lists rapid_rotator filtered to Caveman2Cosmos (its `set-pack-targets`; wpf run 5 found a test profile without the
# filter removed the play profile's 61 files and 27 compiled ones around the run), so the test profile carries the same filter (`--pack
# ID:target=mod:FOLDER`, passed on as the manager's `--pack-target`).
PACK_ARGS = {"flexible_space": "flexible_space", "rapid_rotator": "rapid_rotator:target=mod:Caveman2Cosmos"}
TEST_BASE = ["--stage", "loader", "--stage", "test", "--stage", "play", *[a for p in PACKS for a in ("--stage", f"pack:{p}")], "--loader",
             "--module", "c2c-latitude@play", *[a for p in PACKS for a in ("--pack", PACK_ARGS[p])]]
TEST_ON = TEST_BASE + ["--module", "minimap@test", "--module", "reset-trace@test", "--module", "automation@automation"]
PHASE_PROFILES["D"] = PHASE_PROFILES["F"] = ["--stage", "automation"] + TEST_ON
# Phase F has no off leg: the minimap's OFF state is "its DLL absent" (CEF-002, owner decision 2026-12-14), which needs no run.
PHASE_PROFILES["A"] = PHASE_PROFILES["B"]


def lifecycle_plan(phase: str, run_dir: pathlib.Path | str, restage: bool = False) -> dict:
    """The commands around the watch, as argv lists, all on the one profile run ``run_dir``:
    install (``profile apply`` of the phase's test profile), verify (``profile status --expect-run``: the run's profile applied, no
    drift), launch (launch_hold, which checks the same again and starts the game through the manager) and uninstall (``profile
    restore``: the profile that was applied before, the test profile deleted, the lock released)."""
    cli = [str(DISPATCHER)]
    hold = [sys.executable, "-I", str(HERE.parent / "launch_hold.py"), "--run-dir", str(run_dir)]   # harness/launch_hold.py
    apply_ = cli + ["profile", "apply", "--run-dir", str(run_dir), *(["--restage"] if restage else []), *PHASE_PROFILES[phase]]
    return {"install": [apply_], "verify": [cli + ["profile", "status", "--run-dir", str(run_dir), "--expect-run"]], "launch": hold,
            "uninstall": [cli + ["profile", "restore", "--run-dir", str(run_dir)]]}


def t_build_sha(manifest: pathlib.Path | None = None) -> tuple[str | None, str]:
    """The sha256 of the test stage's minimap.dll as the stage's own manifest records it (never a constant in this file: the build
    changes). (sha, "") or (None, why)."""
    try:
        m = re.search(r"^([0-9a-f]{64})  \./civ4ml/modules/minimap\.dll$", (manifest or T_MANIFEST).read_text(), re.M)
    except OSError as exc:
        return None, f"cannot read the test stage's manifest ({exc.strerror}): `make stage-test` writes it"
    return (m.group(1), "") if m else (None, "the test stage's manifest has no `<sha256>  ./civ4ml/modules/minimap.dll` line")


def preflight(phase: str, view_file: pathlib.Path, expect_sha: str | None = None) -> list[str]:
    """Why the phase must not start, from files alone (empty: go)."""
    out = []
    if phase in ("C", "B") and not view_file.is_file():
        out.append(f"{view_file} is missing: phase C0 writes it (its first overlay check waits for it); run C0 first")
    if phase in ("D", "F"):
        sha, why = t_build_sha()
        if sha is None:
            out.append(why)
        elif expect_sha and sha != expect_sha:
            out.append(f"the test build's manifest names sha256 {sha[:8]}..., --expect-sha is {expect_sha[:8]}...: the build "
                       "changed; confirm it is the intended one, then pass its sha256")
    return out


def preflight_live(plan: dict, run: Callable[..., subprocess.CompletedProcess] = subprocess.run,
                   expect_sha: str | None = None) -> list[str]:
    """Why the phase must not start, from the machine (empty: go): `civ4-test spike status` must show no game (running or lingering),
    no profile run holding the run lock, and AgentRepl write mode on. ``expect_sha``: the test stage's
    manifest must name that sha256 for the module (what the profile will install)."""
    out = []
    p = run([str(DISPATCHER), "spike", "status"], capture_output=True, text=True)
    text = (p.stdout or "") + (p.stderr or "")
    if p.returncode != 0:
        out.append(f"`civ4-test spike status` failed (exit {p.returncode}): {text.strip()[-200:]}")
    st = gstatus.parse_status(text)
    if st.game_running is None:
        out.append("`civ4-test spike status` did not say whether a game runs")
    elif st.game_running:
        out.append("a game is running or lingering (`civ4-test spike status`): close it first")
    if st.run_lock not in ("none", ""):
        out.append(f"a profile run holds the run lock ({st.run_lock}): `civ4-test profile status`, then finish it, "
                   + recovery.steps("<its run folder>"))
    off = gstatus.write_mode_off_text(st.enable_write)   # the run stops at its start, before anything is installed
    if off:
        out.append(off)
    if expect_sha:
        sha, why = t_build_sha()
        if sha is None:
            out.append(why)
        elif sha != expect_sha:
            out.append(f"the test stage's manifest names minimap.dll sha256 {sha[:8]}..., not {expect_sha[:8]}...: the profile would not "
                       "install the build you named")
    return out


def main(argv: list[str] | None = None, run: Callable[..., subprocess.CompletedProcess] = subprocess.run) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("phase", choices=("A", "C0", "C", "B", "D", "F"))
    ap.add_argument("--dry-run", action="store_true", help="print the plan and the steps and run the preflight; change nothing")
    ap.add_argument("--multi", action="store_true", help="phase A: one launch, sizes switched through the console (A+)")
    ap.add_argument("--view-file", type=pathlib.Path, default=VIEW_FILE)
    ap.add_argument("--restage", action="store_true", help="rebuild the profile's stages first (`civ4-test profile apply --restage`)")
    ap.add_argument("--save", help="phase F: the name of the one save the operator loads (shown in the OPERATOR block). Never written: the run "
                    "saves nothing itself; the launch backs up the Saves folder and puts back what the game changed)")
    ap.add_argument("--load-save", metavar="FILE", help="phase F: load this save at launch through launch_hold's /FXSLOAD (a verified copy of it goes "
                    "in --save-copy-dir; the file itself is never moved or written); the operator then clicks no load")
    ap.add_argument("--save-copy-dir", metavar="DIR", help="phase F with --load-save: the folder the copy goes in (in its `civml saves` subfolder) "
                    "(default: launch_hold's own: CIV4_SAVE_COPY_DIR or [paths] save_copy_dir)")
    ap.add_argument("--size", help="phase F: the grid of that save as WxH (a load of another size is refused as the wrong save); "
                    "without it the size is only reported")
    ap.add_argument("--expect-sha", help="phases D and F: the sha256 of the test build's minimap.dll you intend (default: whatever the "
                                         "build's manifest names)")
    ap.add_argument("--only", action="append", help="run only the steps that load this save")
    ap.add_argument("--from", dest="from_step", help="resume: start at this step id; the steps before it (menu steps excepted) "
                    "are recorded as done in the earlier run")
    ap.add_argument("--group", choices=("stock", "landfull", "all"), default="all", help="phase A: which probe variant")
    args = ap.parse_args(argv)
    if args.phase == "A":
        import phase_a
        return phase_a.main(args)
    plan = lifecycle_plan(args.phase, "<run folder>", args.restage)   # the run folder is chosen when the run starts
    try:
        size = _grid(args.size) if args.size else None
        if args.phase != "F" and (args.load_save or args.save_copy_dir):
            raise ValueError("--load-save and --save-copy-dir are phase F's")
        if args.save_copy_dir and not args.load_save:
            raise ValueError("--save-copy-dir goes with --load-save")
        name = args.save or (pathlib.Path(args.load_save).stem if args.load_save else None)
        steps = phase_steps(args.phase, name, size, autoload=bool(args.load_save))
    except ValueError as exc:
        print(f"session_driver.py: STOP: {exc}", file=sys.stderr)
        return 4
    if args.phase == "F":
        plan["launch_extra"] = (["--load-save", args.load_save] if args.load_save else []) \
            + (["--save-copy-dir", args.save_copy_dir] if args.save_copy_dir else [])
    earlier: list[Row] = []
    if args.from_step:
        try:
            steps, earlier = resume_steps(steps, args.from_step)
        except ValueError as exc:
            print(f"session_driver.py: STOP: {exc}", file=sys.stderr)
            return 4
    expect = (args.expect_sha or t_build_sha()[0]) if args.phase in ("D", "F") else None
    why = preflight(args.phase, args.view_file, args.expect_sha) + preflight_live(plan, run, expect)
    if args.dry_run:
        print(f"phase {args.phase}: " + ("WOULD STOP: " + "; ".join(why) if why else "preflight ok"))
        for k in ("install", "verify", "uninstall"):
            for cmd in plan[k]:
                print(f"  {k}: {' '.join(cmd)}")
        print(f"  launch: {' '.join(plan['launch'] + plan.get('launch_extra', []))}")
        for r in earlier:
            print(f"  step {r.step}: EARLIER (done in the earlier run, not repeated)")
        probe = Driver(None, args.phase, steps, view_file=args.view_file)   # only its reuse check is used here
        for st in steps:
            if st.role != "menu" and args.only and st.save not in args.only:
                print(f"  step {st.id}: not run (--only {', '.join(args.only)})")
                continue
            note = ""
            if st.role == "empty" and "place" in st.actions and st.base:
                bad = probe.reuse_problem(st.base, st.size)
                note = "; SKIPPED: the baseline and markers saves are on disk, sha256 verified" if bad is None else f"; will place ({bad})"
            what = "runs the tools, no operator action" if st.role == "auto" else (st.ask or "load " + st.save)
            print(f"  step {st.id}: {what}; checks {list(st.checks)}; prep {list(st.prep)}; "
                  f"captures {list(st.captures)}; actions {list(st.actions)}{note}")
        return 4 if why else 0
    if why:
        for w in why:
            print("session_driver.py: STOP: " + w, file=sys.stderr)
        return 4
    run_dir = new_run_dir(args.phase)
    launch_extra = plan.get("launch_extra")
    plan = lifecycle_plan(args.phase, run_dir, args.restage)
    return run_session(args.phase, plan, steps, args.view_file, run_dir, set(args.only) if args.only else None, earlier=earlier,
                       launch_extra=launch_extra)


def _grid(text: str) -> tuple[int, int]:
    m = re.fullmatch(r"([1-9]\d{0,3})x([1-9]\d{0,3})", text)
    if not m:
        raise ValueError(f"--size wants WxH (two numbers, for example 232x224), got {text!r}")
    return int(m.group(1)), int(m.group(2))


def new_run_dir(phase: str, now: float | None = None) -> pathlib.Path:
    """A fresh run folder under the saves-run root for this invocation (one invocation is one run); the profile run's first apply
    creates it."""
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(time.time() if now is None else now))
    base = RUN / f"fix001-{phase}-{stamp}"
    cand, i = base, 1
    while cand.exists() or cand.is_symlink():
        i += 1
        cand = base.with_name(f"{base.name}-{i}")
    return cand


def default_env(run_dir: pathlib.Path) -> RealEnv:
    """The real world of a phase: the AgentRepl client and the game folder of the profile run (``run.json``, written by its apply)."""
    import profile_run  # noqa: PLC0415
    import repl_client  # noqa: PLC0415

    ns = argparse.Namespace(mod_root=None, debug_tools=None, repl_timeout=30.0, run_dir=run_dir)
    game_dir = profile_run.Run.load(run_dir).target.game_dir if (pathlib.Path(run_dir) / profile_run.RUN_FILE).is_file() else None
    return RealEnv(repl_client.make_repl(ns), game_dir, CAPTURES)


def run_session(label: str, plan: dict, steps: list[Step], view_file: pathlib.Path, run_dir: pathlib.Path, only: set[str] | None = None,
                launch_extra: list[str] | None = None, env: Env | None = None, earlier: "list[Row] | None" = None,
                run: Callable[..., subprocess.CompletedProcess] = subprocess.run,
                popen: Callable[..., subprocess.Popen] = subprocess.Popen,
                signals: DriverSignals | None = None, say: Callable[[str], None] | None = None) -> int:
    """Install and verify, launch through launch_hold, watch until the game exits, then uninstall (never under a live game).
    Every way out, a failed verify, an exception, a signal, goes through the same game-absent gate; the exit code says if the
    session is still installed (5), a signal arrived (130), or the launcher failed."""
    say = say or (lambda m: print(m, file=sys.stderr))
    launch_extra = list(launch_extra or [])
    own_env = env is None
    if own_env:
        env = default_env(run_dir)   # before the apply the run has no game folder yet; made again once it has
    sig = signals or DriverSignals()
    sig.install()
    rc, launcher, failed, drv = 1, None, False, None
    try:
        for cmd in plan["install"] + plan["verify"]:
            if run_step(cmd, run).returncode != 0:
                say(f"session_driver.py: STOP: {' '.join(cmd[1:])} failed; nothing was launched. Whatever was installed is "
                    "removed below (when no game runs)")
                failed = True
                break
            if sig.count:
                break
        if sig.count:
            rc = EXIT_INTERRUPTED   # before the launch: nothing is started, and what was applied is taken back below
        elif not failed:
            if own_env:
                env = default_env(run_dir)
            RUN.mkdir(parents=True, exist_ok=True)
            if isinstance(env, RealEnv):
                env.launch_epoch = time.time()
            say("Game is starting. Do nothing until a NEXT line appears.")
            launcher = popen(plan["launch"] + (launch_extra or []), start_new_session=True)
            t0 = env.now()
            # the run's own game, recorded and proven (own_game): any other raises, and nothing of the phase is asked of it
            while (own_game_now(env, run_dir).word != own_game.OWN and launcher.poll() is None
                   and env.now() - t0 < 300 and not sig.count):
                env.sleep(2)
            drv = Driver(env, label, steps, view_file=view_file, only=only, signals=sig, earlier=earlier, run_dir=run_dir)
            rc = drv.run()
            if drv.interrupted:
                rc = EXIT_INTERRUPTED
            else:
                while launcher.poll() is None:  # the launcher restores the ini only when the game has exited
                    env.sleep(2)
                    if sig.count:
                        rc = EXIT_INTERRUPTED
                        break
    except (Stop, own_game.NotOwnGame) as exc:
        say(f"session_driver.py: STOP: {exc.message}\n{exc.next_line}" if isinstance(exc, Stop) else f"session_driver.py: STOP: {exc}")
        failed = True
    finally:
        if drv is not None:
            drv.close_operator()   # the run is over: no operator block stays open in the ack state file
        try:   # the driver's handlers stay until the profile is taken back
            clean = gated_uninstall(plan["uninstall"], env, say, run,
                                    busy=(lambda: launcher is not None and launcher.poll() is None))
        finally:
            sig.restore()
    if failed:
        return 4 if clean else EXIT_CLEANUP
    if rc == 0 and launcher is not None and launcher.returncode not in (0, None):
        say(f"session_driver.py: the launcher exited {launcher.returncode} (see {pathlib.Path(run_dir) / lh.LOG_NAME})")
        rc = 1
    if rc == 0 and not clean:
        rc = EXIT_CLEANUP
    return rc


if __name__ == "__main__":
    with signal_hold.unwind():
        raise SystemExit(main())

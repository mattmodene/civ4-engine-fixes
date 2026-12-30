"""harness/map_shot.py (CEF-005 items 38 to 40, the rendered whole-map capture): the offline core (geometry, stitcher,
preview, limits, blank-frame rule, manifest, seams, selfcheck, stitch) on a synthetic textured world, and every live behaviour (gates,
request templates, state and restore, calibration, settle, checkpoint and resume, hang, the diagnosis flags) against a fake game that
answers the tool's own request templates and draws the synthetic world. No game, no AgentRepl, no window grab, no real clock."""

from __future__ import annotations

import argparse
import ast
import json
import os
import pathlib
import re

import map_png
import map_shot as ms
import pytest
from fake_proc import record_own_game
import capture as capture_mod  # noqa: E402  (the module; `capture` below is this file's own helper)
import spike
from map_shot import Grab, GrabError, ShotStop

HERE = pathlib.Path(__file__).resolve()
SOURCE = HERE.parent.parent.parent / "harness" / "map_shot.py"

GRID, WINDOW, PPX = (30, 24), (320, 200), 12
ORIGINAL_ZOOM = 0.487237


# ------------------------------------------------------------------------------------------------ the fake game

class FakeGame:
    """The game's camera, interface and revealed state, and the picture the camera sees."""

    def __init__(self, world: ms.SyntheticWorld):
        self.world = world
        self.iface, self.zoom, self.pitch, self.turn = 0, ORIGINAL_ZOOM, 0.0, 0.0
        self.ortho, self.fog, self.revealed = False, True, False
        self.revealed_rows: set[int] = set()
        self.reveal_rows_per_request = 7              # the fake's in-game time limit: how many rows one reveal request gets done
        self.reveal_ms = 300                          # what a reveal request reports having taken in the game
        self.reveal_misses = 0                        # plots that stay unrevealed (the reveal did not take effect)
        self.globe_above: float | None = None         # live (2026-12-09, 168 x 276): the globe view is up when the zoom is beyond this (about 0.52); None: never
        self.look: tuple[int, int] | None = None
        self.looks = 0
        self.selection_cleared = False
        self.has_clear = True
        self.capital: tuple[int, int] | None = (3, 4)
        self.unit: tuple[int, int] | None = (5, 6)
        self.kind = {"network": 0, "hotseat": 0, "pbem": 0}
        self.view_world = None                        # a function pitch -> SyntheticWorld: the picture the camera sees at that pitch (quick tests)
        self.lit_beyond_the_edge = False
        self.perspective_zoom_floor = None            # live 2026-12-09: a camera setup that asks a zoom and then turns the orthographic camera on stays at 0.5448 when 0.5138 is asked
        self.zoom_max = None                          # live: a SetZoom beyond what the camera allows stops short (asked 0.55, stayed at 0.5138)
        self.reselects = False                        # live (2026-12-08): clearSelectionList holds for a moment, then CvGame::update re-selects the unit within a frame
        self.selection_sticks = False                 # live: the game re-selects the active unit; clearSelectionList reports success, the unit stays selected
        self.debug = False                            # the game's debug mode: every plot counts as visible to the renderer
        self.debug_toggles = 0
        self.yields: bool | None = False              # the game's plot-yield display (CyInterface().isYieldVisibleMode()); None: the build has no getter
        self.yield_toggles = 0
        self.slow_toggles = False                     # live: a debug-mode or yield toggle takes over 2 s, the in-game budget, unless the request has none
        self.swallow_toggle_answer = False            # live: the budget interrupts the line after the toggle and the guard prints step_failed
        self.toggle_sticks = False                    # the debug mode refuses to go off
        self.unit_id, self.unit_type = 8192, 469      # the head unit the game keeps selecting (live: the Ancestral Band, a settler type)
        self.unit_activity, self.unit_queue = 0, 0    # 0 awake, 2 asleep (the game's own values; a Fortify push also reads back 2, live)
        self.unit_can_sleep, self.unit_can_fortify = False, True      # live: Sleep cannot start for the band, Fortify can
        self.unit_gone = False
        self.push_ignored = False                     # the push is answered but the activity does not change
        self.wake_ignored = False                     # the wake is answered but the activity stays asleep
        self.reselect_never = False                   # after the restore's clear the game does not select the unit again
        self.selected_by_us = False
        self.pushes: list[str] = []
        self.wakes = 0
        self.select_sends = 0
        self.over_budget = False
        self.moving_polls = 0
        self.stuck_in_ortho_at_pitch_zero = False     # the real game: isMoving() stays 1 after the camera is restored while ortho is still on
        self.gone = False
        self.die_after_looks: int | None = None
        self.hang_at_look: int | None = None
        self.flaky_at_look: int | None = None
        self.flaky_done = False
        self.grab_hook = None
        self.attempt = 0
        self.grabs = 0
        self.fields = {"ENABLE": "present", "ENABLE_WRITE": "present", "write_enabled": "true", "context": "game", "game_epoch": "2",
                       "game_fp": "fp-1"}


def _game_selects(self) -> bool:
    """The game selects its ready unit again whenever the selection is empty (CvGame::update, live); a sleeping or missing unit is skipped."""
    return bool((self.selection_sticks or self.reselects) and not self.reselect_never and self.unit_activity == 0 and not self.unit_gone)


FakeGame.game_selects = _game_selects


class FakeRepl:
    def __init__(self, game: FakeGame):
        self.game = game
        self.sent: list[tuple[str, bool, str]] = []
        self.no_budget_tags: list[str] = []

    @property
    def tags(self) -> list[str]:
        return [t for t, _w, _c in self.sent]

    def status_fields(self):
        return 0, dict(self.game.fields)

    def request(self, code, *, timeout=None, budget=None, write=False, no_budget=False):
        g = self.game
        tag = re.match(r"# mapshot:(\S+)\n", code).group(1)
        if tag == "look":
            n = g.looks + 1
            if g.hang_at_look == n:
                self.sent.append((tag + "-timeout", write, code))
                return 3, "", "timed out"
            if g.flaky_at_look == n and not g.flaky_done:
                g.flaky_done = True
                self.sent.append((tag + "-timeout", write, code))
                return 3, "", "timed out"
        self.sent.append((tag, write, code))
        if no_budget:
            self.no_budget_tags.append(tag)
        g.over_budget = g.slow_toggles and not no_budget
        if tag == "sight-on" and g.over_budget and not g.debug:
            g.debug = True                                   # the toggle ran; the budget then cut the request off (civ4dbg exit 3)
            g.debug_toggles += 1
            return 3, "", "execution budget exceeded in the game"
        return 0, self.answer(tag, code), ""

    def answer(self, tag: str, code: str) -> str:
        g, w = self.game, self.game.world
        if tag == "read-state":
            lines = [f"grid_w={w.grid[0]}", f"grid_h={w.grid[1]}", "wrap_x=1", "wrap_y=0", "mapscript=Fake", f"iface={g.iface}", "active=0", "team=0", f"debug={int(g.debug)}",
                     *[f"{k}={v}" for k, v in g.kind.items()]]
            if g.capital:
                lines.append("capital=%d,%d" % g.capital)
            if g.yields is not None:
                lines.append(f"yield={int(g.yields)}")
            return "\n".join(lines) + "\n"
        if tag == "read-flags":
            return f"debug={int(g.debug)}\n" + (f"yield={int(g.yields)}\n" if g.yields is not None else "")
        if tag == "yields-off":
            if g.yields:
                g.yields = False
                g.yield_toggles += 1
            return "yield_now=%d\n" % int(g.yields)
        if tag == "read-camera":
            return f"zoom={g.zoom!r}\npitch={g.pitch!r}\nturn={g.turn!r}\n"
        if tag == "read-first-unit":
            return "unit=%d,%d\n" % g.unit if g.unit else ""
        if tag == "clear-selection":
            if g.has_clear:
                g.selection_cleared = True
                return "selection=cleared\n" + ("still_selected=1\n" if g.selection_sticks and g.game_selects() else "still_selected=0\n")
            return "selection=missing\n"
        if tag == "read-selection":
            back = g.game_selects()
            return f"sel_len={int(back)}\n" + ("head_found=1\n" if back else "")
        if tag == "read-head":
            if not g.game_selects():
                return "head=none\n"
            return (f"head={g.unit_id}\nunit_type={g.unit_type}\nactivity={g.unit_activity}\nqueue={g.unit_queue}\nfortify=0\ngroup_units=1\n"
                    "sleep_const=2\nawake_const=0\n")
        if tag == "sleep-unit":
            assert f"getUnit({g.unit_id})" in code and f"getUnitType() != {g.unit_type}" in code
            if g.unit_gone:
                return "pushed=gone\n"
            if g.unit_can_sleep:
                kind = "sleep"
            elif g.unit_can_fortify:
                kind = "fortify"
            else:
                return "pushed=none\n"
            g.pushes.append(kind)
            if not g.push_ignored:
                g.unit_activity = 2
            return f"pushed={kind}\n"
        if tag == "read-unit":
            if g.unit_gone:
                return "unit=gone\nsel_len=0\n"
            sel = g.game_selects() or g.selected_by_us
            return (f"unit=present\nactivity={g.unit_activity}\nqueue={g.unit_queue}\nsel_len={int(sel)}\n" + (f"head_id={g.unit_id}\n" if sel else ""))
        if tag == "hide-interface":
            g.iface = 2
            return "iface_now=2\n"
        if tag == "camera-setup":
            g.zoom = float(re.search(r"SetZoom\(([-\d.e]+)\)", code).group(1))
            if g.zoom_max is not None:
                g.zoom = min(g.zoom, g.zoom_max)
            g.pitch = float(re.search(r"SetBasePitch\(([-\d.e]+)\)", code).group(1))
            g.turn = float(re.search(r"SetBaseTurn\(([-\d.e]+)\)", code).group(1))
            g.ortho = "setOrthoCamera(True)" in code
            if g.ortho and g.perspective_zoom_floor is not None:
                g.zoom = max(g.zoom, g.perspective_zoom_floor)
            g.moving_polls = 2
            return "camera_set=1\n"
        if tag == "reveal":
            y0 = int(re.search(r"\ny = (\d+)\n", code).group(1))
            h = int(re.search(r"while y < (\d+) ", code).group(1))
            nxt = min(h, y0 + g.reveal_rows_per_request)
            g.revealed_rows |= set(range(y0, nxt))
            g.revealed = nxt >= h
            return f"next_row={nxt}\nms={g.reveal_ms}\n"
        if tag == "read-revealed":
            y0, y1 = (int(v) for v in re.search(r"range\((\d+), (\d+)\)", code).groups())
            w_ = int(re.search(r"for x in range\((\d+)\)", code).group(1))
            n = sum(w_ for y in range(y0, y1) if y in g.revealed_rows)
            return f"revealed={max(0, n - (g.reveal_misses if y0 == 0 else 0))}\n"
        if tag == "sight-on":
            if not g.debug:
                g.debug = True
                g.debug_toggles += 1
            return f"debug_now=1\nvisible={w.grid[0] * w.grid[1]}\ntotal={w.grid[0] * w.grid[1]}\n"
        if tag == "camera-zoom":
            g.zoom = float(re.search(r"SetZoom\(([-\d.e]+)\)", code).group(1))
            if g.zoom_max is not None:
                g.zoom = min(g.zoom, g.zoom_max)
            g.moving_polls = 2
            return "zoom_set=1\n"
        if tag == "camera-pitch":
            g.pitch = float(re.search(r"SetBasePitch\(([-\d.e]+)\)", code).group(1))
            g.moving_polls = 2
            return "pitch_set=1\n"
        if tag in ("fog-off", "fog-on"):
            g.fog = tag == "fog-on"
            return "fog=on\n" if tag == "fog-on" else "fog=off\n"
        if tag == "look":
            m = re.search(r"plot\((\d+), (\d+)\)", code)
            g.look = (int(m.group(1)), int(m.group(2)))
            g.looks += 1
            g.attempt = 0
            g.moving_polls = 1
            if g.die_after_looks is not None and g.looks >= g.die_after_looks:
                g.gone = True
            return f"looked={g.look[0]},{g.look[1]}\n"
        if tag == "poll":
            moving = 1 if g.moving_polls > 0 or (g.stuck_in_ortho_at_pitch_zero and g.ortho and g.pitch == 0.0) else 0
            g.moving_polls = max(0, g.moving_polls - 1)
            globe = int(g.globe_above is not None and g.zoom > g.globe_above)
            return f"moving={moving}\nzoom={g.zoom!r}\nglobe={globe}\n"
        if tag.startswith("restore-"):
            return self.restore(code, over_budget=g.over_budget)
        raise AssertionError(f"the fake game has no answer for template {tag}")

    def restore(self, code: str, over_budget: bool = False) -> str:
        g, out = self.game, []
        for block in code.split("try:\n")[1:]:
            name = re.search(r"step_ok=(\S+)'", block).group(1)
            if "setActivityType" in block:
                if g.unit_gone:
                    out.append("wake=gone")
                elif g.unit_activity == 2:
                    if not g.wake_ignored:
                        g.unit_activity = 0
                    g.wakes += 1
                    out.append("wake=done")
                else:
                    out.append("wake=skipped")
                if not g.unit_gone:
                    out.append(f"activity_now={g.unit_activity}")
                    out.append("awake_const=0")
            elif "clearSelectionList" in block:
                g.selected_by_us = False
            elif "selectUnit" in block:
                g.selected_by_us = True
                g.select_sends += 1
            elif "INTERFACE_" in block:
                g.iface = int(re.search(r"int\(e\) == (\d+)", block).group(1))
                out.append(f"iface_now={g.iface}")
            elif "SetZoom" in block or "SetBasePitch" in block or "SetBaseTurn" in block:
                for attr, call in (("zoom", "SetZoom"), ("pitch", "SetBasePitch"), ("turn", "SetBaseTurn")):
                    m = re.search(call + r"\(([-\d.e]+)\)", block)
                    if m:
                        setattr(g, attr, float(m.group(1)))
                g.moving_polls = 1
            elif "toggleDebugMode" in block:
                want = bool(int(re.search(r"isDebugMode\(\) != (\d)", block).group(1)))
                if g.debug != want and not g.toggle_sticks:
                    g.debug = want
                    g.debug_toggles += 1
                if over_budget or g.swallow_toggle_answer:
                    out.append(f"step_failed={name}")
                    continue
                out.append(f"debug_now={int(g.debug)}")
            elif "toggleYieldVisibleMode" in block:
                want = bool(int(re.search(r"isYieldVisibleMode\(\) != (\d)", block).group(1)))
                if g.yields != want:
                    g.yields = want
                    g.yield_toggles += 1
                if over_budget:
                    out.append(f"step_failed={name}")
                    continue
                out.append(f"yield_now={int(g.yields)}")
            elif "setOrthoCamera(False)" in block:
                g.ortho = False
            elif "JustLookAt" in block:
                m = re.search(r"plot\((\d+), (\d+)\)", block)
                g.look = (int(m.group(1)), int(m.group(2)))
            elif "setFogOfWar(True)" in block:
                g.fog = True
            out.append(f"step_ok={name}")
        return "\n".join(out) + "\n"


class FakeEnv:
    def __init__(self, game: FakeGame, go_ahead: bool = True):
        self.game, self.repl = game, FakeRepl(game)
        self.allow = go_ahead
        self.part = None
        self.sleeps: list[float] = []
        self.t = 0.0
        self.go_ahead_calls = 0

    def go_ahead(self):
        self.go_ahead_calls += 1
        if not self.allow:
            raise ShotStop("NO GO-AHEAD: fake. Nothing was sent to the game", ms.EXIT_REFUSED)
        return {"record": "attach-record.json", "pid": 4242, "pid_start": "99", "game_dir": "game", "session_header": "header: loader fake"}

    def game_alive(self, ident):
        return not self.game.gone

    def find_window(self):
        return "0x1", {"x": 0, "y": 0, "width": WINDOW[0], "height": WINDOW[1]}, "Civ IV"

    def grab(self):
        g = self.game
        g.grabs += 1
        g.attempt += 1
        if g.grab_hook is not None:
            got = g.grab_hook(g, g.look, g.attempt)
            if got is not None:
                return got
        w, h = WINDOW
        world = g.view_world(g.pitch, g.zoom) if g.view_world else g.world
        if g.debug and g.look and g.look[1] == 0 and g.lit_beyond_the_edge:        # live: under debug mode the band below the south edge is not dark
            return Grab(w, h, world.frame(10, 10), "fake")
        return Grab(w, h, world.frame(*(g.look or (15, 12))), "fake")

    def sleep(self, s):
        self.sleeps.append(s)

    def clock(self):
        self.t += 1.0
        return self.t


@pytest.fixture(scope="module")
def world():
    return ms.SyntheticWorld(GRID, PPX, PPX, WINDOW, offset=(0, -16), seed=5)


@pytest.fixture
def game(world):
    return FakeGame(world)


def run(argv, game, tmp_path, env=None, go_ahead=True):
    env = env or FakeEnv(game, go_ahead)
    rc = ms.main([*argv, "--attach-record", "x", "--work-dir", str(tmp_path)], env_factory=lambda args: env)
    return rc, env


def capture(game, tmp_path, *extra, name="run", env=None):
    return run(["capture", "--out-dir", str(tmp_path / name), *extra], game, tmp_path, env)


def manifest_of(tmp_path, name="run"):
    return json.loads((tmp_path / name / ms.MANIFEST_NAME).read_text())


@pytest.fixture(scope="module")
def golden(world, tmp_path_factory):
    """One complete default capture, read by the tests that only look at its results."""
    tmp = tmp_path_factory.mktemp("golden")
    game = FakeGame(world)
    env = FakeEnv(game)
    rc = ms.main(["capture", "--out-dir", str(tmp / "run"), "--attach-record", "x", "--work-dir", str(tmp)], env_factory=lambda a: env)
    return {"rc": rc, "game": game, "env": env, "tmp": tmp, "run": tmp / "run", "manifest": json.loads((tmp / "run" / ms.MANIFEST_NAME).read_text())}


# ------------------------------------------------------------------------------------------------ MS1: the offline core

def test_selfcheck_passes_and_its_negative_controls_fail_as_listed(capsys):
    assert ms.main(["selfcheck"]) == 0
    out = capsys.readouterr().out
    assert out.rstrip().endswith("selfcheck: PASS")
    for control in ("a scale off by one pixel", "mirrored plot Y", "narrower than the stop pitch", "a resume with a changed parameter",
                    "planted 5 px misregistration"):
        assert any(control in ln and ln.lstrip().startswith("ok") for ln in out.splitlines()), control


def test_selfcheck_would_fail_if_the_stitcher_were_wrong(monkeypatch, capsys):
    real = ms.stitch_canvas

    def broken(plan, load):
        w, h, canvas = real(plan, load)
        canvas[3][0] ^= 0x55          # one wrong byte
        return w, h, canvas

    monkeypatch.setattr(ms, "stitch_canvas", broken)
    assert ms.main(["selfcheck"]) == ms.EXIT_FAILED
    assert "FAIL" in capsys.readouterr().out


def test_the_planner_gives_the_spikes_stops_for_the_real_window():
    plan = ms.plan_stops((84, 128), (2048, 1152), 122.75, 122.75, (0.0, -158.0))
    assert plan["xs"] == [5, 16, 27, 38, 49, 60, 71, 82]
    assert len(plan["ys"]) == 22 and plan["ys"][0] == 4 and plan["ys"][-1] == 127
    assert len(plan["stops"]) == 176 and plan["stops"][0] == [5, 127] and plan["stops"][-1] == [82, 4]   # north row first
    for axis, n, cover, shift in (("x", 84, 12.5, 0.0), ("y", 128, 864 / 122.75, -158 / 122.75)):
        s = plan["xs"] if axis == "x" else plan["ys"]
        assert s[0] + shift - cover / 2 <= -0.5 and s[-1] + shift + cover / 2 >= n - 0.5
        assert all(b - a + 1e-9 <= cover - 1 for a, b in zip(s, s[1:])), "stops overlap by at least a plot"
        assert all(0 <= v < n for v in s)


@pytest.mark.parametrize("n,cover,shift", [(20, 9.0, -1.25), (84, 12.5, 0.0), (128, 7.04, -1.29), (5, 4.0, 0.0), (30, 20.0, -1.0)])
def test_the_planned_stops_cover_every_plot_with_a_plot_of_overlap(n, cover, shift):
    s = ms.plan_axis(n, cover, shift)
    covered = set()
    for v in s:
        lo, hi = v + shift - cover / 2, v + shift + cover / 2
        covered |= {p for p in range(n) if lo <= p - 0.5 + 1e-9 and p + 0.5 <= hi + 1e-9 or lo < p < hi}
    assert covered == set(range(n))
    assert all(b - a <= cover - 1 + 1e-9 or b == n - 1 for a, b in zip(s, s[1:]))


def test_the_default_pair_is_the_adrs(capsys):
    assert (ms.DEFAULT_ZOOM, ms.DEFAULT_PITCH) == (0.487, -48.2)
    args = ms.build_parser().parse_args(["capture"])
    p = ms.build_params(args)
    assert (p["zoom"], p["pitch"], p["turn"], p["ortho"], p["interface"], p["crop_fraction"]) == (0.487, -48.2, 0.0, True, "hide", 0.75)
    assert ms.preview_factor(10311, 15712, 2000) == 8 and ms.MAX_PIXELS == 200_000_000


def test_a_mosaic_over_the_limit_is_refused_unless_raised():
    with pytest.raises(ShotStop) as e:
        ms.check_limits(15000, 15000, ms.MAX_PIXELS)
    assert e.value.code == ms.EXIT_USAGE and "--max-pixels" in str(e.value)
    ms.check_limits(15000, 15000, 250_000_000)
    ms.check_limits(10311, 15712, ms.MAX_PIXELS)      # the spike's 162 Mpx mosaic is under it


def test_blank_frame_classification():
    w, h = 64, 64
    grey = [bytes((90, 90, 90)) * w] * h
    black = [bytes(3 * w)] * h
    near = [bytes((3, 2, 1)) * w] * h
    stray = [bytearray(bytes(3 * w)) for _ in range(h)]
    stray[10][30:33] = b"\xff\xff\xff"
    texture = ms.synth_world(w, h, 1)
    assert ms.classify(grey, w, h)["kind"] == "flat"
    assert ms.classify(black, w, h)["kind"] == "pure-black"
    assert ms.classify(near, w, h)["kind"] == "near-black"
    assert ms.classify([bytes(r) for r in stray], w, h)["kind"] == "near-black"      # 99 percent black: listed, accepted
    assert ms.classify(texture, w, h)["kind"] == "ok"


def test_the_synthetic_world_stitches_through_the_manifest_byte_reproducibly(tmp_path):
    world = ms.SyntheticWorld((20, 14), 8, 8, (96, 64), offset=(0, -10))
    (tmp_path / "run").mkdir()
    man = ms.synthetic_capture(world, tmp_path / "run")
    man.update(map={"w": 20, "h": 14, "wrap_x": True, "wrap_y": False}, game={}, frames=man["frames"])
    man["window"] = {"width": 96, "height": 64}
    (tmp_path / "run" / ms.MANIFEST_NAME).write_text(json.dumps(man))
    outs = []
    for name in ("a.png", "b.png"):
        argv = ["stitch", "--out-dir", str(tmp_path / "run"), "--out", str(tmp_path / name), "--preview-long", "40"]
        assert ms.main(argv) == 0
        outs.append((tmp_path / name).read_bytes())
    assert outs[0] == outs[1]
    w, h, rows = map_png.decode_png(outs[0])
    assert (w, h) == (world.width, world.height) and [bytes(r) for r in rows] == world.map_rows
    assert (tmp_path / "a-preview.png").is_file() and map_png.decode_png((tmp_path / "a-preview.png").read_bytes())[0] == world.width // 4
    side = json.loads((tmp_path / "a.json").read_text())
    assert side["evidence"] == ms.EVIDENCE and "Earth-like half only" in side["acceptance"] and len(side["frame_hashes"]) == len(man["frames"])


def test_stitch_refuses_to_overwrite_a_changed_frame_a_limit_and_a_dirty_folder(tmp_path):
    world = ms.SyntheticWorld((20, 14), 8, 8, (96, 64), offset=(0, -10))
    (tmp_path / "run").mkdir()
    man = ms.synthetic_capture(world, tmp_path / "run")
    man.update(map={"w": 20, "h": 14, "wrap_x": True, "wrap_y": False}, game={}, window={"width": 96, "height": 64})
    (tmp_path / "run" / ms.MANIFEST_NAME).write_text(json.dumps(man))
    base = ["stitch", "--out-dir", str(tmp_path / "run")]
    assert ms.main([*base, "--out", str(tmp_path / "m.png"), "--preview-long", "0"]) == 0
    assert ms.main([*base, "--out", str(tmp_path / "m.png"), "--preview-long", "0"]) == ms.EXIT_USAGE      # exists
    assert ms.main([*base, "--out", str(tmp_path / "n.png"), "--max-pixels", "100"]) == ms.EXIT_USAGE      # over the limit
    assert not (tmp_path / "n.png").exists()
    victim = tmp_path / "run" / man["frames"][0]["file"]
    victim.write_bytes(victim.read_bytes()[:-20] + b"x" * 20)
    assert ms.main([*base, "--out", str(tmp_path / "o.png")]) == ms.EXIT_FAILED                            # hash differs
    assert not (tmp_path / "o.png").exists()


def test_the_output_never_goes_inside_a_git_work_tree(tmp_path, capsys):
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    assert ms.main(["seams", "--out-dir", str(repo / "run")]) == ms.EXIT_USAGE
    assert "git work tree" in capsys.readouterr().err
    game_ = FakeGame(ms.SyntheticWorld(GRID, PPX, PPX, WINDOW, offset=(0, -16)))
    env = FakeEnv(game_)
    assert ms.main(["capture", "--out-dir", str(repo / "run"), "--attach-record", "x"], env_factory=lambda a: env) == ms.EXIT_USAGE
    assert env.repl.sent == [] and env.go_ahead_calls == 0
    assert ms.main(["capture", "--out-dir", "../escape", "--work-dir", str(tmp_path), "--attach-record", "x"], env_factory=lambda a: env) == ms.EXIT_USAGE


def test_seams_ranks_a_planted_misregistration_first(tmp_path, capsys):
    world = ms.SyntheticWorld((20, 14), 8, 8, (96, 64), offset=(0, -10))
    (tmp_path / "run").mkdir()
    man = ms.synthetic_capture(world, tmp_path / "run", planted=(19, 13, 5))
    man.update(map={"w": 20, "h": 14, "wrap_x": True, "wrap_y": False}, game={}, window={"width": 96, "height": 64})
    (tmp_path / "run" / ms.MANIFEST_NAME).write_text(json.dumps(man))
    assert ms.main(["seams", "--out-dir", str(tmp_path / "run"), "--row-step", "1", "--json", str(tmp_path / "s.json"), "--split-y", "7"]) == 0
    out = capsys.readouterr().out
    first = next(ln for ln in out.splitlines() if "mad" in ln)
    assert "[19, 13]" in first
    report = json.loads((tmp_path / "s.json").read_text())
    assert report["pairs"][0]["mad"] > 20 and report["worst_at_or_above_split"]["mad"] > report["worst_below_split"]["mad"]
    assert ms.main(["seams", "--out-dir", str(tmp_path / "run"), "--json", str(tmp_path / "s.json")]) == ms.EXIT_USAGE   # never overwritten


# ------------------------------------------------------------------------------------------------ MS2: templates

TEMPLATES = [lambda: ms.t_read_state(), lambda: ms.t_read_camera(), lambda: ms.t_read_first_unit(), lambda: ms.t_clear_selection(),
             lambda: ms.t_hide_interface(), lambda: ms.t_camera_setup(0.487, -48.2, 0.0, True), lambda: ms.t_camera_setup(0.7, -14.2, 0.0, False),
             lambda: ms.t_reveal(0, 3, 30, 24), lambda: ms.t_read_revealed(0, 0, 24, 30), lambda: ms.t_fog_off(), lambda: ms.t_fog_on(), lambda: ms.t_look(3, 4, 30, 24), lambda: ms.t_poll(),
             lambda: ms.t_restore_step("interface", ms.restore_interface_body(2)),
             lambda: ms.t_restore_step("camera", ms.restore_camera_body(0.48, 0.0, 0.0)),
             lambda: ms.t_restore_step("ortho", ms.RESTORE_ORTHO_BODY), lambda: ms.t_restore_step("look-at", ms.restore_look_body(1, 2, 30, 24))]


def test_true_is_sent_only_to_the_named_calls():
    allowed = [r"c\.setOrthoCamera\(True\)", r"m\.plot\(x, y\)\.setRevealed\(\d+, True, False, -1\)", r"CyEngine\(\)\.setFogOfWar\(True\)"]
    seen = set()
    for make in TEMPLATES:
        code = make()
        for pat in allowed:
            if re.search(pat, code):
                seen.add(pat)
            code = re.sub(pat, "", code)
        assert "True" not in code, make()
    assert seen == set(allowed)
    assert "setFogOfWar(True)" not in ms.t_fog_off() and "True" not in ms.t_look(0, 0, 3, 3)


@pytest.mark.parametrize("bad", [(-1, 0), (0, -1), (30, 0), (0, 24), (True, 0), (0, False), (1.0, 2), ("1", 2), ("0); import os #", 0), (None, 0), (10**9, 0)])
def test_no_template_sends_an_out_of_range_plot(bad):
    with pytest.raises(ms.TemplateError):
        ms.t_look(bad[0], bad[1], 30, 24)
    with pytest.raises(ms.TemplateError):
        ms.restore_look_body(bad[0], bad[1], 30, 24)
    assert ms.t_look(29, 23, 30, 24).count("plot(29, 23)") == 1


@pytest.mark.parametrize("zoom,pitch,turn", [(float("nan"), -48.2, 0.0), (0.0, -48.2, 0.0), (9.0, -48.2, 0.0), (0.5, 200.0, 0.0), (0.5, -48.2, 999.0),
                                             (True, -48.2, 0.0), ("0.5", -48.2, 0.0), (0.5, float("inf"), 0.0)])
def test_zoom_pitch_and_turn_are_range_checked_floats(zoom, pitch, turn):
    with pytest.raises(ms.TemplateError):
        ms.t_camera_setup(zoom, pitch, turn, True)


def test_team_and_interface_values_are_range_checked():
    for bad in (-1, 64, True, "0"):
        with pytest.raises(ms.TemplateError):
            ms.t_reveal(bad, 0, 30, 24)
    for bad in (-1, 10, True, "2"):
        with pytest.raises(ms.TemplateError):
            ms.restore_interface_body(bad)


def test_every_template_is_python_2_4_compatible_code():
    for make in TEMPLATES:
        code = make()
        compile(code, "<template>", "exec")        # parses under this interpreter
        assert not re.search(r"\bwith\b|\bf['\"]|\bas e\b|:=|\bnonlocal\b| if .* else ", code), code   # nothing a 2.4 interpreter refuses
        assert code.startswith("# mapshot:")


# ------------------------------------------------------------------------------------------------ MS2: gates

def test_without_a_go_ahead_exit_4_and_nothing_is_sent(game, tmp_path, capsys):
    rc, env = run(["capture", "--out-dir", str(tmp_path / "run")], game, tmp_path, go_ahead=False)
    assert rc == ms.EXIT_REFUSED and env.repl.sent == [] and game.grabs == 0
    assert not (tmp_path / "run").exists()
    assert "NO GO-AHEAD" in capsys.readouterr().err


def test_the_real_go_ahead_refuses_without_a_record_and_a_wrong_one(tmp_path):
    args = argparse.Namespace(attach_record=None, work_dir=str(tmp_path / "empty-work"))
    with pytest.raises(ShotStop) as e:
        ms.RealEnv(args).go_ahead()
    assert e.value.code == ms.EXIT_REFUSED and "Nothing was sent" in str(e.value)
    for path in (tmp_path / "attach-record.json", tmp_path / "other.json"):
        args = argparse.Namespace(attach_record=str(path))
        with pytest.raises(ShotStop) as e:
            ms.RealEnv(args).go_ahead()
        assert e.value.code == ms.EXIT_REFUSED
    (tmp_path / "attach-record.json").write_text('{"go-ahead": "owner", "started-by": "agent"}')
    with pytest.raises(ShotStop) as e:
        ms.RealEnv(argparse.Namespace(attach_record=str(tmp_path / "attach-record.json"))).go_ahead()
    assert e.value.code == ms.EXIT_REFUSED and "attach record" in str(e.value)


def _record(path, pid, start, recorded):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"go-ahead": "user-launch", "started-by": "user", "recorded": recorded, "game_dir": "game",
                                "evidence": {"game": {"pid": pid, "pid_start": start}}}))
    return path


def test_with_no_attach_record_given_the_record_of_the_running_game_is_found_under_the_work_folder(tmp_path):
    import attach
    import run_lock
    me = os.getpid()
    old = _record(tmp_path / "attach-record.json", 2 ** 22 + 7, "5", "2026-12-08T10:00:00+0000")           # an ended game
    reused = _record(tmp_path / "attach" / "20261208-pid1-1" / "attach-record.json", me, "1", "2026-12-08T11:00:00+0000")   # same pid, other start
    cur = _record(tmp_path / "attach" / "20261209-pid2-2" / "attach-record.json", me, run_lock.pid_start(me), "2026-12-09T09:00:00+0000")
    env = ms.RealEnv(argparse.Namespace(attach_record=None, work_dir=str(tmp_path)))
    assert env.current_attach_record(attach) == str(cur) and old.exists() and reused.exists()


def test_with_no_attach_record_given_and_none_for_the_running_game_it_refuses(tmp_path):
    import attach
    _record(tmp_path / "attach-record.json", 2 ** 22 + 7, "5", "2026-12-08T10:00:00+0000")
    env = ms.RealEnv(argparse.Namespace(attach_record=None, work_dir=str(tmp_path)))
    with pytest.raises(ShotStop) as e:
        env.current_attach_record(attach)
    assert e.value.code == ms.EXIT_REFUSED and "NO GO-AHEAD" in str(e.value) and "Nothing was sent" in str(e.value)


def test_two_records_naming_running_games_refuse(tmp_path):
    import attach
    import run_lock
    me = os.getpid()
    _record(tmp_path / "attach-record.json", me, run_lock.pid_start(me), "2026-12-08T10:00:00+0000")
    _record(tmp_path / "attach" / "x" / "attach-record.json", me, run_lock.pid_start(me), "2026-12-08T11:00:00+0000")
    with pytest.raises(ShotStop) as e:
        ms.RealEnv(argparse.Namespace(attach_record=None, work_dir=str(tmp_path))).current_attach_record(attach)
    assert e.value.code == ms.EXIT_REFUSED


def test_go_ahead_with_no_attach_record_uses_the_found_one_and_still_checks_the_evidence(tmp_path, monkeypatch):
    import attach
    import run_lock
    me = os.getpid()
    _record(tmp_path / "attach" / "g" / "attach-record.json", me, run_lock.pid_start(me), "2026-12-08T10:00:00+0000")
    seen = []

    def no_evidence(game_dir):
        seen.append(game_dir)
        raise attach.AttachError(["game process: none"])
    monkeypatch.setattr(attach, "collect_evidence", no_evidence)
    monkeypatch.setattr(attach, "refuse_during_a_harness_run", lambda game_dir: None)
    with pytest.raises(ShotStop) as e:
        ms.RealEnv(argparse.Namespace(attach_record=None, work_dir=str(tmp_path))).go_ahead()
    assert seen and "the evidence no longer holds" in str(e.value)


def test_the_real_environment_reads_proc_for_the_recorded_pid():
    import run_lock

    pid = os.getpid()
    env = ms.RealEnv(argparse.Namespace())
    assert env.game_alive({"pid": pid, "pid_start": run_lock.pid_start(pid)})
    assert not env.game_alive({"pid": pid, "pid_start": "1"})
    assert not env.game_alive({"pid": 2 ** 22 + 12345, "pid_start": "1"})


@pytest.mark.parametrize("change,word", [({"ENABLE_WRITE": "absent"}, "WRITE MODE IS OFF"), ({"write_enabled": "false"}, "WRITE MODE IS OFF"),
                                         ({"context": "menu"}, "context"), ({"ENABLE": "absent"}, "switched off")])
def test_console_gates_exit_12_and_send_nothing(game, tmp_path, capsys, change, word):
    game.fields.update(change)
    rc, env = run(["capture", "--out-dir", str(tmp_path / "run")], game, tmp_path)
    assert rc == ms.EXIT_REPL and env.repl.sent == [] and word in capsys.readouterr().err
    assert game.grabs == 0 and game.looks == 0


def test_write_mode_off_names_the_owners_instruction(game, tmp_path, capsys):
    game.fields["ENABLE_WRITE"] = "absent"
    run(["capture", "--out-dir", str(tmp_path / "run")], game, tmp_path)
    assert "civ4-test repl on --write" in capsys.readouterr().err


@pytest.mark.parametrize("kind", ["network", "hotseat", "pbem"])
def test_a_game_that_is_not_single_player_is_refused_before_anything_changes(game, tmp_path, capsys, kind):
    game.kind[kind] = 1
    rc, env = run(["capture", "--out-dir", str(tmp_path / "run")], game, tmp_path)
    assert rc == ms.EXIT_REPL and "single-player" in capsys.readouterr().err
    assert env.repl.tags == ["read-state"] and game.grabs == 0 and not game.revealed and game.iface == 0


# ------------------------------------------------------------------------------------------------ MS2: a whole run

def test_the_default_capture_runs_end_to_end(golden):
    g, m = golden["game"], golden["manifest"]
    assert golden["rc"] == 0
    assert (m["params"]["zoom"], m["params"]["pitch"]) == (0.487, -48.2) and m["params"]["ortho"] is True
    assert len(m["frames"]) == len(m["stops"]) == 6 and m["calibration"]["square"] is True
    assert m["calibration"]["px_per_plot_x"] == 12.0 and m["calibration"]["offset_y"] == -16.0
    assert m["evidence"] == ms.EVIDENCE and "Earth-like half only" in m["acceptance"] and m["attach"]["pid"] == 4242
    assert m["experiment"]["experiment"] is False and m["experiment"]["changed"] == []
    assert all(f["crop"] == [40, 25, 240, 150] and f["size"] == [240, 150] and f["flags"] == [] for f in m["frames"])
    assert (golden["run"] / "preflight.png").is_file() and not list(golden["run"].glob("full-*"))
    assert not (golden["run"] / ".grab.part.png").exists()
    assert m["map"]["w"] == 30 and m["game"]["game_fp"] == "fp-1" and m["game"]["game_epoch"] == "2"


def test_the_state_rule_changed_restored_and_left_in_place(golden):
    g, m = golden["game"], golden["manifest"]
    # restored exactly (getters) ...
    assert g.iface == 0 and abs(g.zoom - ORIGINAL_ZOOM) < 1e-12 and (g.pitch, g.turn) == (0.0, 0.0)
    # ... restored to a stated neutral value, labelled assumed (no getter) ...
    assert g.ortho is False and g.look == (3, 4)
    steps = {s["step"]: s for s in m["restores"][-1]["steps"]}
    assert [s["step"] for s in m["restores"][-1]["steps"]] == ["interface", "camera", "ortho", "look-at", "sight"]
    assert steps["interface"]["basis"] == "exact" and steps["camera"]["basis"] == "exact after the settle"
    assert steps["ortho"]["basis"] == "assumed" and steps["look-at"]["basis"] == "assumed"
    assert steps["camera"]["readback_equals_originals"] is True and steps["interface"]["status"] == "restored"
    assert m["originals"]["ortho"]["basis"].startswith("assumed") and m["originals"]["look_at"]["source"] == "the active player's capital"
    assert m["originals"]["zoom"]["basis"] == "exact (getter)"
    # ... left in place and announced
    assert g.revealed is True and g.fog is False and g.selection_cleared is True
    left = " ".join(m["restores"][-1]["left_in_place"])
    assert "selection" in left and "revealed" in left and "fog" in left


def test_the_requests_come_in_order_and_zoom_pitch_and_ortho_are_sent_once(golden):
    tags = golden["env"].repl.tags
    assert tags[0] == "read-state" and tags.index("read-camera") < tags.index("clear-selection")
    assert tags.index("clear-selection") < tags.index("hide-interface") < tags.index("camera-setup") < tags.index("reveal") < tags.index("fog-off")
    assert tags.index("fog-off") < tags.index("look")
    assert tags.count("camera-setup") == 1 and tags.count("clear-selection") == 1 and tags.count("hide-interface") == 1
    assert [t for t in tags if t.startswith("restore-")] == ["restore-interface", "restore-camera", "restore-ortho", "restore-look-at", "restore-sight"]
    after = [t for t in tags[tags.index("restore-ortho"):] if t != "poll"]
    assert after[:3] == ["restore-ortho", "read-camera", "restore-look-at"]      # the ortho camera is off before the camera is settled and read back
    writes = {t: w for t, w, _c in golden["env"].repl.sent}
    assert writes["read-state"] is False and writes["look"] is True and writes["read-camera"] is True and writes["poll"] is True


def test_settle_has_a_floor_then_polls_until_the_camera_is_still(golden):
    sleeps = [x for x in golden["env"].sleeps if x != ms.SELECTION_SETTLE]      # the wait before the selection read-back is not a settle
    assert sleeps[0] == ms.SETTLE_FLOOR + ms.SETTLE_FIRST_EXTRA          # the first look also waits for the pitch animation
    assert sleeps.count(ms.SETTLE_FLOOR) >= 6
    assert max(sleeps) == ms.SETTLE_FLOOR + ms.SETTLE_FIRST_EXTRA and ms.SETTLE_POLL in sleeps       # polled while the camera still moved


def test_a_camera_that_never_settles_is_flagged_after_15_seconds(game, tmp_path):
    game.moving_polls = 10 ** 9
    env = FakeEnv(game)
    orig = game.moving_polls

    def poll_forever(self=env.repl, real=env.repl.answer):
        def answer(tag, code):
            game.moving_polls = orig if tag == "poll" else game.moving_polls
            return real(tag, code)
        return answer

    env.repl.answer = poll_forever()
    rc, _ = capture(game, tmp_path, "--stops", "9,7", env=env)
    m = manifest_of(tmp_path)
    assert rc == 0 and m["frames"][0]["flags"] == ["settle-timeout"]
    assert sum(1 for t in env.repl.tags if t == "poll") >= int(ms.SETTLE_MAX / ms.SETTLE_POLL)


def test_the_capture_stitches_back_to_the_world_pixel_for_pixel(golden, world, tmp_path):
    assert ms.main(["stitch", "--out-dir", str(golden["run"]), "--out", str(tmp_path / "mosaic.png"), "--preview-long", "64",
                    "--map-dump", str(HERE)]) == 0
    w, h, rows = map_png.decode_png((tmp_path / "mosaic.png").read_bytes())
    assert (w, h) == (world.width, world.height) and [bytes(r) for r in rows] == world.map_rows
    side = json.loads((tmp_path / "mosaic.json").read_text())
    assert side["map_dump_sha256"] and side["seam_report"]["worst"]["mad"] == 0.0 and side["scale"] == [12.0, 12.0] and side["offset"] == [0.0, -16.0]
    assert side["game"]["game_fp"] == "fp-1" and side["black_frames"] == [] and side["zoom"] == 0.487 and side["pitch"] == -48.2
    assert (tmp_path / "mosaic-preview.png").is_file()


def test_a_second_run_into_the_same_folder_is_refused_without_resume(golden, game, tmp_path):
    env = FakeEnv(game)
    rc = ms.main(["capture", "--out-dir", str(golden["run"]), "--attach-record", "x"], env_factory=lambda a: env)
    assert rc == ms.EXIT_USAGE and env.repl.sent == [] and env.go_ahead_calls == 0


def test_a_missing_clear_selection_warns_and_continues(game, tmp_path, capsys):
    game.has_clear = False
    rc, _ = capture(game, tmp_path, "--stops", "9,7")
    assert rc == 0 and game.selection_cleared is False
    assert "clearSelectionList is missing" in capsys.readouterr().out
    assert "selection" in " ".join(manifest_of(tmp_path)["restores"][-1]["left_in_place"])


def test_the_restore_plot_falls_back_from_the_capital_to_the_first_unit(game, tmp_path):
    game.capital = None
    assert capture(game, tmp_path, "--stops", "9,7")[0] == 0 and game.look == (5, 6)
    assert manifest_of(tmp_path)["originals"]["look_at"]["source"] == "the first unit's plot"
    g2 = FakeGame(game.world)
    g2.capital, g2.unit = None, None
    assert capture(g2, tmp_path, "--stops", "9,7", name="run2")[0] == 0
    m = manifest_of(tmp_path, "run2")
    assert m["originals"]["look_at"]["plot"] == [15, 12] and m["originals"]["look_at"]["source"].startswith("the map centre")
    assert [s["step"] for s in m["restores"][-1]["steps"]] == ["interface", "camera", "ortho", "look-at", "sight"]
    g3 = FakeGame(game.world)
    assert run(["capture", "--out-dir", str(tmp_path / "run3"), "--stops", "9,7", "--restore-plot", "7,8"], g3, tmp_path)[0] == 0
    assert g3.look == (7, 8) and manifest_of(tmp_path, "run3")["originals"]["look_at"]["source"] == "--restore-plot"


# ------------------------------------------------------------------------------------------------ MS2: calibration

def test_an_override_is_refused_unless_calibration_reports_a_square_plot(tmp_path, capsys):
    flat = ms.SyntheticWorld(GRID, 12, 9, WINDOW, offset=(0, -12), seed=5)      # 12 x 9 px per plot: not square
    for extra in ((), ("--zoom", "0.70", "--pitch", "-14.2")):
        g = FakeGame(flat)
        rc, env = capture(g, tmp_path, *extra, name="r" + str(len(extra)))
        assert rc == ms.EXIT_CALIBRATION and "not square" in capsys.readouterr().out
        m = manifest_of(tmp_path, "r" + str(len(extra)))
        assert m["calibration"]["square"] is False and m["frames"] == []
        assert g.iface == 0 and g.ortho is False and abs(g.zoom - ORIGINAL_ZOOM) < 1e-12        # the state was put back
    ok = FakeGame(ms.SyntheticWorld(GRID, 12, 12, WINDOW, offset=(0, -16), seed=5))
    rc, _ = capture(ok, tmp_path, "--zoom", "0.70", "--pitch", "-14.2", name="rok")
    m = manifest_of(tmp_path, "rok")
    assert rc == 0 and (m["params"]["zoom"], m["params"]["pitch"]) == (0.7, -14.2) and m["experiment"]["changed"] == ["pitch", "zoom"]


def test_the_calibration_bands_stop_the_run_before_the_capture(tmp_path, capsys):
    odd = ms.SyntheticWorld(GRID, 12, 12, WINDOW, offset=(0, -40), seed=5)         # the looked-at plot 3.3 plots above the centre
    g = FakeGame(odd)
    rc, env = capture(g, tmp_path)
    assert rc == ms.EXIT_CALIBRATION and "above the frame centre" in capsys.readouterr().out and manifest_of(tmp_path)["frames"] == []
    assert g.looks == 6 and g.grabs == 1 + 7         # preflight, five scale frames, two south-edge frames (read until two agree), and no stop was taken


def _south_edge_frames(world, bad: list[int]):
    """A grab hook: the first frames taken at the south-edge stop (plot row 0) are the world drawn ``bad`` pixels low, one per entry (a camera that is
    still moving although the poll said it was still, live 2026-12-09: the edge read 5 plots off once), then the true frame."""
    queue = list(bad)

    def hook(g, look, att):
        if look and look[1] == 0 and queue:
            return Grab(WINDOW[0], WINDOW[1], world.frame(*look, shift=(0, -queue.pop(0))), "fake")
        return None
    return hook


def test_a_south_edge_frame_taken_while_the_camera_still_moves_is_not_believed(world, tmp_path):
    g = FakeGame(world)
    g.grab_hook = _south_edge_frames(world, [60])                    # 5 plots of 12 px off, once; the next frame is right
    rc, env = capture(g, tmp_path, "--stops", "9,7")
    cal = manifest_of(tmp_path)["calibration"]
    assert rc == 0 and cal["offset_y"] == -16.0 and cal["notes"] == [] and cal["stitchable"] is True


def test_a_south_edge_that_never_holds_still_fails_the_calibration_naming_the_readings(world, tmp_path, capsys):
    g = FakeGame(world)
    g.grab_hook = _south_edge_frames(world, [40, 20, 60, 30, 50, 70])
    rc, _ = capture(g, tmp_path)
    cap = capsys.readouterr()
    out = cap.out + cap.err
    assert rc == ms.EXIT_CALIBRATION and "did not hold still" in out and "centre offset cannot be trusted" in out
    assert manifest_of(tmp_path)["frames"] == []


def test_a_supplied_centre_offset_replaces_the_south_edge_measurement(game, tmp_path):
    rc, _ = capture(game, tmp_path, "--centre-offset-y", "-16", "--stops", "9,7")
    m = manifest_of(tmp_path)
    assert rc == 0 and m["calibration"]["offset_y_source"] == "supplied with --centre-offset-y" and game.looks == 5 + 1


def test_a_featureless_view_gives_no_calibration(game, tmp_path, capsys):
    game.grab_hook = lambda g, look, att: Grab(WINDOW[0], WINDOW[1], [bytes((70, 80, 90)) * 320] * 200, "fake") if att == 1 and g.looks > 0 else None
    rc, _ = capture(game, tmp_path)
    assert rc in (ms.EXIT_CAPTURE, ms.EXIT_CALIBRATION)


def test_selfcheck_live_calibrates_and_restores_without_capturing(game, tmp_path):
    rc, env = run(["selfcheck", "--live", "--out-dir", str(tmp_path / "run")], game, tmp_path)
    m = manifest_of(tmp_path)
    assert rc == 0 and m["frames"] == [] and m["calibration"]["px_per_plot_x"] == 12.0
    assert game.iface == 0 and game.ortho is False and game.look == (3, 4)
    assert game.grabs == 1 + 7                              # preflight + calibration only (the south edge is read twice)
    # a capture can continue that folder and reuses its calibration
    looks = game.looks
    assert run(["capture", "--resume", "--out-dir", str(tmp_path / "run")], game, tmp_path)[0] == 0
    assert game.looks - looks == 6 and len(manifest_of(tmp_path)["frames"]) == 6


# ------------------------------------------------------------------------------------------------ MS2: checkpoint, resume, hang

def test_the_manifest_is_checkpointed_after_every_frame(game, tmp_path, monkeypatch):
    seen = []
    real = ms.atomic_write_json

    def spy(path, doc):
        seen.append(len(doc["frames"]))
        real(path, doc)

    monkeypatch.setattr(ms, "atomic_write_json", spy)
    assert capture(game, tmp_path)[0] == 0
    assert all(n in seen for n in range(0, 7)) and not list((tmp_path / "run").glob("*.tmp"))


def test_a_game_that_exits_stops_the_run_and_restores_nothing_then_resume_finishes(game, tmp_path, capsys):
    game.die_after_looks = 6 + 3                        # calibration takes six looks, then three stops
    rc, env = capture(game, tmp_path)
    assert rc == ms.EXIT_REFUSED and "go-ahead ended" in capsys.readouterr().err
    m = manifest_of(tmp_path)
    assert len(m["frames"]) == 3 and m["restores"][-1]["steps"] == [] and "gone" in m["restores"][-1]["note"]
    assert not any(t.startswith("restore-") for t in env.repl.tags)
    assert game.revealed and game.iface == 2 and game.ortho is True                    # left as it was: nothing was restored
    # the next game with the same world: resume keeps the frames, takes the rest, and restores the TRUE originals
    game.gone, game.die_after_looks = False, None
    looks = game.looks
    rc, env2 = run(["capture", "--resume", "--out-dir", str(tmp_path / "run")], game, tmp_path)
    m = manifest_of(tmp_path)
    assert rc == 0 and len(m["frames"]) == 6 and game.looks - looks == 3 and len(m["attach_history"]) == 1
    assert game.iface == 0 and abs(game.zoom - ORIGINAL_ZOOM) < 1e-12 and game.ortho is False
    assert [f["plot"] for f in m["frames"]][:3] == m["stops"][:3]
    assert m["originals"]["zoom"]["value"] == ORIGINAL_ZOOM


def test_resume_refuses_changed_parameters_a_different_map_and_another_game(game, tmp_path, capsys):
    game.die_after_looks = 6 + 2
    capture(game, tmp_path)
    game.gone, game.die_after_looks = False, None
    base = ["capture", "--resume", "--out-dir", str(tmp_path / "run")]
    for extra in (["--zoom", "0.6"], ["--crop-fraction", "0.5"], ["--no-reveal"], ["--interface", "show"], ["--keep-uncropped"], ["--fog-back"]):
        looks = game.looks
        rc, env = run([*base, *extra], game, tmp_path)
        assert rc == ms.EXIT_USAGE and "refuses changed parameters" in capsys.readouterr().err, extra
        assert game.looks == looks and not any(t in env.repl.tags for t in ("camera-setup", "reveal", "look"))
    game.fields["game_fp"] = "another-game"
    rc, _ = run(base, game, tmp_path)
    assert rc == ms.EXIT_USAGE and "fingerprint" in capsys.readouterr().err
    other = FakeGame(ms.SyntheticWorld((31, 24), 12, 12, WINDOW, offset=(0, -16), seed=5))
    assert run(base, other, tmp_path)[0] == ms.EXIT_USAGE
    assert run(["capture", "--resume", "--out-dir", str(tmp_path / "nothing")], game, tmp_path)[0] == ms.EXIT_USAGE


def test_a_resume_refuses_to_overwrite_a_frame_that_differs_from_its_hash(game, tmp_path, capsys):
    game.die_after_looks = 6 + 2
    capture(game, tmp_path)
    game.gone, game.die_after_looks = False, None
    victim = tmp_path / "run" / manifest_of(tmp_path)["frames"][0]["file"]
    victim.write_bytes(b"changed")
    rc, _ = run(["capture", "--resume", "--out-dir", str(tmp_path / "run")], game, tmp_path)
    assert rc == ms.EXIT_USAGE and "not overwritten" in capsys.readouterr().err and victim.read_bytes() == b"changed"


def test_a_request_that_times_out_once_is_retried(game, tmp_path, capsys):
    game.flaky_at_look = 8
    rc, env = capture(game, tmp_path)
    assert rc == 0 and "retrying once" in capsys.readouterr().out
    assert env.repl.tags.count("look-timeout") == 1 and len(manifest_of(tmp_path)["frames"]) == 6


def test_a_request_that_times_out_twice_stops_with_one_best_effort_restore(game, tmp_path, capsys):
    game.hang_at_look = 8
    rc, env = capture(game, tmp_path)
    err = capsys.readouterr()
    assert rc == ms.EXIT_REPL and "did not answer in time, twice" in err.err
    tags = env.repl.tags
    assert tags.count("look-timeout") == 2 and tags[-1] == "restore-all" and tags.count("restore-all") == 1
    assert not any(t in tags for t in ("restore-interface", "restore-camera"))                  # one request, not the step-by-step restore
    m = manifest_of(tmp_path)
    assert m["restores"][-1]["single_request"] is True and len(m["frames"]) == 1 and m["finished"]
    assert game.iface == 0 and game.ortho is False
    assert "restore interface" in err.out and "left in place" in err.out                       # what was and was not restored is printed


def test_another_console_failure_stops_the_run_and_restores(game, tmp_path, capsys):
    env = FakeEnv(game)
    real = env.repl.request

    def refuse(code, **kw):
        if "# mapshot:reveal" in code:
            return 5, "", "refused"
        return real(code, **kw)

    env.repl.request = refuse
    rc, _ = capture(game, tmp_path, env=env)
    assert rc == ms.EXIT_REPL and "write mode off?" in capsys.readouterr().err
    assert game.iface == 0 and game.ortho is False


# ------------------------------------------------------------------------------------------------ MS2: the blank-frame rule

def grey_frame():
    return Grab(WINDOW[0], WINDOW[1], [bytes((90, 90, 90)) * WINDOW[0]] * WINDOW[1], "fake")


def black_frame(tint=0):
    return Grab(WINDOW[0], WINDOW[1], [bytes((tint, tint, tint)) * WINDOW[0]] * WINDOW[1], "fake")


def test_a_flat_frame_is_grabbed_once_more_and_flagged(game, tmp_path):
    seen = set()

    def hook(g, look, att):
        if look == (28, 7) and att == 1:
            seen.add(look)
            return grey_frame()
        return None

    game.grab_hook = hook
    rc, _ = capture(game, tmp_path)
    frames = {tuple(f["plot"]): f for f in manifest_of(tmp_path)["frames"]}
    assert rc == 0 and seen and frames[(28, 7)]["flags"] == ["regrabbed"] and frames[(28, 7)]["kind"] == "ok"


def test_a_flat_frame_twice_fails_the_run(game, tmp_path, capsys):
    game.grab_hook = lambda g, look, att: grey_frame() if look == (28, 7) else None
    rc, _ = capture(game, tmp_path)
    assert rc == ms.EXIT_CAPTURE and "one colour fills" in capsys.readouterr().err
    assert game.iface == 0 and game.ortho is False and len(manifest_of(tmp_path)["frames"]) == 5     # restored; the frames so far are kept


def test_the_same_pixels_as_the_previous_stop_fail_when_the_look_at_moved(game, tmp_path, capsys):
    first = {}

    def hook(g, look, att):
        if look == (28, 7):
            return Grab(WINDOW[0], WINDOW[1], first["rows"], "fake")      # the previous stop's picture again
        if look == (9, 7):
            first["rows"] = g.world.frame(*look)
        return None

    game.grab_hook = hook
    stops = "9,7;28,7"
    rc, _ = capture(game, tmp_path, "--stops", stops)
    assert rc == ms.EXIT_CAPTURE and "same pixels as the previous stop" in capsys.readouterr().err


def test_a_grab_error_is_retried_once_then_fails(game, tmp_path, capsys):
    def once(g, look, att):
        if look == (9, 7) and att == 1:
            raise GrabError("import: no picture")

    game.grab_hook = once
    rc, _ = capture(game, tmp_path, "--stops", "9,7")
    assert rc == 0 and manifest_of(tmp_path)["frames"][0]["flags"] == ["regrabbed"]
    game2 = FakeGame(game.world)

    def always(g, look, att):
        if look == (9, 7):
            raise GrabError("import: no picture")

    game2.grab_hook = always
    rc, _ = capture(game2, tmp_path, "--stops", "9,7", name="run2")
    assert rc == ms.EXIT_CAPTURE and "grab error" in capsys.readouterr().err


def test_black_frames_are_accepted_and_listed_by_stop(world, tmp_path):
    g = FakeGame(world)
    g.grab_hook = lambda g_, look, att: black_frame() if look and look[1] == 23 else (black_frame(5) if look == (28, 18) else None)
    rc, _ = capture(g, tmp_path)
    m = manifest_of(tmp_path)
    assert rc == 0 and len(m["frames"]) == 6
    kinds = {tuple(f["plot"]): f["kind"] for f in m["frames"]}
    assert kinds[(9, 23)] == kinds[(28, 23)] == "pure-black"     # two identical black frames in a row: legitimate, not the same-hash fault
    assert kinds[(28, 18)] == "near-black" and sum(k != "ok" for k in kinds.values()) == 3
    assert ms.main(["stitch", "--out-dir", str(tmp_path / "run"), "--out", str(tmp_path / "m.png"), "--no-seams"]) == 0
    side = json.loads((tmp_path / "m.json").read_text())
    assert sorted(b["plot"] for b in side["black_frames"]) == [[9, 23], [28, 18], [28, 23]]


def test_a_frame_of_another_size_fails_the_run(game, tmp_path, capsys):
    game.grab_hook = lambda g, look, att: Grab(100, 100, [bytes(300)] * 100, "fake") if look == (28, 7) else None
    rc, _ = capture(game, tmp_path, "--stops", "9,7;28,7")
    assert rc == ms.EXIT_CAPTURE and "window changed size" in capsys.readouterr().err


# ------------------------------------------------------------------------------------------------ MS2: restore

def test_restore_puts_back_a_run_that_was_cut_short(game, tmp_path):
    game.die_after_looks = 6 + 2
    capture(game, tmp_path)
    assert game.iface == 2 and game.ortho is True
    game.gone = False
    rc, env = run(["restore", "--out-dir", str(tmp_path / "run")], game, tmp_path)
    m = manifest_of(tmp_path)
    assert rc == 0 and game.iface == 0 and game.ortho is False and abs(game.zoom - ORIGINAL_ZOOM) < 1e-12 and game.look == (3, 4)
    assert len(m["restores"]) == 2 and [s["step"] for s in m["restores"][-1]["steps"]] == ["interface", "camera", "ortho", "look-at", "sight"]
    assert env.repl.tags[0] == "read-state"
    game.gone = True
    rc, env = run(["restore", "--out-dir", str(tmp_path / "run")], game, tmp_path)
    assert rc == 0 and not any(t.startswith("restore-") for t in env.repl.tags)        # the game is gone: nothing is sent


def test_restore_needs_the_go_ahead_and_a_manifest_with_originals(game, tmp_path):
    (tmp_path / "run").mkdir()
    (tmp_path / "run" / ms.MANIFEST_NAME).write_text(json.dumps({"schema": ms.SCHEMA, "version": 1, "originals": None, "params": {}}))
    assert run(["restore", "--out-dir", str(tmp_path / "run")], game, tmp_path)[0] == ms.EXIT_USAGE
    assert run(["restore", "--out-dir", str(tmp_path / "run")], game, tmp_path, go_ahead=False)[0] in (ms.EXIT_USAGE, ms.EXIT_REFUSED)
    game.die_after_looks = 6 + 2
    capture(game, tmp_path, name="cut")
    rc, env = run(["restore", "--out-dir", str(tmp_path / "cut")], game, tmp_path, go_ahead=False)
    assert rc == ms.EXIT_REFUSED and env.repl.sent == []


def test_a_restore_step_that_fails_prints_the_manual_fix(game, tmp_path, capsys):
    env = FakeEnv(game)
    real = env.repl.answer

    def answer(tag, code):
        if tag == "restore-ortho":
            return "step_failed=ortho\n"
        return real(tag, code)

    env.repl.answer = answer
    rc, _ = capture(game, tmp_path, "--stops", "9,7", env=env)
    out = capsys.readouterr().out
    steps = {s["step"]: s for s in manifest_of(tmp_path)["restores"][-1]["steps"]}
    assert steps["ortho"]["status"] == "failed" and steps["look-at"]["status"] == "restored"       # one failure does not skip the others
    assert "MANUAL FIX for ortho" in out


def test_a_camera_whose_read_back_differs_is_not_reported_as_restored(game, tmp_path, capsys):
    env = FakeEnv(game)
    real = env.repl.answer

    def answer(tag, code):
        out = real(tag, code)
        if tag == "restore-camera":
            game.zoom = ORIGINAL_ZOOM + 0.1          # the game did not take the zoom back
        return out

    env.repl.answer = answer
    capture(game, tmp_path, "--stops", "9,7", env=env)
    out = capsys.readouterr().out
    steps = {s["step"]: s for s in manifest_of(tmp_path)["restores"][-1]["steps"]}
    assert steps["camera"]["status"] == "sent, read-back differs" and steps["camera"]["readback_equals_originals"] is False
    assert "MANUAL FIX for camera" in out


# ------------------------------------------------------------------------------------------------ MS3: the diagnosis flags

def test_stops_takes_exactly_those_plots_and_records_the_experiment(game, tmp_path):
    rc, _ = capture(game, tmp_path, "--stops", "9,7;28,18", "--label", "A and B")
    m = manifest_of(tmp_path)
    assert rc == 0 and m["stops"] == [[9, 7], [28, 18]] and [f["plot"] for f in m["frames"]] == [[9, 7], [28, 18]]
    assert m["experiment"] == {"experiment": True, "changed": ["stops"], "label": "A and B", "values": {"stops": [[9, 7], [28, 18]]}}
    assert m["params"]["stops"] == [[9, 7], [28, 18]]


@pytest.mark.parametrize("bad", ["", "9", "9,7,3", "a,b", "30,0", "0,24", "-1,2", "9,7;x"])
def test_stops_refuses_a_plot_outside_the_map_or_malformed(game, tmp_path, bad):
    rc, env = capture(game, tmp_path, "--stops", bad)
    assert rc == ms.EXIT_USAGE and not any(t in env.repl.tags for t in ("camera-setup", "look"))
    assert game.iface == 0 and game.revealed is False


def test_keep_uncropped_keeps_every_full_window_frame(game, tmp_path):
    rc, _ = capture(game, tmp_path, "--stops", "9,7", "--keep-uncropped")
    m = manifest_of(tmp_path)
    rec = m["frames"][0]
    assert rc == 0 and rec["full_file"] == "full-0009_0007.png" and m["params"]["keep_uncropped"] is True
    w, h, _rows = map_png.decode_png((tmp_path / "run" / rec["full_file"]).read_bytes())
    assert (w, h) == WINDOW and ms.sha256_bytes((tmp_path / "run" / rec["full_file"]).read_bytes()) == rec["full_sha256"]
    assert m["experiment"]["changed"] == ["keep_uncropped", "stops"]
    capture(FakeGame(game.world), tmp_path, "--stops", "9,7", name="plain")
    assert not list((tmp_path / "plain").glob("full-*"))


def test_interface_show_leaves_the_interface_alone(game, tmp_path):
    rc, env = capture(game, tmp_path, "--stops", "9,7", "--interface", "show")
    m = manifest_of(tmp_path)
    assert rc == 0 and "hide-interface" not in env.repl.tags and "restore-interface" not in env.repl.tags and game.iface == 0
    assert m["params"]["interface"] == "show" and "interface" in m["experiment"]["changed"]
    assert [s["step"] for s in m["restores"][-1]["steps"]][0] == "camera"
    g2 = FakeGame(game.world)
    capture(g2, tmp_path, "--stops", "9,7", "--interface", "hide", name="hide")
    assert g2.iface == 0                                     # hidden during the run, back at the end


def test_no_reveal_skips_the_reveal_call_and_leaves_nothing_revealed(game, tmp_path):
    rc, env = capture(game, tmp_path, "--stops", "9,7", "--no-reveal")
    m = manifest_of(tmp_path)
    assert rc == 0 and "reveal" not in env.repl.tags and "fog-off" in env.repl.tags and game.revealed is False
    assert m["params"]["reveal"] is False and "reveal" in m["experiment"]["changed"]
    assert not any("revealed" in line for line in m["restores"][-1]["left_in_place"])


def test_fog_back_sets_the_fog_on_again_at_the_end(game, tmp_path):
    rc, env = capture(game, tmp_path, "--stops", "9,7", "--fog-back")
    m = manifest_of(tmp_path)
    assert rc == 0 and game.fog is True and [s["step"] for s in m["restores"][-1]["steps"]][-2] == "fog"
    assert next(s for s in m["restores"][-1]["steps"] if s["step"] == "fog")["basis"] == "assumed" and m["params"]["fog_back"] is True
    g2 = FakeGame(game.world)
    capture(g2, tmp_path, "--stops", "9,7", name="plain")
    assert g2.fog is False                                    # left in place by default
    assert "the fog of war stays off" in " ".join(manifest_of(tmp_path, "plain")["restores"][-1]["left_in_place"])


def test_zoom_and_pitch_flags_reach_the_camera_and_the_manifest(game, tmp_path):
    rc, env = capture(game, tmp_path, "--stops", "9,7", "--zoom", "0.70", "--pitch", "-14.2")
    m = manifest_of(tmp_path)
    cam = next(c for t, _w, c in env.repl.sent if t == "camera-setup")
    assert rc == 0 and "SetZoom(0.7)" in cam and "SetBasePitch(-14.2)" in cam and m["params"]["zoom"] == 0.7
    assert m["experiment"]["values"] == {"pitch": -14.2, "stops": [[9, 7]], "zoom": 0.7}
    for flag, value in (("--zoom", "3"), ("--pitch", "120"), ("--zoom", "nan")):
        g2 = FakeGame(game.world)
        rc, e2 = capture(g2, tmp_path, "--stops", "9,7", flag, value, name="bad" + flag)
        assert rc == ms.EXIT_USAGE and e2.repl.sent == []


def test_perspective_is_an_experiment_that_needs_stops_and_is_not_stitchable(game, tmp_path, capsys):
    assert capture(game, tmp_path, "--perspective")[0] == ms.EXIT_USAGE
    rc, env = capture(game, tmp_path, "--perspective", "--stops", "9,7", name="p")
    cam = next(c for t, _w, c in env.repl.sent if t == "camera-setup")
    assert rc == 0 and "setOrthoCamera" not in cam and game.ortho is False
    assert "ortho" not in [s["step"] for s in manifest_of(tmp_path, "p")["restores"][-1]["steps"]]


def test_an_experiment_run_records_a_calibration_out_of_band_instead_of_stopping(tmp_path, capsys):
    flat = FakeGame(ms.SyntheticWorld(GRID, 12, 9, WINDOW, offset=(0, -12), seed=5))
    rc, _ = capture(flat, tmp_path, "--stops", "9,7", "--zoom", "0.7", "--pitch", "-14.2")
    m = manifest_of(tmp_path)
    assert rc == 0 and m["calibration"]["stitchable"] is False and m["calibration"]["notes"] and len(m["frames"]) == 1
    assert ms.main(["stitch", "--out-dir", str(tmp_path / "run"), "--out", str(tmp_path / "x.png")]) == ms.EXIT_USAGE


# ------------------------------------------------------------------------------------------------ the harness around it

def test_picture_facts_has_a_near_black_option(tmp_path):
    w, h = 64, 64

    def png(name, rows):
        path = tmp_path / name
        capture_mod.write_png(path, w, h, rows)
        return path

    black = png("black.png", [bytes(3 * w)] * h)
    near = png("near.png", [bytes((4, 4, 4)) * w] * h)
    grey = png("grey.png", [bytes((90, 90, 90)) * w] * h)
    spotted = [bytearray(3 * w) for _ in range(h)]
    spotted[10][30:33] = b"\xff\xff\xff"
    spot = png("spot.png", [bytes(r) for r in spotted])
    lit = [bytearray(bytes((200, 10, 10)) * w) for _ in range(h)]
    lit[5][9:12] = b"\x00\x00\x00"
    bright_dominant = png("bright.png", [bytes(r) for r in lit])
    for p in (black, near, grey, spot):
        with pytest.raises(capture_mod.CaptureProblem):
            capture_mod.picture_facts(p)                                  # the default is unchanged: flat, dominant, near-black all refused
    assert capture_mod.picture_facts(black, near_black=True)["near_black"] is True
    assert capture_mod.picture_facts(near, near_black=True)["near_black"] is True
    assert capture_mod.picture_facts(spot, near_black=True)["near_black"] is True
    with pytest.raises(capture_mod.CaptureProblem):
        capture_mod.picture_facts(grey, near_black=True)                  # a flat colour that is not near black is still a failed grab
    with pytest.raises(capture_mod.CaptureProblem):
        capture_mod.picture_facts(bright_dominant, near_black=True)
    textured = png("tex.png", [bytes(r) for r in ms.synth_world(w, h, 3)])
    assert "near_black" not in capture_mod.picture_facts(textured, near_black=True)


def test_the_real_grab_asks_for_the_near_black_option(tmp_path, monkeypatch):
    calls = []

    def fake_capture(method, wid, geo, part, timeout, near_black=False):
        calls.append((method, near_black))
        capture_mod.write_png(part, 8, 4, [bytes(range(24))] * 4)
        return {}

    monkeypatch.setattr(capture_mod, "capture_with", fake_capture)
    env = ms.RealEnv(argparse.Namespace(method="auto", capture_timeout=5.0))
    env.window, env.part = ("0x1", {"width": 8, "height": 4, "x": 0, "y": 0}, "Civ"), tmp_path / ".part.png"
    g = env.grab()
    assert calls == [("import", True)] and (g.width, g.height, g.method) == (8, 4, "import") and not env.part.exists()
    assert env.method == "import"

    def failing(method, wid, geo, part, timeout, near_black=False):
        raise capture_mod.CaptureProblem("blank")

    monkeypatch.setattr(capture_mod, "capture_with", failing)
    env.method, env.args = None, argparse.Namespace(method="xwd", capture_timeout=5.0)
    with pytest.raises(GrabError):
        env.grab()
    assert not env.part.exists()


def test_the_real_grab_falls_through_to_another_method_for_a_frame_the_first_cannot_take(tmp_path, monkeypatch):
    """Live, 2026-12-09: `import` produced a PNG the reader refuses (not 8-bit) for one stop, twice, and the run stopped at frame 131 of 203."""
    calls = []

    def fake_capture(method, wid, geo, part, timeout, near_black=False):
        calls.append(method)
        if method == "import" and len(calls) > 1:
            raise capture_mod.CaptureProblem("the PNG is not 8-bit grey/RGB/RGBA without interlacing")
        capture_mod.write_png(part, 8, 4, [bytes(range(24))] * 4)
        return {}

    monkeypatch.setattr(capture_mod, "capture_with", fake_capture)
    env = ms.RealEnv(argparse.Namespace(method="auto", capture_timeout=5.0))
    env.window, env.part = ("0x1", {"width": 8, "height": 4, "x": 0, "y": 0}, "Civ"), tmp_path / ".part.png"
    assert env.grab().method == "import" and env.method == "import"
    g = env.grab()
    assert calls[1:3] == ["import", capture_mod.CAPTURE_METHODS[1] if capture_mod.CAPTURE_METHODS[0] == "import" else capture_mod.CAPTURE_METHODS[0]]
    assert g.method != "import" and env.method == "import" and not env.part.exists()      # the pin stays on the first method
    env.args = argparse.Namespace(method="import", capture_timeout=5.0)
    with pytest.raises(GrabError):
        env.grab()                                                          # an explicit --method never falls through


def test_the_driver_wires_mapshot(capsys):
    assert spike.main(["mapshot", "selfcheck"]) == 0
    assert "selfcheck: PASS" in capsys.readouterr().out
    assert spike.main(["mapshot", "seams"]) == 2                    # argparse: --out-dir or --manifest
    text = (SOURCE.parent / "civ4-test").read_text()
    assert "mapshot" in text.split("spike needs")[1].split("\n")[0] and "| mapshot |" in text


def test_the_module_names_no_way_to_end_or_interrupt_a_process():
    text = SOURCE.read_text()
    for word in ("signal", "kill", "SIGTERM", "SIGKILL", "terminate", "os.kill", "killpg", "ptrace", "winedbg", "pkill", "subprocess"):
        assert word not in text, word
    names = set()
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            names |= {a.name.split(".")[0] for a in node.names} | ({node.module.split(".")[0]} if isinstance(node, ast.ImportFrom) and node.module else set())
    assert "signal" not in names and "subprocess" not in names and "ctypes" not in names


def test_the_module_is_standard_library_plus_the_harness_only():
    import sys

    harness = {p.stem for p in SOURCE.parent.glob("*.py")}
    tree = ast.parse(SOURCE.read_text())
    seen = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            seen |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            seen.add(node.module.split(".")[0])
    third = {n for n in seen if n not in sys.stdlib_module_names and n not in harness and n != "__future__"}
    assert not third, third


def test_it_commits_no_machine_path_or_scratch_reference():
    text = SOURCE.read_text()
    scratch = "." + "ai-" + "scratchpad"            # spelled in two pieces: the repository-wide scan would flag this file otherwise
    assert scratch not in text and not re.search(r"(?<![\w.])/(data|home)/|sprint-[0-9a-f]{8}", text)


# ------------------------------------------------------------------------------------------------ the MS4 fixes

def test_an_orphan_frame_stops_a_resume_naming_the_file_and_nothing_is_changed(game, tmp_path, capsys):
    game.die_after_looks = 6 + 2
    capture(game, tmp_path)
    game.gone, game.die_after_looks = False, None
    run_dir = tmp_path / "run"
    listed = {f["file"] for f in manifest_of(tmp_path)["frames"]}
    orphan = run_dir / "frame-0028_0018.png"                        # written, then the process was cut off before the checkpoint
    assert orphan.name not in listed
    orphan.write_bytes(b"half a story")
    env = FakeEnv(game)
    rc, _ = run(["capture", "--resume", "--out-dir", str(run_dir)], game, tmp_path, env)
    err = capsys.readouterr().err
    assert rc == ms.EXIT_USAGE and "frame-0028_0018.png" in err and "Move or delete them by hand" in err
    assert orphan.read_bytes() == b"half a story"                   # never overwritten
    assert not any(t in env.repl.tags for t in ("camera-setup", "hide-interface", "reveal", "look"))
    full = run_dir / "full-0001_0001.png"
    full.write_bytes(b"x")
    rc, _ = run(["capture", "--resume", "--out-dir", str(run_dir)], game, tmp_path)
    err = capsys.readouterr().err
    assert rc == ms.EXIT_USAGE and "frame-0028_0018.png, full-0001_0001.png" in err
    orphan.rename(run_dir / "frame-0028_0018.png.orphan")           # the manual step the message names
    full.rename(run_dir / "full-0001_0001.png.orphan")
    (run_dir / "notes.png").write_bytes(b"not a frame of this run's naming")      # other files are not orphans
    assert run(["capture", "--resume", "--out-dir", str(run_dir)], game, tmp_path)[0] == 0
    assert len(manifest_of(tmp_path)["frames"]) == 6


def make_profile_run(tmp_path, game_record="running", locked=True, name="owner-run", pid=None, pid_start=None):
    """A profile run folder as the run's apply and its launch leave it: `run.json`, the run lock (held by this run unless `locked` is
    False) and (by default) the record of the game the launch started, here the test process itself."""
    import profile_run as pr
    import run_lock
    import run_record as rr

    run_dir = tmp_path / name
    run_dir.mkdir()
    root = tmp_path / f"root-{name}"
    run = pr.Run(run_dir, "20261214-000000-aaaa", "test-20261214-000000-aaaa", pr.Target("steam", tmp_path / "game", False), root,
                 manager_bin="/fake/civ4ml-manager", manager_sha256="0" * 64)
    run.save()
    if locked:
        run_lock.acquire(root, run.run_id, run_dir)
    if game_record == "launching":
        rr.begin_launch(run_dir, 1, 0.0)
    elif game_record == "running":
        me = os.getpid()
        record_own_game(run_dir, me if pid is None else pid, pid_start or run_lock.pid_start(me), 1, 0.0)
    return run_dir


class State:
    def __init__(self, state="running", pids=None):
        self.state, self.pids = state, (pids if pids is not None else (os.getpid(),))


def test_a_profile_runs_game_is_accepted_while_the_run_lock_holds_its_id(tmp_path, monkeypatch):
    import common
    import run_lock

    run_dir = make_profile_run(tmp_path)
    ident = ms.run_game_ident(run_dir, lambda: State())
    assert ident["pid"] == os.getpid() and ident["pid_start"] == run_lock.pid_start(os.getpid())
    assert ident["kind"] == "profile-run" and ident["run_id"] == "20261214-000000-aaaa" and ident["record"].endswith("run-game.json")
    assert "approval" not in ident
    env = ms.RealEnv(argparse.Namespace(attach_record=None, run_dir=str(run_dir)))
    monkeypatch.setattr(common, "game_state", lambda: State())
    assert env.go_ahead()["pid"] == os.getpid() and env.game_alive(ident)


@pytest.mark.parametrize("case", ["no-run", "lock-released", "foreign-lock", "no-record", "still-launching", "no-game", "two-games", "different-pid",
                                  "same-pid-other-start", "owners-own-later-game", "both-options", "damaged", "damaged-record"])
def test_a_profile_run_is_refused_unless_it_holds_the_lock_and_the_game_is_the_one_the_launch_recorded(tmp_path, case):
    state = State()
    kw = {"locked": case not in ("lock-released", "foreign-lock")}
    if case == "no-record":
        kw["game_record"] = None
    elif case == "still-launching":
        kw["game_record"] = "launching"
    elif case == "different-pid":
        kw["pid"] = os.getpid() + 1
    elif case == "owners-own-later-game":                           # the run's game ended; the owner started another with a pid of its own
        kw.update(pid=os.getpid() + 7, pid_start="123456789")
    elif case == "same-pid-other-start":
        kw["pid_start"] = "1"
    run_dir = make_profile_run(tmp_path, **kw)
    if case == "no-run":
        run_dir = tmp_path / "empty"
        run_dir.mkdir()
    elif case == "foreign-lock":                                    # another run holds the lock now
        import run_lock

        run_lock.acquire(tmp_path / "root-owner-run", "20261214-000000-bbbb", tmp_path / "other")
    elif case == "no-game":
        state = State("absent", ())
    elif case == "two-games":
        state = State(pids=(os.getpid(), os.getpid() + 1))
    elif case == "damaged":
        (run_dir / "run.json").write_text("{not json")
    elif case == "damaged-record":
        (run_dir / "run-game.json").write_text("{not json")
    with pytest.raises(ShotStop) as e:
        if case == "both-options":
            ms.RealEnv(argparse.Namespace(attach_record=str(tmp_path / "attach-record.json"), run_dir=str(run_dir))).go_ahead()
        else:
            ms.run_game_ident(run_dir, lambda: state)
    assert e.value.code == ms.EXIT_REFUSED and "NO GO-AHEAD" in str(e.value) and "Nothing was sent" in str(e.value)
    if case in ("different-pid", "owners-own-later-game"):
        assert "not the run's game" in str(e.value)
    if case == "same-pid-other-start":
        assert "reused" in str(e.value)
    if case == "no-record":
        assert "has not recorded one" in str(e.value)


def test_restore_works_after_the_runs_lock_is_gone_but_only_for_the_recorded_game(tmp_path):
    import run_record as rr

    run_dir = make_profile_run(tmp_path, locked=False)              # the run's lock is gone
    with pytest.raises(ShotStop) as e:
        ms.run_game_ident(run_dir, lambda: State())                 # a capture needs the live run
    assert e.value.code == ms.EXIT_REFUSED
    ident = ms.run_game_ident(run_dir, lambda: State(), restore=True)
    assert ident["pid"] == os.getpid() and ident["game_record"].endswith("run-game.json")
    env = ms.RealEnv(argparse.Namespace(attach_record=None, run_dir=str(run_dir), command="restore"))
    import common

    orig = common.game_state
    common.game_state = lambda: State()
    try:
        assert env.go_ahead()["pid"] == os.getpid()
        env.args.command = "capture"
        with pytest.raises(ShotStop):
            env.go_ahead()
    finally:
        common.game_state = orig
    for other in (State(pids=(os.getpid() + 1,)), State("absent", ()), State(pids=(os.getpid(), os.getpid() + 1))):
        with pytest.raises(ShotStop) as e:
            ms.run_game_ident(run_dir, lambda: other, restore=True)
        assert e.value.code == ms.EXIT_REFUSED
    rr.begin_launch(run_dir, 1, 0.0)                                # a relaunch is starting: no recorded game yet
    with pytest.raises(ShotStop):
        ms.run_game_ident(run_dir, lambda: State(), restore=True)
    with pytest.raises(ShotStop):                                   # without a run folder there is nothing to restore from
        ms.run_game_ident(tmp_path / "nowhere", lambda: State(), restore=True)


def test_a_run_whose_lock_belongs_to_a_later_run_is_refused_for_a_capture(tmp_path):
    import run_lock

    run_dir = make_profile_run(tmp_path)
    assert run_lock.release(tmp_path / "root-owner-run", "20261214-000000-aaaa")
    run_lock.acquire(tmp_path / "root-owner-run", "20261214-000000-cccc", tmp_path / "later")
    with pytest.raises(ShotStop) as e:
        ms.run_game_ident(run_dir, lambda: State())
    assert e.value.code == ms.EXIT_REFUSED and "is not run 20261214-000000-aaaa's" in str(e.value)


def test_the_cli_takes_a_profile_run_in_place_of_an_attach_record(tmp_path):
    args = ms.build_parser().parse_args(["capture", "--run-dir", str(tmp_path), "--out-dir", str(tmp_path / "o")])
    assert args.run_dir == str(tmp_path) and args.out_dir == str(tmp_path / "o") and args.attach_record is None
    rc = ms.main(["capture", "--out-dir", str(tmp_path / "run2"), "--work-dir", str(tmp_path), "--run-dir", str(tmp_path / "none")])
    assert rc == ms.EXIT_REFUSED and not (tmp_path / "run2" / ms.MANIFEST_NAME).exists()


def test_the_experiment_rule_for_a_non_square_pair_is_stated_in_the_help_and_the_manifest(tmp_path):
    capture_parser = ms.build_parser()._subparsers._group_actions[0].choices["capture"]
    helps = " ".join(a.help for a in capture_parser._actions if a.dest in ("stops", "zoom", "pitch"))
    assert "recorded as not stitchable" in helps and "refused (exit 10)" in helps and "square" in helps
    flat = FakeGame(ms.SyntheticWorld(GRID, 12, 9, WINDOW, offset=(0, -12), seed=5))
    rc, _ = capture(flat, tmp_path, "--stops", "9,7", "--zoom", "0.7", "--pitch", "-14.2")
    cal = manifest_of(tmp_path)["calibration"]
    assert rc == 0 and cal["stitchable"] is False and any("experiment (--stops)" in n and "not stitchable" in n for n in cal["notes"])
    rc, _ = capture(FakeGame(flat.world), tmp_path, "--zoom", "0.7", "--pitch", "-14.2", name="no-stops")
    assert rc == ms.EXIT_CALIBRATION                                     # without --stops the same pair is refused


# ------------------------------------------------------------------------------------------------ the MS5 calibration fix

def test_the_estimators_y_range_is_shorter_than_a_span_of_four_plots_in_the_real_window():
    """The proof for the live failure: in a 2048 x 1152 window the shift search reaches 608 px in x but only 344 px in y, and a span of four
    plots at 123 px per plot is 492 px, so x was found (123.00, confidence 3 to 4) and y was not (61 to 87 px, confidence about 1)."""
    assert (ms.max_shift(2048, 1152, "x"), ms.max_shift(2048, 1152, "y")) == (608, 344)
    assert 4 * 123 <= ms.max_shift(2048, 1152, "x") and 4 * 123 > ms.max_shift(2048, 1152, "y")
    assert ms.span_for(123.0, 2048, 1152, "y") == 2 and ms.span_for(123.0, 2048, 1152, "x") == 3
    assert ms.span_for(123.0, 1280, 720, "y") == 1 and ms.span_for(5.0, 2048, 1152, "x") == 4


def test_calibration_measures_a_scale_whose_four_plot_span_is_beyond_the_shift_search(tmp_path):
    big = ms.SyntheticWorld(GRID, 20, 20, WINDOW, offset=(0, -26), seed=5)        # 4 x 20 = 80 px in y, the search reaches 60
    g = FakeGame(big)
    rc, _ = capture(g, tmp_path, "--stops", "9,7")
    cal = manifest_of(tmp_path)["calibration"]
    assert rc == 0 and (cal["px_per_plot_x"], cal["px_per_plot_y"]) == (20.0, 20.0) and cal["offset_y"] == -26.0
    assert cal["attempts"][0]["spans"] == [3, 2] and cal["attempts"][0]["accepted"] is True


def test_calibration_skips_a_black_view_and_starts_near_the_players_unit(tmp_path, capsys):
    world = ms.SyntheticWorld(GRID, 12, 12, WINDOW, offset=(0, -16), seed=5, black_rows_from=12)     # rows 12 and up are black, like space
    g = FakeGame(world)
    g.capital = (15, 22)                                             # the unit's own plot is in the black band
    rc, _ = capture(g, tmp_path, "--stops", "9,7")
    m = manifest_of(tmp_path)
    attempts = m["calibration"]["attempts"]
    assert rc == 0 and attempts[0]["plot"] == [15, 17] and attempts[0].get("skipped") == "black or flat view" and attempts[-1]["accepted"] is True
    assert "skipped" in capsys.readouterr().out


def test_restore_reads_the_camera_back_after_the_orthographic_camera_is_off(game, tmp_path, capsys):
    game.stuck_in_ortho_at_pitch_zero = True                         # observed live: isMoving() stays 1 until ortho is off
    rc, env = capture(game, tmp_path, "--stops", "9,7")
    out = capsys.readouterr().out
    tags = [t for t in env.repl.tags if t.startswith("restore-") or t == "read-camera"]
    assert rc == 0 and "did not settle" not in out
    assert tags[-5:] == ["restore-camera", "restore-ortho", "read-camera", "restore-look-at", "restore-sight"]
    steps = {s["step"]: s for s in manifest_of(tmp_path)["restores"][-1]["steps"]}
    assert steps["camera"]["readback_equals_originals"] is True and steps["camera"]["status"] == "restored"


def test_the_first_unit_template_does_not_use_a_method_the_unit_lacks():
    assert "isNone" not in ms.t_read_first_unit()                    # CyUnit has no isNone: the exception was swallowed and no plot came back


def test_a_failing_first_unit_read_is_reported_not_swallowed(game, tmp_path, capsys):
    game.capital = None
    env = FakeEnv(game)
    real = env.repl.answer
    env.repl.answer = lambda tag, code: "unit_error=1\n" if tag == "read-first-unit" else real(tag, code)
    rc, _ = capture(game, tmp_path, "--stops", "9,7", env=env)
    look = manifest_of(tmp_path)["originals"]["look_at"]
    assert rc == 0 and "firstUnit raised" in capsys.readouterr().out
    assert look["source"] == "the map centre (no capital, and reading the first unit failed)" and look["basis"].startswith("assumed")
    assert "unit_error" in ms.t_read_first_unit() and "pass" not in ms.t_read_first_unit()


def test_with_no_capital_and_no_unit_the_look_at_returns_to_the_map_centre_labelled_assumed(game, tmp_path):
    game.capital, game.unit = None, None
    rc, _ = capture(game, tmp_path, "--stops", "9,7")
    m = manifest_of(tmp_path)
    look = m["originals"]["look_at"]
    assert rc == 0 and look["plot"] == [15, 12] and look["source"] == "the map centre (no capital and no unit found)" and look["basis"].startswith("assumed")
    assert game.look == (15, 12) and [s["step"] for s in m["restores"][-1]["steps"]][-2] == "look-at"


# ------------------------------------------------------------------------------------------------ sight: the whole map visible for the capture

def test_full_sight_is_on_by_default_and_undone_exactly(game, tmp_path):
    seen = {}
    env = FakeEnv(game)
    real = env.repl.answer

    def answer(tag, code):
        if tag == "look":
            seen["debug_during_stops"] = game.debug
        return real(tag, code)

    env.repl.answer = answer
    rc, _ = capture(game, tmp_path, "--stops", "9,7", env=env)
    m = manifest_of(tmp_path)
    assert rc == 0 and seen["debug_during_stops"] is True and game.debug is False and game.debug_toggles == 2
    tags = env.repl.tags
    last_look = len(tags) - 1 - tags[::-1].index("look")
    assert tags.index("fog-off") < tags.index("sight-on") < last_look and tags.count("sight-on") == 1
    assert tags.index("sight-on") > max(i for i, t in enumerate(tags[:last_look]) if t == "look")      # after the calibration, before the first stop
    sight = next(a for a in m["applied"] if a["step"] == "sight")
    assert "debug mode" in sight["result"] and "30 x 24" in sight["result"] and m["originals"]["debug_mode"]["value"] is False
    step = next(s for s in m["restores"][-1]["steps"] if s["step"] == "sight")
    assert step["status"] == "restored" and step["basis"] == "exact" and step["readback"] == "0"
    assert m["params"]["sight"] is True and "sight" not in m["experiment"]["changed"]
    assert not any("debug" in line for line in m["restores"][-1]["left_in_place"])


def test_no_sight_leaves_the_games_visibility_alone(game, tmp_path):
    rc, env = capture(game, tmp_path, "--stops", "9,7", "--no-sight")
    m = manifest_of(tmp_path)
    assert rc == 0 and "sight-on" not in env.repl.tags and game.debug_toggles == 0 and m["params"]["sight"] is False
    assert "sight" in m["experiment"]["changed"] and "sight" not in [s["step"] for s in m["restores"][-1]["steps"]]


def test_debug_mode_that_was_already_on_is_left_on(game, tmp_path):
    game.debug = True
    rc, env = capture(game, tmp_path, "--stops", "9,7")
    m = manifest_of(tmp_path)
    assert rc == 0 and game.debug is True and game.debug_toggles == 0 and m["originals"]["debug_mode"]["value"] is True


def test_a_cut_short_run_leaves_sight_on_and_restore_undoes_it(game, tmp_path):
    game.die_after_looks = 6 + 1
    capture(game, tmp_path)
    assert game.debug is True                                       # the game vanished: nothing was restored
    game.gone = False
    rc, _ = run(["restore", "--out-dir", str(tmp_path / "run")], game, tmp_path)
    assert rc == 0 and game.debug is False and game.debug_toggles == 2
    rc, _ = run(["restore", "--out-dir", str(tmp_path / "run")], game, tmp_path)
    assert rc == 0 and game.debug is False and game.debug_toggles == 2      # restoring again toggles nothing (it compares with the original)


def test_a_hang_restores_sight_in_the_one_best_effort_request(game, tmp_path):
    game.hang_at_look = 8
    rc, env = capture(game, tmp_path)
    assert rc == ms.EXIT_REPL and env.repl.tags[-1] == "restore-all" and game.debug is False


def test_the_sight_templates_send_no_true_and_are_range_checked():
    for code in (ms.t_sight_on(), ms.t_restore_step("sight", ms.restore_sight_body(0)), ms.t_restore_step("sight", ms.restore_sight_body(1))):
        assert "True" not in code
        compile(code, "<template>", "exec")
    for bad in (2, -1, True, "1", None):
        with pytest.raises(ms.TemplateError):
            ms.restore_sight_body(bad)


# ------------------------------------------------------------------------------------------------ plot yields, and the sight restore

def test_yields_that_were_on_are_off_for_the_capture_and_put_back_exactly(game, tmp_path):
    game.yields = True
    seen: list[bool] = []
    game.grab_hook = lambda g, look, attempt: seen.append(g.yields) and None
    rc, env = capture(game, tmp_path, "--stops", "9,7")
    m = manifest_of(tmp_path)
    assert rc == 0 and seen[0] is True and len(seen) > 1 and set(seen[1:]) == {False}      # the preflight grab is before any change
    assert game.yields is True and game.yield_toggles == 2
    assert m["originals"]["yields"] == {"value": True, "basis": "exact (getter)"}
    row = next(a for a in m["applied"] if a["step"] == "yields")
    assert "off" in row["result"] and "undone at restore" in row["result"]
    step = next(s for s in m["restores"][-1]["steps"] if s["step"] == "yields")
    assert step["status"] == "restored" and step["readback"] == "1" and step["basis"] == "exact"


def test_yields_that_were_off_are_left_alone(game, tmp_path):
    game.yields = False
    rc, env = capture(game, tmp_path, "--stops", "9,7")
    m = manifest_of(tmp_path)
    assert rc == 0 and "yields-off" not in env.repl.tags and game.yield_toggles == 0
    assert next(a for a in m["applied"] if a["step"] == "yields")["result"].startswith("already off")
    assert "yields" not in [s["step"] for s in m["restores"][-1]["steps"]]


def test_a_build_with_no_yield_getter_warns_and_goes_on(game, tmp_path, capsys):
    game.yields = None
    rc, env = capture(game, tmp_path, "--stops", "9,7")
    out = capsys.readouterr().out
    m = manifest_of(tmp_path)
    assert rc == 0 and "WARNING" in out and "yield" in out and "yields-off" not in env.repl.tags
    assert m["originals"]["yields"]["value"] is None
    assert "not changed" in next(a for a in m["applied"] if a["step"] == "yields")["result"]
    assert "yields" not in [s["step"] for s in m["restores"][-1]["steps"]]


def test_a_cut_short_run_leaves_yields_off_and_restore_puts_them_back(game, tmp_path):
    game.yields = True
    game.die_after_looks = 6 + 1
    capture(game, tmp_path)
    game.gone = False
    rc, _ = run(["restore", "--out-dir", str(tmp_path / "run")], game, tmp_path)
    assert rc == 0 and game.yields is True
    rc, _ = run(["restore", "--out-dir", str(tmp_path / "run")], game, tmp_path)
    assert rc == 0 and game.yields is True and game.yield_toggles == 2      # a second restore toggles nothing


def test_the_slow_toggles_are_sent_with_no_in_game_budget(game, tmp_path):
    """Live (2026-12-08): toggling debug mode off took 6.8 s and a yield toggle 2.3 s, over the 2 s budget, which interrupted the next line
    and the restore's own guard printed step_failed although the toggle had happened."""
    game.yields = True
    game.slow_toggles = True
    rc, env = capture(game, tmp_path, "--stops", "9,7")
    m = manifest_of(tmp_path)
    assert rc == 0 and game.debug is False and game.yields is True
    assert {"sight-on", "yields-off", "restore-sight", "restore-yields"} <= set(env.repl.no_budget_tags)
    steps = {s["step"]: s for s in m["restores"][-1]["steps"]}
    assert steps["sight"]["status"] == "restored" and steps["yields"]["status"] == "restored"


def test_a_hang_restore_request_for_the_slow_toggles_has_no_budget_either(game, tmp_path):
    game.yields = True
    game.slow_toggles = True
    game.hang_at_look = 8
    rc, env = capture(game, tmp_path)
    assert rc == ms.EXIT_REPL and env.repl.tags[-1] == "restore-all" and "restore-all" in env.repl.no_budget_tags
    assert game.debug is False and game.yields is True


def test_the_restore_trusts_the_read_back_not_the_step_answer(game, tmp_path):
    """The step printed step_failed (the budget cut it off after the toggle) but the game's debug mode is back: that is a restored step."""
    game.swallow_toggle_answer = True
    rc, env = capture(game, tmp_path, "--stops", "9,7")
    step = next(s for s in manifest_of(tmp_path)["restores"][-1]["steps"] if s["step"] == "sight")
    assert rc == 0 and game.debug is False and step["status"] == "restored" and step["readback"] == "0"
    assert "read-flags" in env.repl.tags


def test_a_debug_mode_that_stays_on_is_still_reported_with_the_manual_fix(game, tmp_path, capsys):
    game.toggle_sticks = True
    rc, _ = capture(game, tmp_path, "--stops", "9,7")
    out = capsys.readouterr().out
    step = next(s for s in manifest_of(tmp_path)["restores"][-1]["steps"] if s["step"] == "sight")
    assert rc == 0 and game.debug is True and step["status"] == "sent, read-back differs" and step["readback"] == "1" and "MANUAL FIX for sight" in out
    rc, _ = run(["restore", "--out-dir", str(tmp_path / "run")], game, tmp_path)
    assert rc == ms.EXIT_REPL                                       # the restore command exits non-zero while a step is not shown restored


def test_the_yield_templates_are_valid_range_checked_and_tolerate_a_missing_getter():
    for code in (ms.t_yields_off(), ms.t_read_flags(), ms.t_restore_step("yields", ms.restore_yields_body(1))):
        assert "True" not in code
        compile(code, "<template>", "exec")
    assert "hasattr" in ms.t_read_flags() and "hasattr" in ms.t_yields_off()
    for bad in (2, -1, True, "1", None):
        with pytest.raises(ms.TemplateError):
            ms.restore_yields_body(bad)


# ------------------------------------------------------------------------------------------------ the deselect is read back after a delay

def test_a_deselect_that_holds_is_confirmed_by_a_delayed_read_before_the_yields_are_touched(game, tmp_path):
    game.yields = True
    rc, env = capture(game, tmp_path, "--stops", "9,7")
    tags = env.repl.tags
    m = manifest_of(tmp_path)
    assert rc == 0 and tags.index("clear-selection") < tags.index("read-selection") < tags.index("hide-interface") < tags.index("yields-off")
    assert ms.SELECTION_SETTLE in env.sleeps[:3] or ms.SELECTION_SETTLE in env.sleeps
    sel = next(a for a in m["applied"] if a["step"] == "selection")
    assert "none selected" in sel["result"]


def test_a_selection_the_game_takes_back_after_the_clear_is_found_by_the_delayed_read(game, tmp_path, capsys):
    """Live, 2026-12-08: clearSelectionList answered selLen 0 and head None in the same request; one poll 0.9 s later the unit was selected again
    (CvGame::update cycles to a ready unit every frame while the selection is empty), and a selected settler makes the game draw the yields."""
    game.reselects = True
    game.yields = True
    rc, env = capture(game, tmp_path, "--stops", "9,7", "--no-sleep")
    out = capsys.readouterr().out
    m = manifest_of(tmp_path)
    sel = next(a for a in m["applied"] if a["step"] == "selection")
    assert rc == 0 and "re-selected" in sel["result"]
    assert "WARNING" in out and "re-selected" in out and "yield" in out and "by hand" in out
    assert game.yields is True and game.yield_toggles == 2                        # the yield mode is still put off and back
    assert any("re-selected" in line or "selected" in line for line in m["restores"][-1]["left_in_place"])
    assert not any("is not restored" in line and "selection" in line for line in m["restores"][-1]["left_in_place"])


# ------------------------------------------------------------------------------------------------ calibration under --stops

def test_stops_records_a_calibration_without_a_confident_reading_and_continues(game, tmp_path, capsys):
    game.grab_hook = lambda g, look, att: grey_frame() if look != (9, 7) and look is not None else None      # nothing to measure anywhere
    rc, _ = capture(game, tmp_path, "--stops", "9,7")
    m = manifest_of(tmp_path)
    cal = m["calibration"]
    assert rc == 0 and len(m["frames"]) == 1
    assert cal["stitchable"] is False and cal["px_per_plot_x"] is None and cal["px_per_plot_y"] is None and cal["offset_y"] is None
    assert any("no interior plot gave a confident scale" in n for n in cal["notes"]) and any("experiment (--stops)" in n for n in cal["notes"])
    assert "CALIBRATION" in capsys.readouterr().out
    assert ms.main(["stitch", "--out-dir", str(tmp_path / "run"), "--out", str(tmp_path / "x.png")]) == ms.EXIT_USAGE
    assert ms.main(["seams", "--out-dir", str(tmp_path / "run")]) == ms.EXIT_USAGE
    g2 = FakeGame(game.world)
    g2.grab_hook = game.grab_hook
    rc, _ = capture(g2, tmp_path, name="no-stops")
    assert rc == ms.EXIT_CALIBRATION                                 # a full capture still stops


def test_stops_records_a_missing_south_edge_and_continues(game, tmp_path):
    flat = ms.SyntheticWorld(GRID, 12, 12, WINDOW, offset=(0, -16), seed=5)
    g = FakeGame(flat)
    real = g.world.frame
    g.world.frame = lambda x, y, shift=(0, 0): real(x, y, shift) if y > 0 else real(10, 10)      # the south-edge stop shows no dark band
    rc, _ = capture(g, tmp_path, "--stops", "9,7")
    cal = manifest_of(tmp_path)["calibration"]
    assert rc == 0 and cal["stitchable"] is False and cal["px_per_plot_x"] == 12.0 and cal["offset_y"] is None
    assert any("no dark band" in n for n in cal["notes"])


# ------------------------------------------------------------------------------------------------ the quick capture

def quick_world_for(pitch, zoom=0.7, cache={}):
    """A plot is 16 px wide and sin(75 degrees - pitch) times that tall: the engine's ortho law with a default tilt of 75 degrees."""
    import math

    ppy = int(round(16 * math.sin(math.radians(75.0 - pitch))))
    if ppy not in cache:
        cache[ppy] = ms.SyntheticWorld(GRID, 16, ppy, WINDOW, offset=(0, -20), seed=5)
    return cache[ppy]


def test_quick_searches_a_square_pitch_for_its_zoom_and_stitches(tmp_path, world):
    g = FakeGame(world)
    g.view_world = quick_world_for
    rc, env = capture(g, tmp_path, "--quick")
    m = manifest_of(tmp_path)
    cal = m["calibration"]
    assert rc == 0 and m["params"]["quick"] is True and m["params"]["zoom"] is None and m["resolved_zoom"] == ms.QUICK_ZOOM == 0.70 and m["params"]["pitch"] is None
    assert cal["square"] is True and cal["px_per_plot_x"] == 16.0 and cal["px_per_plot_y"] == 16.0
    search = cal["pitch_search"]
    assert len(search) >= 2 and search[0]["pitch"] == 0.0 and abs(search[0]["ratio"] - 1) > ms.SQUARE_TOLERANCE and abs(search[-1]["ratio"] - 1) <= ms.SQUARE_TOLERANCE
    assert m["resolved_pitch"] == cal["pitch"] == search[-1]["pitch"] and -25.0 < m["resolved_pitch"] < -15.0
    setups = [c for t, _w, c in env.repl.sent if t == "camera-setup"]
    assert len(setups) == 1 and "SetZoom(0.7)" in setups[0] and "SetBasePitch(0.0)" in setups[0] and env.repl.tags.count("camera-pitch") == len(search) - 1
    assert m["experiment"]["experiment"] is False and "quick" in m["experiment"]["changed"]
    assert abs(g.zoom - ORIGINAL_ZOOM) < 1e-12 and g.pitch == 0.0 and g.ortho is False and g.debug is False      # all put back
    assert ms.main(["stitch", "--out-dir", str(tmp_path / "run"), "--out", str(tmp_path / "q.png"), "--preview-long", "0"]) == 0
    w, h, rows = map_png.decode_png((tmp_path / "q.png").read_bytes())
    final = quick_world_for(m["resolved_pitch"])
    assert (w, h) == (final.width, final.height) and [bytes(r) for r in rows] == final.map_rows
    assert json.loads((tmp_path / "q.json").read_text())["pitch"] == m["resolved_pitch"]


def test_the_quick_offset_band_is_wider_because_the_offset_is_a_screen_distance(tmp_path, world):
    def view(pitch, zoom=0.7):
        import math
        ppy = int(round(16 * math.sin(math.radians(75.0 - pitch))))
        return ms.SyntheticWorld(GRID, 16, ppy, WINDOW, offset=(0, -26), seed=5)       # about 1.6 plots above the centre

    g = FakeGame(world)
    g.view_world = view
    assert capture(g, tmp_path, "--quick")[0] == 0 and manifest_of(tmp_path)["calibration"]["notes"] == []
    flat = FakeGame(ms.SyntheticWorld(GRID, 16, 16, WINDOW, offset=(0, -26), seed=5))   # the same offset in the default run is out of band
    assert capture(flat, tmp_path, "--zoom", "0.70", "--pitch", "-14.2", name="d")[0] == ms.EXIT_CALIBRATION


def test_quick_resumes_with_the_resolved_pitch_and_no_second_search(tmp_path, world):
    g = FakeGame(world)
    g.view_world = quick_world_for
    g.die_after_looks = 15                                          # the calibration (search included) is over by then
    capture(g, tmp_path, "--quick")
    m = manifest_of(tmp_path)
    assert m["resolved_pitch"] < -15.0 and 0 < len(m["frames"]) < len(m["stops"])
    g.gone, g.die_after_looks = False, None
    looks = g.looks
    rc, env = run(["capture", "--resume", "--quick", "--out-dir", str(tmp_path / "run")], g, tmp_path)
    m2 = manifest_of(tmp_path)
    setups = [c for t, _w, c in env.repl.sent if t == "camera-setup"]
    assert rc == 0 and len(m2["frames"]) == len(m2["stops"]) and f"SetBasePitch({m['resolved_pitch']!r})" in setups[0]
    assert "camera-pitch" not in env.repl.tags and g.looks - looks == len(m2["stops"]) - len(m["frames"])


def test_quick_that_finds_no_square_pitch_stops_before_the_capture_and_restores(tmp_path, world, capsys):
    g = FakeGame(world)
    g.view_world = lambda pitch, zoom=0.7: ms.SyntheticWorld(GRID, 16, 10, WINDOW, offset=(0, -14), seed=5)       # never square
    rc, _ = capture(g, tmp_path, "--quick")
    m = manifest_of(tmp_path)
    assert rc == ms.EXIT_CALIBRATION and m["frames"] == [] and "square pitch" in capsys.readouterr().err
    assert g.ortho is False and abs(g.zoom - ORIGINAL_ZOOM) < 1e-12


def test_quick_is_a_preset_that_refuses_a_zoom_or_pitch_of_its_own(game, tmp_path):
    for extra in (["--zoom", "0.6"], ["--pitch", "-10"]):
        rc, env = capture(game, tmp_path, "--quick", *extra, name="r" + extra[0])
        assert rc == ms.EXIT_USAGE and env.repl.sent == []
    rc, env = capture(game, tmp_path, "--quick", "--perspective", "--stops", "9,7", name="rp")
    assert rc == ms.EXIT_USAGE and env.repl.sent == []


def test_the_default_run_is_unchanged_by_quick(game, tmp_path):
    p = ms.build_params(ms.build_parser().parse_args(["capture"]))
    assert p["quick"] is False and (p["zoom"], p["pitch"]) == (0.487, -48.2) and ms.QUICK_ZOOM < 0.75      # the far view changes mode from 0.75


def test_quick_stops_for_the_real_window_are_far_fewer_than_the_default():
    plan = ms.plan_stops((84, 128), (2048, 1152), 64.0, 64.0, (0.0, -83.0))
    assert len(plan["stops"]) < 60 and len(plan["stops"]) < 176 / 3


def test_sight_is_turned_on_after_the_calibration_because_it_changes_the_south_edge(game, tmp_path):
    game.lit_beyond_the_edge = True                                # live: the centre offset read 401 px, not 148, with debug mode already on
    rc, env = capture(game, tmp_path, "--stops", "9,7")
    cal = manifest_of(tmp_path)["calibration"]
    assert rc == 0 and cal["offset_y"] == -16.0 and cal["stitchable"] is True and game.debug is False
    rc, _ = run(["selfcheck", "--live", "--out-dir", str(tmp_path / "sc")], FakeGame(game.world), tmp_path)
    assert rc == 0


def test_the_south_edge_is_found_through_an_in_world_text_line_in_the_dark_band():
    """Live: "Press <ENTER> to end turn..." is drawn in the black below the map. It broke the dark band, so the edge was read at the text
    line and the centre offset came out as +401 px (-3.26 plots) instead of -148.5."""
    w, h = 320, 200
    world = ms.SyntheticWorld((24, 16), 12, 12, (w, h), offset=(0, -16), seed=11)
    rows = [bytearray(r) for r in world.frame(10, 0)]
    edge = ms.find_south_edge([bytes(r) for r in rows], w, h)
    assert edge == 90
    for y in range(176, 182):                                       # a text line (sparse strokes) in the dark band
        for x in range(110, 210, 8):                                # glyph strokes: about 8 percent of the central width is lit
            rows[y][3 * x:3 * (x + 2)] = bytes((220, 220, 220)) * 2
    assert ms.find_south_edge([bytes(r) for r in rows], w, h) == 90
    flat = [bytes((90, 90, 90)) * w] * h                            # no dark band at all: still None
    assert ms.find_south_edge(flat, w, h) is None


# ------------------------------------------------------------------------------------------------ MS6: the second map (168 x 372)

def big_map_view(pitch, zoom=0.7, cache={}):
    """A map twice as wide: the same zoom gives half the pixels per plot (live: 32 px at 0.70, against 64 px on the 84-wide map), and the
    renderer draws the terrain blurred, with no texture, while a plot is under 14 px (live: under about 60 px)."""
    import math

    ppx = int(round(6.3 * zoom ** -1.8))
    ppy = int(round(ppx * math.sin(math.radians(75.0 - pitch))))
    key = (ppx, ppy)
    if key not in cache:
        w = ms.SyntheticWorld(GRID, ppx, ppy, WINDOW, offset=(0, -20), seed=5)
        if ppx < 14:
            w.map_rows = [bytes((100 + 3 * (((x // 7) + (y // 7)) % 2),) * 3) * w.width for x, y in ((0, v) for v in range(w.height))]
        cache[key] = w
    return cache[key]


def test_quick_finds_a_zoom_whose_plots_are_big_enough_to_be_drawn_sharp(tmp_path, world):
    g = FakeGame(world)
    g.view_world = big_map_view
    rc, env = capture(g, tmp_path, "--quick")
    m = manifest_of(tmp_path)
    cal = m["calibration"]
    assert rc == 0 and m["params"]["zoom"] is None and ms.QUICK_ZOOM > m["resolved_zoom"] >= 0.6          # one step closer, then refined back toward 0.70
    assert cal["px_per_plot_x"] >= 14 and cal["square"] is True and cal["zoom"] == m["resolved_zoom"]
    log = cal["zoom_search"]
    assert log[0]["zoom"] == ms.QUICK_ZOOM and log[0]["sharp"] is False and max(e["zoom"] for e in log if e["sharp"]) == m["resolved_zoom"]
    assert abs(g.zoom - ORIGINAL_ZOOM) < 1e-12 and g.ortho is False and g.debug is False          # all put back
    assert [e["zoom"] for e in log if not e["sharp"]] and min(e["zoom"] for e in log if not e["sharp"]) > m["resolved_zoom"]
    assert env.repl.tags.count("camera-zoom") >= 2


def test_quick_keeps_the_start_zoom_when_it_is_already_sharp(tmp_path, world):
    g = FakeGame(world)
    g.view_world = quick_world_for                                    # 16 px at 0.70: sharp at once
    rc, env = capture(g, tmp_path, "--quick")
    m = manifest_of(tmp_path)
    assert rc == 0 and m["resolved_zoom"] == 0.7 and len(m["calibration"]["zoom_search"]) == 1 and "camera-zoom" not in env.repl.tags


def test_quick_that_never_gets_sharp_stops_before_the_capture_and_restores(tmp_path, world, capsys):
    g = FakeGame(world)
    g.view_world = lambda pitch, zoom=0.7: ms.SyntheticWorld(GRID, 8, 8, WINDOW, offset=(0, -10), seed=5, black_rows_from=0)      # nothing to match at any zoom
    rc, _ = capture(g, tmp_path, "--quick")
    assert rc == ms.EXIT_CALIBRATION and manifest_of(tmp_path)["frames"] == []
    assert abs(g.zoom - ORIGINAL_ZOOM) < 1e-12 and g.ortho is False


def test_quick_resume_uses_the_resolved_zoom_and_pitch(tmp_path, world):
    g = FakeGame(world)
    g.view_world = big_map_view
    g.die_after_looks = 20
    capture(g, tmp_path, "--quick")
    m = manifest_of(tmp_path)
    assert m["resolved_zoom"] < 0.7 and len(m["frames"]) < len(m["stops"])
    g.gone, g.die_after_looks = False, None
    rc, env = run(["capture", "--resume", "--quick", "--out-dir", str(tmp_path / "run")], g, tmp_path)
    setups = [c for t, _w, c in env.repl.sent if t == "camera-setup"]
    assert rc == 0 and f"SetZoom({m['resolved_zoom']!r})" in setups[0] and env.repl.tags.count("camera-zoom") == 1      # the one re-ask of the calibrated zoom


def test_a_selection_that_stays_is_reported_not_claimed_cleared(game, tmp_path, capsys):
    game.selection_sticks = True
    rc, _ = capture(game, tmp_path, "--stops", "9,7", "--no-sleep")
    out = capsys.readouterr().out
    m = manifest_of(tmp_path)
    assert rc == 0 and "selection is still there" in out
    assert next(a for a in m["applied"] if a["step"] == "selection")["result"].startswith("cleared, but the unit is still selected")
    assert any("re-selected its active unit" in line for line in m["restores"][-1]["left_in_place"])


def test_the_pixel_limit_message_says_what_the_mosaic_needs_and_how_to_raise_it():
    with pytest.raises(ShotStop) as e:
        ms.check_limits(10752, 23808, ms.MAX_PIXELS)
    text = str(e.value)
    assert "256 Mpx" in text and "--max-pixels 300000000" in text and "GB" in text
    ms.check_limits(10752, 23808, 300_000_000)
    helps = " ".join(a.help for a in ms.build_parser()._subparsers._group_actions[0].choices["capture"]._actions if a.dest == "max_pixels")
    assert "GB" in helps


def test_the_size_is_checked_for_a_big_map_before_the_capture_and_the_run_is_restored(tmp_path, world, capsys):
    g = FakeGame(world)
    g.view_world = quick_world_for
    rc, env = capture(g, tmp_path, "--quick", "--max-pixels", "100000")
    assert rc == ms.EXIT_USAGE and manifest_of(tmp_path)["frames"] == [] and "--max-pixels" in capsys.readouterr().err
    assert g.ortho is False and g.debug is False and abs(g.zoom - ORIGINAL_ZOOM) < 1e-12


def test_quick_uses_the_zoom_the_camera_reached_and_does_not_wait_for_one_it_cannot(tmp_path, world, capsys):
    g = FakeGame(world)
    g.view_world = big_map_view
    g.zoom_max = 0.62                                              # asked 0.648 by the bisection, the camera stops at 0.62
    env = FakeEnv(g)
    rc, _ = capture(g, tmp_path, "--quick", env=env)
    m = manifest_of(tmp_path)
    assert rc == 0 and "did not settle" not in capsys.readouterr().out
    assert m["resolved_zoom"] <= 0.62 and m["calibration"]["zoom"] == m["resolved_zoom"]
    assert all(f["flags"] == [] for f in m["frames"])
    reached = [e for e in m["calibration"]["zoom_search"] if e["sharp"]]
    assert reached and all(e["zoom"] <= 0.62 for e in m["calibration"]["zoom_search"]) and "asked" in m["calibration"]["zoom_search"][0]
    assert max(env.sleeps) < ms.SETTLE_MAX and sum(env.sleeps) < 120                         # no 15 s settle waits for a zoom that cannot be reached


# ------------------------------------------------------------------------------------------------ the selected unit is put to sleep (owner, 2026-12-09)

def steps_of(tmp_path, name="run", idx=-1):
    return {s["step"]: s for s in manifest_of(tmp_path, name)["restores"][idx]["steps"]}


def test_a_selection_the_game_keeps_puts_the_head_unit_to_sleep_before_the_yields_are_touched(game, tmp_path, capsys):
    """Live, 2026-12-09: Sleep cannot start for the band, Fortify can (activity 2); the selection then stays empty."""
    game.selection_sticks = True
    game.yields = True
    rc, env = capture(game, tmp_path, "--stops", "9,7")
    tags, m, out = env.repl.tags, manifest_of(tmp_path), capsys.readouterr().out
    assert rc == 0 and game.pushes == ["fortify"]
    assert tags.index("clear-selection") < tags.index("read-head") < tags.index("sleep-unit") < tags.index("read-unit") < tags.index("hide-interface") < tags.index("yields-off")
    sl = m["sleep"]
    assert (sl["unit_id"], sl["unit_type"], sl["activity_before"], sl["queue_before"], sl["pushed"], sl["status"]) == (8192, 469, 0, 0, "fortify", "pushed")
    assert sl["activity_after"] == 2 and sl["selection_after"] == "0" and sl["verified"] is True
    assert m["selection_stuck"] is False and m["selection_stuck_before_sleep"] is True
    assert next(a for a in m["applied"] if a["step"] == "sleep")["result"].startswith("unit 8192 fortified")
    assert "WARNING the unit" not in out and "WARNING the selection is not empty" not in out


def test_sleep_is_used_when_the_game_allows_it(game, tmp_path):
    game.selection_sticks, game.unit_can_sleep = True, True
    rc, _ = capture(game, tmp_path, "--stops", "9,7")
    assert rc == 0 and game.pushes == ["sleep"] and manifest_of(tmp_path)["sleep"]["pushed"] == "sleep"


def test_the_unit_is_recorded_in_the_manifest_before_the_order_is_sent(game, tmp_path):
    game.selection_sticks = True
    seen = {}
    env = FakeEnv(game)
    orig = env.repl.answer

    def spy(tag, code, orig=orig):
        if tag == "sleep-unit":
            seen["rec"] = json.loads((tmp_path / "run" / ms.MANIFEST_NAME).read_text()).get("sleep")
        return orig(tag, code)

    env.repl.answer = spy
    rc, _ = capture(game, tmp_path, "--stops", "9,7", env=env)
    assert rc == 0 and seen["rec"]["unit_id"] == 8192 and seen["rec"]["status"] == "pending" and seen["rec"]["pushed"] is None


def test_restore_wakes_the_unit_and_the_game_selects_it_again_each_step_read_back(game, tmp_path, capsys):
    game.selection_sticks = True
    rc, env = capture(game, tmp_path, "--stops", "9,7")
    steps, m = steps_of(tmp_path), manifest_of(tmp_path)
    assert rc == 0 and game.unit_activity == 0 and game.wakes == 1 and game.select_sends == 0
    assert steps["sleep"]["status"] == "restored" and steps["sleep"]["readback"] == {"wake": "done", "activity": "0"}
    assert steps["selection"]["status"] == "restored" and steps["selection"]["readback"]["head"] == "8192" and "by" not in steps["selection"]["readback"]
    assert m["sleep"]["woken"] == "yes"
    names = list(steps)
    assert names.index("sleep") < names.index("selection") and names[-2:] == ["sleep", "selection"]
    assert env.repl.tags.index("restore-sleep") < env.repl.tags.index("restore-selection")
    assert any("put to sleep" in line for line in m["restores"][-1]["left_in_place"])
    out = capsys.readouterr().out
    assert "restore sleep: restored" in out and "restore selection: restored" in out


def test_restore_selects_the_unit_itself_when_the_game_does_not(game, tmp_path):
    g2 = FakeGame(game.world)
    g2.selection_sticks = True
    orig = ms.Shot.apply_sleep

    def then_never(self):
        row = orig(self)
        self.env.game.reselect_never = True
        return row

    ms.Shot.apply_sleep = then_never
    try:
        rc, env2 = capture(g2, tmp_path, "--stops", "9,7", name="fb")
    finally:
        ms.Shot.apply_sleep = orig
    steps = steps_of(tmp_path, "fb")
    assert rc == 0 and g2.select_sends == 1 and "restore-selection-fallback" in env2.repl.tags
    assert steps["selection"]["status"] == "restored" and steps["selection"]["readback"]["by"] == "selectUnit"


def test_each_restore_step_is_independent_a_wake_that_does_not_take_is_reported_and_the_selection_still_runs(game, tmp_path, capsys):
    game.selection_sticks, game.wake_ignored = True, True
    rc, env = capture(game, tmp_path, "--stops", "9,7")
    steps, out = steps_of(tmp_path), capsys.readouterr().out
    assert rc == 0 and steps["sleep"]["status"] == "sent, read-back differs" and steps["sleep"]["readback"]["activity"] == "2"
    assert "MANUAL FIX for sleep" in out and "selection" in steps and manifest_of(tmp_path)["sleep"]["woken"] == "no"
    rc, _ = run(["restore", "--out-dir", str(tmp_path / "run")], game, tmp_path)
    assert rc == ms.EXIT_REPL                                  # a step not shown restored: non-zero


def test_a_push_that_does_not_make_the_unit_sleep_or_cannot_start_is_a_warning_not_a_stop(game, tmp_path, capsys):
    game.selection_sticks, game.unit_can_fortify = True, False
    rc, env = capture(game, tmp_path, "--stops", "9,7")
    m, out = manifest_of(tmp_path), capsys.readouterr().out
    assert rc == 0 and m["sleep"]["status"] == "not pushed" and "could not be put to sleep or fortified" in out and "read-unit" not in env.repl.tags
    assert "sleep" not in steps_of(tmp_path) and m["selection_stuck"] is True
    g2 = FakeGame(game.world)
    g2.selection_sticks, g2.push_ignored = True, True
    rc, _ = capture(g2, tmp_path, "--stops", "9,7", name="ign")
    assert rc == 0 and "not asleep" in capsys.readouterr().out and manifest_of(tmp_path, "ign")["selection_stuck"] is True


def test_no_sleep_is_not_done_without_a_stuck_selection_or_with_the_flag(game, tmp_path, capsys):
    rc, env = capture(game, tmp_path, "--stops", "9,7")
    assert rc == 0 and "read-head" not in env.repl.tags and "sleep" not in manifest_of(tmp_path) and game.pushes == []
    g2 = FakeGame(game.world)
    g2.selection_sticks = True
    rc, env2 = capture(g2, tmp_path, "--stops", "9,7", "--no-sleep", name="off")
    m = manifest_of(tmp_path, "off")
    assert rc == 0 and "read-head" not in env2.repl.tags and g2.pushes == [] and m["params"]["sleep"] is False and "sleep" not in m
    assert next(a for a in m["applied"] if a["step"] == "sleep")["result"] == "not done (--no-sleep)"
    assert ms.default_params()["sleep"] is True and "sleep" in m["experiment"]["changed"]


def test_a_unit_that_is_already_asleep_is_not_pushed_and_not_woken(game, tmp_path):
    game.reselects = True
    real = FakeGame.game_selects

    def selects_while_reporting_asleep(self):
        return real(self) or True

    game.unit_activity = 2
    FakeGame.game_selects = selects_while_reporting_asleep
    try:
        rc, _ = capture(game, tmp_path, "--stops", "9,7")
    finally:
        FakeGame.game_selects = real
    assert rc == 0 and game.pushes == [] and "sleep" not in manifest_of(tmp_path) and game.wakes == 0


def test_a_cut_off_run_is_woken_by_restore_only_that_unit_and_only_while_asleep(game, tmp_path):
    game.selection_sticks = True
    game.die_after_looks = 6 + 1
    rc, env = capture(game, tmp_path)
    assert rc == ms.EXIT_REFUSED and game.unit_activity == 2 and manifest_of(tmp_path)["sleep"]["unit_id"] == 8192
    assert game.wakes == 0                                       # nothing is sent to a game that is gone
    game.gone, game.die_after_looks = False, None
    rc, env2 = run(["restore", "--out-dir", str(tmp_path / "run")], game, tmp_path)
    steps = steps_of(tmp_path)
    assert rc == 0 and game.unit_activity == 0 and game.wakes == 1 and steps["sleep"]["status"] == "restored" and steps["selection"]["status"] == "restored"
    sent = [c for t, _w, c in env2.repl.sent if t == "restore-sleep"][0]
    assert "getUnit(8192)" in sent and "getUnitType() != 469" in sent and "ACTIVITY_SLEEP" in sent and "ACTIVITY_AWAKE" in sent
    # a second restore finds the unit already woken from our push: it sends no wake and no selection change
    rc, env3 = run(["restore", "--out-dir", str(tmp_path / "run")], game, tmp_path)
    assert rc == 0 and "sleep" not in steps_of(tmp_path) and "restore-sleep" not in env3.repl.tags and game.wakes == 1


def test_restore_leaves_a_unit_that_is_no_longer_asleep_or_is_gone(game, tmp_path):
    game.selection_sticks = True
    game.die_after_looks = 6 + 1
    capture(game, tmp_path)
    game.gone, game.die_after_looks, game.unit_activity = False, None, 0        # someone woke it
    rc, _ = run(["restore", "--out-dir", str(tmp_path / "run")], game, tmp_path)
    steps = steps_of(tmp_path)
    assert rc == 0 and game.wakes == 0 and steps["sleep"]["status"].startswith("skipped (the unit was no longer asleep")
    g2 = FakeGame(game.world)
    g2.selection_sticks, g2.die_after_looks = True, 6 + 1
    capture(g2, tmp_path, name="gone")
    g2.gone, g2.die_after_looks, g2.unit_gone = False, None, True
    rc, _ = run(["restore", "--out-dir", str(tmp_path / "gone")], g2, tmp_path)
    steps = steps_of(tmp_path, "gone")
    assert rc == 0 and steps["sleep"]["status"].startswith("skipped (the unit is no longer there") and steps["selection"]["status"].startswith("skipped")


def test_the_hang_restore_wakes_the_unit_in_its_one_request(game, tmp_path):
    game.selection_sticks = True
    game.hang_at_look = 8
    rc, env = capture(game, tmp_path)
    m = manifest_of(tmp_path)
    assert rc == ms.EXIT_REPL and m["restores"][-1]["single_request"] is True and game.unit_activity == 0 and game.wakes == 1
    assert {s["step"] for s in m["restores"][-1]["steps"]} >= {"sleep", "selection"}


SLEEP_TEMPLATES = [lambda: ms.t_read_head(), lambda: ms.t_sleep_unit(8192, 469), lambda: ms.t_read_unit(8192),
                   lambda: ms.t_restore_step("sleep", ms.restore_sleep_body(8192, 469)),
                   lambda: ms.t_restore_step("selection", ms.RESTORE_SELECTION_BODY),
                   lambda: ms.t_restore_step("selection-fallback", ms.restore_select_body(8192))]


def test_the_sleep_templates_are_python_2_4_code_range_checked_and_send_true_only_to_the_named_calls():
    for make in SLEEP_TEMPLATES:
        code = make()
        compile(code, "<template>", "exec")
        assert code.startswith("# mapshot:") and not re.search(r"\bwith\b|\bf['\"]|\bas e\b|:=|\bnonlocal\b| if .* else ", code), code
        code = re.sub(r"g\.pushMission\(MissionTypes\.MISSION_(SLEEP|FORTIFY), -1, -1, 0, False, True, MissionAITypes\.NO_MISSIONAI, pl, u\)", "", code)
        code = re.sub(r"CyInterface\(\)\.selectUnit\(u, True, False, False\)", "", code)
        assert "True" not in code, make()
    s = ms.t_sleep_unit(8192, 469)
    assert "canStartMission(int(MissionTypes.MISSION_SLEEP), -1, -1, pl, False)" in s and "MISSION_FORTIFY" in s       # five arguments, mission as an integer
    assert "moveTo" not in s and "MISSION_MOVE" not in s and "doTurn" not in s and "kill" not in s and "initUnit" not in s
    for bad in (-1, True, "1", None, 2**31, 1.0):
        for fn in (lambda b: ms.t_sleep_unit(b, 469), lambda b: ms.t_read_unit(b), lambda b: ms.restore_sleep_body(b, 469), lambda b: ms.restore_select_body(b)):
            with pytest.raises(ms.TemplateError):
                fn(bad)
    with pytest.raises(ms.TemplateError):
        ms.t_sleep_unit(1, -1)


# ------------------------------------------------------------------------------------------------ the end-turn prompt stays outside the kept crop

def test_the_default_crop_ends_above_the_prompt_band_for_the_real_window():
    """Live, 2026-12-09: the prompt's rows are 1025 to 1042 in a 2048 x 1152 frame. The kept crop is centred on the window (it does not move with the
    looked-at plot's offset), so it ends at row 144 + 864 = 1008, above the band that starts at 1016."""
    assert ms.crop_box(2048, 1152, ms.CROP_FRACTION) == (256, 144, 1536, 864)
    assert ms.prompt_band_top(1152) == 1016 and ms.crop_clears_prompt(2048, 1152, ms.CROP_FRACTION)
    assert not ms.crop_clears_prompt(2048, 1152, 0.9) and not ms.crop_clears_prompt(2048, 1152, 1.0)
    safe = ms.prompt_safe_fraction(1152, 0.9)
    assert abs(safe - 0.764) < 1e-9 and ms.crop_clears_prompt(2048, 1152, safe) and ms.prompt_safe_fraction(1152, 0.5) == 0.5
    for h in (200, 720, 1080, 1440):
        assert ms.crop_clears_prompt(h * 16 // 9, h, ms.prompt_safe_fraction(h, 1.0))


def test_a_wider_crop_is_trimmed_before_the_capture_and_recorded(game, tmp_path, capsys):
    rc, _ = capture(game, tmp_path, "--stops", "9,7", "--crop-fraction", "0.95")
    m, out = manifest_of(tmp_path), capsys.readouterr().out
    assert rc == 0 and abs(m["params"]["crop_fraction"] - 0.764) < 1e-9 and "end-turn prompt" in out and "trimmed" in out
    rc, _ = capture(FakeGame(game.world), tmp_path, "--stops", "9,7", name="d")
    assert rc == 0 and manifest_of(tmp_path, "d")["params"]["crop_fraction"] == 0.75 and "end-turn prompt" not in capsys.readouterr().out


def test_a_resumed_run_puts_the_woken_unit_to_sleep_again_keeping_the_first_originals_and_wakes_it_at_the_end(game, tmp_path):
    """An interrupted run restores (the unit is awake and selected again); the resume must sleep it again and wake it again at its own end."""
    game.selection_sticks = True
    game.hang_at_look = 8
    rc, _ = capture(game, tmp_path)
    assert rc == ms.EXIT_REPL and game.unit_activity == 0 and "woken" not in manifest_of(tmp_path)["sleep"]      # the one-request restore reads nothing back
    game.hang_at_look = None
    rc, env = run(["capture", "--resume", "--out-dir", str(tmp_path / "run")], game, tmp_path)
    m = manifest_of(tmp_path)
    assert rc == 0 and game.pushes == ["fortify", "fortify"] and game.unit_activity == 0 and game.wakes == 2 and m["sleep"]["woken"] == "yes"
    assert m["sleep"]["activity_before"] == 0 and steps_of(tmp_path)["sleep"]["status"] == "restored"


def test_the_zoom_probe_takes_a_sharp_ocean_view_without_yield_icons_and_still_refuses_the_blurred_one(game, tmp_path, monkeypatch):
    """Live, 2026-12-09: without the yield icons the ocean at 60 px per plot reads 1.9 (it was refused at 2.0, so the zoom search went on to 109 px per
    plot and 806 stops); the blurred far view reads 1.03 to 1.2."""
    shot = ms.Shot(FakeEnv(game), argparse.Namespace(), tmp_path, {"params": ms.default_params()}, lambda m: None)
    shot.grid, shot.ident = GRID, {"pid": 1}
    for conf, want in ((1.93, True), (1.5, True), (1.2, False), (1.05, False)):
        monkeypatch.setattr(ms, "estimate_shift", lambda a, b, axis, conf=conf: {"dx": 60.0, "dy": -60.0, "confidence": conf})
        assert shot.probe_sharp(9, 7, 0.5)["sharp"] is want, conf
    assert ms.QUICK_SHARP_CONFIDENCE < ms.CALIB_CONFIDENCE and ms.QUICK_SHARP_CONFIDENCE > 1.2


# ------------------------------------------------------------------------------------------------ a resume captures at the calibrated zoom

def quick_first_half(tmp_path, world, die_after):
    g = FakeGame(world)
    g.view_world = quick_world_for
    g.die_after_looks = die_after
    rc, _ = capture(g, tmp_path, "--quick")
    assert rc == ms.EXIT_REFUSED
    g.gone, g.die_after_looks = False, None
    return g


def test_a_resume_asks_the_calibrated_zoom_again_with_the_orthographic_camera_on(tmp_path, world):
    """Live, 2026-12-09: the resume's camera setup (zoom asked before the orthographic camera is on) left the camera at 0.5448 for a calibrated 0.5138;
    every frame of the resumed half was at another scale and was flagged zoom-differs, and the halves did not stitch."""
    g = quick_first_half(tmp_path, world, 20)
    m = manifest_of(tmp_path)
    z = m["resolved_zoom"]
    g.perspective_zoom_floor = z + 0.1                 # the setup alone lands above the calibrated zoom
    rc, env = run(["capture", "--resume", "--quick", "--max-pixels", "100000000", "--out-dir", str(tmp_path / "run")], g, tmp_path)
    m = manifest_of(tmp_path)
    assert rc == 0 and len(m["frames"]) == len(m["stops"])
    assert all("zoom-differs" not in f["flags"] for f in m["frames"])
    asks = [c for t, _w, c in env.repl.sent if t == "camera-zoom"]
    assert len(asks) == 1 and f"SetZoom({z!r})" in asks[0]
    assert env.repl.tags.index("camera-setup") < env.repl.tags.index("camera-zoom") < env.repl.tags.index("look")


def test_a_resume_that_cannot_reach_the_calibrated_zoom_stops_before_a_frame_and_restores(tmp_path, world, capsys, monkeypatch):
    g = quick_first_half(tmp_path, world, 20)
    before = len(manifest_of(tmp_path)["frames"])
    z = manifest_of(tmp_path)["resolved_zoom"]
    real = FakeRepl.answer

    def never_below(self, tag, code):
        out = real(self, tag, code)
        if tag in ("camera-zoom", "camera-setup"):
            self.game.zoom = max(self.game.zoom, z + 0.2)         # the camera cannot come closer than this, however often it is asked
        return out

    monkeypatch.setattr(FakeRepl, "answer", never_below)
    rc, env = run(["capture", "--resume", "--quick", "--max-pixels", "100000000", "--out-dir", str(tmp_path / "run")], g, tmp_path)
    m = manifest_of(tmp_path)
    assert rc == ms.EXIT_CALIBRATION and len(m["frames"]) == before and env.repl.tags.count("camera-zoom") == 2
    assert "not the calibrated" in capsys.readouterr().err and abs(g.zoom - ORIGINAL_ZOOM) < 1e-12 and g.ortho is False      # and restored


def test_a_resumed_frame_at_another_zoom_stops_the_run_instead_of_being_kept(tmp_path, world, capsys):
    g = quick_first_half(tmp_path, world, 20)
    before = len(manifest_of(tmp_path)["frames"])
    calls = {"n": 0}

    def drift(game, look, attempt):
        calls["n"] += 1
        if calls["n"] == 2:
            game.zoom = game.zoom + 0.2                # the camera moves on by itself after the second resumed frame
        return None

    g.grab_hook = drift
    rc, env = run(["capture", "--resume", "--quick", "--max-pixels", "100000000", "--out-dir", str(tmp_path / "run")], g, tmp_path)
    m = manifest_of(tmp_path)
    assert rc == ms.EXIT_CALIBRATION and len(m["frames"]) == before + 2 and all("zoom-differs" not in f["flags"] for f in m["frames"])
    assert "not the calibrated" in capsys.readouterr().err and m["restores"][-1]["steps"]


def test_a_quick_first_run_stops_on_a_frame_at_another_zoom_than_its_calibration(tmp_path, world, capsys):
    """A quick run's calibration was measured at the zoom the camera reached, so a later frame at another zoom would not stitch to the ones taken:
    the run stops, restores and reports (it never goes on for 100 frames flagged zoom-differs)."""
    g = FakeGame(world)
    g.view_world = quick_world_for
    calls = {"n": 0}

    def drift(game, look, attempt):
        calls["n"] += 1
        if calls["n"] == 12:
            game.zoom = game.zoom + 0.2
        return None

    g.grab_hook = drift
    rc, _ = capture(g, tmp_path, "--quick")
    m = manifest_of(tmp_path)
    assert rc == ms.EXIT_CALIBRATION and all("zoom-differs" not in f["flags"] for f in m["frames"])
    assert "not the calibrated" in capsys.readouterr().err and m["restores"][-1]["steps"] and abs(g.zoom - ORIGINAL_ZOOM) < 1e-12 and g.ortho is False


def test_a_default_first_run_still_flags_and_keeps_a_frame_at_another_zoom(tmp_path, world):
    """Only a resumed or quick run stops on it: a default run's zoom is the one asked (which the camera may not reach, for every frame alike), and
    the flag is the record."""
    g = FakeGame(world)
    calls = {"n": 0}

    def drift(game, look, attempt):
        calls["n"] += 1
        if calls["n"] == 12:
            game.zoom = game.zoom + 0.2
        return None

    g.grab_hook = drift
    rc, _ = capture(g, tmp_path)
    m = manifest_of(tmp_path)
    assert rc == 0 and any("zoom-differs" in f["flags"] for f in m["frames"])


# ------------------------------------------------------------------------------------------------ reveal in chunks, read-backs, the globe view (live, 2026-12-09)
# The 2026-12-09 run on a 168 x 276 map: one `setRevealedPlots` took 2.2 s (every plot fires the plotRevealed event into Python), AgentRepl's 2 s budget raised
# Timeout inside a BUG event handler (the Python error popup), the request still answered ok, and the tool recorded the reveal as applied. The zoom it asked
# (0.7) was in the globe view, where every probe was a flat or black frame.

def test_the_reveal_is_sent_in_chunks_that_each_end_inside_the_budget_and_is_read_back(game, tmp_path):
    rc, env = capture(game, tmp_path, "--stops", "9,7")
    m = manifest_of(tmp_path)
    reveals = [c for t, _w, c in env.repl.sent if t == "reveal"]
    assert rc == 0 and len(reveals) == 4 and not any("setRevealedPlots" in c for c in reveals)       # 24 rows, 7 rows per request
    assert all(f"clock() - t0 < {ms.REVEAL_LOOP_SECONDS!r}" in c for c in reveals)                      # a time limit inside the game, below its 2 s budget
    assert ms.REVEAL_LOOP_SECONDS < 2.0
    tags = env.repl.tags
    assert tags.index("reveal") < tags.index("read-revealed") < tags.index("fog-off")
    assert next(a for a in m["applied"] if a["step"] == "reveal")["result"].startswith("setRevealed on every plot in 4 requests; read back: 720 of 720")


def test_a_reveal_that_does_not_read_back_complete_stops_before_a_frame_and_restores(game, tmp_path, capsys):
    game.reveal_misses = 3
    rc, env = capture(game, tmp_path, "--stops", "9,7")
    assert rc == ms.EXIT_CALIBRATION and "717 of 720 plots read back as revealed" in capsys.readouterr().err
    assert "look" not in env.repl.tags and "fog-off" not in env.repl.tags and "restore-camera" in env.repl.tags
    assert game.iface == 0 and game.ortho is False
    assert not any(a["step"] == "reveal" for a in manifest_of(tmp_path).get("applied", []))


def test_a_reveal_request_that_came_close_to_the_budget_stops_the_run(game, tmp_path, capsys):
    game.reveal_ms = ms.REVEAL_SLOW_MS
    rc, env = capture(game, tmp_path, "--stops", "9,7")
    assert rc == ms.EXIT_REPL and "popup" in capsys.readouterr().err and env.repl.tags.count("reveal") == 1
    assert "look" not in env.repl.tags and game.ortho is False


def test_a_request_the_games_budget_cut_off_is_a_failure_never_retried_or_applied(game, tmp_path, capsys):
    env = FakeEnv(game)
    real = env.repl.request

    def cut_off(code, **kw):
        if "# mapshot:reveal" in code and "reveal" not in env.repl.tags:
            env.repl.sent.append(("reveal", True, code))
            return 3, "", "error: execution budget exceeded in the game (budget 2.0 s exceeded); the code was interrupted"
        return real(code, **kw)

    env.repl.request = cut_off
    rc, _ = capture(game, tmp_path, "--stops", "9,7", env=env)
    assert rc == ms.EXIT_REPL and "budget ran out" in capsys.readouterr().err and env.repl.tags.count("reveal") == 1      # not retried
    assert "look" not in env.repl.tags and game.ortho is False and game.iface == 0
    assert not any(a["step"] == "reveal" for a in manifest_of(tmp_path).get("applied", []))


@pytest.mark.parametrize("tag,line", [("fog-off", "fog=off"), ("camera-setup", "camera_set=1")])
def test_an_ok_answer_that_does_not_confirm_the_request_is_not_taken_as_applied(game, tmp_path, capsys, tag, line):
    env = FakeEnv(game)
    real = env.repl.answer
    env.repl.answer = lambda t, code: "" if t == tag else real(t, code)
    rc, _ = capture(game, tmp_path, "--stops", "9,7", env=env)
    assert rc == ms.EXIT_REPL and line in capsys.readouterr().err and "look" not in env.repl.tags
    assert not any(a["step"] == "fog" for a in manifest_of(tmp_path).get("applied", []))


def test_a_zoom_ask_in_the_globe_view_is_a_stop_before_any_frame_and_restores(game, tmp_path, capsys):
    game.globe_above = 0.4
    rc, env = capture(game, tmp_path, "--stops", "9,7", "--zoom", "0.487", "--pitch", "-48.2")
    assert rc == ms.EXIT_CALIBRATION and "globe view" in capsys.readouterr().err
    assert "look" not in env.repl.tags and game.ortho is False and abs(game.zoom - ORIGINAL_ZOOM) < 1e-12


def test_an_explicit_zoom_the_camera_does_not_reach_is_a_stop(game, tmp_path, capsys):
    game.zoom_max = 0.3
    rc, env = capture(game, tmp_path, "--stops", "9,7", "--zoom", "0.487", "--pitch", "-48.2")
    assert rc == ms.EXIT_CALIBRATION and "not the 0.487 asked" in capsys.readouterr().err and "look" not in env.repl.tags


def test_quick_moves_its_start_zoom_closer_until_the_globe_view_is_gone(tmp_path, world):
    """Live: on the 168 x 276 map the start zoom 0.7 was the globe view (from 0.55); the search must not probe it."""
    g = FakeGame(world)
    g.view_world = big_map_view
    g.globe_above = 0.62
    rc, env = capture(g, tmp_path, "--quick")
    m = manifest_of(tmp_path)
    assert rc == 0 and m["resolved_zoom"] <= 0.62
    check = next(a for a in m["applied"] if a["step"] == "camera-check")
    assert "globe view off" in check["result"]
    assert env.repl.tags.index("camera-zoom") < env.repl.tags.index("look")                     # closer before the first look
    assert not any(e.get("globe") for e in m["calibration"]["zoom_search"])


def test_a_globe_view_during_the_zoom_search_is_stepped_past_not_probed(tmp_path, world):
    g = FakeGame(world)
    g.view_world = big_map_view
    env = FakeEnv(g)
    real = env.repl.answer
    state = {"done": False}

    def late_globe(tag, code):
        out = real(tag, code)
        if tag == "poll" and "look" in env.repl.tags and not state["done"]:
            state["done"] = "moving=0" in out                     # the globe is up at the search's first probe, until the camera is still once
            return out.replace("globe=0", "globe=1")
        return out

    env.repl.answer = late_globe
    rc, _ = capture(g, tmp_path, "--quick", env=env)
    m = manifest_of(tmp_path)
    log = m["calibration"]["zoom_search"] if m.get("calibration") else []
    assert rc == 0
    globes = [e for e in log if e.get("globe")]
    assert len(globes) == 1 and not globes[0]["sharp"] and log[-1].get("sharp") is not None

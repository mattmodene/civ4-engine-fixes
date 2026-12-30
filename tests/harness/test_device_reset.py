"""device_reset.py (``civ4-test spike device-reset``) over a fake game: the gates (4 or 12, nothing changed), the originals read once and
kept in the manifest (a resume restores the TRUE originals), the change with its read-back, the restore in ``finally`` with its read-back
(also when the change fails), a restore that does not hold (exit 1, the manual fix), range-checked templates, the region compare and
``reset-verdict.json`` with the reset trace counted between the captures, and the mutation proof that a device-reset with no restore
leaves the game changed. Nothing reaches a game, a window or the desktop."""

from __future__ import annotations

import json
import pathlib
import re

import pytest

import capture
import device_reset as dr
from common import HarnessError

MODES = ["1024 x 768", "1600 x 900", "2048 x 1152"]
RECT = (10, 10, 8, 6)
TRACE = "seq=0000000001 10:00:00 tid=1 INFO core mod: level=info module=minimap CIV4CEF-TEST-TRACE "


class Repl:
    def __init__(self, g):
        self.g = g
        self.sent: list[tuple[str, bool]] = []

    def status_fields(self):
        return self.g.status_rc, dict(self.g.fields)

    def request(self, code, write=False, timeout=None):
        g = self.g
        self.sent.append((code, write))
        if code == dr.READ_CODE:
            return 0, (f"res={g.res}\nres_max={len(MODES)}\naa={g.aa}\naa_max=4\n"
                       + "".join(f"mode {i} {m}\n" for i, m in enumerate(MODES))), ""
        if code == dr.KIND_CODE:
            return 0, f"network=0\nhotseat={g.hotseat}\npbem=0\n", ""
        m = re.search(r"p\.(setResolution|setAntiAliasing)\((\d+)\)", code)
        if m:
            if not write:
                return 5, "", "refused"
            g.sets.append((m.group(1), int(m.group(2))))
            if g.fail_set and len(g.sets) == 1:
                return 1, "", "Traceback: boom"
            if not (g.sticky and len(g.sets) > 1) and not g.ignore_set:
                setattr(g, "res" if m.group(1) == "setResolution" else "aa", int(m.group(2)))
                if m.group(1) == "setResolution":
                    g.move_window(int(m.group(2)))
                g.log(TRACE + f"reset n={len(g.sets)} at=enter\n" + TRACE + f"reset n={len(g.sets)} at=exit\n")
        if "getResolution()" in code or "getAntiAliasing()" in code:
            return 0, f"res={g.res}\naa={g.aa}\n", ""
        raise AssertionError(f"unexpected request {code!r}")


class Game:
    """The fake game and everything device-reset's Env offers."""

    def __init__(self, tmp: pathlib.Path):
        self.tmp = tmp
        self.res, self.aa, self.hotseat = 2, 0, 0
        self.status_rc = 0
        self.fields = {"ENABLE": "present", "ENABLE_WRITE": "present", "write_enabled": "true", "context": "game"}
        self.sets: list[tuple[str, int]] = []
        self.fail_set = self.sticky = self.ignore_set = False
        self.differ_after = False
        self.stable_noise = 0        # the first N stability-gate captures alternate in colour (a minimap still changing)
        self.stable_seen = 0
        self.before_differs = False  # the before capture differs from the gate's last picture (a change after the gate)
        self.ready_differs = False   # the ready capture differs from the before capture (run 6: 26 pixels)
        self.faint_after = 0         # this many pixels of the minimap rectangle are one level off in the after capture
        # the window apart from the getter (run 4, 2026-12-14): win is the mode the window has, pending the one the game will show next
        self.win = self.pending = 2
        self.lag = False             # the window shows the PREVIOUS mode on each CHANGE of value (runs 4 and 5); the same value again does nothing
        self.lag_sets = 10**6        # the lag applies only to the first this-many sets, then the window follows at once (a game that catches up)
        self.stuck_window = False    # the window never moves
        self.window_frozen_from = 0  # from this set count on (1-based) the window ignores every set; 0: never
        self.popup_for = 0           # the first N `ready` captures show a modal dialog in the middle of the window
        self.popup_survives_dismiss = False   # the module's dismiss-popups does not clear it (or is not run)
        self.need_reveal = False     # the minimap image is drawn only once reveal-map ran (a fogged map shows nothing)
        self.revealed = False
        self.commands: list[str] = []
        self.command_word = "called"
        self.left_script: list[int] = []     # what successive dismiss-popups asks report as left (the Dawn of Man needed three asks, run 5)
        self.left_forced: int | None = None   # what dismiss-popups reports as left (a modal choice popup the picture check does not see); -1 unknown
        self.command_error: HarnessError | None = None
        self.ready_seen = 0
        self.size = (40, 30)         # the picture's size, and the minimap image rectangle in it
        self.rect = RECT
        self.after_size: tuple[int, int] | None = None
        self.ident_error: HarnessError | None = None
        self.display_error: HarnessError | None = None
        self.r = Repl(self)
        self.t = 0.0
        (tmp / "game" / "civ4ml").mkdir(parents=True)
        self.log_path = tmp / "game" / "civ4ml" / "civ4ml-game-20261214T100000Z-0000000001.log"
        self.log_path.write_text(TRACE + "reset trace on window=testbuild-trace-recreate by=table rva=0x005a4f90\n")   # core/reset_trace.cpp format_on: by=<table|scan>, an RVA

    def log(self, text):
        with open(self.log_path, "a") as fh:
            fh.write(text)

    def check_display(self):
        if self.display_error:
            raise self.display_error

    # Env
    def go_ahead(self):
        if self.ident_error:
            raise self.ident_error
        return {"pid": 4242, "pid_start": "1"}

    def game_dir(self, ident):
        return self.tmp / "game"

    def repl(self):
        return self.r

    def command(self, name):
        """Env.command: the module's answer to one staged automation command."""
        import automation_log as AL

        self.commands.append(name)
        if self.command_error:
            raise self.command_error
        extra = ""
        if name == "dismiss-popups":
            closed = 1 if self.popup_for > self.ready_seen else 0
            if not self.popup_survives_dismiss:
                self.popup_for = 0
            left = self.left_forced if self.left_forced is not None else (1 if self.popup_for > self.ready_seen else 0)
            if self.left_script:
                left = self.left_script.pop(0)
            extra = f" closed={closed} cleared=1 left={'unknown' if left < 0 else left}"
        elif name == "reveal-map":
            self.revealed = True
            extra = " count=52416"
        line = f"module=automation automation: command={name} seq={len(self.commands)} result={self.command_word}" + (extra if self.command_word == "called" else "")
        return AL.Outcome(name, seq=len(self.commands), accepted=True, word=self.command_word, lines=[line])

    def move_window(self, mode):
        """What a setResolution does to the window: it follows at once, one change late (``lag``), or not at all."""
        if self.stuck_window or (self.window_frozen_from and len(self.sets) >= self.window_frozen_from):
            return
        if self.lag and len(self.sets) <= self.lag_sets:
            if mode != self.pending:
                self.win, self.pending = self.pending, mode
        else:
            self.win = self.pending = mode

    def geometry(self):
        w, h = (int(v) for v in MODES[self.win].split(" x "))
        return {"x": 0, "y": 0, "width": w, "height": h}

    def capture(self, out_dir, name):
        colour = (200, 100, 50) if not (self.differ_after and name.startswith("after")) else (10, 220, 30)
        if name.startswith("stable"):
            self.stable_seen += 1
            if self.stable_seen <= self.stable_noise:        # a minimap still redrawing: each gate capture differs from the one before
                colour = (200, 100, 50) if self.stable_seen % 2 else (10, 220, 30)
        if (self.before_differs and name.startswith("before")) or (self.ready_differs and name.startswith("ready")):
            colour = (10, 220, 30)
        w, h = self.after_size if (self.after_size and name.startswith("after")) else self.size
        popup = False
        if name.startswith("ready"):
            self.ready_seen += 1
            popup = self.ready_seen <= self.popup_for
        rx, ry, rw, rh = self.rect
        rows = []
        for y in range(h):
            row = bytearray(b"\0\0\0" * w)
            if ry <= y < ry + rh and (self.revealed or not self.need_reveal):
                for x in range(rx, rx + rw):
                    row[x * 3:x * 3 + 3] = bytes(colour)
            if popup and round(h * 0.25) <= y < round(h * 0.68):
                for x in range(round(w * 0.32), round(w * 0.68)):
                    row[x * 3:x * 3 + 3] = bytes((100, 110, 150))   # a dialog's panel: blue-grey
            if self.faint_after and name.startswith("after") and y == ry:
                for k in range(min(self.faint_after, rw)):
                    row[(rx + k) * 3] = row[(rx + k) * 3] + 1
            rows.append(bytes(row))
        path = out_dir / f"{name}.png"
        capture.write_png(path, w, h, rows)
        return path

    def read_png(self, path):
        return capture.read_png(path.read_bytes())

    def sleep(self, s):
        self.t += s

    def clock(self):
        return self.t


@pytest.fixture
def game(tmp_path):
    return Game(tmp_path)


def view(tmp_path) -> str:
    p = tmp_path / "view.json"
    p.write_text(json.dumps({"search": [0, 0, 40, 30], "background": [0, 0, 0]}))
    return str(p)


def go(game, tmp_path, *more) -> int:
    return dr.main(["--run-dir", str(tmp_path / "run"), "--out-dir", str(tmp_path / "out"), "--view", view(tmp_path), *more], game)


def verdict(tmp_path) -> dict:
    return json.loads((tmp_path / "out" / dr.VERDICT).read_text())


def manifest(tmp_path) -> dict:
    return json.loads((tmp_path / "out" / dr.MANIFEST).read_text())


# ---- the pass

def test_a_resolution_change_there_and_back_with_an_unchanged_minimap_passes(game, tmp_path):
    assert go(game, tmp_path, "--via", "resolution") == dr.EXIT_OK
    assert game.res == 2 and game.sets == [("setResolution", 1), ("setResolution", 2)]
    v = verdict(tmp_path)
    assert v["outcome"] == "pass" and v["change"]["readback"] == 1 and v["restore"]["ok"] and v["compare"]["identical"]
    assert v["compare"]["view_checked"] is True and v["compare"]["rect"] == list(RECT)
    assert v["change"]["geometry"]["width"] == 1600 and v["restore"]["geometry"]["width"] == 2048
    assert v["trace_reset"]["code"] == 0 and v["log"]["since"] < v["log"]["until"]
    assert manifest(tmp_path)["originals"]["res"] == 2 and manifest(tmp_path)["state"] == "restored"
    writes = [w for c, w in game.r.sent if "set" in c and "CyUserProfile" in c and ("setResolution" in c)]
    assert writes == [True, True] and all(not w for c, w in game.r.sent if c in (dr.READ_CODE, dr.KIND_CODE))


def test_a_faint_difference_passes_and_the_verdict_reports_the_count_and_the_delta(game, tmp_path):
    """Owner decision 2026-12-14: a few pixels one level off (run 5's anti-aliasing compare: 1 of 37,961) are not a different picture."""
    game.faint_after = 1
    assert go(game, tmp_path, "--via", "antialiasing") == dr.EXIT_OK
    c = verdict(tmp_path)["compare"]
    assert verdict(tmp_path)["outcome"] == "pass" and c["identical"] and c["byte_identical"] is False
    assert c["raw_different"] == 1 and c["raw_max_channel_difference"] == 1 and c["tolerated_faint"]["count"] == 1


# ---- the stability gate (wpf run 6)

def test_a_stable_screen_passes_the_gate_in_three_captures_and_the_verdict_says_so(game, tmp_path):
    assert go(game, tmp_path, "--via", "antialiasing") == dr.EXIT_OK
    s = verdict(tmp_path)["stability"]
    assert s["checked"] and s["ok"] and s["captures"] == 3 and s["consecutive_needed"] == dr.STABLE_CONSECUTIVE
    assert s["last_difference"]["raw_different"] == 0 and len(s["history"]) == 3 and s["before_check"]["identical"] is True
    assert len(list((tmp_path / "out").glob("stable-*.png"))) == 3
    assert verdict(tmp_path)["ready_vs_before"]["raw_different"] == 0 and "reading" not in verdict(tmp_path)


def test_a_minimap_that_settles_late_is_waited_on_and_the_gate_counts_the_captures(game, tmp_path):
    game.stable_noise = 4
    assert go(game, tmp_path, "--via", "antialiasing") == dr.EXIT_OK
    s = verdict(tmp_path)["stability"]
    assert s["ok"] and s["captures"] == 7 and s["last_difference"]["raw_different"] == 0
    assert [h["identical"] for h in s["history"][1:]] == [False, False, False, False, True, True]     # the streak restarts at each change
    assert game.sets == [("setAntiAliasing", 2), ("setAntiAliasing", 0)]


def test_a_minimap_that_never_settles_is_screen_not_stable_and_nothing_was_changed(game, tmp_path, capsys):
    game.stable_noise = 10**6
    assert go(game, tmp_path, "--via", "antialiasing", "--stable-timeout", "10") == dr.EXIT_REFUSED
    v = verdict(tmp_path)
    assert v["outcome"] == "screen-not-stable" and v["stability"]["ok"] is False and v["stability"]["captures"] == 11
    assert v["stability"]["last_difference"]["raw_different"] > 0 and "still changing" in v["stability"]["problem"]
    assert game.sets == [] and "captures" not in v and not list((tmp_path / "out").glob("before-*"))
    assert "nothing is changed" in capsys.readouterr().out


def test_a_change_between_the_gate_and_the_before_capture_is_not_a_stable_start(game, tmp_path):
    game.before_differs = True
    assert go(game, tmp_path, "--via", "antialiasing") == dr.EXIT_REFUSED
    v = verdict(tmp_path)
    assert v["outcome"] == "screen-not-stable" and "before capture differs" in v["stability"]["problem"] and game.sets == []


def test_the_ready_capture_against_the_before_capture_is_reported(game, tmp_path):
    game.ready_differs = True
    assert go(game, tmp_path, "--via", "antialiasing") == dr.EXIT_OK
    r = verdict(tmp_path)["ready_vs_before"]
    assert r["raw_different"] == 8 * 6 and r["raw_max_channel_difference"] > 100 and r["identical"] is False and r["rect"] == list(RECT)


def test_the_gate_can_be_switched_off_and_a_difference_then_does_not_claim_the_reset(game, tmp_path):
    game.differ_after = True
    assert go(game, tmp_path, "--via", "antialiasing", "--stable-timeout", "0") == dr.EXIT_FAILED
    v = verdict(tmp_path)
    assert v["stability"] == {"checked": False, "ok": True} and not list((tmp_path / "out").glob("stable-*"))
    assert "may predate the reset" in v["reading"] and "came from the device reset" not in v["reading"]


def test_a_difference_after_a_stable_start_is_read_as_the_resets_own_effect(game, tmp_path, capsys):
    """FIX-001's reading rule: with the gate passed, a region that still differs after the reset is a finding, not a harness fault."""
    game.differ_after = True
    assert go(game, tmp_path, "--via", "antialiasing") == dr.EXIT_FAILED
    v = verdict(tmp_path)
    assert v["outcome"] == "region-differs" and v["stability"]["ok"]
    assert "came from the device reset" in v["reading"] and "not a harness fault" in v["reading"]
    assert "reading:" in capsys.readouterr().out


def test_the_gate_derives_the_view_itself_when_given_neither_view_nor_rect(game, tmp_path):
    game.size, game.rect = (400, 300), (360, 265, 20, 15)
    args = ["--run-dir", str(tmp_path / "run"), "--out-dir", str(tmp_path / "out"), "--via", "antialiasing"]
    assert dr.main(args, game) == dr.EXIT_OK
    v = verdict(tmp_path)
    assert v["stability"]["ok"] and v["stability"]["rect"] == [360, 265, 20, 15]


def test_a_faint_difference_over_the_pixel_limit_is_region_differs(game, tmp_path):
    game.faint_after = 5
    assert go(game, tmp_path, "--via", "antialiasing") == dr.EXIT_FAILED
    v = verdict(tmp_path)
    assert v["outcome"] == "region-differs" and v["compare"]["different"] == 5 and v["compare"]["max_channel_difference"] == 1


def test_anti_aliasing_is_the_alternative(game, tmp_path):
    assert go(game, tmp_path, "--via", "antialiasing") == dr.EXIT_OK
    assert game.sets == [("setAntiAliasing", 2), ("setAntiAliasing", 0)] and game.aa == 0


def test_the_mode_can_be_named_by_its_text(game, tmp_path):
    assert go(game, tmp_path, "--via", "resolution", "--mode", "1024x768") == dr.EXIT_OK and game.sets[0] == ("setResolution", 0)


# ---- the originals, read once

def test_a_resume_restores_the_true_originals_from_the_manifest(game, tmp_path):
    assert go(game, tmp_path, "--via", "resolution") == dr.EXIT_OK
    game.res = game.win = game.pending = 0           # an interrupted run left the game changed: the manifest still says 2
    game.sets.clear()
    (tmp_path / "out" / dr.VERDICT).rename(tmp_path / "out" / "first-verdict.json")
    assert go(game, tmp_path, "--via", "resolution") == dr.EXIT_OK
    assert game.res == 2 and game.sets[0] == ("setResolution", 2)    # put back before the before capture
    m = manifest(tmp_path)
    assert m["originals"]["res"] == 2 and m["resumes"][0]["found"]["res"] == 0


# ---- the restore

def test_the_restore_runs_in_finally_when_the_change_fails(game, tmp_path):
    game.fail_set = True
    assert go(game, tmp_path, "--via", "resolution") == dr.EXIT_FAILED
    assert game.sets == [("setResolution", 1), ("setResolution", 2)] and game.res == 2
    assert verdict(tmp_path)["outcome"] == "change-not-applied"


def test_a_restore_that_does_not_read_back_fails_with_the_manual_fix(game, tmp_path, capsys):
    game.sticky = True
    assert go(game, tmp_path, "--via", "resolution") == dr.EXIT_FAILED
    captured = capsys.readouterr()
    assert "RESTORE FAILED" in captured.out + captured.err
    v = verdict(tmp_path)
    assert v["restore"]["ok"] is False and "after" not in v["captures"] and manifest(tmp_path)["state"] == "restore-failed"
    assert v["outcome"] == "restore-failed"      # the label is for a getter that did not read the original back


def test_mutation_proof_a_device_reset_with_no_restore_leaves_the_game_changed(game, tmp_path, monkeypatch):
    """The restored resolution checked above is the restore's and nothing else's: with it taken out (claiming success) the game is left at
    the changed mode."""
    monkeypatch.setattr(dr.Reset, "restore", lambda self, via, orig, *more: {"ok": True, "window_ok": True, "readback": orig["res"]})
    go(game, tmp_path, "--via", "resolution")
    assert game.res != 2


# ---- the templates and the compare

@pytest.mark.parametrize("more", [["--index", "5"], ["--index", "2"], ["--aa", "9"]])
def test_a_template_outside_the_games_range_or_equal_to_now_is_refused_before_a_change(game, tmp_path, more):
    via = "antialiasing" if "--aa" in more else "resolution"
    assert go(game, tmp_path, "--via", via, *more) == dr.EXIT_REFUSED and game.sets == []


def test_a_minimap_that_differs_after_the_reset_fails(game, tmp_path):
    game.differ_after = True
    assert go(game, tmp_path, "--via", "resolution") == dr.EXIT_FAILED
    v = verdict(tmp_path)
    assert v["outcome"] == "region-differs" and v["restore"]["ok"] and game.res == 2


def test_a_setter_the_game_ignores_is_not_a_pass(game, tmp_path):
    game.ignore_set = True
    assert go(game, tmp_path, "--via", "resolution") == dr.EXIT_FAILED and verdict(tmp_path)["outcome"] == "change-not-applied"


def test_a_malformed_rect_or_view_is_a_usage_error_before_the_game_is_touched(game, tmp_path):
    assert dr.main(["--run-dir", str(tmp_path), "--via", "resolution", "--rect", "1,2,3"], game) == dr.EXIT_USAGE and game.r.sent == []
    bad = tmp_path / "bad.json"
    bad.write_text("{}")
    assert dr.main(["--run-dir", str(tmp_path), "--via", "resolution", "--view", str(bad)], game) == dr.EXIT_USAGE and game.r.sent == []


# ---- the window, not the getter (run 4, 2026-12-14)

def test_a_window_that_follows_only_the_previous_change_is_modelled_and_is_its_own_verdict(game, tmp_path, capsys):
    """Run 5: the window stays at the old size after the change and takes the PREVIOUS mode's size at the next change of value; the same
    value again does nothing. No sequence of setters ends with the window and the getter agreeing, so the walk checks it a second time
    and the verdict says so (window-lags), with the reset trace still read and no compare made."""
    game.lag = True
    assert go(game, tmp_path, "--via", "resolution") == dr.EXIT_FAILED
    assert game.sets == [("setResolution", 1), ("setResolution", 2), ("setResolution", 1), ("setResolution", 2)]   # no same-value re-application
    v = verdict(tmp_path)
    assert v["outcome"] == "window-lags" and manifest(tmp_path)["state"] == "window-lags"
    assert v["restore"]["ok"] is True and v["restore"]["window_ok"] is False and v["restore"]["readback"] == 2
    assert v["change"]["window"]["matches"] == "previous" and v["change"]["window"]["observed"] == [2048, 1152]
    assert v["restore"]["window"]["observed"] == [1600, 900]            # the size of the mode before the last change (the walk's mode 1)
    assert [w["round"] for w in v["restore"]["walk"]] == [1]
    m = v["window_model"]
    assert m["follows"] == "previous-change" and m["evidence_steps"] == 4 and m["previous"] == 4 and m["current"] == 0
    assert [h["matches"] for h in m["history"]] == ["previous"] * 4
    assert "trace_reset" in v and v["trace_reset"]["code"] == 0          # the pairs are read although the restore did not hold
    assert "after" not in v["captures"] and "compare" not in v
    out = capsys.readouterr().out
    assert "walk 1 of 1" in out and "follows only the PREVIOUS resolution change" in out and "applying it again" not in out


def test_the_walk_can_be_switched_off(game, tmp_path):
    game.lag = True
    assert go(game, tmp_path, "--via", "resolution", "--restore-walks", "0") == dr.EXIT_FAILED
    v = verdict(tmp_path)
    assert game.sets == [("setResolution", 1), ("setResolution", 2)] and v["restore"]["walk"] == []
    assert v["window_model"]["evidence_steps"] == 2 and v["outcome"] == "window-lags"      # two checked steps are enough to call it a lag


def test_one_checked_step_is_not_enough_to_call_a_window_a_lag(game, tmp_path):
    game.lag = True
    assert go(game, tmp_path, "--via", "resolution", "--restore-walks", "0", "--index", "0") == dr.EXIT_FAILED
    assert verdict(tmp_path)["outcome"] == "window-lags"      # (two steps again: the change and the restore); one needs a failed change
    assert dr.lagging({"ok": True, "window_ok": False, "window_model": {"follows": "previous-change", "evidence_steps": 1}}) is False
    assert dr.lagging({"ok": True, "window_ok": False, "window_model": {"follows": "mixed", "evidence_steps": 4}}) is False
    assert dr.lagging({"ok": False, "window_ok": False, "window_model": {"follows": "previous-change", "evidence_steps": 4}}) is False


def test_a_change_of_value_that_moves_the_window_makes_the_walk_restore_it(game, tmp_path, capsys):
    """If the game catches up (the window follows the getter from the third setter call on), the walk's second change puts the window
    back and the run passes: the model is a finding of the run, not an assumption of the code."""
    game.lag, game.lag_sets = True, 2
    assert go(game, tmp_path, "--via", "resolution") == dr.EXIT_OK
    v = verdict(tmp_path)
    assert v["outcome"] == "pass" and v["restore"]["window_ok"] is True and game.win == 2 and v["compare"]["identical"]
    assert len(v["restore"]["walk"]) == 1 and v["restore"]["walk"][0]["restored"]["window"]["observed"] == [2048, 1152]
    assert v["window_model"]["follows"] == "mixed" and manifest(tmp_path)["state"] == "restored"
    assert "walk 1 of 1" in capsys.readouterr().out


def test_no_capture_is_made_for_the_compare_until_the_window_is_the_original_size(game, tmp_path, monkeypatch):
    game.lag = True
    seen = []
    real = game.capture

    def capture_logged(out_dir, name):
        seen.append((name.split("-")[0], dr.size_of(game.geometry())))
        return real(out_dir, name)

    monkeypatch.setattr(game, "capture", capture_logged)
    assert go(game, tmp_path, "--via", "resolution", "--ready-timeout", "0") == dr.EXIT_FAILED
    assert seen == [("stable", (2048, 1152))] * 3 + [("before", (2048, 1152))]   # the gate's three, then no after capture: the window is not at the original size


def test_the_start_window_must_be_the_size_of_the_mode_the_getter_reads(game, tmp_path, capsys):
    """Run 5's anti-aliasing route started with the window lagging from the resolution route: refused, nothing changed, its own verdict."""
    game.win = 1                                       # the getter reads mode 2 (2048x1152), the window is 1600x900
    for via in ("antialiasing", "resolution"):
        game.sets.clear()
        out = tmp_path / via
        assert dr.main(["--run-dir", str(tmp_path / "run"), "--out-dir", str(out), "--view", view(tmp_path), "--via", via], game) == dr.EXIT_REFUSED
        v = json.loads((out / dr.VERDICT).read_text())
        assert v["outcome"] == "start-window-mismatch" and game.sets == [] and not (out / dr.MANIFEST).exists()
        assert v["start_window"] == {"checked": True, "expected": [2048, 1152], "observed": [1600, 900], "ok": False, "mode": 2}
    assert "the window is lagging" in capsys.readouterr().out


def test_a_second_route_in_the_same_folder_is_refused_while_the_window_lags_from_the_first(game, tmp_path):
    """The resumed run reads its originals from the manifest, so the start check is the only thing that notices the lagging window."""
    game.lag = True
    assert go(game, tmp_path, "--via", "resolution") == dr.EXIT_FAILED
    (tmp_path / "out" / dr.VERDICT).rename(tmp_path / "out" / "first-verdict.json")
    game.sets.clear()
    assert go(game, tmp_path, "--via", "antialiasing") == dr.EXIT_REFUSED
    v = verdict(tmp_path)
    assert v["outcome"] == "start-window-mismatch" and game.sets == [] and v["start_window"]["ok"] is False


def test_a_left_over_setting_that_cannot_be_put_back_with_the_window_is_the_restore_outcome(game, tmp_path):
    assert go(game, tmp_path, "--via", "resolution") == dr.EXIT_OK
    (tmp_path / "out" / dr.VERDICT).rename(tmp_path / "out" / "first-verdict.json")
    game.lag = True
    game.res = 0
    game.win = game.pending = 0
    game.sets.clear()
    assert go(game, tmp_path, "--via", "antialiasing", "--restore-walks", "0") == dr.EXIT_FAILED
    v = verdict(tmp_path)
    assert v["outcome"] == "window-not-restored" and game.sets == [("setResolution", 2)] and "pre_restore" in v


def test_a_window_that_never_takes_the_new_size_is_its_own_verdict_naming_both_sizes(game, tmp_path, capsys):
    game.stuck_window = True
    assert go(game, tmp_path, "--via", "resolution") == dr.EXIT_FAILED
    v = verdict(tmp_path)
    assert v["outcome"] == "change-window-mismatch" and v["change_applied"] is True and game.res == 2
    assert v["change"]["window"]["expected"] == [1600, 900] and v["change"]["window"]["observed"] == [2048, 1152]
    assert "after" not in v["captures"] and "compare" not in v
    assert "expected 1600x900, observed 2048x1152" in capsys.readouterr().out
    assert [s for s in game.sets].count(("setResolution", 1)) == 1          # applied once: the same value again does nothing


def test_a_restore_the_getter_confirms_but_the_window_does_not_follow_is_window_not_restored(game, tmp_path, capsys):
    game.window_frozen_from = 2                      # the change moves the window; every later set leaves it where it is
    assert go(game, tmp_path, "--via", "resolution") == dr.EXIT_FAILED
    out = capsys.readouterr().out
    v = verdict(tmp_path)
    assert v["outcome"] == "window-not-restored" and v["outcome"] != "restore-failed"
    assert v["restore"]["ok"] is True and v["restore"]["window_ok"] is False and v["restore"]["readback"] == 2
    assert v["restore"]["window"]["expected"] == [2048, 1152] and v["restore"]["window"]["observed"] == [1600, 900]
    assert "after" not in v["captures"] and manifest(tmp_path)["state"] == "window-not-restored"
    assert "RESTORE FAILED" in out and "window is 1600x900 where the original is 2048x1152" in out and "Fix by hand" in out


def test_pictures_of_two_sizes_are_their_own_label_when_the_restore_held(game, tmp_path):
    game.after_size = (50, 30)
    assert go(game, tmp_path, "--via", "resolution") == dr.EXIT_FAILED
    v = verdict(tmp_path)
    assert v["outcome"] == "picture-size-mismatch" and v["restore"]["ok"] and v["restore"]["window_ok"]
    assert "before 40x30, after 50x30" in v["compare"]["error"]


def test_a_compare_the_pictures_refuse_for_another_reason_is_not_comparable(game, tmp_path):
    other = tmp_path / "empty-view.json"
    other.write_text(json.dumps({"search": [0, 0, 5, 5], "background": [0, 0, 0]}))      # nothing in the search area but background
    assert dr.main(["--run-dir", str(tmp_path / "run"), "--out-dir", str(tmp_path / "out"), "--view", str(other), "--via", "resolution"], game) == 1
    v = verdict(tmp_path)
    assert v["outcome"] == "not-comparable" and "no minimap image found" in v["compare"]["error"]


def test_every_outcome_is_named_by_the_step_that_decided_it():
    import inspect

    assert list(inspect.signature(dr.finish).parameters) == ["r", "verdict", "stamp", "code", "outcome"]
    assert dr.restore_outcome({"ok": False}) == "restore-failed" and dr.restore_outcome({"ok": True, "window_ok": False}) == "window-not-restored"
    assert dr.restore_outcome({"ok": True, "window_ok": False, "window_model": {"follows": "previous-change", "evidence_steps": 2}}) == "window-lags"
    assert dr.restore_held({"ok": True, "window_ok": True}) and not dr.restore_held({"ok": True, "window_ok": False})


def test_the_anti_aliasing_route_expects_the_original_window_size_and_checks_it(game, tmp_path):
    assert go(game, tmp_path, "--via", "antialiasing") == dr.EXIT_OK
    v = verdict(tmp_path)
    assert v["change"]["window"]["expected"] == [2048, 1152] and v["change"]["window"]["ok"] is True and v["restore"]["window_ok"] is True
    assert dr.change_expect("antialiasing", 2, {"geometry": {"width": 7, "height": 8}}, []) == (7, 8)


def test_a_window_that_moves_on_an_anti_aliasing_change_is_caught_and_the_setter_applied_again(game, tmp_path, monkeypatch):
    real = game.geometry
    state = {"n": 0}

    def jumpy():
        g = real()
        if game.aa == 2 and state["n"] < 3:           # the window shows a wrong size for a few reads after the change
            state["n"] += 1
            return {**g, "width": 1600, "height": 900}
        return g

    monkeypatch.setattr(game, "geometry", jumpy)
    assert go(game, tmp_path, "--via", "antialiasing", "--window-timeout", "1", "--poll", "0.5") == dr.EXIT_OK
    assert verdict(tmp_path)["change"]["window"]["ok"] is True


def test_the_anti_aliasing_route_also_puts_a_left_over_resolution_back_first(game, tmp_path):
    assert go(game, tmp_path, "--via", "resolution") == dr.EXIT_OK
    (tmp_path / "out" / dr.VERDICT).rename(tmp_path / "out" / "first-verdict.json")
    game.res = game.win = game.pending = 0           # an interrupted resolution run
    game.sets.clear()
    assert go(game, tmp_path, "--via", "antialiasing") == dr.EXIT_OK
    assert game.sets[0] == ("setResolution", 2) and game.res == 2 and "resolution" in verdict(tmp_path)["pre_restore"]


# ---- a clear screen first

def test_the_dismiss_command_clears_the_popup_before_the_first_check_so_no_operator_is_needed(game, tmp_path, capsys):
    game.popup_for = 999                              # a popup that only the module's command removes
    assert go(game, tmp_path, "--via", "resolution") == dr.EXIT_OK
    v = verdict(tmp_path)
    assert game.commands == ["dismiss-popups", "reveal-map"]                 # both through the module, before the first capture
    assert v["prepare"]["dismiss"]["word"] == "called" and v["prepare"]["dismiss"]["count"] is None
    assert v["prepare"]["reveal"]["count"] == 52416
    assert v["ready"] == {"checked": True, "ok": True, "polls": 1, "seconds": v["ready"]["seconds"], "left": 0}
    assert v["prepare"]["dismiss"]["closed"] == 1 and v["prepare"]["dismiss"]["cleared"] == 1 and v["prepare"]["dismiss"]["left"] == 0
    assert "dismiss-popups: result=called closed=1 cleared=1 left=0" in capsys.readouterr().out
    assert game.sets[0] == ("setResolution", 1)                                           # nothing changed until the screen was clear


def test_dismiss_is_asked_again_until_left_is_zero_before_anything_else(game, tmp_path):
    game.left_script = [1, 1, 0]
    assert go(game, tmp_path, "--via", "antialiasing", "--ready-timeout", "0") == dr.EXIT_OK
    assert game.commands == ["dismiss-popups"] * 3 + ["reveal-map"]
    p = verdict(tmp_path)["prepare"]
    assert p["dismiss"]["left"] == 1 and [d["left"] for d in p["dismiss_repeats"]] == [1, 0]


def test_the_dismiss_repeat_is_bounded(game, tmp_path):
    game.left_script = [1] * 20
    go(game, tmp_path, "--via", "antialiasing", "--ready-timeout", "0", "--dismiss-repeats", "2")
    assert game.commands.count("dismiss-popups") == 2 and verdict(tmp_path)["outcome"] == "pass"   # left is not the check with the timeout 0


def test_an_unknown_or_refused_dismiss_is_not_asked_again(game, tmp_path):
    game.left_script = [-1]
    go(game, tmp_path, "--via", "antialiasing", "--ready-timeout", "0")
    assert game.commands.count("dismiss-popups") == 1


def test_a_refused_dismiss_is_not_asked_again(game, tmp_path):
    game.command_word = "gate-kind"
    go(game, tmp_path, "--via", "antialiasing", "--ready-timeout", "0")
    assert game.commands.count("dismiss-popups") == 1


def test_a_popup_that_goes_on_a_moment_after_the_dismiss_is_waited_on_and_the_run_goes_on(game, tmp_path, capsys):
    game.popup_for = 2
    game.popup_survives_dismiss = True                # the screen takes a few frames to leave
    assert go(game, tmp_path, "--via", "resolution") == dr.EXIT_OK
    v = verdict(tmp_path)
    assert v["ready"]["ok"] is True and v["ready"]["polls"] == 3
    assert len(list((tmp_path / "out").glob("ready-*.png"))) == 3
    out = capsys.readouterr().out
    assert "waiting up to" in out and "the module reports 1 popup(s) or screen(s) still up" in out
    assert game.commands.count("dismiss-popups") >= 2                                     # asked again while waiting
    assert v["prepare"]["dismiss_again"] and v["prepare"]["dismiss_again"][-1]["left"] == 0


def test_a_popup_still_up_after_the_dismiss_is_screen_not_ready_and_nothing_was_changed(game, tmp_path, capsys):
    game.popup_for = 999
    game.popup_survives_dismiss = True
    assert go(game, tmp_path, "--via", "resolution", "--ready-timeout", "9", "--ready-poll", "3") == dr.EXIT_REFUSED
    v = verdict(tmp_path)
    assert v["outcome"] == "screen-not-ready" and v["ready"]["ok"] is False and "popup" in v["ready"]["problem"]
    assert v["prepare"]["dismiss"]["word"] == "called"                                    # the command ran; the check is what refused
    assert game.sets == [] and "captures" not in v and not list((tmp_path / "out").glob("before-*"))


def test_a_modal_choice_the_module_leaves_up_is_screen_not_ready_even_when_the_picture_shows_no_popup(game, tmp_path, capsys):
    game.left_forced = 1                          # e.g. a choose-production popup: the module never answers it and says it is left
    assert go(game, tmp_path, "--via", "resolution", "--ready-timeout", "9", "--ready-poll", "3") == dr.EXIT_REFUSED
    v = verdict(tmp_path)
    assert v["outcome"] == "screen-not-ready" and v["ready"]["left"] == 1 and "1 popup(s) or screen(s) still up" in v["ready"]["problem"]
    assert game.sets == [] and v["prepare"]["dismiss"]["left"] == 1
    assert "never" not in v["ready"]["problem"] and "popup" in capsys.readouterr().out


def test_an_unknown_left_does_not_block_and_the_picture_check_alone_decides(game, tmp_path):
    game.left_forced = -1                         # the module could not read what is left
    assert go(game, tmp_path, "--via", "resolution") == dr.EXIT_OK
    v = verdict(tmp_path)
    assert v["prepare"]["dismiss"]["left"] is None and v["ready"]["ok"] is True and v["ready"]["left"] is None


def test_a_refused_or_unanswered_command_is_recorded_and_the_popup_check_decides(game, tmp_path):
    game.command_word = "python-error"
    assert go(game, tmp_path, "--via", "resolution") == dr.EXIT_OK                        # no popup was up: the run goes on
    v = verdict(tmp_path)
    assert v["prepare"]["dismiss"]["word"] == "python-error" and v["prepare"]["dismiss"]["count"] is None
    game.command_error = HarnessError("AgentRepl WRITE MODE IS OFF", dr.EXIT_REPL)
    game.popup_for, game.popup_survives_dismiss = 999, True
    (tmp_path / "out" / dr.VERDICT).rename(tmp_path / "out" / "first-verdict.json")
    assert go(game, tmp_path, "--via", "resolution", "--ready-timeout", "3") == dr.EXIT_REFUSED
    assert "error" in verdict(tmp_path)["prepare"]["dismiss"] and verdict(tmp_path)["outcome"] == "screen-not-ready"


def test_the_commands_can_be_skipped(game, tmp_path):
    assert go(game, tmp_path, "--via", "resolution", "--no-dismiss", "--no-reveal") == dr.EXIT_OK
    assert game.commands == [] and verdict(tmp_path)["prepare"] == {}


def test_the_ready_check_can_be_switched_off(game, tmp_path):
    game.popup_for = 999
    game.popup_survives_dismiss = True
    assert go(game, tmp_path, "--via", "resolution", "--ready-timeout", "0") == dr.EXIT_OK
    assert verdict(tmp_path)["ready"] == {"checked": False, "ok": True} and not list((tmp_path / "out").glob("ready-*"))


# ---- a visible map for the compare

def test_a_fogged_map_gives_the_derived_view_nothing_and_the_reveal_command_fixes_it(game, tmp_path):
    game.size, game.rect, game.need_reveal = (400, 300), (360, 265, 20, 15), True
    args = ["--run-dir", str(tmp_path / "run"), "--out-dir", str(tmp_path / "out"), "--via", "resolution"]
    # derive_view needs only the background; the image is found in the search area afterwards: with no reveal there is none
    assert dr.main([*args, "--no-reveal"], game) == dr.EXIT_FAILED
    v = verdict(tmp_path)
    assert v["outcome"] == "not-comparable" and "no minimap image found" in v["compare"]["error"]
    out2 = tmp_path / "out2"                                    # a second run has its own folder (captures are never overwritten)
    assert dr.main(["--run-dir", str(tmp_path / "run"), "--out-dir", str(out2), "--via", "resolution"], game) == dr.EXIT_OK
    v = json.loads((out2 / dr.VERDICT).read_text())
    assert v["compare"]["view_checked"] is True and v["compare"]["rect"] == [360, 265, 20, 15] and game.revealed


def test_the_popup_detector_on_synthetic_pictures():
    import compare_captures as cc

    def pic(colour, w=100, h=100):
        return (w, h, 3, [bytes(colour) * w for _ in range(h)])

    assert cc.popup_problem(pic((0, 0, 0))) is None                    # a fogged, black map
    assert cc.popup_problem(pic((60, 120, 50))) is None                # grass
    assert cc.popup_problem(pic((30, 80, 140))) is None                # ocean: a wider spread than a dialog's
    assert "popup" in cc.popup_problem(pic((100, 110, 150)))           # a dialog panel
    assert "popup" in cc.popup_problem(pic((33, 45, 76)))              # the dark panel of the dialog's text box


# ---- the view file

def test_with_no_view_and_no_rect_the_view_is_derived_from_the_before_capture_and_the_same_view_check_runs(game, tmp_path):
    game.size, game.rect = (400, 300), (360, 265, 20, 15)
    assert dr.main(["--run-dir", str(tmp_path / "run"), "--out-dir", str(tmp_path / "out"), "--via", "resolution"], game) == dr.EXIT_OK
    v = verdict(tmp_path)
    assert v["compare"]["view_checked"] is True and v["compare"]["rect"] == [360, 265, 20, 15]
    written = json.loads(pathlib.Path(v["view_file"]).read_text())
    assert pathlib.Path(v["view_file"]).parent == tmp_path / "out" and pathlib.Path(v["view_file"]).name.startswith("view-")
    assert written["derived"] is True and written["background"] == [0, 0, 0] and written["reference"] == v["captures"]["before"]
    assert written["search"] == [353, 258, 42, 39] and len(written["panel"]) == 4
    assert dr.read_view(v["view_file"]) == ((353, 258, 42, 39), (0, 0, 0))           # the file is one the compare tool itself reads back


def test_a_rect_alone_is_still_the_unchecked_compare_and_writes_no_view(game, tmp_path):
    assert dr.main(["--run-dir", str(tmp_path / "run"), "--out-dir", str(tmp_path / "out"), "--via", "resolution",
                    "--rect", "10,10,8,6"], game) == dr.EXIT_OK
    v = verdict(tmp_path)
    assert v["compare"]["view_checked"] is False and "view_file" not in v and not list((tmp_path / "out").glob("view-*"))


def test_a_picture_too_small_to_place_the_panel_is_a_usage_stop_before_any_change(game, tmp_path, capsys):
    assert dr.main(["--run-dir", str(tmp_path / "run"), "--out-dir", str(tmp_path / "out"), "--via", "resolution"], game) == dr.EXIT_USAGE
    assert game.sets == [] and "give --view or --rect" in capsys.readouterr().err


def test_derive_view_places_the_panel_of_the_real_2048x1152_window():
    import compare_captures as cc

    w, h = 2048, 1152
    rows = [bytes((10, 20, 30)) * w for _ in range(h)]
    view_ = cc.derive_view((w, h, 3, rows))
    assert view_["search"] == [1806, 992, 216, 150] and view_["panel"] == [1800, 986, 243, 162] and view_["background"] == [10, 20, 30]
    with pytest.raises(ValueError, match="too small"):
        cc.derive_view((40, 30, 3, [bytes(3) * 40 for _ in range(30)]))


# ---- the gates

@pytest.mark.parametrize("setup,code", [
    (lambda g: setattr(g, "ident_error", HarnessError("NO GO-AHEAD: not the run's game", 4)), dr.EXIT_REFUSED),
    (lambda g: g.fields.update(ENABLE_WRITE="absent"), dr.EXIT_REPL),
    (lambda g: g.fields.update(context="menu"), dr.EXIT_REPL),
    (lambda g: setattr(g, "status_rc", 3), dr.EXIT_REPL),
    (lambda g: setattr(g, "hotseat", 1), dr.EXIT_REPL),
])
def test_each_gate_stops_before_anything_is_changed(game, tmp_path, setup, code):
    setup(game)
    assert go(game, tmp_path, "--via", "resolution") == code
    assert game.sets == [] and not (tmp_path / "out" / dr.MANIFEST).exists()


def test_an_unavailable_display_is_exit_9_before_anything_is_changed(game, tmp_path, capsys):
    game.display_error = HarnessError("display not available: session locked (loginctl LockedHint=yes)", dr.EXIT_CAPTURE)
    assert go(game, tmp_path, "--via", "resolution") == dr.EXIT_CAPTURE == 9
    assert "display not available: session locked" in capsys.readouterr().err
    assert game.sets == [] and not (tmp_path / "out" / dr.MANIFEST).exists() and not (tmp_path / "out" / dr.VERDICT).exists()


def test_a_window_that_cannot_be_read_for_the_originals_is_exit_9_not_a_traceback(game, tmp_path, monkeypatch, capsys):
    def gone():
        raise HarnessError("the game window cannot be read: no window", dr.EXIT_CAPTURE)

    monkeypatch.setattr(game, "geometry", gone)
    assert go(game, tmp_path, "--via", "resolution") == 9
    assert "cannot be read" in capsys.readouterr().err
    assert game.sets == [] and not (tmp_path / "out" / dr.MANIFEST).exists()


def test_a_window_lost_during_the_change_still_restores(game, tmp_path, monkeypatch):
    real = game.geometry

    def lost():
        if game.res != 2:
            raise HarnessError("the game window cannot be read: gone", dr.EXIT_CAPTURE)
        return real()

    monkeypatch.setattr(game, "geometry", lost)
    go(game, tmp_path, "--via", "resolution")
    assert game.res == 2 and game.sets[-1] == ("setResolution", 2) and manifest(tmp_path)["state"] == "restored"


def real_env(**over):
    import argparse

    ns = argparse.Namespace(window_id=None, capture_timeout=5.0, run_dir=None, attach_record=None, work_dir=None, debug_tools=None,
                            mod_root=None, repl_timeout=5.0)
    ns.__dict__.update(over)
    return dr.Env(ns)


def test_the_real_env_stages_a_command_and_reads_the_modules_answer_from_the_log(tmp_path):
    folder = tmp_path / "game" / "civ4ml"
    folder.mkdir(parents=True)
    log = folder / "civ4ml-game-20261214T100000Z-0000000001.log"
    log.write_text("seq=1 INFO core earlier line\n")

    class Repl:
        def request(self, code, write=False, timeout=None):
            assert write is True and "automationStage('dismiss-popups')" in code
            with open(log, "a") as fh:      # what the module writes after it takes the command
                fh.write("seq=2 INFO core mod: level=info module=automation automation: accepted command=dismiss-popups seq=1\n"
                         "seq=3 INFO core mod: level=info module=automation automation: command=dismiss-popups seq=1 result=called count=1\n")
            return 0, "staged=5\n", ""

    env = real_env(repl_timeout=5.0, command_timeout=5.0, poll=0.01)
    env._game_dir = tmp_path / "game"
    env._repl = Repl()
    out = env.command("dismiss-popups")
    assert out.done and out.word == "called" and out.count == 1 and out.accepted


def test_the_real_env_reports_an_unstageable_command_as_the_consoles_exit(tmp_path):
    folder = tmp_path / "game" / "civ4ml"
    folder.mkdir(parents=True)
    (folder / "civ4ml-game-20261214T100000Z-0000000001.log").write_text("x\n")

    class Repl:
        def request(self, code, write=False, timeout=None):
            return 5, "", "write mode off"

    env = real_env(repl_timeout=5.0, command_timeout=5.0, poll=0.01)
    env._game_dir, env._repl = tmp_path / "game", Repl()
    with pytest.raises(HarnessError) as ei:
        env.command("reveal-map")
    assert ei.value.code == 12 and "write mode is off" in str(ei.value)
    env._game_dir = None
    with pytest.raises(HarnessError, match="no game folder"):
        env.command("reveal-map")


def test_the_real_env_turns_a_capture_problem_into_exit_9(monkeypatch):
    """Hermetic: no display tool runs. `Env.geometry` goes through `capture.find_window` and `Env.check_display` through `display_check_presence`;
    both end in `capture.locate_window`, so that is the seam (patching `find_window` alone left `check_display` to ask the real `loginctl` and the
    real `xwininfo`, which found the game's window whenever a display and the game were up). `session_locked` is the other real read."""
    def boom(args):
        raise capture.CaptureProblem("no window with 'x' in its name")

    monkeypatch.setattr(capture, "locate_window", boom)
    monkeypatch.setattr(capture, "session_locked", lambda timeout: False)
    with pytest.raises(HarnessError) as ei:
        real_env().geometry()
    assert ei.value.code == 9 and "no window" in str(ei.value)
    with pytest.raises(HarnessError) as ei:
        real_env().check_display()
    assert ei.value.code == 9 and "display not available" in str(ei.value)


def test_the_real_env_refuses_a_locked_session_and_an_unmapped_window(monkeypatch):
    seen = []

    def runner(argv, timeout):
        seen.append(argv[0])
        if argv[0] == "loginctl":
            return 0, "yes\n"
        raise AssertionError("no window tool may run once the session is known locked")

    monkeypatch.setattr(capture, "capture_run", runner)
    with pytest.raises(HarnessError) as ei:
        real_env().check_display()
    assert ei.value.code == 9 and "session locked" in str(ei.value) and seen == ["loginctl"]

    def unmapped(args):
        raise capture.WindowNotShown(capture.NOT_DRAWN, "a window has the title but is not shown: 0x5e00001 'x': it is not drawn (map state IsUnMapped)")

    monkeypatch.setattr(capture, "capture_run", lambda argv, timeout: (0, "no\n"))
    monkeypatch.setattr(capture, "locate_window", unmapped)
    with pytest.raises(HarnessError) as ei:
        real_env().check_display()
    assert ei.value.code == 9 and "display not available: window not drawn" in str(ei.value)


def test_an_unreadable_picture_after_the_restore_is_exit_9_with_a_verdict(game, tmp_path, monkeypatch):
    real = game.read_png

    def bad(path):
        if path.name.startswith("after"):
            raise HarnessError("after.png is not a usable picture: the file is not a PNG", dr.EXIT_CAPTURE)
        return real(path)

    monkeypatch.setattr(game, "read_png", bad)
    assert go(game, tmp_path, "--via", "resolution") == 9
    assert game.res == 2 and verdict(tmp_path)["outcome"] == "capture-unreadable"


def test_an_unreadable_before_picture_stops_before_any_change(game, tmp_path, monkeypatch):
    def bad(path):
        raise HarnessError("before.png is not a usable picture: the file is not a PNG", dr.EXIT_CAPTURE)

    monkeypatch.setattr(game, "read_png", bad)
    assert go(game, tmp_path, "--via", "resolution", "--ready-timeout", "0") == 9 and game.sets == []


def test_the_restore_also_runs_when_the_change_dies_of_a_non_harness_error(game, tmp_path, monkeypatch):
    """A window or file error (OSError from the geometry read) during the change is not a HarnessError: the restore still runs (the
    original is back and read back), then the error ends the run as a file error (exit 5)."""
    real = game.geometry

    def flaky():
        if game.res != 2:                          # while the mode is changed
            raise OSError("xwininfo died")
        return real()

    monkeypatch.setattr(game, "geometry", flaky)
    assert go(game, tmp_path, "--via", "resolution") == 5
    assert game.res == 2 and game.sets[-1] == ("setResolution", 2) and manifest(tmp_path)["state"] == "restored"


def test_a_ctrl_c_during_the_change_puts_the_original_back(game, tmp_path, monkeypatch):
    real = game.geometry

    def interrupt():
        if game.res != 2:
            raise KeyboardInterrupt
        return real()

    monkeypatch.setattr(game, "geometry", interrupt)
    assert go(game, tmp_path, "--via", "resolution") == 130
    assert game.res == 2 and game.sets[-1] == ("setResolution", 2)
    assert manifest(tmp_path)["state"] == "restored"

"""``civ4-test spike device-reset``: FIX-001 ledger row 24's device reset, with no Alt+Tab and no Options menu (owner decision 2026-12-14).

The game's own options screen changes the resolution live through ``CyUserProfile().setResolution(i)`` (and the anti-aliasing through
``setAntiAliasing(j)``) `[source: C2C EntryPoints/CvOptionsScreenCallbackInterface.py]`; a backbuffer or multisample change makes the
renderer reset its Direct3D device `[inferred]`. This command does that from the console and puts it back:

0. **Gates.** The run's own game (``--run-dir``: the run lock holds that run's id and the one running game is the one ``run-game.json``
   recorded) or a developer-launched game (``--attach-record``), else exit 4; AgentRepl on with write mode, ``context: game`` and a
   single-player game, else exit 12. Then a read-only display check (``capture.display_check``: ``loginctl`` LockedHint and the window's
   ``xwininfo`` map state): a locked session or an unmapped window is "display not available", exit 9, before the manifest is written.
   A window or picture the tools cannot read later is exit 9 too (never a traceback); the restore still runs when anything was changed.
1.**The originals**, read once into ``reset-manifest.json`` in the output folder (``getResolution``, its string, the mode list,
   ``getAntiAliasing``, its maximum, the window geometry by ``xwininfo``, read only). A later run in the same folder (a resume) takes
   the originals from the manifest, never from the game, so a mode left changed by an interrupted run is put back to the true original.
2. **A usable screen, through the automation module and no operator.** The module's ``dismiss-popups`` command (code 7) clears the queued
   popups, hides the open start and advisor screens (the Dawn of Man, the tech splash, the advisors) and reports ``closed=``, ``cleared=``
   and ``left=`` (what is still up or queued: a modal engine popup, above all a choice, is never answered and stays); its ``reveal-map``
   command (code 8) reveals every plot for the active team, so the minimap rectangle covers real terrain (``--no-dismiss`` and
   ``--no-reveal`` skip them; ``--command-timeout`` bounds each answer; coverage table: AUT-003). Afterwards the screen is CHECKED
   (``--ready-timeout``, default 60 s; 0 skips it): a capture is taken every ``--ready-poll`` seconds until
   ``compare_captures.popup_problem`` finds no modal dialog in the middle of the window AND the module's ``left`` is 0 (``left`` unknown
   or absent does not block); while it does not, ``dismiss-popups`` is asked again each poll. Still not ready at the timeout is the outcome
   ``screen-not-ready`` (exit 4), before anything is changed, with the picture's and the module's reasons. No input is sent to the desktop.
2b. **A stable screen** (wpf run 6: the minimap was still changing before the first reset, so its band differed afterwards and the cause could
   not be told). The compare region is captured every ``--stable-interval`` seconds (``STABLE_INTERVAL``) until ``--stable-consecutive``
   (``STABLE_CONSECUTIVE``) successive pairs are identical within ``compare_captures``' tolerance, at most ``--stable-timeout``
   (``STABLE_TIMEOUT``; 0 skips the gate). Only then is the before capture taken, and it must equal the last stable capture. Never settling
   is the outcome ``screen-not-stable`` (exit 4, nothing changed). The verdict's ``stability`` carries the number of captures, the seconds,
   the last difference and every pair's counts, and ``ready_vs_before`` the ready capture's difference from the before capture. READING RULE:
   with the gate passed, a compare that still differs came from the reset (``verdict["reading"]`` says so): a finding about the reset's
   effect on the minimap, not a harness fault.
3. **Before**: the game window captured (``capture.py``), and the loader log's size noted. With neither ``--view`` nor ``--rect`` the view
   file is derived from this picture (``compare_captures.derive_view``: the minimap panel's place in the window, the background colour
   inside it) and written beside the captures as ``view-<stamp>.json``; the same-view check then runs.
4. **The change**: the other mode from a fixed template (``--index N``/``--mode WxH``, or the neighbouring listed mode; ``--aa N``, or
   2 (0 when the original is not 0)), range-checked against the game's own maximum; then a settle with a floor (``--settle-floor``, 2 s)
   until the getter reads the new value back and the window geometry is stable, and then the WINDOW check: the window's own size
   (``xwininfo``) must equal the size the change expects (the new mode's size for a resolution change, the original size for an
   anti-aliasing change). The game applies a window change late: runs 4 and 5 (2026-12-14) showed the window staying at the old size
   after a change and taking the size of the PREVIOUS mode at the next change of value, while a setter with the value already in force
   did nothing (three re-applications left the window where it was). So a window that does not match is waited on
   (``--window-timeout``) and recorded with what it matches (``current``, ``previous`` or ``neither``); the setter is not re-applied.
   **Before anything is changed** (step 1's end) the window must also be the size of the mode the getter reads, or the run stops with
   ``start-window-mismatch`` (exit 4): a window still lagging from an earlier resolution change would give wrong originals, so the
   anti-aliasing route is run before the resolution route (or the game is restarted).
5. **The restore** of the original, with a read-back, the same settle and the same window check against ``originals.geometry``: a second
   reset. When the getter reads the original but the window does not (resolution route), the restore **walks** (``--restore-walks``,
   default 1 round): another listed mode (the change's own value), then the original again, the window checked after each, because a
   change of value is the only thing that moves the window. The checks are the model's evidence (``window_model`` in the verdict:
   ``follows`` is ``current``, ``previous-change``, ``mixed``, ``neither`` or ``unobserved``). If the window follows only the previous
   change, no sequence of the setters the harness uses ends with the window and the getter agreeing (the window after a change of value
   is the size of the mode before it), the walk shows it again, and the outcome is ``window-lags``; the game's persisted settings were
   never changed, so a restart shows the original. The compare is then not made on that route (the pictures would be of two sizes). It runs in ``finally``, each step guarded. A getter that does not read back is ``restore-failed``; a getter that reads back
   while the window stays at another size is ``window-not-restored`` (the expected and observed sizes are named). Either prints the manual
   fix (Options, Graphics) and the run fails.
6. **After**: the window captured again, only once the window is at the original size, and the log's size noted.
7. **The compare**: the pictures' sizes first (``picture-size-mismatch`` when they differ), then the minimap region
   (``compare_captures.region_compare``: the view file finds the image and checks the view, ``--rect`` compares a fixed rectangle
   unchecked), and ``reset-verdict.json`` with everything above and, when the loader log is there, ``session_checks.trace_reset_check``
   over the log between the two captures (the test build's reset trace). The region passes when it is byte-identical or within
   ``compare_captures``' tolerances (the blinking unit marker, and at most ``FAINT_MAX_PIXELS`` pixels each off by at most
   ``FAINT_MAX_DELTA`` level: owner decision 2026-12-14); the verdict's ``compare`` carries the raw differing count, the raw maximum
   channel difference and what was tolerated.

Outcomes (``reset-verdict.json`` ``outcome``, always set by the step that decided it): ``pass``, ``region-differs``,
``change-not-applied`` (the getter did not read the new value), ``change-window-mismatch`` (the getter did, the window never took the
new size; nothing was compared), ``restore-failed``, ``window-not-restored``, ``window-lags`` (the getter reads the original, the window
follows only the previous change: see the walk), ``start-window-mismatch`` (exit 4, nothing changed), ``screen-not-ready``, ``screen-not-stable`` (exit 4, nothing changed), ``picture-size-mismatch``,
``not-comparable`` (the compare refused the pictures for another reason: no image found, the views differ), ``capture-unreadable``.

The ini guard of the launch that started the game restores ``CivilizationIV.ini`` after the game exits, in case the profile write
reaches it `[gap]`. Exit: 0 restored and the region identical, 1 any other outcome that follows a change (the region differs, the
change did not take, the restore or the window did not hold, the pictures could not be compared), 2 usage, 4 no go-ahead, no other
mode or the screen not ready, 5 file error, 9 a capture failed, 12 the console not ready, not in game or not single player.
Never signals or kills anything, and sends no input to the desktop. Standard library only.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import sys
import time

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))  # python3 -I does not add the script folder
import automation_log as AL  # noqa: E402
import compare_captures as cc  # noqa: E402
import config  # noqa: E402
import save_runs as sr  # noqa: E402
from common import EXIT_IO, HarnessError  # noqa: E402
from config import ConfigError  # noqa: E402

EXIT_OK, EXIT_FAILED, EXIT_USAGE, EXIT_REFUSED, EXIT_CAPTURE, EXIT_REPL = 0, 1, 2, 4, 9, 12
MANIFEST, VERDICT = "reset-manifest.json", "reset-verdict.json"
AA_TEMPLATE = 2

# The stability gate (wpf run 6, 2026-12-14): the ready capture and the before capture of the anti-aliasing route differed by 26 pixels, so
# the minimap was still changing before the first reset (a late redraw from reveal-map's updateMinimapColor is the suspect `[inferred]`), and
# the compare then showed 1526 differing pixels that could not be told from the reset's own effect. Before the before capture the compare
# region is captured every STABLE_INTERVAL seconds until STABLE_CONSECUTIVE successive pairs are identical (within compare_captures' tolerance).
STABLE_INTERVAL = 1.0      # seconds between gate captures: about the length of a few frames plus a capture, so a redraw spread over several
                           # frames shows in at least one pair, and a minimap that changes only every few seconds is still caught by the K pairs
STABLE_CONSECUTIVE = 2     # identical successive pairs needed (three captures, two intervals): one equal pair can be a minimap between two redraws
STABLE_TIMEOUT = 30.0      # seconds the gate waits at most (half the ready check's 60 s): run 6's ready capture was 5.4 s after the first ask and the
                           # change still came later, but a redraw of a 232x224 map taking longer than 30 s is itself a finding, not a wait

READ_CODE = ("p = CyUserProfile()\nprint('res=%d' % p.getResolution())\nprint('res_max=%d' % p.getResolutionMaxModes())\n"
             "print('aa=%d' % p.getAntiAliasing())\nprint('aa_max=%d' % p.getAntiAliasingMaxMultiSamples())\n"
             "for i in range(p.getResolutionMaxModes()):\n    print('mode %d %s' % (i, p.getResolutionString(i)))\n")
KIND_CODE = ("g = gc.getGame()\nprint('network=%d' % int(g.isNetworkMultiPlayer()))\nprint('hotseat=%d' % int(g.isHotSeat()))\n"
             "print('pbem=%d' % int(g.isPbem()))\n")
SETTERS = {"resolution": ("setResolution", "getResolution", "res"), "antialiasing": ("setAntiAliasing", "getAntiAliasing", "aa")}


def set_code(via: str, value: int) -> str:
    setter, getter, key = SETTERS[via]
    return f"p = CyUserProfile()\np.{setter}({int(value)})\nprint('{key}=%d' % p.{getter}())\n"


def kv(text: str) -> dict[str, str]:
    return dict(re.findall(r"^(\w+)=(-?\d+)$", text or "", re.M))


def modes(text: str) -> list[str]:
    return [m for _i, m in sorted((int(i), m.strip()) for i, m in re.findall(r"^mode (\d+) (.*)$", text or "", re.M))]


def size_of(geo: dict) -> tuple[int, int]:
    """The (width, height) of an ``xwininfo`` geometry; the window's position is not part of "the same size"."""
    return int(geo["width"]), int(geo["height"])


def mode_size(text: str | None) -> tuple[int, int] | None:
    """The size a listed mode's text names (``2048 x 1152``), or None when it names none."""
    m = re.match(r"\s*(\d+)\s*[xX]\s*(\d+)", text or "")
    return (int(m.group(1)), int(m.group(2))) if m else None


class Env:
    """The game, the window and the clock as device-reset uses them; tests pass a fake with the same methods."""

    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self._repl = None
        self._game_dir: pathlib.Path | None = None
        self.window: tuple[str, dict, str] | None = None

    def go_ahead(self) -> dict:
        import map_shot  # noqa: PLC0415

        ns = argparse.Namespace(attach_record=self.args.attach_record, run_dir=self.args.run_dir, command="device-reset",
                                work_dir=self.args.work_dir)
        try:
            return map_shot.RealEnv(ns).go_ahead()
        except map_shot.ShotStop as exc:
            raise HarnessError(str(exc), exc.code) from None

    def game_dir(self, ident: dict) -> pathlib.Path | None:
        if ident.get("game_dir"):
            self._game_dir = pathlib.Path(ident["game_dir"])
        elif self.args.run_dir:
            import profile_run  # noqa: PLC0415

            self._game_dir = profile_run.Run.load(pathlib.Path(self.args.run_dir)).target.game_dir
        return self._game_dir

    def command(self, name: str) -> AL.Outcome:
        """Stage one automation command (a ``#@ write`` request) and read the module's answer from the loader log: the Outcome (``done``
        False when it did not answer in ``--command-timeout``). Raises HarnessError when nothing could be staged."""
        if self._game_dir is None:
            raise HarnessError(f"no game folder to read the module's answer to {name} from", EXIT_USAGE)
        tail = AL.LogTail(self._game_dir)
        if tail.mark() is None:
            raise HarnessError(f"no loader session log in {self._game_dir / 'civ4ml'}: the module's answer to {name} could not be read", EXIT_IO)
        try:
            AL.stage(self.repl(), name, timeout=self.args.repl_timeout)
        except AL.AutomationError as exc:
            raise HarnessError(str(exc), exc.code) from None
        return AL.wait_answer(tail, name, self.args.command_timeout, poll=self.args.poll, sleep=self.sleep, clock=self.clock)

    def repl(self):
        if self._repl is None:
            import repl_client  # noqa: PLC0415

            self._repl = repl_client.make_repl(argparse.Namespace(debug_tools=self.args.debug_tools, mod_root=self.args.mod_root,
                                                                   mod_name=None, repl_timeout=self.args.repl_timeout,
                                                                   run_dir=self.args.run_dir))
        return self._repl

    def _window_args(self) -> argparse.Namespace:
        import capture  # noqa: PLC0415

        return argparse.Namespace(window_id=self.args.window_id, window_title=capture.DEFAULT_WINDOW_TITLE, expect_size=None,
                                  capture_timeout=self.args.capture_timeout)

    def geometry(self) -> dict[str, int]:
        """The game window's geometry now (``xwininfo``, read only); the window is found once."""
        import capture  # noqa: PLC0415

        try:
            if self.window is None:
                self.window = capture.find_window(self._window_args())
            geo, _name, _state = capture.window_geometry(self.window[0], self.args.capture_timeout)
        except capture.CaptureProblem as exc:
            raise HarnessError(f"the game window cannot be read: {exc}", EXIT_CAPTURE) from None
        return geo

    def check_display(self) -> None:
        """Refuse (HarnessError 9) before anything is changed when the session is locked or the game window is not on screen."""
        import capture  # noqa: PLC0415

        self.window = capture.display_check(self._window_args())

    def capture(self, out_dir: pathlib.Path, name: str) -> pathlib.Path:
        """One picture of the game window through ``capture.cmd_capture`` (never overwritten); raises HarnessError(9) when none was made."""
        import capture  # noqa: PLC0415

        ns = argparse.Namespace(**vars(self._window_args()), out_dir=str(out_dir), name=name, method="auto", calibrate=False)
        if self.window is not None:
            ns.window_id = self.window[0]
        rc = capture.cmd_capture(ns)
        path = out_dir / f"{name}.png"
        if rc != 0 or not path.is_file():
            raise HarnessError(f"the {name} capture failed (exit {rc})", EXIT_CAPTURE)
        return path

    def read_png(self, path: pathlib.Path):
        import capture  # noqa: PLC0415

        try:
            return capture.read_png(path.read_bytes())
        except capture.CaptureProblem as exc:
            raise HarnessError(f"{path.name} is not a usable picture: {exc}", EXIT_CAPTURE) from None

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)

    def clock(self) -> float:
        return time.monotonic()


def parse_rect(text: str | None) -> tuple[int, int, int, int] | None:
    if not text:
        return None
    m = re.fullmatch(r"([0-9]+),([0-9]+),([0-9]+),([0-9]+)", text.strip())
    if m is None:
        raise HarnessError(f"--rect wants X,Y,W,H: {text!r}", EXIT_USAGE)
    return tuple(int(v) for v in m.groups())  # type: ignore[return-value]


def read_view(path: str | None) -> tuple[tuple[int, int, int, int], tuple[int, int, int]] | None:
    """The search area and background of a ``view.json`` (the FIX-001 session's calibration file)."""
    if not path:
        return None
    try:
        d = json.loads(pathlib.Path(path).read_text())
        search, bg = d["search"], d["background"]
        if len(search) != 4 or len(bg) != 3 or not all(isinstance(v, int) for v in [*search, *bg]):
            raise ValueError("search wants [x,y,w,h] and background [r,g,b]")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise HarnessError(f"--view {path} is not a usable view.json ({exc})", EXIT_USAGE) from None
    return tuple(search), tuple(bg)  # type: ignore[return-value]


def choose_value(via: str, orig: dict, args: argparse.Namespace) -> int:
    """The other value from the fixed template, range-checked against the game's own maximum. Raises HarnessError (2 or 4)."""
    if via == "resolution":
        n, cur, names = orig["res_max"], orig["res"], orig.get("modes") or []
        if args.mode:
            want = re.sub(r"\s+", "", args.mode.lower())
            hits = [i for i, s in enumerate(names) if re.sub(r"\s+", "", s.lower()).startswith(want)]
            if len(hits) != 1:
                raise HarnessError(f"--mode {args.mode} matches {len(hits)} of the game's listed modes {names}", EXIT_USAGE)
            value = hits[0]
        elif args.index is not None:
            value = args.index
        else:
            value = cur - 1 if cur > 0 else cur + 1
        if not 0 <= value < n:
            raise HarnessError(f"resolution index {value} is outside the game's {n} listed modes (0 to {n - 1})", EXIT_REFUSED)
    else:
        n, cur = orig["aa_max"], orig["aa"]
        value = args.aa if args.aa is not None else (0 if cur != 0 else AA_TEMPLATE)
        value = min(value, n) if args.aa is None else value
        if not 0 <= value <= n:
            raise HarnessError(f"anti-aliasing {value} is outside the game's range 0 to {n}", EXIT_REFUSED)
    if value == cur:
        raise HarnessError(f"{via} {value} is the value the game has now: no change, so no reset; pick another", EXIT_REFUSED)
    return value


def change_expect(via: str, value: int, orig: dict, names: list[str]) -> tuple[int, int]:
    """The window size the change must produce: the new mode's own size for a resolution change, the original window's for an anti-aliasing
    change (the window keeps its size). Raises HarnessError (4) before anything is changed when the mode's text names no size."""
    if via != "resolution":
        return size_of(orig["geometry"])
    size = mode_size(names[value] if 0 <= value < len(names) else None)
    if size is None:
        raise HarnessError(f"the game's mode {value} ({names[value] if 0 <= value < len(names) else 'not listed'!r}) names no WxH size, so the window "
                           "cannot be checked against it. Nothing was changed", EXIT_REFUSED)
    return size


class Reset:
    def __init__(self, args: argparse.Namespace, env, out_dir: pathlib.Path) -> None:
        self.args, self.env, self.out_dir = args, env, out_dir
        self.repl = env.repl()
        self.manifest_path = out_dir / MANIFEST
        self.manifest: dict = {}
        self.left: int | None = None            # popups and screens still up or queued, as the module's last dismiss-popups said
        self.prep_again: list[dict] = []        # the dismiss-popups asked again while waiting
        self.names: list[str] = []              # the game's listed modes (text), for the size each names
        self.res_now: int | None = None         # the resolution the getter read after the last resolution step (None: not known yet)
        self.history: list[dict] = []           # every resolution step with the window it produced, for the window model
        self.ready_pic = None                   # the last picture of the ready check (None: not taken), for the ready-against-before report
        self.stable_pic = None                  # the last picture of the stability gate and the rectangle it was compared in
        self.stable_rect: tuple[int, int, int, int] | None = None

    def say(self, text: str) -> None:
        print(f"device-reset: {text}", flush=True)

    def send(self, code: str, write: bool, what: str) -> str:
        rc, out, err = self.repl.request(code, write=write, timeout=self.args.repl_timeout)
        if rc != 0:
            hint = " (write mode off? the owner runs `civ4-test repl on --write`)" if write and rc in (4, 5) else ""
            raise HarnessError(f"{what}: the console answered exit {rc}{hint}: {(err or out).strip()[:300]}", EXIT_REPL)
        return out

    def gates(self) -> dict:
        ident = self.env.go_ahead()
        rc, fields = self.repl.status_fields()
        if fields.get("ENABLE") != "present":
            raise HarnessError("AgentRepl is switched off (no ENABLE): the owner runs `civ4-test repl on --write`. Nothing was changed", EXIT_REPL)
        if fields.get("ENABLE_WRITE") != "present" or fields.get("write_enabled", "true") != "true":
            raise HarnessError("AgentRepl WRITE MODE IS OFF, and the mode change needs it. The owner turns it on (it needs a terminal): "
                               "`civ4-test repl on --write`. Nothing was changed", EXIT_REPL)
        if rc != 0 or fields.get("context") != "game":
            raise HarnessError(f"the console is not ready in a game (status exit {rc}, context {fields.get('context')!r}). Nothing was changed",
                               EXIT_REPL)
        kind = kv(self.send(KIND_CODE, False, "read the game kind"))
        if [kind.get(k) for k in ("network", "hotseat", "pbem")] != ["0", "0", "0"]:
            raise HarnessError("this is not a single-player game (or its kind could not be read): the mode change is made only in a "
                               "single-player game. Nothing was changed", EXIT_REPL)
        return ident

    def read_now(self) -> dict:
        out = self.send(READ_CODE, False, "read the profile's resolution and anti-aliasing")
        vals = kv(out)
        try:
            return {"res": int(vals["res"]), "res_max": int(vals["res_max"]), "aa": int(vals["aa"]), "aa_max": int(vals["aa_max"]),
                    "modes": modes(out)}
        except KeyError as exc:
            raise HarnessError(f"the game did not report {exc} (CyUserProfile's getters differ in this build?): {out.strip()[:200]!r}. "
                               "Nothing was changed", EXIT_REPL) from None

    def save_manifest(self, create: bool = False) -> None:
        data = (json.dumps(self.manifest, indent=2, sort_keys=True) + "\n").encode()
        if create:
            with open(self.manifest_path, "xb") as fh:
                fh.write(data)
            return
        tmp = self.manifest_path.with_name(MANIFEST + f".{os.getpid()}.part")
        tmp.write_bytes(data)
        os.replace(tmp, self.manifest_path)

    def originals(self, now: dict) -> dict:
        """Read once: an existing manifest's originals win over what the game reports now (a resume after an interrupted change)."""
        if self.manifest_path.is_file():
            self.manifest = json.loads(self.manifest_path.read_text())
            orig = self.manifest.get("originals")
            if not isinstance(orig, dict) or not {"res", "aa", "res_max", "aa_max"} <= set(orig):
                raise HarnessError(f"{self.manifest_path} holds no usable originals; it is not changed (move it away to start afresh)", EXIT_REFUSED)
            self.manifest.setdefault("resumes", []).append({"at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "found": {"res": now["res"], "aa": now["aa"]}})
            self.save_manifest()
            self.say(f"resume: the originals come from {self.manifest_path.name} (res {orig['res']}, aa {orig['aa']}); the game reports res "
                     f"{now['res']}, aa {now['aa']} now")
            return orig
        orig = {**now, "res_string": (now["modes"][now["res"]] if 0 <= now["res"] < len(now["modes"]) else None),
                "geometry": self.env.geometry()}
        self.manifest = {"schema": "civ4-device-reset-manifest", "version": 1, "created": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                         "originals": orig, "state": "read"}
        self.save_manifest(create=True)
        return orig

    def settle(self, via: str, value: int) -> dict:
        """Wait at least the floor, then until the getter reads ``value`` back and the window geometry is the same twice in a row."""
        _setter, getter, key = SETTERS[via]
        start = self.env.clock()
        self.env.sleep(self.args.settle_floor)
        last_geo, readback = None, None
        while True:
            got = kv(self.send(f"p = CyUserProfile()\nprint('{key}=%d' % p.{getter}())\n", False, "read back")).get(key)
            readback = int(got) if got is not None else None
            geo = self.env.geometry()
            if readback == value and geo == last_geo:
                return {"readback": readback, "geometry": geo, "seconds": round(self.env.clock() - start, 1), "settled": True}
            if self.env.clock() - start >= self.args.settle_timeout:
                return {"readback": readback, "geometry": geo, "seconds": round(self.env.clock() - start, 1), "settled": False}
            last_geo = geo
            self.env.sleep(self.args.poll)

    def start_window(self, res: int, names: list[str]) -> dict:
        """The window's size now against the size of the mode the getter reads (``res``). A window that follows only the previous change
        (run 5) is not at the getter's mode after a resolution change, and a route that took its "original" window size from it would
        restore to the wrong size and compare pictures of two sizes. ``checked`` False when the mode's text names no size."""
        want = mode_size(names[res] if 0 <= res < len(names) else None)
        if want is None:
            return {"checked": False, "ok": True}
        live = size_of(self.env.geometry())
        return {"checked": True, "expected": list(want), "observed": list(live), "ok": live == want, "mode": res}

    def await_window(self, expect: tuple[int, int], lag: tuple[int, int] | None = None) -> dict:
        """Poll the window's own size until it equals ``expect`` or ``--window-timeout`` passes. The getter says what the game was told;
        this says what the window is (run 5, 2026-12-14: the getter read the new mode while the window kept the old one). ``matches`` names
        what the last read was: ``current`` (``expect``), ``previous`` (``lag``: the size of the mode in force before this change, which
        is where a window that follows only the PREVIOUS change would be) or ``neither``."""
        start = self.env.clock()
        while True:
            observed = size_of(self.env.geometry())
            seconds = round(self.env.clock() - start, 1)
            if observed == expect:
                return {"expected": list(expect), "observed": list(observed), "ok": True, "seconds": seconds, "matches": "current"}
            if self.env.clock() - start >= self.args.window_timeout:
                return {"expected": list(expect), "observed": list(observed), "ok": False, "seconds": seconds,
                        "matches": "previous" if lag is not None and observed == lag else "neither"}
            self.env.sleep(self.args.poll)

    def apply(self, via: str, value: int, what: str, expect: tuple[int, int]) -> dict:
        """Set ``value``, settle on the getter, then check the window against ``expect``. The setter is NOT applied again when the window
        is wrong: run 5 re-applied the same value three times and the window never moved (a setter with the value already in force is a
        no-op for the window); only a different value moves it, which is what ``restore``'s walk does, bounded. ``window`` in the result is
        the check: expected, observed, ok, ``matches``. A resolution step is also written to ``self.history`` for the window model."""
        _setter, _getter, key = SETTERS[via]
        before = self.res_now if via == "resolution" else None
        lag = mode_size(self.names[before]) if before is not None and 0 <= before < len(self.names) and value != before else None
        got = kv(self.send(set_code(via, value), True, what)).get(key)
        step = {"value": value, "immediate_readback": int(got) if got is not None else None}
        step.update(self.settle(via, value))
        win = self.await_window(expect, lag)
        step["window"] = win
        if via == "resolution":
            self.history.append({"what": what, "value": value, "from": before, "distinct": value != before, "expected": list(expect),
                                 "lag_expected": list(lag) if lag else None, "observed": win["observed"], "matches": win["matches"]})
            if step.get("readback") is not None:
                self.res_now = step["readback"]
        return step

    def window_model(self) -> dict:
        """What the resolution steps say about when the window follows a change. Only a step that changed the value and whose two
        candidate sizes differ is evidence: ``current`` (the window took the new mode's size), ``previous`` (it took the size of the mode in
        force before). ``follows``: ``current``, ``previous-change`` (every evidence step was ``previous``: the window shows the mode of
        the change before, run 5), ``mixed``, ``neither`` or ``unobserved`` (no evidence step)."""
        ev = [h for h in self.history if h["distinct"] and h["lag_expected"] and h["lag_expected"] != h["expected"]]
        cur = sum(1 for h in ev if h["matches"] == "current")
        prev = sum(1 for h in ev if h["matches"] == "previous")
        follows = ("unobserved" if not ev else "current" if cur == len(ev) else "previous-change" if prev == len(ev)
                   else "mixed" if cur and prev else "neither")
        return {"follows": follows, "evidence_steps": len(ev), "current": cur, "previous": prev, "history": list(self.history)}

    def restore(self, via: str, orig: dict, intermediate: int | None = None) -> dict:
        """Put the original back with a read-back and the window at ``originals.geometry``; never raises (each part guarded), says the manual
        fix when it does not hold. ``ok`` is the getter's read-back, ``window_ok`` the window's size: the two are judged apart.

        The walk (resolution only, ``--restore-walks`` rounds, default 1; 0 is off). When the getter reads the original but the window does
        not, one round sets ``intermediate`` (a different listed mode: the change's own value, or a neighbour) and then the original again,
        checking the window after each: run 5 showed that the window moves only on a change of value and then takes the size of the PREVIOUS
        mode, so a different value is the only thing that can move it. Each step is checked and written to the result's ``walk``; the last
        check decides. If the window follows only the previous change (``window_model``), no sequence of setters ends with the window and
        the getter agreeing, and the walk shows it a second time instead of assuming it: that is the honest result, and the label is
        ``window-lags`` (``restore_outcome``)."""
        _setter, _getter, key = SETTERS[via]
        want = orig[key]
        expect = size_of(orig["geometry"])
        walks: list[dict] = []
        try:
            step = self.apply(via, want, f"restore {via} {want}", expect)
            rounds = 0
            while (via == "resolution" and intermediate is not None and intermediate != want and step.get("readback") == want
                   and not step["window"]["ok"] and rounds < self.args.restore_walks):
                rounds += 1
                inter_size = mode_size(self.names[intermediate]) if 0 <= intermediate < len(self.names) else None
                if inter_size is None:
                    break
                self.say(f"restore: the window is {step['window']['observed'][0]}x{step['window']['observed'][1]}, the original is "
                         f"{expect[0]}x{expect[1]}: walk {rounds} of {self.args.restore_walks} (mode {intermediate}, then {want}), the window "
                         "checked after each")
                first = self.apply(via, intermediate, f"walk {rounds}: set {via} {intermediate}", inter_size)
                step = self.apply(via, want, f"walk {rounds}: restore {via} {want}", expect)
                walks.append({"round": rounds, "intermediate": first, "restored": step})
        except Exception as exc:  # noqa: BLE001 - "never raises": a window or file error here must still end in the manual fix and the verdict
            step = {"value": want, "error": str(exc), "settled": False, "readback": None, "window": None}
        step = dict(step)
        step["walk"] = walks
        step["ok"] = step.get("readback") == want
        step["window_ok"] = bool(step.get("window") and step["window"]["ok"])
        model = self.window_model() if via == "resolution" else None
        if model is not None:
            step["window_model"] = {k: v for k, v in model.items() if k != "history"}
        if not step["ok"] or not step["window_ok"]:
            fix = (f"Options > Graphics > Resolution: {orig.get('res_string') or 'mode ' + str(want)}" if via == "resolution"
                   else f"Options > Graphics > Anti-Aliasing: {want}")
            win = step.get("window")
            seen = f"{win['observed'][0]}x{win['observed'][1]}" if win else "unread"
            self.say(f"RESTORE FAILED: the game reads {step.get('readback')} where the original is {want}, and the window is {seen} where "
                     f"the original is {expect[0]}x{expect[1]}. Fix by hand in the game: {fix}")
            if lagging(step):
                self.say("the window follows only the PREVIOUS resolution change (its size is the size of the mode before the last "
                         f"change, in {model['evidence_steps']} checked steps), so setters cannot make it match the getter again; "
                         "the persisted settings were never changed, a restart of the game shows the original")
        self.manifest["state"] = ("restored" if step["ok"] and step["window_ok"] else "restore-failed" if not step["ok"]
                                  else "window-lags" if lagging(step) else "window-not-restored")
        self.save_manifest()
        return step

    def run_command(self, name: str) -> dict:
        """One automation command through the module (``Env.command``). Never raises: a command that could not be staged, was refused or
        did not answer is recorded and the popup check that follows decides whether the screen is usable."""
        try:
            out = self.env.command(name)
        except HarnessError as exc:
            self.say(f"{name}: not staged ({exc})")
            return {"command": name, "error": str(exc)}
        rec = {"command": name, "done": out.done, "word": out.word, "seq": out.seq, "count": out.count, "lines": list(out.lines),
               "fields": out.fields}
        if name == "dismiss-popups":   # closed screens, whether the queue clear was called, what is still up or queued (None: unknown)
            rec.update({"closed": out.number("closed"), "cleared": out.number("cleared"), "left": out.number("left")})
            self.left = rec["left"] if out.done and out.word == "called" else None
        self.say(f"{name}: " + (f"result={out.word}" + "".join(f" {k}={v}" for k, v in out.fields.items()) if out.done
                               else f"no answer in {self.args.command_timeout:g} s"))
        return rec

    def prepare_screen(self) -> dict:
        """Before the popup check and the before capture, through the automation module and no operator: ``dismiss-popups`` (closes the
        Dawn of Man screen: AgentRepl.automationDismissPopups, published Python API) and ``reveal-map`` (every plot revealed for the active
        team, so the minimap rectangle covers real terrain and the same-view compare has something to compare). Each is skippable
        (``--no-dismiss``, ``--no-reveal``)."""
        prep: dict = {}
        if not self.args.no_dismiss:
            asks = AL.repeat_dismiss(lambda: self.run_command("dismiss-popups"), self.args.dismiss_repeats, self.args.dismiss_gap, self.env.sleep)
            prep["dismiss"] = asks[0]
            if len(asks) > 1:
                prep["dismiss_repeats"] = asks[1:]
        if not self.args.no_reveal:
            prep["reveal"] = self.run_command("reveal-map")
        return prep

    def wait_ready(self, stamp: str) -> dict:
        """A clear screen before the before capture: captures every ``--ready-poll`` seconds until no modal dialog is in the picture, up to
        ``--ready-timeout`` (0: not checked). Returns ``checked``, ``ok``, ``polls``, ``seconds`` and, when not ok, the problem."""
        if self.args.ready_timeout <= 0:
            return {"checked": False, "ok": True}
        start = self.env.clock()
        polls = 0
        while True:
            polls += 1
            path = self.env.capture(self.out_dir, f"ready-{stamp}-{polls}")
            pic = self.env.read_png(path)
            self.ready_pic = pic
            why = cc.popup_problem(pic)
            left = self.left   # what the module last said is still up or queued (None: it did not say)
            seconds = round(self.env.clock() - start, 1)
            if why is None and not left:
                return {"checked": True, "ok": True, "polls": polls, "seconds": seconds, "left": left}
            problems = [p for p in (why, f"the module reports {left} popup(s) or screen(s) still up or queued after dismiss-popups"
                                    if left else None) if p]
            if self.env.clock() - start >= self.args.ready_timeout:
                return {"checked": True, "ok": False, "polls": polls, "seconds": seconds, "left": left, "problem": "; ".join(problems)}
            if polls == 1:
                self.say("; ".join(problems) + f"; waiting up to {self.args.ready_timeout:g} s for it to clear. Nothing has been changed")
            self.env.sleep(self.args.ready_poll)
            if not self.args.no_dismiss:   # the command is idempotent: ask again, a screen that was still going down is closed now
                self.prep_again.append(self.run_command("dismiss-popups"))

    def region_of(self, pic, view, rect) -> tuple[int, int, int, int] | None:
        """The rectangle the compare will use in ``pic``: ``--rect``, else the minimap image found in the view's search area (None: not
        found, for example a minimap not drawn yet)."""
        if rect is not None:
            return rect
        return cc.find_rect(pic, view[0], view[1]) if view is not None else None

    def wait_stable(self, stamp: str, view, rect) -> dict:
        """The stability gate: the compare region captured every ``--stable-interval`` seconds until ``--stable-consecutive`` successive
        pairs are identical (``compare_captures.compare``, with its blink and faint tolerances), at most ``--stable-timeout`` seconds
        (0: not checked). Nothing is changed. Returns ``checked``, ``ok``, ``captures`` (how many it took), ``seconds``, the limits, the
        ``last_difference`` and the whole ``history`` (one entry per pair: the raw count, the raw maximum, what is left after the
        tolerance). With neither a view nor a rect, the view is derived from the first capture (as the before capture would)."""
        a = self.args
        if a.stable_timeout <= 0:
            return {"checked": False, "ok": True}
        start = self.env.clock()
        prev, streak, n, history, note = None, 0, 0, [], None
        while True:
            n += 1
            pic = self.env.read_png(self.env.capture(self.out_dir, f"stable-{stamp}-{n}"))
            if view is None and rect is None:
                try:
                    derived = cc.derive_view(pic)
                except ValueError as exc:   # before anything is changed
                    raise HarnessError(f"the view cannot be derived from a stability capture ({exc}): give --view or --rect. Nothing was changed",
                                       EXIT_USAGE) from None
                view = (tuple(derived["search"]), tuple(derived["background"]))   # type: ignore[assignment]
            # no image found yet (a minimap not drawn, a fogged map): the view's whole search area is watched, so the gate still sees
            # the screen settle and the compare, not the gate, reports that there is no image
            area = self.region_of(pic, view, rect) or (tuple(view[0]) if view is not None else None)
            entry: dict = {"n": n}
            if prev is not None:
                if area is None:
                    note = "no minimap image found in the search area yet"
                    entry["error"] = note
                    streak = 0
                else:
                    try:
                        res = cc.compare(prev, pic, area)
                    except ValueError as exc:   # a window of another size, a rectangle outside the picture
                        note = str(exc)
                        entry["error"] = note
                        streak = 0
                    else:
                        entry.update({"raw_different": res["raw_different"], "raw_max_channel_difference": res["raw_max_channel_difference"],
                                      "different": res["different"], "identical": res["identical"]})
                        streak = streak + 1 if res["identical"] else 0
                        note = None if res["identical"] else (f"{res['different']} pixel(s) differ by up to {res['max_channel_difference']} "
                                                              "level(s) between the last two captures")
            history.append(entry)
            prev, self.stable_pic, self.stable_rect = pic, pic, area
            seconds = round(self.env.clock() - start, 1)
            last = next((h for h in reversed(history) if "raw_different" in h), None)
            result = {"checked": True, "ok": streak >= a.stable_consecutive, "captures": n, "seconds": seconds,
                      "consecutive_needed": a.stable_consecutive, "interval": a.stable_interval, "timeout": a.stable_timeout,
                      "last_difference": last, "history": history, "rect": list(area) if area else None}
            if result["ok"]:
                return result
            if seconds >= a.stable_timeout:
                result["problem"] = f"the compare region was still changing after {n} captures in {seconds:g} s: " + (note or "no identical pair")
                return result
            if n == 1:
                self.say(f"waiting up to {a.stable_timeout:g} s for the minimap to stop changing (every {a.stable_interval:g} s, "
                         f"{a.stable_consecutive} identical pairs). Nothing has been changed")
            self.env.sleep(a.stable_interval)


def reading(verdict: dict, result: dict) -> str | None:
    """What a compare that is not identical means, for the reader of the verdict (FIX-001 row 24's reading rule): with the screen stable
    for the gate's captures and the before capture equal to the last of them, the change came from the device reset; without the gate it
    cannot be told from a minimap still settling."""
    if result.get("identical"):
        return None
    st = verdict.get("stability") or {}
    if st.get("checked") and st.get("ok"):
        return (f"the compare region was stable for {st['captures']} captures ({st['seconds']:g} s) and the before capture matched the last "
                "of them, yet the after capture differs: the change came from the device reset (or from the restore), a finding about "
                "the reset's effect on the minimap, not a harness fault")
    return ("the stability gate did not run (--stable-timeout 0), so this difference may predate the reset: the minimap may still have "
            "been settling")


def run(args: argparse.Namespace, env=None) -> int:
    if not args.run_dir and not args.attach_record:
        raise HarnessError("give --run-dir (the run's own game) or --attach-record (a developer-launched game)", EXIT_USAGE)
    view = read_view(args.view)
    rect = parse_rect(args.rect)
    out_dir = pathlib.Path(args.out_dir) if args.out_dir else (pathlib.Path(args.run_dir) / "device-reset" if args.run_dir else None)
    if out_dir is None:
        raise HarnessError("--attach-record needs --out-dir (there is no run folder)", EXIT_USAGE)
    import capture  # noqa: PLC0415

    why = capture.outside_every_repo(out_dir)
    if why:
        raise HarnessError(why, EXIT_REFUSED)
    env = env or Env(args)
    out_dir.mkdir(parents=True, exist_ok=True)
    r = Reset(args, env, out_dir)
    ident = r.gates()
    env.check_display()   # locked session or unmapped window: exit 9 here, before the manifest is written or any mode is set
    now = r.read_now()
    via = args.via
    key = SETTERS[via][2]
    stamp = time.strftime("%Y%m%d-%H%M%S")
    if not r.manifest_path.is_file():   # a first run: the originals are about to be read, window included, so the window must be right first
        first = r.start_window(now["res"], now["modes"])
        if first["checked"] and not first["ok"]:
            return refuse_start(r, {"schema": "civ4-device-reset-verdict", "version": 1, "via": via, "start_window": first}, stamp)
    orig = r.originals(now)
    verdict: dict = {"schema": "civ4-device-reset-verdict", "version": 1, "via": via, "game": {"pid": ident.get("pid")}, "originals": orig,
                     "found_at_start": {"res": now["res"], "aa": now["aa"]}}
    tail = None
    game_dir = env.game_dir(ident)
    if game_dir is not None:
        tail = AL.LogTail(game_dir)
    names = orig.get("modes") or now["modes"]
    r.names, r.res_now = list(names), now["res"]
    for other in sorted(SETTERS):   # a setting left changed by an interrupted run of either route is put back first
        okey = SETTERS[other][2]
        if now[okey] != orig[okey]:
            r.say(f"the game is not at the originals ({okey} {now[okey]}, original {orig[okey]}): restoring them before the before capture")
            verdict.setdefault("pre_restore", {})[other] = r.restore(other, orig, walk_value(orig["res"], len(names)))
            if not restore_held(verdict["pre_restore"][other]):
                return finish(r, verdict, stamp, EXIT_FAILED, restore_outcome(verdict["pre_restore"][other]))
    if "pre_restore" in verdict:
        now = r.read_now()   # what the game reads after the left-over setting was put back
        r.res_now = now["res"]
    verdict["start_window"] = r.start_window(now["res"], names)   # the window must be the size of the mode the getter reads, or nothing is changed
    if verdict["start_window"]["checked"] and not verdict["start_window"]["ok"]:
        return refuse_start(r, verdict, stamp)
    value = choose_value(via, {**orig, "modes": names}, args)
    expect_change = change_expect(via, value, orig, names)
    verdict["prepare"] = r.prepare_screen()
    ready = r.wait_ready(stamp)
    verdict["ready"] = ready
    if r.prep_again:
        verdict["prepare"]["dismiss_again"] = r.prep_again
    if not ready["ok"]:
        return finish(r, verdict, stamp, EXIT_REFUSED, "screen-not-ready")
    stability = r.wait_stable(stamp, view, rect)
    verdict["stability"] = stability
    if stability["checked"] and not stability["ok"]:
        r.say(stability["problem"] + ": nothing is changed")
        return finish(r, verdict, stamp, EXIT_REFUSED, "screen-not-stable")
    before = env.capture(out_dir, f"before-{stamp}")
    before_pic = env.read_png(before)
    if stability["checked"]:   # the gate's last picture against the before capture: a change after the gate is not a stable start either
        try:
            late = cc.compare(r.stable_pic, before_pic, r.stable_rect) if r.stable_rect else None
        except ValueError as exc:
            late = {"error": str(exc)}
        stability["before_check"] = (late if late is None or "error" in late else
                                     {k: late[k] for k in ("raw_different", "raw_max_channel_difference", "different", "identical")})
        if late is not None and (("error" in late) or not late["identical"]):
            stability["ok"] = False
            stability["problem"] = "the before capture differs from the last stable capture: " + (
                late.get("error") or f"{late['different']} pixel(s), up to {late['max_channel_difference']} level(s)")
            r.say(stability["problem"] + ": nothing is changed")
            return finish(r, verdict, stamp, EXIT_REFUSED, "screen-not-stable")
    if view is None and rect is None:
        try:
            derived = cc.derive_view(before_pic)
        except ValueError as exc:   # before anything is changed
            raise HarnessError(f"the view cannot be derived from the before capture ({exc}): give --view or --rect. Nothing was changed",
                               EXIT_USAGE) from None
        view_path = out_dir / f"view-{stamp}.json"
        with open(view_path, "x", encoding="utf-8") as fh:
            fh.write(json.dumps({**derived, "reference": str(before), "derived": True}, indent=2, sort_keys=True) + "\n")
        view = (tuple(derived["search"]), tuple(derived["background"]))   # type: ignore[assignment]
        verdict["view_file"] = str(view_path)
        r.say(f"no --view or --rect: the view was derived from the before capture ({view_path.name}): search {derived['search']}, "
              f"background {derived['background']}")
    verdict["ready_vs_before"] = None   # the ready capture against the before capture, in the compare region (None: no ready capture or region)
    ready_area = r.region_of(before_pic, view, rect)
    if r.ready_pic is not None and ready_area is not None:
        try:
            rb = cc.compare(r.ready_pic, before_pic, ready_area)
            verdict["ready_vs_before"] = {k: rb[k] for k in ("raw_different", "raw_max_channel_difference", "different", "identical")}
            verdict["ready_vs_before"]["rect"] = list(ready_area)
        except ValueError as exc:
            verdict["ready_vs_before"] = {"error": str(exc)}
    log_since = None
    if tail is not None and tail.mark() is not None:
        log_since = tail.start
    verdict["captures"] = {"before": str(before)}
    changed = False
    old_handlers = sr.install_signal_handlers()   # SIGTERM and SIGHUP unwind like Ctrl-C, so the restore below always runs
    try:
        r.manifest["state"] = f"changing {key} to {value}"
        r.save_manifest()
        changed = True
        r.say(f"{via}: {orig[key]} -> {value}")
        verdict["change"] = r.apply(via, value, f"set {via} {value}", expect_change)
    except HarnessError as exc:
        verdict["change"] = {"value": value, "error": str(exc)}
    finally:
        if changed:
            sr.cleanup_signal_handlers(r.say)   # a further signal during the restore is logged and deferred
            r.say(f"{via}: restoring {orig[key]}")
            verdict["restore"] = r.restore(via, orig, value)
        sr.restore_signal_handlers(old_handlers)
    if tail is not None and tail.path is not None:   # the reset trace between the captures, read whatever the restore did (row 24's pairs)
        until = tail.path.stat().st_size
        verdict["log"] = {"path": str(tail.path), "since": log_since, "until": until}
        sys.path.insert(0, str(HERE / "fix001"))
        import session_checks as sc  # noqa: PLC0415

        data = tail.path.read_bytes()[log_since or 0:until].decode("utf-8", errors="replace")
        code, why_ = sc.trace_reset_check(data)
        verdict["trace_reset"] = {"code": code, "why": why_}
    if r.history:
        verdict["window_model"] = r.window_model()
    if not restore_held(verdict["restore"]):
        return finish(r, verdict, stamp, EXIT_FAILED, restore_outcome(verdict["restore"]))
    change = verdict.get("change", {})
    applied = change.get("readback") == value
    verdict["change_applied"] = applied
    win = change.get("window")
    # A window that showed the size of the mode before is what a lag looks like at the change step (run 5), and so is a window that never
    # moves; the two are told apart by the later steps: a window that took any other size than the original at some step moved, so the
    # change step's old size was a lag, and the picture at the original size (the restore held) is comparable.
    moved = any(tuple(h["observed"]) != size_of(orig["geometry"]) for h in r.history)
    lagged_change = bool(win and not win.get("ok") and win.get("matches") == "previous" and moved)
    if lagged_change:
        verdict["change_window"] = "lagged"
        r.say("the window kept the original size at the change and took another size at a later step: it follows a change late; the restore "
              "held, so the pictures are compared")
    if applied and not (win or {}).get("ok") and not lagged_change:
        r.say("the getter read the new value but the window never took the new size"
              + (f" (expected {win['expected'][0]}x{win['expected'][1]}, observed {win['observed'][0]}x{win['observed'][1]})" if win else "")
              + ": nothing is compared")
        return finish(r, verdict, stamp, EXIT_FAILED, "change-window-mismatch")
    after = env.capture(out_dir, f"after-{stamp}")
    verdict["captures"]["after"] = str(after)
    try:
        after_pic = env.read_png(after)
    except HarnessError as exc:   # a picture that cannot be read: the restore is already done and held
        verdict["compare"] = {"error": str(exc)}
        return finish(r, verdict, stamp, exc.code, "capture-unreadable")
    if after_pic[:2] != before_pic[:2]:
        verdict["compare"] = {"error": f"the pictures differ in size: before {before_pic[0]}x{before_pic[1]}, after {after_pic[0]}x{after_pic[1]}"}
        r.say(verdict["compare"]["error"] + " (the restore itself held): nothing is compared")
        return finish(r, verdict, stamp, EXIT_FAILED, "picture-size-mismatch")
    try:
        result = cc.region_compare(before_pic, after_pic, rect, *(view or (None, None)))
    except ValueError as exc:
        verdict["compare"] = {"error": str(exc)}
        return finish(r, verdict, stamp, EXIT_FAILED, "not-comparable")
    verdict["compare"] = result
    why_changed = reading(verdict, result)
    if why_changed:
        verdict["reading"] = why_changed
        r.say("reading: " + why_changed)
    ok = applied and result["identical"]
    return finish(r, verdict, stamp, EXIT_OK if ok else EXIT_FAILED,
                  "pass" if ok else ("change-not-applied" if not applied else "region-differs"))


def walk_value(want: int, count: int) -> int | None:
    """A listed mode other than ``want``, for a restore's walk when the run has no change value of its own (the neighbour below, else above)."""
    for v in (want - 1, want + 1):
        if 0 <= v < count:
            return v
    return None


def refuse_start(r: Reset, verdict: dict, stamp: str) -> int:
    """Exit 4, nothing changed: the window is not the size of the getter's mode, so the originals this run would read are wrong."""
    st = verdict["start_window"]
    r.say(f"the game window is {st['observed'][0]}x{st['observed'][1]} but the resolution the game reads (mode {st['mode']}) is "
          f"{st['expected'][0]}x{st['expected'][1]}: the window is lagging behind a resolution change made earlier (the window follows only "
          "the PREVIOUS change). Nothing was changed. Restart the game, or run the anti-aliasing route before the resolution route")
    return finish(r, verdict, stamp, EXIT_REFUSED, "start-window-mismatch")


def restore_held(step: dict) -> bool:
    """Both parts of a restore held: the getter reads the original back and the window is at the original size."""
    return bool(step.get("ok") and step.get("window_ok"))


LAG_MIN_STEPS = 2   # evidence steps (changed value, the two candidate sizes differ) needed to call the window's behaviour a lag


def lagging(step: dict) -> bool:
    """The getter reads the original back and the window does not, and every checked resolution step (at least LAG_MIN_STEPS) put the
    window at the size of the mode before it: the window follows only the previous change (run 5, 2026-12-14)."""
    m = step.get("window_model") or {}
    return bool(step.get("ok") and not step.get("window_ok") and m.get("follows") == "previous-change"
                and m.get("evidence_steps", 0) >= LAG_MIN_STEPS)


def restore_outcome(step: dict) -> str:
    """The honest label of a restore that did not hold: ``restore-failed`` only when the getter did not read the original back;
    ``window-lags`` when the window demonstrably follows only the previous change; ``window-not-restored`` for any other window."""
    return "restore-failed" if not step.get("ok") else "window-lags" if lagging(step) else "window-not-restored"


def finish(r: Reset, verdict: dict, stamp: str, code: int, outcome: str) -> int:
    """Write the verdict. The outcome is always named by the step that decided it (there is no default label)."""
    verdict["outcome"] = outcome
    path = r.out_dir / VERDICT
    if path.exists():
        path = r.out_dir / f"reset-verdict-{stamp}.json"
    with open(path, "x", encoding="utf-8") as fh:
        fh.write(json.dumps(verdict, indent=2, sort_keys=True, default=str) + "\n")
    r.say(f"{verdict['outcome']} -> {path}")
    return code


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="civ4-test spike device-reset", description=__doc__.split("\n\n")[0])
    who = p.add_mutually_exclusive_group()
    who.add_argument("--run-dir", help="the profile run whose game is loaded (its run lock and run-game.json)")
    who.add_argument("--attach-record", help="a developer-launched game's attach-record.json (`civ4-test attach`)")
    p.add_argument("--via", required=True, choices=sorted(SETTERS), help="resolution (setResolution there and back) or antialiasing")
    p.add_argument("--index", type=int, help="the resolution's index in the game's mode list (default: the neighbouring mode)")
    p.add_argument("--mode", metavar="WxH", help="the resolution by its listed text, for example 1920x1080")
    p.add_argument("--aa", type=int, help=f"the anti-aliasing value (default {AA_TEMPLATE}, or 0 when the original is not 0)")
    p.add_argument("--view", help="a view.json (search area and background): the minimap found and the view checked. With neither --view nor "
                   "--rect the view is derived from the before capture and written to <out-dir>/view-<stamp>.json")
    p.add_argument("--rect", help="X,Y,W,H compared as it is (the view not checked unless --view is given too)")
    p.add_argument("--ready-timeout", type=float, default=60.0, help="seconds to wait for a screen with no modal popup before the before "
                   "capture (default 60; 0 skips the check)")
    p.add_argument("--ready-poll", type=float, default=3.0, help="seconds between the popup checks (default 3)")
    p.add_argument("--stable-timeout", type=float, default=STABLE_TIMEOUT, help="seconds the stability gate waits for the compare region to "
                   f"stop changing before the before capture (default {STABLE_TIMEOUT:g}; 0 skips the gate, and a difference at the compare then "
                   "cannot be told from a minimap still settling); never settling is the outcome screen-not-stable, exit 4, nothing changed")
    p.add_argument("--stable-interval", type=float, default=STABLE_INTERVAL, help=f"seconds between the gate's captures (default {STABLE_INTERVAL:g})")
    p.add_argument("--stable-consecutive", type=int, default=STABLE_CONSECUTIVE,
                   help=f"identical successive pairs the gate needs (default {STABLE_CONSECUTIVE})")
    p.add_argument("--no-dismiss", action="store_true", help="do not stage the module's dismiss-popups command first")
    p.add_argument("--dismiss-repeats", type=int, default=AL.DISMISS_REPEATS,
                   help=f"ask dismiss-popups again while it reports popups left, at most this many asks (default {AL.DISMISS_REPEATS})")
    p.add_argument("--dismiss-gap", type=float, default=AL.DISMISS_GAP, help=f"seconds between two dismiss-popups asks (default {AL.DISMISS_GAP:g})")
    p.add_argument("--no-reveal", action="store_true", help="do not stage the module's reveal-map command first (a fogged map gives the "
                   "derived minimap rectangle little or nothing to compare)")
    p.add_argument("--command-timeout", type=float, default=60.0, help="seconds for the module's answer to each staged command (default 60)")
    p.add_argument("--window-timeout", type=float, default=6.0, help="seconds to wait, after each change, for the window to take the "
                   "size the change expects (default 6; the setter is never applied again with the same value: run 5 showed it does nothing)")
    p.add_argument("--restore-walks", type=int, default=1, help="when the getter reads the original but the window does not, how many "
                   "rounds of 'another mode, then the original' the restore tries (resolution route; default 1; 0 is off)")
    p.add_argument("--out-dir", help="the manifest, the captures and the verdict (default <run>/device-reset); outside every repository")
    p.add_argument("--settle-floor", type=float, default=2.0, help="seconds to wait after each change before reading back (default 2)")
    p.add_argument("--settle-timeout", type=float, default=30.0, help="seconds to wait for the read-back and a stable window (default 30)")
    p.add_argument("--poll", type=float, default=0.5, help="seconds between settle polls (default 0.5)")
    p.add_argument("--window-id", help="the game window's X id (default: found by its title)")
    p.add_argument("--capture-timeout", type=float, default=30.0, help="seconds per capture or xwininfo call (default 30)")
    p.add_argument("--repl-timeout", type=float, default=60.0, help="seconds per console request (default 60)")
    p.add_argument("--work-dir", default=str(config.work_dir()), help="the output root (where attach records are found)")
    p.add_argument("--debug-tools", default=None, help=f"the civ4-debug-tools checkout (default: {config.ENV_DEBUG_TOOLS} or [paths] debug_tools)")
    p.add_argument("--mod-root", help=f"the installed mod (default: {config.ENV_MOD_ROOT} or [paths] mod_root)")
    return p


def main(argv: list[str] | None = None, env=None) -> int:
    try:
        return run(build_parser().parse_args(argv), env)
    except (HarnessError, ConfigError) as exc:
        print(f"device-reset: {exc}", file=sys.stderr)
        return exc.code
    except (KeyboardInterrupt, sr.Interrupted):
        print("device-reset: interrupted; the original setting was put back first (see the RESTORE lines above)", file=sys.stderr)
        return 130
    except OSError as exc:
        print(f"device-reset: a file operation failed: {exc}", file=sys.stderr)
        return EXIT_IO


if __name__ == "__main__":
    raise SystemExit(main())

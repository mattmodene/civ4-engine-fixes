"""The operator's desktop signals: a step completed by detection (no ack needed), a block that needs the operator, and a planned quit.

The guided runs follow the game, not the operator: a step the console or the logs can see (a new game started, a save loaded) moves on by
itself, and the only trace used to be a `PASS ...` line on stdout and in `session.log`, which an operator in the full-screen game never sees.
`Flow.operator_action` signals `detected` the moment a detection completes a step; `LiveOperator.show` signals `operator` when a new block opens;
the run signals `quit` just before it ends the game through the automation module (`hung_quit.announce_quit`), so a window that vanishes is not
taken for a crash (re-run 2, 2026-12-16: the owner reported a crash that was the run's own planned quit).

`DesktopNotifier` shows a desktop notification through `notify-send` (the notification daemon draws it; no window is created, focused or raised,
and the game is never touched). It never raises and never stops a run: no `notify-send` on the PATH, no display in the environment, a refused,
failed or slow call each give a `Notice` that says why nothing was shown. The caller writes that result to the session log
(`AckChannel.signal`), so whether a signal went out is on record (it was not in re-run 2). `NullNotifier` is the default of a channel nobody
gave one (a test, a dry run, a cleanup) and says so in its `Notice`.

**The urgency** (`URGENCY`). The Desktop Notifications Specification (freedesktop.org, version 1.2) defines three levels and says critical
notifications "should not automatically expire"; a daemon decides what each level looks like. In re-run 2 the `low` level was used and no
notification was seen over the full-screen game (whether Plasma, the owner's daemon, draws a `low` popup over a full-screen window is a
`[gap]`; it is not relied on any more). So:

* `operator` (a block that needs the operator: one of the few touches left) is `critical`, with no expiry: it must be seen, and it must stay
  until the operator has seen it, which is what the specification reserves the level for;
* `detected` and `quit` are `normal`, with an expiry (8 s and 10 s): information the operator should notice but need not act on. `critical`
  for them would pile up one notification per step that never goes away by itself, and teach the operator to dismiss the level that matters.

Whether either level is drawn over a full-screen game on this desktop is still a `[gap]` until a run's operator says so; the session log now
records each hand-over, so the question can be answered from a run.

Both seams are injected (`which`, `run`, `environ`), so a test uses a fake and no real client is ever started.

**The test guard** (`under_test`). A `DesktopNotifier` built without a `which` (which is what `prompts.ack_channel(..., live=True)` builds) looks
`notify-send` up on the real PATH, so a test of any script built on the harness that reaches a live channel used to send real desktop
notifications (a spike suite sent five critical ones). While a test runs (`PYTEST_CURRENT_TEST` is set in the process environment, which pytest does
for the setup, call and teardown of every test) such a notifier finds no client and its `Notice` says so ("a pytest run ..."), which the channel
writes to the session log as for any other reason. A notifier given its own `which` is a test's explicit seam and is never guarded (its `run` is the
test's recorder). The real process environment is read, not the injected `environ`, so a fake display cannot lift it. A real run is not under pytest
and is not affected: the harness offers no flag or setting that switches the guard off (only removing `PYTEST_CURRENT_TEST` from the process
environment does, as a test of the guard does), so it cannot be left on by mistake in a real run either. A live run driven from inside a pytest
process is guarded too: it gets no desktop notification, and the session log records the reason.
"""

from __future__ import annotations

import dataclasses
import os
import shutil
import subprocess
from collections.abc import Callable, Mapping

APP_NAME = "civ4-test"
TIMEOUT = 5.0   # seconds a notify-send call may take before it is abandoned
# kind -> (urgency, expiry in ms or None for the daemon's own rule); see the module docstring for why
URGENCY: dict[str, tuple[str, int | None]] = {"operator": ("critical", None), "detected": ("normal", 8000), "quit": ("normal", 10000)}
HEADLINE = {"operator": "needs you", "detected": "detected, no ack needed", "quit": "planned quit (not a crash)"}


def find_program(name: str) -> str | None:
    """Where a program is on the PATH (the default `which` of `DesktopNotifier`; the test conftest replaces it, so no test finds a real client)."""
    return shutil.which(name)


def under_test() -> bool:
    """Whether a pytest test is running in this process (pytest sets `PYTEST_CURRENT_TEST` for the setup, call and teardown of each test)."""
    return "PYTEST_CURRENT_TEST" in os.environ


@dataclasses.dataclass(frozen=True)
class Notice:
    """What one signal did: `shown` (handed to `notify-send`, which exited 0; whether the daemon drew it is its own business) and `why`."""

    shown: bool
    why: str

    def __bool__(self) -> bool:
        return self.shown


def describe(kind: str, step: str, notice: Notice) -> str:
    """The session-log line of one signal."""
    return f"notification ({kind}, {step}): " + (notice.why if notice.shown else f"not shown: {notice.why}")


class NullNotifier:
    """Says nothing, and says that it said nothing."""

    def notify(self, kind: str, step: str, text: str = "") -> Notice:
        return Notice(False, "this run has no desktop notifier (a dry run, a cleanup or a test)")

    def detected(self, step: str, text: str = "") -> Notice:
        return self.notify("detected", step, text)


class DesktopNotifier:
    """`notify-send`, when there is a display and the program."""

    def __init__(self, which: Callable[[str], str | None] | None = None, run: Callable[..., object] = subprocess.run,
                 environ: Mapping[str, str] | None = None):
        self.guarded = which is None   # no `which` of its own: the real PATH lookup, which a test run never gets (`under_test`)
        self.which, self.run = which or (lambda name: find_program(name)), run
        self.environ = os.environ if environ is None else environ

    def available(self) -> tuple[str | None, str]:
        """(the notify-send path, "") or (None, why there is nothing to show it with: no display, the test guard, or no notify-send)."""
        if not (self.environ.get("DISPLAY") or self.environ.get("WAYLAND_DISPLAY")):
            return None, "no DISPLAY or WAYLAND_DISPLAY in this process's environment"
        if self.guarded and under_test():
            return None, "a pytest run is in progress and this notifier has no injected `which`: no real desktop notification is sent from a test"
        exe = self.which("notify-send")
        return (exe, "") if exe else (None, "notify-send is not on the PATH")

    def notify(self, kind: str, step: str, text: str = "") -> Notice:
        exe, why = self.available()
        if exe is None:
            return Notice(False, why)
        urgency, expire = URGENCY.get(kind, URGENCY["detected"])
        body = HEADLINE.get(kind, kind) + (f": {' '.join(text.split())[:160]}" if text else "")
        argv = [exe, "--app-name", APP_NAME, "--urgency", urgency, *(["--expire-time", str(expire)] if expire is not None else []),
                f"{APP_NAME}: {step}", body]
        try:
            done = self.run(argv, capture_output=True, timeout=TIMEOUT, check=False, stdin=subprocess.DEVNULL)
        except Exception as exc:  # noqa: BLE001 - OSError, a timeout, a ValueError (a NUL in the text), an encoding error: never stops a run
            return Notice(False, f"notify-send could not be run ({type(exc).__name__}: {exc})")
        rc = getattr(done, "returncode", 0)
        if rc:
            return Notice(False, f"notify-send exited {rc}")
        return Notice(True, f"handed to notify-send (urgency {urgency}" + (f", expires after {expire // 1000} s)" if expire is not None else ", stays until dismissed)"))

    def detected(self, step: str, text: str = "") -> Notice:
        return self.notify("detected", step, text)

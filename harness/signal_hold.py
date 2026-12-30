"""Signals while a test profile is in the game folder: the one helper of every command that applies or restores one (CEF-007 item 6).

A process stopped between the start of an apply and the end of the restore would leave the test profile in the game folder without a word. So:

* ``hold()`` surrounds such a stretch. SIGTERM, SIGHUP and Ctrl-C are noted, said once each and raise nothing: what runs is finished first, a
  second signal included. The code inside asks ``asked()`` at its safe points and ends the run (``profile_run.cmd_restore``) or names the
  recovery command. A hold inside a hold is the same hold. A signal nobody asked about by the end of the outermost one is handed to the
  handler that was there before, a default action as KeyboardInterrupt. A signal that was ignored (``nohup``) stays ignored.
* ``Hold.let_through()`` marks a stretch inside a hold that may be cut short (the game of a replay): the first signal raises there.
* While it lasts, a standard output or error that cannot be written any more (the terminal was closed, the reader of the pipe is gone) is
  dropped instead of raising: the restore goes on, and the run folder's log still has every line.
* ``run_child`` runs a command that changes the applied profile for a guided session: in a session of its own, so the terminal's Ctrl-C does
  not reach it, and inside a hold, so it is waited for and never stopped half-way.
* ``unwind()`` makes SIGTERM and SIGHUP a KeyboardInterrupt, for a session that ends well on Ctrl-C and would die of the other two.

Nothing here sends a signal. SIGKILL cannot be held: the run lock and ``civ4-test profile restore --run-dir`` are the recovery then.
Standard library only.
"""

from __future__ import annotations

import contextlib
import os
import signal
import subprocess
import sys
from collections.abc import Callable, Iterator
from typing import Any

NAMES = {signal.SIGTERM: "SIGTERM", signal.SIGHUP: "SIGHUP", signal.SIGINT: "Ctrl-C"}
EXIT_INTERRUPTED = 130


class _Output:
    """A standard stream that is dropped (its descriptor becomes the null device) once it cannot be written, instead of raising."""

    def __init__(self, stream: Any) -> None:
        self._stream = stream

    def __getattr__(self, name: str) -> Any:
        return getattr(self._stream, name)

    def write(self, text: str) -> int:
        try:
            return self._stream.write(text)
        except OSError:
            self._drop()
            return len(text)

    def flush(self) -> None:
        try:
            self._stream.flush()
        except OSError:
            self._drop()

    def _drop(self) -> None:
        with contextlib.suppress(OSError, ValueError, AttributeError):
            null = os.open(os.devnull, os.O_WRONLY)
            try:
                os.dup2(null, self._stream.fileno())
            finally:
                os.close(null)
            self._stream.flush()


class Hold:
    def __init__(self) -> None:
        self.pending: list[int] = []
        self._seen = 0
        self._old: dict[int, Any] = {}

    def note(self, signum: int, _frame: object = None) -> None:
        self.pending.append(signum)
        with contextlib.suppress(OSError):   # not print: a handler can run inside another print
            os.write(2, f"\n{NAMES.get(signum, signum)} noted: the step that runs is finished first, then the run is ended\n".encode())

    def arm(self) -> None:
        """Note the signals from here on. Called again after code that put handlers of its own in place."""
        for sig in NAMES:
            now = signal.getsignal(sig)
            if now is not signal.Handlers.SIG_IGN or sig in self._old:
                self._old.setdefault(sig, now)
                signal.signal(sig, self.note)

    def let_through(self) -> None:
        """Until ``arm()``, for a stretch that may be cut short: the first signal arms the hold again and raises KeyboardInterrupt, so the
        cleanup it starts is never cut short by a second one. One already noted raises here."""
        def stop(signum: int, _frame: object) -> None:
            self.note(signum)
            self.arm()
            raise KeyboardInterrupt

        for sig in self._old:
            signal.signal(sig, stop)
        if self.pending:
            self.arm()
            raise KeyboardInterrupt

    def asked(self) -> str | None:
        """The name of the first signal noted, or None. The caller now answers for the signals noted so far."""
        self._seen = len(self.pending)
        return NAMES.get(self.pending[0], str(self.pending[0])) if self.pending else None

    def disarm(self) -> None:
        for sig, old in self._old.items():
            signal.signal(sig, old)
        for signum in self.pending[self._seen:]:
            old = self._old.get(signum)
            if not callable(old):
                raise KeyboardInterrupt
            old(signum, None)


_active: Hold | None = None


def active() -> Hold | None:
    return _active


def asked() -> str | None:
    """``Hold.asked`` of the hold that lasts now; None outside one."""
    return None if _active is None else _active.asked()


@contextlib.contextmanager
def hold() -> Iterator[Hold]:
    global _active
    if _active is not None:
        yield _active
        return
    held = Hold()
    out, err = sys.stdout, sys.stderr
    held.arm()
    _active = held
    try:
        sys.stdout, sys.stderr = _Output(out), _Output(err)
        yield held
    finally:
        sys.stdout.flush()
        sys.stdout, sys.stderr = out, err
        _active = None
        held.disarm()


def run_child(argv: list[str], run: Callable[..., subprocess.CompletedProcess] | None = None, **options: Any) -> subprocess.CompletedProcess:
    with hold():
        return (run or subprocess.run)(argv, start_new_session=True, **options)


def changes_the_profile(argv: list[str]) -> bool:
    """Whether ``argv`` is a ``civ4-test profile apply`` or ``profile restore``."""
    return any(argv[i] == "profile" and argv[i + 1] in ("apply", "restore") for i in range(len(argv) - 1))


@contextlib.contextmanager
def unwind() -> Iterator[None]:
    def stop(_signum: int, _frame: object) -> None:
        raise KeyboardInterrupt

    old = {sig: signal.signal(sig, stop) for sig in (signal.SIGTERM, signal.SIGHUP) if signal.getsignal(sig) is signal.Handlers.SIG_DFL}
    try:
        yield
    finally:
        for sig, handler in old.items():
            signal.signal(sig, handler)

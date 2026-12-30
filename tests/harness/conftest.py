"""Test setup for the harness: import paths, and a guard so no test can reach a real mod, game or output folder.

The output root, the configuration file and every location the harness reads are pointed at folders that do not exist
(or at a throwaway one) before the harness modules are imported, so a test that forgets a path option fails instead of
touching real files. Only the two sibling checkouts the real-script tests need (``CIV4ML_REPO``, ``CIV4DBG_REPO``) and
the optional Heroic reader (``CIV4_HEROIC_MODULE``) are left as the caller set them.
"""

from __future__ import annotations

import atexit
import inspect
import os
import pathlib
import re
import resource
import shutil
import sys
import tempfile

# At most 1 GB of private writable memory each for the test process and its children: a check that loops on a fake clock can fill a list
# until the machine's low-memory watchdog closes other programs; with the limit it fails with MemoryError. Not RLIMIT_AS, which also counts
# address space that is only reserved, as every thread does. A lower limit already set stays.
_soft, _hard = resource.getrlimit(resource.RLIMIT_DATA)
resource.setrlimit(resource.RLIMIT_DATA, (min(n for n in (_soft, _hard, 1 << 30) if n != resource.RLIM_INFINITY), _hard))

HERE =pathlib.Path(__file__).resolve().parent
HARNESS = HERE.parent.parent / "harness"
for p in (HERE / "probe", HARNESS / "probe", HARNESS / "fix001", HARNESS, HERE):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))



def _siblings_from_the_real_ini() -> None:
    """The three settings the tests share with the harness (two sibling checkouts, the Heroic reader) are taken from
    the machine's ``harness/local.ini`` when the environment does not set them. Nothing else is read from it."""
    import configparser

    given = os.environ.get("CIV4_HARNESS_INI")
    ini = pathlib.Path(given) if given else HARNESS / "local.ini"
    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read(ini, encoding="utf-8")
    except (OSError, configparser.Error):
        return
    for env, key in (("CIV4ML_REPO", "loader_repo"), ("CIV4DBG_REPO", "debug_tools"), ("CIV4_HEROIC_MODULE", "heroic_module")):
        value = parser.get("paths", key, fallback="").strip()
        if value and not os.environ.get(env):
            path = pathlib.Path(os.path.expanduser(value))
            os.environ[env] = os.path.normpath(path if path.is_absolute() else ini.resolve().parent / path)


_siblings_from_the_real_ini()

# Set before any harness module is imported: several read the output root when they load.
_SCRATCH = pathlib.Path(tempfile.mkdtemp(prefix="civ4-harness-tests-"))
atexit.register(shutil.rmtree, _SCRATCH, ignore_errors=True)
os.environ["CIV4_TEST_WORK"] = str(_SCRATCH / "work")
os.environ["CIV4_HARNESS_INI"] = str(_SCRATCH / "absent" / "local.ini")
os.environ.pop("CIV4_MOD_TARGET", None)

import pytest  # noqa: E402

# The session-over-fakes fixture is shared by several test modules; it is defined beside the fake environment it builds on and
# made available here, so a test module takes it as a plain fixture argument (no import, so no F811 on every use).
from test_latitude_session import world  # noqa: E402,F401

try:
    from py24_calls import RECORDER as PY24_CALLS  # noqa: E402
except pytest.fail.Exception as missing:
    raise pytest.UsageError(str(missing)) from None


def _folder(name: str) -> pathlib.Path:
    """A test's folder that is not its ``tmp_path``. In the scratch folder, which goes at exit: pytest keeps every folder its own factory made
    in a run where any test failed, so one failure would leave those of all the tests that passed."""
    return pathlib.Path(tempfile.mkdtemp(prefix=f"{name}-", dir=_SCRATCH))


@pytest.fixture(autouse=True)
def _no_real_paths(monkeypatch):
    nowhere = _folder("guard") / "absent"
    # CIV4ML_MANAGER_BIN: the harness never finds a real civ4ml-manager in a test (it reads the host's process table); a test that drives
    # one installs the fake (fake_manager.FakeManager.install), and only the opt-in real test reads support.original_env for the real one.
    for name, leaf in (("CIV4_MOD_ROOT", "mod"), ("CIV4_SAVE_COPY_DIR", "copies"), ("CIV4_TEST_WORK", "work"),
                       ("CIV4_HARNESS_INI", "local.ini"), ("CIV4ML_MANAGER_BIN", "no-civ4ml-manager")):
        monkeypatch.setenv(name, str(nowhere / leaf))
    monkeypatch.delenv("CIV4_MOD_TARGET", raising=False)
    monkeypatch.setenv("XDG_STATE_HOME", str(nowhere / "state"))   # no test reads the machine's install record of the manager


@pytest.fixture(autouse=True)
def _python_2_4_calls():
    """A test fails when in-game code it ran called a method or built-in that Python 2.4 lacks (py24_calls.py)."""
    yield
    found = PY24_CALLS.take()
    assert not found, "\n".join(found)


@pytest.fixture(autouse=True)
def _no_desktop_notifier(monkeypatch):
    """The live scripts build a `DesktopNotifier` (guided/notify.py) that looks `notify-send` up on the PATH: no test finds one. A test of the notifier
    injects its own `which`, `run` and `environ`; a test of a flow injects a fake notifier on the ack channel."""
    import guided.notify
    monkeypatch.setattr(guided.notify, "find_program", lambda name: None)


_PROC_LISTING_GUARD = {"on": False}

_SPAWN_EVENTS = {"subprocess.Popen", "os.system", "os.exec", "os.posix_spawn", "os.spawn", "pty.spawn"}

# The display clients the harness runs (read only, but they talk to the real screen, session and game window): a test never starts one, whatever the
# environment holds (DISPLAY set or not, the owner's game up or not). A test of code that would run one replaces the seam (`capture.capture_run`,
# `capture.locate_window`, `capture.session_locked`, the env's `windows`) with a fake. Matching is on the program's name as Popen gets it.
_DISPLAY_TOOLS = frozenset({"notify-send", "xwininfo", "xdotool", "xwd", "xprop", "xrandr", "xdpyinfo", "wmctrl", "loginctl", "import", "ffmpeg", "scrot", "grim"})


def _display_tool_of(spawned) -> str | None:
    """The display tool a spawn names as its program (the first word, or the first two behind `env`), else None."""
    argv = [os.fsdecode(a) for a in spawned[0] if isinstance(a, (str, bytes, os.PathLike))] if spawned and isinstance(spawned[0], (list, tuple)) else []
    for word in argv[:2]:
        name = os.path.basename(word)
        if name in _DISPLAY_TOOLS:
            return name
    return None


def _is_the_real_proc(target) -> bool:
    """Whether a listing target is the host's /proc: a path (relative ones against the cwd, links resolved), a file descriptor, or None (the cwd)."""
    try:
        if isinstance(target, int):
            path = os.readlink(f"/proc/self/fd/{target}")
        elif target is None:
            path = os.getcwd()
        elif isinstance(target, (str, bytes, os.PathLike)):
            path = os.path.join(os.getcwd(), os.fsdecode(target))
        else:
            return False
        return os.path.realpath(path) == "/proc"
    except OSError:
        return False


def _refuse_a_read_of_the_real_process_table(event: str, args: tuple) -> None:
    """Audit hook (it cannot be removed, so it acts only while a test runs). It refuses, as a failed test:

    * listing the host's /proc (``os.listdir``, ``os.scandir``, and so ``iterdir``, ``glob``, ``os.walk``), by path, relative path, link or file
      descriptor: that is how any process-table read starts, whoever writes it;
    * starting a process that may read the host's table (``fake_proc.reads_the_table``: ``civ4-test`` and harness entry points with a verb that
      checks the game, ``pgrep``/``ps`` and the like, the real civ4-debug-tools scripts), however it is spelled: ``Popen``, ``os.system``,
      ``os.exec*``, ``os.posix_spawn``, ``os.spawn*``, inside a ``bash -c`` string, behind ``env`` or ``python``.

    Not covered, because Python cannot see it: a listing done by native code (ctypes, an extension) or by a process started in a way that names
    none of the above (a copied or renamed script, a program that reads /proc itself), a child made by ``os.fork`` or ``multiprocessing`` (no
    process is started, so nothing is classified), and a ``make`` target a test starts (``make`` itself is not classified, so a test that ran
    ``make`` over a harness target would pass the guard). Reads of one pid's own files (``/proc/<pid>/stat``) are
    allowed: the harness and its tests do that for their own children.

    Each refusal is also recorded (``fake_proc.VIOLATIONS``) and the ``fake_proc`` fixture fails the test at teardown when one is left, so code
    under test that swallows the AssertionError cannot turn a refused read into a quiet pass (a test that provokes one on purpose uses
    ``fake_proc.refused``)."""
    if not _PROC_LISTING_GUARD["on"]:
        return
    if event in ("os.listdir", "os.scandir") and args and _is_the_real_proc(args[0]):
        from fake_proc import violation

        raise violation("a test (or the harness code under test) listed the host's real /proc: the process table is faked (fake_proc)")
    if event == "subprocess.Popen":
        tool = _display_tool_of(args[1:2])
        if tool is not None:
            from fake_proc import violation

            raise violation(f"a test (or the harness code under test) started the display tool `{tool}` for real: it talks to the real screen, session and "
                            f"game window; replace the seam (capture.capture_run, capture.locate_window, capture.session_locked) with a fake: {str(args[1])[:160]}")
    if event in _SPAWN_EVENTS:
        from fake_proc import reads_the_table, violation

        which = {"os.spawn": args[1:3], "os.system": args[:1], "pty.spawn": args[:1]}.get(event, args[:2])    # the program and its arguments, not the env or cwd
        spawned = [a for a in which if a is not None]
        if reads_the_table(spawned):
            raise violation(f"a test started a process that may read the host's real process table: {str(spawned)[:160]}")


sys.addaudithook(_refuse_a_read_of_the_real_process_table)


@pytest.fixture(autouse=True)
def fake_proc():
    """Every test runs on a fake process table: the harness's game check (``common.game_state``) reads ``common.PROC_ROOT``, which
    is pointed here at a quiet machine (no game), so the suite never reads the host's real /proc and answers the same whether or not the
    owner's game is running. A test that needs another state says so on the returned table (``running``, ``lingering``, ``unreadable``).
    As a backstop, the vendored detector itself refuses the real /proc during a test, and an audit hook refuses a listing of /proc and the start of a
    process that may read the real table (see ``_refuse_a_read_of_the_real_process_table`` for what that does not cover): a read of the real table
    fails the test instead of silently depending on the machine. The seam exists only here (a module attribute); no flag or variable of the real tool reaches it.

    It patches through its own MonkeyPatch, not the test's: several tests call ``monkeypatch.undo()`` midway, which would otherwise put the
    real table (and the real civ4-debug-tools scripts) back under the rest of the test."""
    import common
    import game_process
    from fake_proc import FakeProcTable

    import fake_proc as fake_proc_module

    fake_proc_module.VIOLATIONS.clear()
    with pytest.MonkeyPatch.context() as monkeypatch:
        table = FakeProcTable(_folder("fake-proc") / "proc")
        yield from _fake_proc_patched(monkeypatch, table, common, game_process)
    left = list(fake_proc_module.VIOLATIONS)
    fake_proc_module.VIOLATIONS.clear()
    if left:
        pytest.fail("a read of the host's real process table was refused during the test (even if the code under test swallowed the "
                    f"AssertionError): {left}", pytrace=False)


def _fake_proc_patched(monkeypatch, table, common, game_process):
    monkeypatch.setattr(common, "PROC_ROOT", table.root)
    import run_lock

    monkeypatch.setattr(run_lock, "PROC", table.root)   # the per-pid readers answer from the same table: a listed game has its start time there
    # The one signal call of the harness (hung_quit.SEND) never reaches a real process in a test: a test that exercises the ladder installs
    # its own recorder over it; any other test that gets as far as a signal fails here, whatever pid it names.
    import hung_quit

    def no_real_signal(pid, sig, pidfd=None):
        from fake_proc import violation

        raise violation(f"a test sent signal {sig} to pid {pid} through hung_quit.SEND; install a recorder (test_hung_quit.py) instead")

    monkeypatch.setattr(hung_quit, "SEND", no_real_signal)

    # No test opens a pidfd on a real pid either: the fake answers from the fake table (a pid that is not there is ProcessLookupError, as the
    # kernel says) and hands out a number that is no open file; closing it does nothing.
    def fake_pidfd_open(pid):
        if not (common.PROC_ROOT / str(pid)).exists():
            raise ProcessLookupError(3, "No such process")
        return 900000 + pid

    monkeypatch.setattr(hung_quit, "PIDFD_OPEN", fake_pidfd_open)
    monkeypatch.setattr(hung_quit, "PIDFD_CLOSE", lambda fd: None)
    monkeypatch.setattr(hung_quit, "default_grab", lambda out_dir: "window grab not made in a test")   # the real one starts civ4-test
    real = game_process.game_state

    def guarded(proc_root=pathlib.Path("/proc")):
        if os.path.realpath(proc_root) == "/proc":
            from fake_proc import violation

            raise violation("a test read the host's real process table; use the fake_proc fixture (tests/harness/fake_proc.py)")
        return real(proc_root)

    monkeypatch.setattr(game_process, "game_state", guarded)

    monkeypatch.setitem(_PROC_LISTING_GUARD, "on", True)
    # civ4-debug-tools' real scripts read the host's real process table: the harness is never pointed at them by the environment
    # (a test that wants a file of the checkout reads support.original_env; the one that runs its scripts opts in).
    monkeypatch.delenv("CIV4DBG_REPO", raising=False)
    yield table


@pytest.fixture(autouse=True)
def _keep_driver_output_out_of_the_real_run_folder(tmp_path, monkeypatch):
    """The driver's log and verdicts are evidence of a real session: a test must never append fake rows to them."""
    try:
        import session_driver as d
    except ImportError:
        return
    monkeypatch.setattr(d, "LOG", tmp_path / "driver.log")
    monkeypatch.setattr(d, "VERDICTS", tmp_path / "verdicts.md")
    # the marker saves and records of the real work folder must not make a test skip its empty step or reuse real saves
    monkeypatch.setattr(d.Driver, "marker_dir", tmp_path / "no-marker-records")


# Tests that need the optional Heroic reader (--target gog) are skipped, saying why, when none is configured.
_HEROIC_USE = re.compile(r"heroic_world|\bH\.|(?i:s1c)|gog_argv|--heroic-dir|\"gog\"")


def pytest_collection_modifyitems(config, items):
    import spike

    if spike.H.AVAILABLE:
        return
    skip = pytest.mark.skip(reason="the optional Heroic reader is not configured (set CIV4_HEROIC_MODULE)")
    for item in items:
        try:
            source = inspect.getsource(item.function)
        except (OSError, TypeError, AttributeError):
            continue
        if _HEROIC_USE.search(source):
            item.add_marker(skip)


def pytest_terminal_summary(terminalreporter):
    """Say why tests were skipped, grouped, so a mass skip is never silent."""
    skipped = terminalreporter.stats.get("skipped", [])
    if not skipped:
        return
    reasons: dict[str, int] = {}
    for report in skipped:
        longrepr = report.longrepr
        text = longrepr[2] if isinstance(longrepr, tuple) and len(longrepr) == 3 else str(longrepr)
        text = re.sub(r"^Skipped: ", "", text)
        reasons[text] = reasons.get(text, 0) + 1
    terminalreporter.write_sep("-", f"harness skips by reason ({len(skipped)} in all)")
    for text, count in sorted(reasons.items(), key=lambda kv: -kv[1]):
        terminalreporter.write_line(f"{count:5d}  {text}")

"""No test under tests/harness reads the host's real process table.

The suite runs on a fake table (conftest's ``fake_proc``; ``common.PROC_ROOT``), so ``make check`` answers the same whether or not the owner's
game is running and needs no wrapper of the container's game-down guard. What holds that, and what this file checks of each:

* the seam: ``PROC_ROOT`` is a module attribute of ``harness/common.py``, named nowhere else in ``harness/``; ``game_state`` and ``game_running``
  take no argument, and nothing in ``harness/`` passes one. No flag, variable or file of the real tool can point the game check at another
  table (the owner's container-level running-game rule, "never hide the game");
* the runtime guards of the conftest (the REAL guard: a read fails the test while it runs): the vendored detector refuses the real ``/proc``, an
  audit hook refuses a listing of ``/proc`` (path, relative path, link, descriptor) and the start of a process that may read the table
  (``civ4-test`` and the harness entry points with a verb that checks the game, process tools, the real civ4-debug-tools scripts), whatever the
  spelling (``bash -c``, ``env``, ``python``, ``os.system``, ``os.exec*``, ``Popen``). Native code that lists /proc, and a program that reads it
  without naming any of the above, are not seen: ``conftest._refuse_a_read_of_the_real_process_table`` says so;
* a static scan of every test source for the same spellings, a second line that fails before a test runs; it is proven by planting each
  violation in a source string. It is shallow (it reads string constants), so the runtime guards, not the scan, are what a clean run rests on.

``ALLOW`` lists a test file that may read the real table. It holds only a test that is marked opt-in and skips by default; there is none.
"""

from __future__ import annotations

import ast
import os
import pathlib
import re
import subprocess
import sys

import pytest

import common
import game_process
import support
import fake_proc as fake_proc_module
from fake_proc import FakeProcTable, reads_the_table, refused

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent.parent

ALLOW: dict[str, str] = {}   # file name -> why; only an opt-in test that skips by default belongs here

# A test whose real variant runs a script of a sibling checkout that reads the real table: it must skip unless a person opts in.
OPT_IN: dict[str, str] = {"test_agentrepl_deploy.py": "CIV4_HARNESS_REAL_DEBUG_TOOLS"}

NOT_SCANNED = {"conftest.py",          # the guard itself names the real root
               "fake_proc.py",         # the fake table and the command classifier
               pathlib.Path(__file__).name}   # holds the planted violations as text

DETECTOR_CALLS = {"game_state", "game_running"}
RUNNERS = {"run", "Popen", "call", "check_call", "check_output", "system", "popen", "spawn", "execl", "execle", "execlp", "execlpe", "execv",
           "execve", "execvp", "execvpe", "posix_spawn", "posix_spawnp", "spawnl", "spawnle", "spawnlp", "spawnlpe", "spawnv", "spawnve",
           "spawnvp", "spawnvpe"}


def _strings(node: ast.AST) -> list[str]:
    return [n.value for n in ast.walk(node) if isinstance(n, ast.Constant) and isinstance(n.value, str)]


def violations(source: str) -> list[str]:
    """The ways ``source`` could read the host's real process table, one line each (empty when none). A word in a data list (a fake process's
    command line, a banned-word list) is not a read: only a process that is started (judged by ``reads_the_table`` over every string constant of
    the call, so ``bash -c "civ4-test status"`` and ``["env", "civ4-test", ...]`` count), a listing of the bare ``/proc`` and a default-rooted
    detector call."""
    found: list[str] = []
    tree = ast.parse(source)
    parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
            if name in RUNNERS:
                words = [s for arg in [*node.args, *(k.value for k in node.keywords if k.arg in {"args", "cmd", "command"})] for s in _strings(arg)]
                if words and reads_the_table(words):
                    found.append(f"line {node.lineno}: starts a process that may read the real table ({' '.join(words)[:60]!r})")
            if name in DETECTOR_CALLS and isinstance(node.func, ast.Attribute):
                owner = node.func.value
                if isinstance(owner, ast.Name) and owner.id in {"game_process", "GP", "_gp"} and not node.args and not node.keywords:
                    found.append(f"line {node.lineno}: calls the vendored detector with its default root (the real /proc)")
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value.rstrip("/") == "/proc":
            parent = parents.get(node)
            lone_argument = isinstance(parent, ast.Call) and len(parent.args) == 1   # Path("/proc"), os.listdir("/proc"); not Path("/proc", pid, "stat")
            if lone_argument or isinstance(parent, (ast.Assign, ast.AnnAssign, ast.keyword)):
                found.append(f"line {node.lineno}: names the bare real /proc ({node.value!r})")
    return found


def test_the_scan_catches_each_planted_read_of_the_real_table():
    planted = {
        "pgrep": "import subprocess\nsubprocess.run(['pgrep', '-x', 'Civ4BeyondSword'])\n",
        "pkill": "import subprocess\nsubprocess.run('pkill -x Civ4BeyondSword', shell=True)\n",
        "ps": "import subprocess\nsubprocess.run(['ps', 'aux'])\n",
        "bash -c": "import subprocess\nsubprocess.run(['bash', '-c', 'civ4-test status'])\n",
        "bash -c, pgrep": "import subprocess\nsubprocess.run(['sh', '-c', 'pgrep -x Civ4BeyondSword'])\n",
        "python entry": "import subprocess, sys\nsubprocess.run([sys.executable, 'harness/civ4-test', 'attach'])\n",
        "env": "import subprocess\nsubprocess.Popen(['env', 'X=1', 'civ4-test', 'status'])\n",
        "os.system": "import os\nos.system('civ4-test profile restore --run-dir x')\n",
        "os.execv": "import os\nos.execv('/bin/sh', ['sh', '-c', 'ps aux'])\n",
        "spike.py": "import subprocess\nsubprocess.run(['python3', 'harness/spike.py', 'status'])\n",
        "keyword args": "import subprocess\nsubprocess.Popen(args=['civ4-test', 'status'])\n",
        "proc listing": "import pathlib\nlist(pathlib.Path('/proc').iterdir())\n",
        "proc listing, slash": "import os\nos.listdir('/proc/')\n",
        "default detector": "import game_process\ngame_process.game_running()\n",
        "default detector, alias": "import game_process as GP\nGP.game_state()\n",
        "proc assigned": "PROC = '/proc'\n",
    }
    for name, source in planted.items():
        assert violations(source), f"the scan missed a planted read: {name}"
    for clean in ("import pathlib\npathlib.Path('/proc/self/status').read_text()\n",
                  "import game_process as GP\nGP.game_state(root)\n",
                  "import subprocess\nsubprocess.run(['civ4-test', '--help'])\nsubprocess.run(['bash', '-c', 'civ4-test spike mapdiff a b'])\n",
                  "x = ['pgrep', 'ps']\nbanned = ('pkill', 'kill')\nimport pathlib\npathlib.Path('/proc', '1', 'stat')\nf'/proc/{1}/stat'\n"):
        assert not violations(clean), clean


def test_no_test_source_reads_the_real_process_table():
    scanned = 0
    bad: dict[str, list[str]] = {}
    for path in sorted(HERE.rglob("*.py")):
        if path.name in NOT_SCANNED or path.name in ALLOW or "__pycache__" in path.parts:
            continue
        scanned += 1
        found = violations(path.read_text(encoding="utf-8"))
        if found:
            bad[path.relative_to(HERE).as_posix()] = found
    assert scanned > 40, f"the scan found only {scanned} sources: it is not looking where the tests are"
    assert not bad, f"tests that read the real process table: {bad}"


def test_the_allow_list_holds_only_opt_in_tests_that_skip_by_default():
    # Nothing is allowed today. An entry must name a file that exists, and carry a reason that says it is opt-in and skips by default.
    for name, why in ALLOW.items():
        assert (HERE / name).is_file() and "opt-in" in why and "skips by default" in why, name


def test_a_test_that_runs_a_sibling_script_reading_the_real_table_skips_unless_a_person_opts_in():
    for name, variable in OPT_IN.items():
        text = (HERE / name).read_text(encoding="utf-8")
        assert "OPT_IN_REAL_DEBUG_TOOLS" in text and "pytest.skip" in text, name
        assert variable == "CIV4_HARNESS_REAL_DEBUG_TOOLS" == __import__("fake_proc").OPT_IN_REAL_DEBUG_TOOLS


def test_a_real_debug_tools_script_is_refused_as_a_subprocess_unless_opted_in(tmp_path, monkeypatch):
    checkout = tmp_path / "dbg"
    (checkout / "tools").mkdir(parents=True)
    script = checkout / "tools" / "agentrepl_switch.py"
    script.write_text("pass\n")
    fake = tmp_path / "fake" / "tools" / "agentrepl_switch.py"
    fake.parent.mkdir(parents=True)
    fake.write_text("pass\n")
    monkeypatch.setitem(support.ORIGINAL_ENV, "CIV4DBG_REPO", str(checkout))
    assert reads_the_table([sys.executable, "-I", str(script), "status"]) and not reads_the_table([sys.executable, "-I", str(fake), "status"])
    monkeypatch.setenv("CIV4_HARNESS_REAL_DEBUG_TOOLS", "1")
    assert not reads_the_table([sys.executable, "-I", str(script), "status"])


def test_the_game_check_has_one_seam_and_the_real_tool_cannot_reach_it():
    named = {p.relative_to(ROOT / "harness").as_posix() for p in (ROOT / "harness").rglob("*.py") if "PROC_ROOT" in p.read_text(encoding="utf-8")}
    assert named == {"common.py", "hung_quit.py"}, named        # hung_quit reads the ONE table (common.PROC_ROOT); it never names or sets another
    hq = (ROOT / "harness" / "hung_quit.py").read_text(encoding="utf-8")
    assert re.findall(r"[\w.]*PROC_ROOT", hq) and set(re.findall(r"[\w.]*PROC_ROOT", hq)) == {"common.PROC_ROOT"}
    assert not re.search(r"PROC_ROOT\s*=", hq)
    text = (ROOT / "harness" / "common.py").read_text(encoding="utf-8")
    assert len(re.findall(r"^PROC_ROOT\s*=", text, re.M)) == 1
    # no way to set it from the environment, a flag or a file: nothing in harness/ reads a variable or option naming a process table
    for path in (ROOT / "harness").rglob("*.py"):
        body = path.read_text(encoding="utf-8")
        assert not re.search(r"environ[^\n]*PROC|PROC[^\n]*environ|--proc-root|--fake-proc|CIV4[A-Z0-9_]*PROC", body), path.name


def test_nothing_in_harness_passes_a_root_to_the_game_check():
    for path in (ROOT / "harness").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", "")) in DETECTOR_CALLS:
                if isinstance(node.func, ast.Attribute) and getattr(node.func.value, "id", "") == "_gp":
                    assert path.name == "common.py"        # the one wrapper that hands PROC_ROOT to the vendored detector
                    continue
                assert not node.args and not node.keywords, f"{path.name}:{node.lineno} passes an argument to the game check"
    import inspect
    assert not inspect.signature(common.game_state).parameters and not inspect.signature(common.game_running).parameters


def test_the_default_seam_is_the_real_proc_and_the_suite_points_it_elsewhere(fake_proc):
    assert common.PROC_ROOT == fake_proc.root and fake_proc.root != pathlib.Path("/proc")
    assert common.game_state().state == common.STATE_ABSENT and not common.game_running()


def test_the_vendored_detector_refuses_the_real_proc_during_a_test():
    with refused("real process table"):
        game_process.game_state()
    with refused("real process table"):
        game_process.game_running(pathlib.Path("/proc"))


def test_listing_the_real_proc_fails_the_test_however_it_is_spelled(tmp_path, monkeypatch):
    link = tmp_path / "p"
    link.symlink_to("/proc")
    listers = [lambda: list(pathlib.Path("/proc").iterdir()), lambda: os.listdir("/proc"), lambda: list(os.scandir("/proc/")),
               lambda: list(pathlib.Path("/proc").glob("[0-9]*")), lambda: os.listdir(link), lambda: os.listdir(b"/proc"),
               lambda: list(os.walk("/proc"))]
    for lister in listers:
        with refused("real /proc"):
            lister()
    fd = os.open("/proc", os.O_RDONLY)
    try:
        with refused("real /proc"):
            os.listdir(fd)
        monkeypatch.chdir("/proc")
        for lister in (lambda: os.listdir("."), lambda: os.listdir(), lambda: list(os.scandir()), lambda: os.listdir("self/..")):
            with refused("real /proc"):
                lister()
    finally:
        os.close(fd)
    monkeypatch.chdir(tmp_path)
    assert os.listdir(tmp_path) == ["p"] and pathlib.Path("/proc/self/status").read_text()   # one pid's own files, and other folders, are fine


def test_the_fake_table_has_the_four_states(fake_proc):
    fake_proc.running(2 ** 22 + 5)
    st = common.game_state()
    assert st.state == common.STATE_RUNNING and st.pids == (2 ** 22 + 5,)
    fake_proc.absent()
    assert common.game_state().state == common.STATE_ABSENT
    fake_proc.lingering()
    assert common.game_state().state == common.STATE_LINGERING and common.game_running()
    fake_proc.unreadable()
    st = common.game_state()
    assert st.state == common.STATE_RUNNING and st.pids == () and common.game_running()      # fails closed


def test_the_fake_table_of_a_quiet_machine_is_absent_not_unreadable(tmp_path):
    assert game_process.game_state(FakeProcTable(tmp_path / "p").root).state == common.STATE_ABSENT


@pytest.mark.parametrize("argv, reads", [
    (["civ4-test", "status"], True),
    (["x/civ4-test", "attach", "--exe", "e"], True),
    (["civ4-test", "profile", "restore", "--run-dir", "w"], True),
    (["civ4-test", "spike", "status"], True),
    (["civ4-test", "spike", "uninstall", "--dry-run"], True),
    (["civ4-test", "profile", "apply", "--run-dir", "w"], True),
    (["civ4-test", "repl", "install"], True),
    (["civ4-test", "spike", "mapdump", "--out", "x"], True),
    (["civ4-test", "spike", "quick-slot", "backup"], True),
    (["civ4-test", "session", "latitude"], True),
    (["civ4-test", "repl", "status"], True),
    (["civ4-test", "launch-hold", "--run-dir", "x"], True),
    (["bash", "-c", "civ4-test status"], True),
    (["sh", "-c", "cd x && civ4-test attach"], True),
    (["bash", "-c", "echo hi; civ4-test spike status | cat"], True),
    (["env", "X=1", "civ4-test", "profile", "status"], True),
    ([sys.executable, "-I", "harness/civ4-test", "status"], True),
    ([sys.executable, "-I", "harness/spike.py", "status"], True),
    ([sys.executable, "harness/launch_hold.py", "--run-dir", "x"], True),
    # spike.py run directly is default-deny: its own verbs beyond the dispatcher's spike list (attach, repl) and any unknown verb read
    ([sys.executable, "harness/spike.py", "attach"], True),
    ([sys.executable, "harness/spike.py", "recover", "--work-dir", "x"], True),
    ([sys.executable, "harness/spike.py", "repl", "status"], True),
    ([sys.executable, "harness/spike.py", "nope"], True),
    ([sys.executable, "harness/spike.py", "mapdiff", "a", "b"], False),
    ([sys.executable, "harness/spike.py", "attach", "--help"], False),
    ([sys.executable, "harness/spike.py"], False),
    # every harness script run directly reads, but the offline ones and --help
    ([sys.executable, "harness/profile_run.py", "status", "--run-dir", "w"], True),
    ([sys.executable, "harness/save_runs.py", "make-save"], True),
    ([sys.executable, "-I", "harness/fix001/session_driver.py", "--phase", "C"], True),
    ([sys.executable, "harness/profile_run.py", "--help"], False),
    ([sys.executable, "harness/compare_captures.py", "a", "b"], False),
    # a tool named inside code the shell leaves whole cannot be classified: it reads
    ([sys.executable, "-c", 'import subprocess; subprocess.run(["civ4-test", "status"])'], True),
    ([sys.executable, "-c", "import os; os.system('civ4-test status')"], True),
    ([sys.executable, "-c", "import subprocess; subprocess.run(['/x/civ4ml-manager', 'status'])"], True),
    ([sys.executable, "-c", "import subprocess; subprocess.run(['python3', 'harness/spike.py', 'attach'])"], True),
    ([sys.executable, "-c", "import subprocess; subprocess.run(['pgrep', 'x'])"], True),
    ([sys.executable, "-c", "print('civ4-test-synthetic')"], False),
    ("civ4-test status", True),
    ("env civ4-test attach --dry-run", True),
    (["pgrep", "-x", "Civ4BeyondSword"], True),
    (["/usr/bin/ps", "aux"], True),
    (["bash", "-c", "pgrep -f x"], True),
    (["civ4-test", "help"], False),
    (["civ4-test", "attach", "--help"], False),
    (["bash", "-c", "civ4-test spike mapdiff a b"], False),
    (["civ4-test", "spike", "mapdiff", "a", "b"], False),
    (["civ4-test", "spike", "row-compare", "a", "b"], False),
    (["civ4-test", "nope"], False),
    (["civ4-test", "spike"], False),
    (["civ4-test", "spike", "nope"], False),
    (["civ4-test", "repl"], False),
    (["civ4-test", "session", "nope"], False),
    (["civ4-test"], False),
    ([sys.executable, "-I", "-c", "pass"], False),
])
def test_which_commands_read_the_table(argv, reads):
    assert reads_the_table(argv) is reads


def test_a_refusal_the_code_under_test_swallows_is_still_recorded_for_teardown():
    """Code with a broad ``except`` turns the hook's AssertionError into a quiet fallback; the record survives and the fixture fails the test."""
    before = len(fake_proc_module.VIOLATIONS)
    try:
        os.listdir("/proc")
    except Exception:                       # what careless code under test would do
        pass
    try:
        subprocess.run([sys.executable, "-I", str(ROOT / "harness" / "spike.py"), "attach"], capture_output=True)
    except BaseException:
        pass
    recorded = fake_proc_module.VIOLATIONS[before:]
    assert len(recorded) == 2 and "real /proc" in recorded[0] and "real process table" in recorded[1]
    del fake_proc_module.VIOLATIONS[before:]  # consumed here, so this test itself passes


def test_a_test_cannot_start_a_process_that_reads_the_table_however_it_is_spelled():
    tool = str(ROOT / "harness" / "civ4-test")
    attempts = [
        lambda: subprocess.run([tool, "status"], capture_output=True),
        lambda: subprocess.Popen([tool, "attach"]),
        lambda: subprocess.run(["bash", "-c", f"{tool} status"], capture_output=True),
        lambda: subprocess.run(f"{tool} profile restore --run-dir x", shell=True, capture_output=True),
        lambda: subprocess.run(["env", tool, "status"], capture_output=True),
        lambda: subprocess.run([sys.executable, "-I", str(ROOT / "harness" / "spike.py"), "status"], capture_output=True),
        lambda: subprocess.run(args=["pgrep", "-x", "Civ4BeyondSword"], capture_output=True),
        lambda: os.system(f"{tool} status"),
        lambda: os.execv("/bin/sh", ["sh", "-c", f"{tool} status"]),
        lambda: os.posix_spawn("/bin/sh", ["sh", "-c", "ps aux"], os.environ),
    ]
    for attempt in attempts:
        with refused("real process table"):
            attempt()
    done = subprocess.run([tool, "attach", "--help"], capture_output=True, text=True)
    assert done.returncode == 0 and "attach" in (done.stdout + done.stderr)
    assert subprocess.run(["bash", "-c", f"{tool} help > /dev/null"]).returncode == 0


def _dispatcher_case_labels() -> tuple[set[str], dict[str, set[str]]]:
    """The case labels of ``harness/civ4-test``: the top-level words, and per top-level word the words of its nested ``case "$1" in``.
    Read by indentation (the dispatcher's layout: top labels at four spaces, nested labels at twelve)."""
    text = (ROOT / "harness" / "civ4-test").read_text(encoding="utf-8")
    body = text.split('case "$command" in', 1)[1]
    top_re = re.compile(r"^ {4}([a-z][a-z0-9-]*(?: \| [-a-z][-a-z0-9]*)*)\)")
    sub_re = re.compile(r"^ {12}([a-z][a-z0-9-]*(?: \| [a-z][a-z0-9-]*)*)\)")
    top: set[str] = set()
    nested: dict[str, set[str]] = {}
    current: list[str] = []
    for line in body.splitlines():
        m = top_re.match(line)
        if m:
            current = [w for w in m.group(1).split(" | ") if w not in ("help", "-h", "--help")]
            top.update(current)
            continue
        m = sub_re.match(line)
        if m and current:
            for word in current:
                nested.setdefault(word, set()).update(m.group(1).split(" | "))
    return top, nested


def test_the_guard_lists_are_the_dispatchers_case_labels():
    """The guard is default-ALLOW for a top-level word it does not know (the dispatcher's own usage error), so a verb added to
    ``harness/civ4-test`` and not to the ``_KNOWN_*`` sets would run its game check on the host's table unseen. The lists equal the labels."""
    from fake_proc import (_KNOWN_AUTO, _KNOWN_CENSUS, _KNOWN_FIX001, _KNOWN_PROFILE, _KNOWN_REPL, _KNOWN_REPLAY, _KNOWN_SESSION, _KNOWN_SPIKE,
                           _KNOWN_TOP)

    top, nested = _dispatcher_case_labels()
    assert top == _KNOWN_TOP, f"top-level verbs: dispatcher {sorted(top)}, guard {sorted(_KNOWN_TOP)}"
    assert nested.get("spike") == _KNOWN_SPIKE
    assert nested.get("session") == _KNOWN_SESSION
    assert nested.get("repl") == _KNOWN_REPL
    assert nested.get("profile") == _KNOWN_PROFILE
    assert nested.get("fix001") == _KNOWN_FIX001
    assert nested.get("auto") == _KNOWN_AUTO
    assert nested.get("map-census") == _KNOWN_CENSUS
    assert nested.get("replay") == _KNOWN_REPLAY
    assert set(nested) == {"spike", "session", "repl", "profile", "fix001", "auto", "map-census", "replay"}, "a verb with a nested case that the guard does not list"


@pytest.mark.parametrize("argv", [["xwininfo", "-root", "-tree"], ["/usr/bin/loginctl", "show-session", "-p", "LockedHint"], ["env", "xdotool", "getactivewindow"],
                                  ["xwd", "-root"], ["import", "-window", "root", "x.png"]])
def test_a_display_tool_is_refused_whatever_the_environment_holds(argv, monkeypatch):
    """A test never reaches the real screen, session or game window (the device-reset test once did, through `Env.check_display`, whenever DISPLAY
    and the game's window were up): starting a display client fails the test, DISPLAY set or not. Code under test that needs one runs on a fake seam."""
    monkeypatch.setenv("DISPLAY", ":1")
    with refused("display tool"):
        subprocess.run(argv, capture_output=True, text=True)

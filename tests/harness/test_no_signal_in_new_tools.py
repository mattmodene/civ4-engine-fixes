"""Only `harness/hung_quit.py` may signal a process (CEF-005 item 15, the hung-quit escalation; games/Civ4/AGENTS.md "Running-game safety").

Two scans of every other source under `harness/` (each `.py`, the probe scripts, and the `civ4-test` dispatcher):

* an AST scan (`ast_findings`, standard-library `ast`) of every Python source, which does not care how a name was spelled or imported: any
  `os`/`signal` kill-family call (`kill`, `killpg`, `pthread_kill`, `raise_signal`, `pidfd_send_signal`, `_exit`, `abort`), a `from os import kill
  as k` (the import itself is the finding), `Popen.send_signal/terminate/kill`, any `SIG*` name beyond SIGINT, SIGTERM and SIGHUP, `getattr`/`vars`/
  `__dict__` on the `os`/`signal` modules (also under an alias), `__import__`/`importlib.import_module`, `ctypes`, the signal seam
  `SEND` of `hung_quit` named anywhere else, and any string (a constant, an f-string's text, a folded `"ki" + "ll"`) whose shell command words
  start `kill`, `pkill`, `killall`, `xkill` or `taskkill` (also after `;`, `&&`, `|`, `sudo`, `xargs`, `sh -c '...'` and the like). Docstrings are
  not read as commands.
* the older line regex (`NEEDLES`), a second line of defence over every file and the only scan of the bash dispatcher and of a probe script that
  Python 3 cannot parse (the game's Python 2.4 scripts).

The scan covers the whole harness tree, so a signal call added to ANY other module fails here, and `hung_quit.py` itself is held to exactly one
signal call (`signal.pidfd_send_signal(`) by `test_hung_quit.py`. The harness's own signal HANDLERS (`launch_hold`, `save_runs`: SIGINT, SIGTERM,
SIGHUP caught for the driver's own process) are not sends and are allowed. Planted positive controls (fixtures, never real modules) cover each
spelling; negative controls cover what must stay allowed.
"""

from __future__ import annotations

import ast
import re
import shlex

import pytest
from support import ROOT

HARNESS = ROOT / "harness"
ALLOWED = {"harness/hung_quit.py"}                   # the one module that may signal
SKIP_DIRS = {"__pycache__"}

NEEDLES = [r"\bos\.kill\b", r"\bkillpg\b", r"\bsignal\.SIG(?!INT\b|TERM\b|HUP\b)", r"\.send_signal\(", r"\.terminate\(", r"\.kill\(",
           r"\bsignal\.raise_signal\b", r"\bpthread_kill\b", r"\bpidfd_send_signal\b",
           r"\bpkill\b", r"\bkillall\b", r"TerminateProcess", r"\bos\._exit\b", r"\bsubprocess\b.*\bkill\b", r"\bxdotool\b.*\bkey\b",
           r"""["']kill["']""", r"\bkill\s+-\w+", r"\bkill\s+\$"]

# ---- the AST scan's vocabulary
SIGNAL_MODULES = {"os", "signal", "posix", "_signal"}
KILL_NAMES = {"kill", "killpg", "pthread_kill", "raise_signal", "pidfd_send_signal", "_exit", "abort"}       # a call of these, however imported
KILL_ATTRS = KILL_NAMES | {"send_signal", "terminate", "TerminateProcess", "SEND"}                          # these as an attribute of anything
ALLOWED_SIGNALS = {"SIGINT", "SIGTERM", "SIGHUP"}
KILL_COMMANDS = {"kill", "pkill", "killall", "killall5", "xkill", "taskkill", "taskkill.exe"}
WRAPPERS = {"sudo", "doas", "env", "xargs", "nohup", "exec", "timeout", "command", "time", "nice", "ionice", "setsid", "stdbuf", "busybox", "eval"}
SHELL_CONTROL = {";", "&&", "||", "|", "&", "|&", "(", ")", "`"}
DYNAMIC_BUILTINS = {"__import__"}
DYNAMIC_MODULES = {"os", "signal", "posix", "_signal", "subprocess"}


def _is_dangerous_signal_name(name: str) -> bool:
    return name.startswith("SIG") and not name.startswith("SIG_") and name.isupper() and name not in ALLOWED_SIGNALS


def _fold(node: ast.AST) -> str | None:
    """The text of a string expression made of constants only (``"ki" + "ll"``, an f-string with its fields left out), else None."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _fold(node.left), _fold(node.right)
        return left + right if left is not None and right is not None else None
    if isinstance(node, ast.JoinedStr):
        return "".join(v.value if isinstance(v, ast.Constant) and isinstance(v.value, str) else "\0" for v in node.values)
    return None


def _command_words(text: str) -> list[list[str]]:
    """The command (word list) starting each simple command of a shell string; a quoted word that holds a space is itself read as a command."""
    try:
        toks = list(shlex.shlex(text.replace("\n", ";"), posix=True, punctuation_chars=True))
    except ValueError:
        toks = text.split()
    out: list[list[str]] = []
    cur: list[str] = []
    for tok in toks:
        if tok in SHELL_CONTROL:
            out.append(cur)
            cur = []
        else:
            cur.append(tok)
    out.append(cur)
    return out


def _kills(text: str, depth: int = 0) -> bool:
    """Whether a string, run as a shell command, would start a kill-family command (first word, or after a wrapper such as sudo or xargs)."""
    if depth > 3:
        return False
    for words in _command_words(text):
        i = 0
        while i < len(words) and (words[i].rsplit("/", 1)[-1] in WRAPPERS or "=" in words[i] or (i > 0 and words[i].startswith("-"))):
            i += 1
        if i < len(words) and words[i].rsplit("/", 1)[-1] in KILL_COMMANDS:
            return True
        if any(re.search(r"\s", w) and _kills(w, depth + 1) for w in words):          # sh -c 'kill 1': the quoted body is a command
            return True
    return False


def ast_findings(src: str) -> list[tuple[int, str]]:
    """(line, what) for every way the source could signal a process, however it spelled it. Raises SyntaxError for a source Python 3 cannot parse."""
    tree = ast.parse(src)
    findings: list[tuple[int, str]] = []
    modules = set(DYNAMIC_MODULES)          # the names bound to os, signal, posix or subprocess (an alias included)
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            modules |= {a.asname for a in n.names if a.asname and a.name.split(".")[0] in DYNAMIC_MODULES}
    doc_nodes = {id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant)}

    def add(node: ast.AST, what: str) -> None:
        findings.append((getattr(node, "lineno", 0), what))

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name.split(".")[0] in {"ctypes", "_ctypes"}:
                    add(node, f"import {a.name}")
        elif isinstance(node, ast.ImportFrom):
            mod = (node.module or "").split(".")[0]
            if mod in {"ctypes", "_ctypes"}:
                add(node, f"from {mod} import ...")
            if mod in SIGNAL_MODULES:
                for a in node.names:
                    if a.name == "*" or a.name in KILL_NAMES or _is_dangerous_signal_name(a.name):
                        add(node, f"from {mod} import {a.name}")
            for a in node.names:
                if a.name in {"SEND", "send_signal", "pidfd_send_signal"}:
                    add(node, f"from {mod} import {a.name}")
        elif isinstance(node, ast.Attribute):
            if node.attr in KILL_ATTRS:
                add(node, f".{node.attr}")
            elif _is_dangerous_signal_name(node.attr):
                add(node, f".{node.attr}")
            elif node.attr in {"import_module", "__import__"}:
                add(node, f".{node.attr}")
            elif node.attr == "__dict__" and isinstance(node.value, ast.Name) and node.value.id in modules:
                add(node, f"{node.value.id}.__dict__")
        elif isinstance(node, ast.Name):
            if _is_dangerous_signal_name(node.id) and isinstance(node.ctx, ast.Load):
                add(node, node.id)
            elif node.id in {"SEND", "TerminateProcess"}:
                add(node, node.id)
        elif isinstance(node, ast.Call):
            f = node.func
            if isinstance(f, ast.Name) and f.id in KILL_NAMES:
                add(node, f"{f.id}(...)")
            if isinstance(f, ast.Name) and f.id in DYNAMIC_BUILTINS:
                add(node, f"{f.id}(...)")
            first = node.args[0] if node.args else None
            on_module = isinstance(first, ast.Name) and first.id in modules
            if isinstance(f, ast.Name) and f.id in {"getattr", "vars"}:
                name = _fold(node.args[1]) if f.id == "getattr" and len(node.args) > 1 else None
                # dynamic access to the signal functions is banned: any getattr/vars on os, signal, posix or subprocess (a name is never trusted
                # there), or a literal kill-family name on anything. (getattr on an unknown object with a variable name is not decidable by a scan.)
                constant = name is not None and name.isupper() and not _is_dangerous_signal_name(name)   # getattr(os, "O_NOFOLLOW", 0)
                if (on_module and not constant) or (name is not None and (name in KILL_ATTRS or name in KILL_NAMES)):
                    add(node, f"{f.id}(...)")
        elif isinstance(node, ast.Subscript):
            key = _fold(node.slice) if not isinstance(node.slice, ast.Slice) else None
            if key is not None and (key in KILL_ATTRS or key in KILL_NAMES):
                add(node, f"[{key!r}]")
        if isinstance(node, (ast.Constant, ast.JoinedStr, ast.BinOp)) and id(node) not in doc_nodes:
            text = _fold(node)
            if text is not None and _kills(text):
                add(node, f"a shell command string {text[:40]!r}")
    return findings


def sources() -> list[str]:
    out = []
    for path in sorted(HARNESS.rglob("*")):
        if not path.is_file() or any(part in SKIP_DIRS for part in path.relative_to(HARNESS).parts):
            continue
        if path.suffix == ".py" or path.name == "civ4-test":
            out.append(path.relative_to(ROOT).as_posix())
    return out


def found_in(text: str) -> list[tuple[str, str]]:
    return [(n, line.strip()) for n in NEEDLES for line in text.splitlines() if re.search(n, line)]


def scan_source(rel: str, text: str) -> list:
    """Every finding of both scans. A Python source that Python 3 cannot parse (the game's own Python 2.4 scripts) has the regex scan only."""
    out: list = list(found_in(text))
    if rel.endswith(".py"):
        try:
            out += ast_findings(text)
        except SyntaxError:
            pass
    return out


def test_the_scan_covers_the_whole_harness_tree_and_the_allowed_module_exists():
    srcs = sources()
    assert "harness/hung_quit.py" in srcs and "harness/new_game.py" in srcs and "harness/guided/lifecycle.py" in srcs
    assert "harness/civ4-test" in srcs and "harness/fix001/provoke.py" in srcs and len(srcs) > 40
    assert ALLOWED <= set(srcs)


@pytest.mark.parametrize("rel", [s for s in sources() if s not in ALLOWED])
def test_no_other_module_holds_a_signal_or_kill(rel):
    assert scan_source(rel, (ROOT / rel).read_text()) == [], rel


def test_the_ast_scan_parses_every_python_source_except_the_games_own_python_24_scripts():
    """The AST scan is not silently skipped: only a source Python 3 cannot parse falls back to the regex, and none but the probe scripts does."""
    unparsed = []
    for rel in sources():
        if rel.endswith(".py"):
            try:
                ast.parse((ROOT / rel).read_text())
            except SyntaxError:
                unparsed.append(rel)
    assert all(r.startswith("harness/probe/") for r in unparsed), unparsed


def test_the_one_allowed_module_does_signal():
    """The scans are not blind to the real thing: both find the escalation's own pidfd call in `hung_quit.py`."""
    text = (ROOT / "harness/hung_quit.py").read_text()
    assert any(n == r"\bpidfd_send_signal\b" for n, _l in found_in(text))
    assert any(what == ".pidfd_send_signal" for _l, what in ast_findings(text))


def test_new_game_handles_signals_only_through_save_runs_own_handlers():
    """The SIGINT and SIGTERM names may appear only as the handlers save_runs installs for the harness's own process (an interrupted run
    restores the ini and removes what it placed); new_game.py itself installs none and sends none, and ends the game only through
    `hung_quit.quit_game`."""
    text = (ROOT / "harness/new_game.py").read_text()
    assert "import signal" not in text and "signal.signal(" not in text
    assert "sr.install_signal_handlers()" in text and "sr.cleanup_signal_handlers(" in text
    assert "HQ.quit_game(" in text


def test_the_lifecycle_ends_the_game_only_through_hung_quit():
    text = (ROOT / "harness/guided/lifecycle.py").read_text()
    assert "hq.quit_game(" in text and not re.search(r"import signal\b", text)   # signal_hold, which only installs handlers, is not it


# ---------------------------------------------------------------------------------------------------- the planted controls (fixtures only)

PLANTED = {
    "os.kill": "import os\nos.kill(1, 9)",
    "os.kill under an alias": "import os as o\no.kill(1, 9)",
    "from os import kill": "from os import kill\nkill(1, 9)",
    "from os import kill as k": "from os import kill as k\nk(1, 9)",
    "from os import killpg": "from os import killpg",
    "from os import *": "from os import *",
    "os.killpg": "import os\nos.killpg(1, 15)",
    "from signal import SIGKILL": "from signal import SIGKILL",
    "from signal import SIGUSR1 as U": "from signal import SIGUSR1 as U",
    "signal.SIGKILL": "import signal\nx = signal.SIGKILL",
    "bare SIGKILL name": "from signal import *\nx = SIGKILL",
    "from signal import pthread_kill": "from signal import pthread_kill",
    "signal.pthread_kill": "import signal\nsignal.pthread_kill(t, 9)",
    "signal.raise_signal": "import signal\nsignal.raise_signal(9)",
    "os.pidfd_send_signal": "import os\nos.pidfd_send_signal(fd, 9)",
    "signal.pidfd_send_signal": "import signal\nsignal.pidfd_send_signal(fd, 9)",
    "from signal import pidfd_send_signal as p": "from signal import pidfd_send_signal as p\np(fd, 9)",
    "os._exit": "import os\nos._exit(1)",
    "os.abort": "import os\nos.abort()",
    "Popen.send_signal": "import subprocess\np = subprocess.Popen(['x'])\np.send_signal(9)",
    "Popen.terminate": "import subprocess\np = subprocess.Popen(['x'])\np.terminate()",
    "Popen.kill": "import subprocess\np = subprocess.Popen(['x'])\np.kill()",
    "getattr(os, literal)": "import os\ngetattr(os, 'kill')(1, 9)",
    "getattr(os, folded name)": "import os\ngetattr(os, 'ki' + 'll')(1, 9)",
    "getattr(os, variable name)": "import os\ndef f(n):\n    return getattr(os, n)(1, 9)",
    "getattr(aliased os, variable name)": "import os as o\ndef f(n):\n    return getattr(o, n)(1, 9)",
    "getattr(os, upper-case name that is a signal)": "import os\ngetattr(os, 'SIGKILL')",
    "vars(aliased signal)": "import signal as s\nvars(s)['k' + 'ill']",
    "getattr(x, literal kill)": "getattr(x, 'killpg')",
    "os.__dict__ lookup": "import os\nos.__dict__['kill'](1, 9)",
    "vars(os) lookup": "import os\nvars(os)['kill'](1, 9)",
    "dict key kill": "t = {}\nt['kill'](1, 9)",
    "__import__": "__import__('os').kill(1, 9)",
    "importlib.import_module": "import importlib\nimportlib.import_module('os')",
    "ctypes": "import ctypes\nctypes.CDLL(None)",
    "from ctypes import": "from ctypes import CDLL",
    "shell string kill": "import subprocess\nsubprocess.run('kill -9 12', shell=True)",
    "os.system pkill": "import os\nos.system('pkill Civ4')",
    "argv list kill": "import subprocess\nsubprocess.run(['kill', '-9', '1'])",
    "argv list pkill": "import subprocess\nsubprocess.run(['pkill', '-x', 'x'])",
    "argv list after sudo": "import subprocess\nsubprocess.run(['sudo', 'kill', '1'])",
    "killall after a semicolon": "import os\nos.system('ls; killall wine')",
    "kill after &&": "import os\nos.system('echo x && kill 1')",
    "kill in a pipe": "import os\nos.system('pgrep x | xargs kill')",
    "sudo kill": "import os\nos.system('sudo kill 1')",
    "sh -c with kill": "import os\nos.system(\"sh -c 'kill 1'\")",
    "f-string kill": "import os\nos.system(f'kill -9 {pid}')",
    "kill a folded string": "import os\nos.system('ki' + 'll 1')",
    "taskkill": "x = 'taskkill /F /PID 4'",
    "xkill": "x = ['xkill']",
    "SEND named elsewhere": "import hung_quit\nhung_quit.SEND(1, 9, 3)",
    "from hung_quit import SEND": "from hung_quit import SEND",
    "TerminateProcess": "k.TerminateProcess(h, 1)",
}

ALLOWED_SPELLINGS = {
    "handlers for the harness's own process": "import signal\nsignal.signal(signal.SIGHUP, h)\nsignal.signal(signal.SIGINT, h)\nsignal.signal(signal.SIGTERM, h)",
    "from signal import the allowed names": "from signal import SIGINT, SIGTERM, SIGHUP, signal",
    "signal.SIG_DFL": "import signal\nsignal.signal(signal.SIGINT, signal.SIG_DFL)",
    "prose about not killing": "x = 'never kill the game; wait for it'",
    "a docstring that starts with kill": "def f():\n    '''kill it by hand'''\n    return 1",
    "an unrelated os call": "import os\nos.getpid()\nos.path.exists('x')",
    "a word that holds kill": "x = ['status', '--kill-switch', 'skill levels', 'killed']",
    "a message": "print('the game is killed')",
    "a method named killer": "obj.killer()",
    "subprocess of the harness's own tools": "import subprocess\nsubprocess.run(['civ4-test', 'status'])",
    "getattr with a literal harmless name": "getattr(cfg, 'value')",
    "getattr on an unrelated object with a variable name": "def f(o, n):\n    return getattr(o, n)",
    "getattr(os, a flag constant)": "import os\nfd = os.open(p, getattr(os, 'O_NOFOLLOW', 0))",
    "vars of a namespace": "import argparse\nvars(argparse.Namespace())",
    "an f-string message": "x = f'run {rid} ended by the operator'",
}


@pytest.mark.parametrize("spelling", sorted(PLANTED))
def test_the_ast_scan_catches_each_planted_spelling(spelling):
    assert ast_findings(PLANTED[spelling]), spelling


@pytest.mark.parametrize("spelling", sorted(ALLOWED_SPELLINGS))
def test_the_ast_scan_allows_what_is_not_a_signal(spelling):
    assert ast_findings(ALLOWED_SPELLINGS[spelling]) == [], spelling


def test_the_scan_catches_a_planted_kill_by_the_line_regex_too():
    """The positive control of the second line: each needle matches a line it is meant to refuse."""
    planted = ["os.kill(pid, 9)", "os.killpg(g, 15)", "signal.SIGKILL", "signal.SIGUSR1", "proc.send_signal(x)", "proc.terminate()", "proc.kill()",
               "signal.raise_signal(2)", "signal.pthread_kill(t, 9)", "os.pidfd_send_signal(fd, 9)",
               "run(['pkill', 'Civ4'])", "killall wine", "TerminateProcess(h)", "os._exit(1)", "run(['kill', '-9', pid])", "kill -TERM $pid"]
    for line in planted:
        assert any(re.search(n, line) for n in NEEDLES), line
    for line in ["signal.signal(signal.SIGHUP, stop)", "signal.SIGINT", "signal.SIGTERM", "never signals the game"]:
        assert not any(re.search(n, line) for n in NEEDLES), line


def test_a_planted_module_in_a_scratch_tree_fails_the_per_file_scan():
    """The per-file test's own machinery, on a planted source: `scan_source` reports it, and a clean source reports nothing."""
    assert scan_source("harness/x.py", "from os import kill as k\nk(1, 9)\n")
    assert scan_source("harness/x.py", "import os\nx = os.getpid()\n") == []
    assert scan_source("harness/probe/p.py", "print 'kill -9 1'") == [("\\bkill\\s+-\\w+", "print 'kill -9 1'")]   # a Python 2 file: the regex scan only

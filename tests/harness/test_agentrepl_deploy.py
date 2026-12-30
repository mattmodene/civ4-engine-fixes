"""`civ4-test repl install` deploys AgentRepl, and `status` checks it for currency (CEF-005 item 29; CDT-002; CEF-007).

AgentRepl is civ4-debug-tools' artefact, deployed by its own installer: `repl install` runs `agentrepl_install.py install --mod-dir
<mod>` (with `--dry-run` under the harness's own); a failure prints the installer's output verbatim and exits 12. The install of the
loader and the modules is civ4ml-manager's now (a profile run), so nothing else runs the installer. `status` prints `AgentRepl:
current|stale|too-old|missing|unknown`, judged by CONTENT (the protocol version stays "4" when an entry point is added): `missing` and
`too-old` from the installed file alone, `stale` and `current` from the `module current:` line of civ4-debug-tools' published
`agentrepl_switch.py status` output (none of its code is imported). Only `too-old` and `missing` are WARN lines, and neither changes an
exit code.

Each test runs twice: against a small fake of civ4-debug-tools (its installer and `status` stand-ins, so the harness's own logic always
runs) and, only when a person opts in (CIV4_HARNESS_REAL_DEBUG_TOOLS=1) and CIV4DBG_REPO names a checkout, against the REAL installer and
the real `status` (which reads the host's real process table, so `make check` never runs it). A fake mod; nothing launches and nothing is
installed anywhere real.
"""

from __future__ import annotations

import os
import pathlib
import textwrap

import pytest

import repl_client as s  # noqa: E402
import spike  # noqa: E402
from fake_proc import OPT_IN_REAL_DEBUG_TOOLS  # noqa: E402
from support import DEBUG_TOOLS  # noqa: E402

CURRENT = b"# AgentRepl, the installer's own source\nVERSION = '4'\ndef onMenuTick():\n    return 1\n"
STALE = b"# an AgentRepl of an earlier build\nVERSION = '4'\ndef onMenuTick():\n    return 0\n"
TOO_OLD = b"# AgentRepl before onMenuTick\nVERSION = '4'\ndef onGameUpdate():\n    return 0\n"
INIT_XML = b'<?xml version="1.0" encoding="UTF-8"?>\n<bug>\n\t<event type="gameUpdate" module="Other" function="tick"/>\n</bug>\n'

FAKE_SWITCH = '''\
import hashlib, pathlib, sys
args = sys.argv[1:]
mod = pathlib.Path(args[args.index("--mod-root") + 1])
installed = mod / "Assets/Python/BUG/AgentRepl.py"
source = pathlib.Path(__file__).resolve().parent.parent / "ingame/AgentRepl.py"
have = installed.read_bytes() if installed.is_file() else None
menu = "yes" if have is not None and b"\\ndef onMenuTick" in b"\\n" + have else "no"
if not source.is_file():
    current = "unknown"
elif have is None:
    current = "no"
else:
    current = "yes" if hashlib.sha256(have).digest() == hashlib.sha256(source.read_bytes()).digest() else "no"
print("mod dir:         " + str(mod))
print("ENABLE:          False")
print("module current: " + current)
print("menu entry: " + menu)
'''

FAKE_INSTALLER = textwrap.dedent('''\
    import pathlib, sys
    args = sys.argv[1:]
    mod = pathlib.Path(args[args.index("--mod-dir") + 1])
    dry = "--dry-run" in args
    here = pathlib.Path(__file__).resolve().parent.parent
    for p in [mod, *mod.parents]:
        if (p / ".git").exists():
            print(f"{mod} is inside a git work tree ({p}). Refusing")
            sys.exit(3)
    print(("would install" if dry else "installed") + " AgentRepl into " + str(mod))
    if not dry:
        (mod / "Assets/Python/BUG/AgentRepl.py").write_bytes((here / "ingame/AgentRepl.py").read_bytes())
        init = mod / "Assets/Config/init.xml"
        text = init.read_text()
        line = '<event type="gameUpdate" module="AgentRepl" function="onGameUpdate"/>'
        if line not in text:
            init.write_text(text.replace("</bug>", "\\t" + line + "\\n</bug>"))
        (mod / "UserSettings/AgentRepl").mkdir(parents=True, exist_ok=True)
''')


@pytest.fixture(params=["fake", "real"])
def dbg(request, tmp_path, monkeypatch) -> pathlib.Path:
    """The civ4-debug-tools checkout the harness is pointed at: a fake, or the real one (skipped when CIV4DBG_REPO is unset)."""
    monkeypatch.setenv("CIV4DBG_STATE_DIR", str(tmp_path / "dbg-state"))     # the real installer's backups go here, never to the user's state
    if request.param == "real" and os.environ.get(OPT_IN_REAL_DEBUG_TOOLS) != "1":
        # opt-in, skips by default: the real `agentrepl_switch.py status` reads the host's real process table, which the suite never does
        pytest.skip(f"the real civ4-debug-tools reads the real process table; opt in with {OPT_IN_REAL_DEBUG_TOOLS}=1 (a person's choice, not make check)")
    real = pathlib.Path(os.fspath(DEBUG_TOOLS)) if request.param == "real" else None    # skips when CIV4DBG_REPO is unset
    monkeypatch.delenv(s.config.ENV_DEBUG_TOOLS, raising=False)    # the harness is pointed at the checkout by `--debug-tools` only
    if real is not None:
        return real
    root = tmp_path / "fake-debug-tools"
    (root / "tools").mkdir(parents=True)
    (root / "ingame").mkdir()
    (root / "ingame" / "AgentRepl.py").write_bytes(CURRENT)
    (root / "tools" / "agentrepl_switch.py").write_text(FAKE_SWITCH)
    (root / "tools" / "agentrepl_install.py").write_text(FAKE_INSTALLER)
    return root


def make_mod(tmp_path: pathlib.Path, name: str = "mod") -> pathlib.Path:
    mod = tmp_path / name
    (mod / "Assets" / "Python" / "BUG").mkdir(parents=True)
    (mod / "Assets" / "Config").mkdir(parents=True)
    (mod / "Assets" / "Config" / "init.xml").write_bytes(INIT_XML)
    return mod


def source_bytes(dbg: pathlib.Path) -> bytes:
    return (dbg / "ingame" / "AgentRepl.py").read_bytes()




def agentrepl_py(mod: pathlib.Path) -> pathlib.Path:
    return mod / s.AGENTREPL_REL


def no_enable_files(root: pathlib.Path) -> bool:
    return not [p for p in root.rglob("*") if p.name in ("ENABLE", "ENABLE_WRITE")]


def repl_install(tmp_path, dbg, mod, *extra: str) -> int:
    return spike.main(["repl", "install", "--work-dir", str(tmp_path / "work"), "--mod-root", str(mod), "--debug-tools", str(dbg), *extra])


def status_out(tmp_path, dbg, mod, capsys) -> str:
    capsys.readouterr()
    rc = spike.main(["status", "--work-dir", str(tmp_path / "work"), "--mod-root", str(mod), "--debug-tools", str(dbg)])
    out = capsys.readouterr()
    assert rc == spike.EXIT_OK
    return out.out


# ------------------------------------------------------------------------------------------------ `repl install`

def test_repl_install_places_agentrepl_equal_to_the_source_adds_one_init_line_and_creates_no_switch(tmp_path, dbg, capsys):
    mod = make_mod(tmp_path)
    assert repl_install(tmp_path, dbg, mod) == s.EXIT_OK
    assert agentrepl_py(mod).read_bytes() == source_bytes(dbg)
    init = (mod / "Assets" / "Config" / "init.xml").read_text()
    assert init.count('module="AgentRepl"') == 1 and no_enable_files(mod)
    assert "agentrepl_install.py install --mod-dir" in capsys.readouterr().out


def test_a_second_repl_install_changes_nothing(tmp_path, dbg):
    mod = make_mod(tmp_path)
    assert repl_install(tmp_path, dbg, mod) == s.EXIT_OK
    before = {q: q.read_bytes() for q in mod.rglob("*") if q.is_file()}
    assert repl_install(tmp_path, dbg, mod) == s.EXIT_OK
    assert {q: q.read_bytes() for q in mod.rglob("*") if q.is_file()} == before


def test_dry_run_writes_nothing_and_prints_the_installers_plan(tmp_path, dbg, capsys):
    mod = make_mod(tmp_path)
    before = {q: q.read_bytes() for q in mod.rglob("*") if q.is_file()}
    assert repl_install(tmp_path, dbg, mod, "--dry-run") == s.EXIT_OK
    assert {q: q.read_bytes() for q in mod.rglob("*") if q.is_file()} == before
    out = capsys.readouterr().out
    assert "DRY RUN" in out and "--dry-run" in out


def test_status_reports_current_right_after_repl_install(tmp_path, dbg, capsys):
    mod = make_mod(tmp_path)
    assert repl_install(tmp_path, dbg, mod) == s.EXIT_OK
    out = status_out(tmp_path, dbg, mod, capsys)
    assert "AgentRepl: current" in out and "WARN: AgentRepl" not in out


@pytest.mark.parametrize("word, content, warns", [("stale", STALE, False), ("too-old", TOO_OLD, True), ("missing", None, True)])
def test_a_stale_an_old_and_a_missing_copy_are_each_named_without_changing_an_exit_code(tmp_path, dbg, capsys, word, content, warns):
    mod = make_mod(tmp_path)
    assert repl_install(tmp_path, dbg, mod) == s.EXIT_OK
    if content is None:
        agentrepl_py(mod).rename(tmp_path / "moved-away.py")
    else:
        agentrepl_py(mod).write_bytes(content)
    out = status_out(tmp_path, dbg, mod, capsys)
    assert f"AgentRepl: {word}\n" in out and ("WARN: " in out) == warns


def test_a_checkout_that_is_not_configured_reads_unknown(tmp_path, dbg, capsys):
    mod = make_mod(tmp_path)
    assert repl_install(tmp_path, dbg, mod) == s.EXIT_OK
    capsys.readouterr()
    rc = spike.main(["status", "--work-dir", str(tmp_path / "work"), "--mod-root", str(mod)])    # no --debug-tools, no variable, no local.ini
    assert rc == spike.EXIT_OK and "AgentRepl: unknown" in capsys.readouterr().out


def test_a_failing_installer_gives_exit_12_and_prints_its_output_verbatim(tmp_path, dbg, capsys):
    mod = make_mod(tmp_path)
    (mod / ".git").mkdir()                                       # both the fake and the real installer refuse a mod inside a git work tree
    assert repl_install(tmp_path, dbg, mod) == s.EXIT_REPL == 12
    err = capsys.readouterr().err
    assert "the AgentRepl installer failed" in err and "git" in err and not agentrepl_py(mod).exists()


def test_an_unconfigured_checkout_or_a_missing_installer_is_exit_12(tmp_path, dbg, capsys, monkeypatch):
    mod = make_mod(tmp_path)
    monkeypatch.delenv(s.config.ENV_DEBUG_TOOLS, raising=False)
    monkeypatch.setattr(s.config, "debug_tools", lambda given=None: None)
    assert spike.main(["repl", "install", "--work-dir", str(tmp_path / "work"), "--mod-root", str(mod)]) == s.EXIT_REPL
    assert "AgentRepl not ready" in capsys.readouterr().err
    monkeypatch.undo()
    assert repl_install(tmp_path, tmp_path / "no-such-checkout", mod) == s.EXIT_REPL
    assert not agentrepl_py(mod).exists()


def test_a_running_game_stops_repl_install_before_the_installer(tmp_path, dbg, capsys, monkeypatch):
    mod = make_mod(tmp_path)
    monkeypatch.setattr(s, "game_running", lambda: True)
    monkeypatch.setattr(s.subprocess, "run", lambda *a, **k: pytest.fail("the installer ran under a running game"))
    assert repl_install(tmp_path, dbg, mod) == s.EXIT_RUNNING
    assert "game is running" in capsys.readouterr().err and not agentrepl_py(mod).exists()


def test_the_installer_is_never_given_a_way_to_create_the_switches(tmp_path, dbg, monkeypatch):
    seen = []
    real = s.subprocess.run

    def spy(argv, *a, **k):
        seen.append(list(argv))
        return real(argv, *a, **k)

    monkeypatch.setattr(s.subprocess, "run", spy)
    assert repl_install(tmp_path, dbg, make_mod(tmp_path)) == s.EXIT_OK
    calls = [c for c in seen if any("agentrepl_install.py" in x for x in c)]
    assert calls and all(not any(x in c for x in ("--enable", "--write", "on")) for c in calls)


# ------------------------------------------------------------------------------------------------ currency

def test_currency_is_judged_by_content_and_never_by_the_protocol_version(tmp_path, dbg):
    """Two files that both say VERSION = '4' differ in content: one is stale. The word never comes from the version line."""
    mod = make_mod(tmp_path)
    agentrepl_py(mod).write_bytes(STALE)
    assert s.agentrepl_currency(mod, dbg) == "stale"
    agentrepl_py(mod).write_bytes(source_bytes(dbg))
    assert s.agentrepl_currency(mod, dbg) == "current"
    agentrepl_py(mod).write_bytes(TOO_OLD.replace(b"'4'", b"'9'"))
    assert s.agentrepl_currency(mod, dbg) == "too-old"
    assert s.agentrepl_currency(None, dbg) == "unknown" and s.agentrepl_currency(mod, None) == ("too-old")   # no checkout: too-old is the file's own
    agentrepl_py(mod).write_bytes(source_bytes(dbg))
    assert s.agentrepl_currency(mod, None) == "unknown" and s.agentrepl_currency(mod, tmp_path / "no-such-checkout") == "unknown"


def test_missing_and_too_old_are_decided_with_no_checkout_configured(tmp_path, dbg, capsys):
    """Only `stale` and `current` need civ4-debug-tools' `status` output: a copy without onMenuTick is too-old and an absent one is missing
    whether or not a checkout is configured (task A1: the unconfigured checkout only makes the hash comparison `unknown`)."""
    mod = make_mod(tmp_path)
    assert s.agentrepl_currency(mod, None) == "missing"
    agentrepl_py(mod).write_bytes(TOO_OLD)
    assert s.agentrepl_currency(mod, None) == "too-old"
    agentrepl_py(mod).write_bytes(CURRENT)
    assert s.agentrepl_currency(mod, None) == "unknown"
    assert s.agentrepl_currency(mod, dbg) in ("current", "stale")


def test_the_currency_reads_the_published_status_output_and_imports_none_of_its_code(tmp_path, dbg):
    mod = make_mod(tmp_path)
    agentrepl_py(mod).write_bytes(CURRENT)
    before = set(s.sys.modules)
    s.agentrepl_currency(mod, dbg)
    assert not [m for m in set(s.sys.modules) - before if "game_common" in m]
    src = pathlib.Path(s.__file__).read_text()
    assert "game_common" not in src and "module_currency" not in src and "spec_from_file_location" not in src


def test_a_status_tool_that_fails_or_says_nothing_reads_unknown(tmp_path, monkeypatch):
    mod = make_mod(tmp_path)
    agentrepl_py(mod).write_bytes(CURRENT)
    tools = tmp_path / "tools-checkout"
    (tools / "tools").mkdir(parents=True)
    (tools / "tools" / "agentrepl_switch.py").write_text("import sys\nprint('module current: maybe')\nsys.exit(3)\n")
    assert s.agentrepl_currency(mod, tools) == "unknown"
    (tools / "tools" / "agentrepl_switch.py").write_text("print('mod dir: x')\n")
    assert s.agentrepl_currency(mod, tools) == "unknown"
    (tools / "tools" / "agentrepl_switch.py").write_text("print('module current: yes')\n")
    assert s.agentrepl_currency(mod, tools) == "current"
    (tools / "tools" / "agentrepl_switch.py").write_text("print('module current: no')\n")
    assert s.agentrepl_currency(mod, tools) == "stale"


def test_a_status_tool_that_cannot_run_or_hangs_reads_unknown(tmp_path, monkeypatch):
    import subprocess
    mod = make_mod(tmp_path)
    agentrepl_py(mod).write_bytes(CURRENT)
    tools = tmp_path / "tools-checkout"
    (tools / "tools").mkdir(parents=True)
    (tools / "tools" / "agentrepl_switch.py").write_text("print('module current: yes')\n")
    assert s.agentrepl_currency(mod, tools) == "current"
    for exc in (OSError("no interpreter"), subprocess.TimeoutExpired("x", 60)):
        def boom(*a, _exc=exc, **k):
            raise _exc
        monkeypatch.setattr(s.subprocess, "run", boom)
        assert s.agentrepl_currency(mod, tools) == "unknown"


def test_onmenutick_counts_only_as_a_definition_at_the_start_of_a_line(tmp_path):
    mod = make_mod(tmp_path)
    for body in (b"# def onMenuTick() would be here\nVERSION = '4'\n", b"class X:\n    def onMenuTick(self):\n        pass\n",
                 b"x = 'def onMenuTick'\n"):
        agentrepl_py(mod).write_bytes(body)
        assert s.agentrepl_currency(mod, None) == "too-old"
    agentrepl_py(mod).write_bytes(b"VERSION = '4'\ndef onMenuTick():\n    pass\n")
    assert s.agentrepl_currency(mod, None) == "unknown"


def test_a_link_in_place_of_the_module_is_missing_not_followed(tmp_path, dbg):
    mod = make_mod(tmp_path)
    target = tmp_path / "elsewhere.py"
    target.write_bytes(source_bytes(dbg))
    agentrepl_py(mod).symlink_to(target)
    assert s.agentrepl_currency(mod, dbg) == "missing"


# ------------------------------------------------------------------------------------------------ a console step refuses on too-old

def test_repl_problems_names_a_too_old_agentrepl_only_when_it_is_installed():
    fields = {"installed": "yes", "exchange safe": "yes", "ENABLE": "True", "ENABLE_WRITE": "True", "menu entry": "no"}
    assert s.repl_problems(fields, need_write=True) == [s.AGENTREPL_TOO_OLD]
    assert s.repl_problems({**fields, "menu entry": "yes"}, need_write=True) == []
    assert s.repl_problems({k: v for k, v in fields.items() if k != "menu entry"}, need_write=True) == []   # an older status tool says nothing
    absent = s.repl_problems({**fields, "installed": "no"}, need_write=True)
    assert absent and s.AGENTREPL_TOO_OLD not in absent                                  # not installed is its own problem, not "too old"
    assert s.parse_repl_status("installed: yes\nmenu entry: no\nmodule current: no\n")["menu entry"] == "no"

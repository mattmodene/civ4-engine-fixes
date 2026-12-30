"""The AgentRepl client side of the harness (`harness/repl_client.py`): the status parse, the readiness problems, the console client,
and that no harness code turns the console on. A fake checkout and a fake exchange; nothing launches.
"""

from __future__ import annotations

import re
import subprocess

import repl_client as s  # noqa: E402
from support import ROOT  # noqa: E402

REPL_OK = ("mod dir:         /m\ninstalled:       yes (init.xml hook line: True; AgentRepl.py present: True)\n"
           "exchange dir:    /m/UserSettings/AgentRepl\nexchange safe:   yes\nENABLE:          True\n"
           "ENABLE_WRITE:    True\ngame running:    False\nheartbeat:       none\n")


# ------------------------------------------------------------------------------------------------ AgentRepl

def test_parse_repl_status_and_problems():
    f = s.parse_repl_status(REPL_OK)
    assert f["installed"].startswith("yes") and f["ENABLE"] == "True" and f["ENABLE_WRITE"] == "True"
    assert s.repl_problems(f, need_write=True) == []
    off = s.parse_repl_status(REPL_OK.replace("ENABLE:          True", "ENABLE:          False"))
    assert any("civ4-test repl on --write" in p for p in s.repl_problems(off, need_write=False))
    ro = s.parse_repl_status(REPL_OK.replace("ENABLE_WRITE:    True", "ENABLE_WRITE:    False"))
    assert s.repl_problems(ro, need_write=False) == []
    assert any("write mode is off" in p for p in s.repl_problems(ro, need_write=True))
    absent = s.parse_repl_status(REPL_OK.replace("installed:       yes", "installed:       no"))
    assert any("not installed" in p for p in s.repl_problems(absent, need_write=False))


class P:
    def __init__(self, out, rc=0):
        self.returncode, self.stdout, self.stderr = rc, out, ""


def test_repl_client_argv_probe_and_token(monkeypatch, tmp_path):
    calls = []
    outs = iter([P("turn=12\nactive=0\nautoplay=0\ngrid_w=132\ngrid_h=160\n"), P("autoplay=3\n"),
                 P("directory: /x\nENABLE: present\nsession: 0123abcd\nheartbeat_age_s: 0.5\n"), P("saved\n")])
    monkeypatch.setattr(s.subprocess, "run", lambda argv, **kw: calls.append(argv) or next(outs))
    r = s.Repl(tmp_path / "civ4dbg.py", tmp_path / "ex", timeout=10)
    assert r.probe() == {"turn": 12, "active": 0, "autoplay": 0, "grid_w": 132, "grid_h": 160}
    assert "--write" not in calls[-1] and calls[-1][3:6] == ["exec", "--dir", str(tmp_path / "ex")]
    r.autoplay(3)
    assert "--write" in calls[-1] and "setAIAutoPlay(p, 3)" in calls[-1][-1]
    assert r.status() == (0, "0123abcd") and calls[-1][-1] == "--status"
    rc, _out = r.save_game("C:\\users\\steamuser\\Documents\\My Games\\Beyond the Sword\\Saves\\x.CivBeyondSwordSave")
    code = calls[-1][-1]
    assert rc == 0 and "--write" in calls[-1] and "os.path.exists" in code and "saveGame" in code


def test_no_harness_code_turns_the_repl_on_and_the_command_needs_the_owners_terminal(monkeypatch, capsys):
    """`repl on` (ENABLE, ENABLE_WRITE) is the owner's. No harness source builds that command, and the dispatcher's own `repl on`
    refuses without a terminal, before anything is run."""
    pattern = re.compile(r"""switch_argv\([^)]*["']on["']|["']repl["']\s*,\s*["']on["']|["']on["']\s*,\s*["']--write["']|\[\s*["']on["']""")
    offenders = []
    for f in sorted((ROOT / "harness").rglob("*.py")):
        for n, line in enumerate(f.read_text().splitlines(), 1):
            if pattern.search(line):
                offenders.append(f"{f.name}:{n}: {line.strip()}")
    assert offenders == []
    calls = []
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: calls.append(a) or subprocess.CompletedProcess(a, 0))
    monkeypatch.setattr(s.sys.stdin, "isatty", lambda: False, raising=False)
    assert s.cmd_repl(s.argparse.Namespace(repl_command="on", write=True)) == s.EXIT_REFUSED
    assert calls == [] and "owner's switch" in capsys.readouterr().err


def test_repl_probe_is_read_only_names():
    import re
    attrs = set(re.findall(r"\.(\w+)\(", s.Repl.PROBE))
    assert attrs and all(a.startswith("get") for a in attrs)


def test_m5_a_heartbeat_from_the_previous_game_is_not_in_game():
    class R:
        def status(self):
            return 0, "old-token"  # fresh status.txt, but written by the game that just exited
    assert s.in_game(R(), "old-token") is None
    assert s.in_game(R(), "another") == "ingame"
    assert s.in_game(R(), None) == "ingame"

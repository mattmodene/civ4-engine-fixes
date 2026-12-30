"""A fake civ4ml-manager for the harness's tests (CEF-007 item 4): it records each command line and answers with a canned document.

The documents are the frozen fixtures of civ4ml-manager's contract (CMM-011 Appendix A), copied into ``manager-contract/`` (a gate holds the
copy equal to the manager's own, ``tools/check-manager-contract.py``), so the harness is tested against exactly what the real binary prints.
A test builds a ``FakeManager`` over a scenario: an ordered list of answers, each for one command (``profile new``, ``profile delete``,
``profile apply``, ``status``, ``launch``), optionally only when given words are on the command line (``--yes``). Each call takes the
first answer of its command that is still unused and whose words match; a call with no answer left exits 99 and says so (the test fails
on it). Placeholders of the fixtures are filled in: ``<SANDBOX>`` with the test's folder, ``<HEX>`` with the answer's own hex (64 digits,
so a test can make two digests differ), ``<UTC>`` with a fixed time, and the fixtures' profile names (``test-r1``, ``test-r2``) with the
profile the call names (the fake answers about the profile it was asked about; ``status`` keeps them). ``patch`` sets members after the fill, keyed by channel and dotted
path (``stdout:installs.0.applied.state``).

The fake is not a pure replay: ``play`` holds each command line to the real grammar of CMM-011 Appendix A.5 (``GRAMMAR`` below: required and
optional flags, no unknown one, ``--json`` always, a store word of ``steam`` or ``heroic``; a violation is a usage error, exit 2, with the
usage text on standard error, as the real tool's), and ``profile apply NAME --yes DIGEST`` is held to the plan digest of the dry run it served for
that profile: another digest answers ``plan-changed`` (exit 3) whatever was scripted, as the real manager does. A ``profile apply`` of a
profile that lists a pack (``FakeManager(pack_profiles=[...])``, or one written with ``profile new --pack``) without ``--prefix`` is
refused ``root-unset`` (exit 1), as the real manager's is, before any scripted answer is taken.

The script itself is ``python3 -I fake_manager.py`` with ``FAKE_MANAGER_STATE`` naming the scenario file; it reads no process table and
touches nothing but its own state file.
"""

from __future__ import annotations

import copy
import json
import os
import pathlib
import stat
import sys

HERE = pathlib.Path(__file__).resolve().parent
CONTRACT = HERE / "manager-contract"
STATE_ENV = "FAKE_MANAGER_STATE"
UTC = "2026-12-13T12:00:00Z"
DEFAULT_HEX = "a" * 64


def fixture(case: str) -> dict:
    return json.loads((CONTRACT / f"{case}.json").read_text(encoding="utf-8"))


FIXTURE_NAMES = ("test-r1", "test-r2")   # the profile names the manager's fixtures were made with


def _fill(value, sandbox: str, hexd: str, name: str | None = None):
    if isinstance(value, str):
        out = value.replace("<SANDBOX>", sandbox).replace("<BASE>", sandbox).replace("<HEX>", hexd).replace("<UTC>", UTC)
        return name if name is not None and out in FIXTURE_NAMES else out
    if isinstance(value, list):
        return [_fill(v, sandbox, hexd, name) for v in value]
    if isinstance(value, dict):
        return {k: _fill(v, sandbox, hexd, name) for k, v in value.items()}
    return value


def _asked_name(args: list[str]) -> str | None:
    """The profile the call names: `profile new|delete|apply NAME`, or `launch --profile NAME`."""
    if len(args) >= 3 and args[0] == "profile":
        return args[2]
    if args and args[0] == "launch" and "--profile" in args[:-1]:
        return args[args.index("--profile") + 1]
    return None


def _set(doc, path: str, value) -> None:
    parts = path.split(".")
    cur = doc
    for p in parts[:-1]:
        cur = cur[int(p)] if isinstance(cur, list) else cur[p]
    last = parts[-1]
    if isinstance(cur, list):
        cur[int(last)] = value
    else:
        cur[last] = value


def launch_document(case: str) -> dict:
    """A ``launch`` answer: the frozen fixture ``case`` (``launch-started``, ``launch-needs-confirmation``, ``refusal-launch-warnings`` or
    ``refusal-launch-warnings-applied``)."""
    return fixture(case)


def answer(case: str | None = None, *, doc: dict | None = None, when: list[str] | None = None, hexd: str = DEFAULT_HEX,
           patch: dict | None = None, command: str | None = None) -> dict:
    """One scripted answer: a fixture case (or a whole document ``doc`` with ``exit``, ``stdout``, ``stderr``), the words that must be on
    the command line for it to be taken, the hex the placeholders get and the members to patch."""
    src = doc if doc is not None else (launch_document(case) if case and (case.startswith("launch-") or case.endswith("launch-warnings"))
                                       else fixture(case))
    cmd = command or _command(src.get("args") or [])
    return {"command": cmd, "when": when or [], "hex": hexd, "patch": patch or {}, "exit": src["exit"], "stdout": src.get("stdout"),
            "stderr": src.get("stderr")}


def refusal(command: str, reason: str, exit_code: int = 1, extra: dict | None = None) -> dict:
    """A refusal answer of ``command`` with ``reason`` (A.4's refusal document)."""
    err = {"format": 1, "outcome": "refused", "reason": reason, "message": f"{reason}: refused by the fake"}
    err.update(extra or {})
    return {"command": command, "when": [], "hex": DEFAULT_HEX, "patch": {}, "exit": exit_code, "stdout": None, "stderr": err}


def _command(args: list[str]) -> str:
    if len(args) >= 2 and args[0] == "profile":
        return f"profile {args[1]}"
    return args[0] if args else ""


class FakeManager:
    """The scenario of one test and the script that plays it. ``binary`` is what the harness is given as its manager; ``calls`` the
    command lines it was run with, in order."""

    def __init__(self, tmp: pathlib.Path, sandbox: pathlib.Path, answers: list[dict] | None = None,
                 pack_profiles: list[str] | None = None) -> None:
        self.dir = pathlib.Path(tmp)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.state = self.dir / "fake-manager-state.json"
        self.sandbox = str(sandbox)
        self.binary = self.dir / "fake-civ4ml"
        self.binary.write_text(f"#!/bin/sh\nexec {sys.executable} -I {HERE / 'fake_manager.py'} \"$@\"\n")
        self.binary.chmod(self.binary.stat().st_mode | stat.S_IXUSR)
        # pack_profiles: profiles whose plan touches a pack (a stored profile like `play`); `profile new --pack` adds the profile it writes
        self._write({"sandbox": self.sandbox, "answers": list(answers or []), "calls": [], "pack_profiles": list(pack_profiles or [])})

    def _write(self, d: dict) -> None:
        self.state.write_text(json.dumps(d, indent=1))

    def _read(self) -> dict:
        return json.loads(self.state.read_text())

    def add(self, *answers: dict) -> None:
        d = self._read()
        d["answers"].extend(answers)
        self._write(d)

    @property
    def calls(self) -> list[list[str]]:
        return self._read()["calls"]

    @property
    def left(self) -> list[dict]:
        return [a for a in self._read()["answers"] if not a.get("used")]

    def env(self) -> dict[str, str]:
        e = dict(os.environ)
        e[STATE_ENV] = str(self.state)
        return e

    def install(self, monkeypatch) -> None:
        """Make this fake the harness's manager for the test (``CIV4ML_MANAGER_BIN``) with its state named in the environment."""
        monkeypatch.setenv("CIV4ML_MANAGER_BIN", str(self.binary))
        monkeypatch.setenv(STATE_ENV, str(self.state))
        monkeypatch.setenv("XDG_STATE_HOME", str(self.state.parent / "xdg-state"))
        self.write_record([])

    def write_record(self, names: list[str], first: str = "civ4ml-manager ledger 2") -> pathlib.Path:
        """The manager's install record of the game folder the status fixture reports, listing ``names`` as placed (the recorded hashes are
        made up: the harness hashes the files on disk)."""
        doc = _fill(fixture("status-reported")["stdout"], str(self.sandbox), "a" * 64)
        path = self.state.parent / "xdg-state" / "civ4ml-manager" / "ledgers" / "0.ledger"
        path.parent.mkdir(parents=True, exist_ok=True)
        lines = [first, f"install steam {doc['installs'][0]['install']['game_dir']}", "runs 1"]
        lines += [f"placed {'0' * 64} - 1 - - - {name}" for name in sorted(names)]
        path.write_text("\n".join(lines) + "\n")
        return path


STORES = {"steam", "heroic"}
# CMM-011 Appendix A.5, per command: how many positional names, the flags that take no value, the flags that take one (a set: the words it
# may be; None: any), which of them may repeat, and which must be present. `--yes` is the one flag whose value is optional (a bare `--yes`
# is the manager's `confirm-needs-digest`).
GRAMMAR: dict[str, dict] = {
    "profile new": {"names": 1, "flags": {"--replace", "--loader", "--json"},
                    "valued": {"--purpose": {"play", "test"}, "--stage": None, "--loader-option": None, "--module": None, "--content": None, "--pack": None,
                               "--pack-target": None},
                    "repeat": {"--stage", "--loader-option", "--module", "--content", "--pack", "--pack-target"}, "required": {"--purpose", "--json"}},
    "profile delete": {"names": 1, "flags": {"--json"}, "valued": {}, "repeat": set(), "required": {"--json"}},
    "profile apply": {"names": 1, "flags": {"--json"}, "valued": {"--store": STORES, "--game-dir": None, "--prefix": None},
                      "optional_value": {"--yes"},
                      "repeat": set(), "required": {"--json", "--store", "--game-dir"}},
    "status": {"names": 0, "flags": {"--json"}, "valued": {"--store": STORES, "--game-dir": None}, "repeat": set(),
               "required": {"--json", "--store", "--game-dir"}},
    "launch": {"names": 0, "flags": {"--json", "--launch-anyway"},
               "valued": {"--profile": None, "--store": STORES, "--game-dir": None, "--mod": None, "--load-save": None, "--observe": None},
               "repeat": set(), "required": {"--json", "--profile", "--store", "--game-dir"}},
}


def check_grammar(args: list[str]) -> str | None:
    """Why the command line is not one the real tool takes (A.5), or None. A usage error of the real tool is exit 2."""
    cmd = _command(args)
    spec = GRAMMAR.get(cmd)
    if spec is None:
        return f"unknown command {' '.join(args[:2])!r}"
    rest = args[2:] if args[0] == "profile" else args[1:]
    seen: dict[str, int] = {}
    names = 0
    i = 0
    while i < len(rest):
        tok = rest[i]
        i += 1
        if not tok.startswith("--"):
            names += 1
            if names > spec["names"]:
                return f"unexpected argument {tok!r}"
            continue
        if tok in spec["flags"]:
            pass
        elif tok in spec["valued"]:
            if i >= len(rest) or rest[i].startswith("--"):
                return f"{tok} needs a value"
            value = rest[i]
            i += 1
            allowed = spec["valued"][tok]
            if allowed is not None and value not in allowed:
                return f"{tok} {value!r}: not one of {', '.join(sorted(allowed))}"
            if tok in ("--game-dir", "--prefix") and not os.path.isabs(value):
                return f"{tok} must be an absolute path"
            if tok == "--observe" and not value.isdigit():
                return "--observe wants a number"
        elif tok in spec.get("optional_value", ()):
            if i < len(rest) and not rest[i].startswith("--"):
                i += 1
        else:
            return f"unknown flag {tok}"
        seen[tok] = seen.get(tok, 0) + 1
        if seen[tok] > 1 and tok not in spec["repeat"]:
            return f"{tok} given twice"
    if names < spec["names"]:
        return "a profile name is missing"
    missing = sorted(spec["required"] - set(seen))
    if missing:
        return f"missing {', '.join(missing)}"
    return None


def _yes_digest(args: list[str]) -> str | None:
    """The digest after ``--yes`` (None: no ``--yes``, or a bare one)."""
    if "--yes" not in args:
        return None
    k = args.index("--yes")
    return args[k + 1] if k + 1 < len(args) and not args[k + 1].startswith("--") else None


def _save(state_path: pathlib.Path, d: dict) -> None:
    state_path.write_text(json.dumps(d, indent=1))


def _emit(out, err) -> None:
    if out is not None:
        sys.stdout.write(json.dumps(out) + "\n")
    if err is not None:
        sys.stderr.write(json.dumps(err) + "\n")


def play(args: list[str], state_path: pathlib.Path) -> int:
    d = json.loads(state_path.read_text())
    d["calls"].append(args)
    d.setdefault("plans", {})
    problem = check_grammar(args)
    if problem is not None:
        _save(state_path, d)
        print(f"error: {problem}\n\nUsage: civ4ml-manager {_command(args) or '<command>'} [OPTIONS] (fake manager: A.5 grammar)", file=sys.stderr)
        return 2
    cmd = _command(args)
    name = _asked_name(args)
    digest = _yes_digest(args)
    if cmd == "profile new" and "--pack" in args:
        d.setdefault("pack_profiles", [])
        if name not in d["pack_profiles"]:
            d["pack_profiles"].append(name)
    if cmd == "profile apply" and name in d.get("pack_profiles", []) and "--prefix" not in args:
        # the real manager: a plan that touches a pack places a file in the Wine prefix, which the request must name (CMM-011 A.5)
        _save(state_path, d)
        _emit(None, {"format": 1, "outcome": "refused", "reason": "root-unset", "message": "root-unset: prefix"})
        return 1
    if cmd == "profile apply" and digest is not None and d["plans"].get(name) != digest:
        # a confirmation of a digest that is not the plan of the dry run this fake served for the profile (or with none served)
        _save(state_path, d)
        hexd = "f" * 64 if digest != "plan:" + "f" * 64 else "e" * 64
        doc = fixture("profile-apply-plan-changed")
        _emit(_fill(doc["stdout"], d["sandbox"], hexd, name), _fill(doc["stderr"], d["sandbox"], hexd, name))
        return int(doc["exit"])
    chosen = None
    for a in d["answers"]:
        if a.get("used") or a["command"] != cmd:
            continue
        if all(w in args for w in a.get("when") or []):
            chosen = a
            break
    if chosen is None:
        _save(state_path, d)
        print(f"fake civ4ml-manager: no answer scripted for {' '.join(args)}", file=sys.stderr)
        return 99
    chosen["used"] = True
    out = _fill(copy.deepcopy(chosen["stdout"]), d["sandbox"], chosen["hex"], name)
    err = _fill(copy.deepcopy(chosen["stderr"]), d["sandbox"], chosen["hex"], name)
    for path, value in (chosen.get("patch") or {}).items():
        target, _, rest = path.partition(":")
        _set(out if target == "stdout" else err, rest, value)
    if cmd == "profile apply" and digest is None and out is not None:
        plan_digest = (out.get("plan") or {}).get("digest")
        if out.get("outcome") == "dry-run" and isinstance(plan_digest, str):
            d["plans"][name] = plan_digest
        else:
            d["plans"].pop(name, None)
    elif cmd == "profile apply" and out is not None and out.get("outcome") in ("performed", "nothing"):
        d["plans"].pop(name, None)
    _save(state_path, d)
    _emit(out, err)
    return int(chosen["exit"])


if __name__ == "__main__":
    state = os.environ.get(STATE_ENV)
    if not state:
        print("fake civ4ml-manager: FAKE_MANAGER_STATE is not set", file=sys.stderr)
        raise SystemExit(98)
    raise SystemExit(play(sys.argv[1:], pathlib.Path(state)))

"""The harness's client of civ4ml-manager's command line: the JSON contract of format 1 (CEF-007 items 1 and 2).

The manager is the only installer of loader, module and pack files (CEF-007); the harness drives it through five commands
and nothing else: ``profile new``, ``profile delete``, ``profile apply`` (a dry run, then ``--yes DIGEST``), ``status`` and
``launch``, each with ``--json``. Their documents, exit codes and refusal words are civ4ml-manager's CMM-011 Appendix A.
This module is the one place that knows that contract:

* **Channels and exits (A.2, A.3).** Exit 0: one result document on standard output. Exit 1: standard output empty, one refusal
  document on standard error. Exit 2: usage, plain text. Exit 3: the plan document on standard output and the refusal document on
  standard error. Any other exit status is outside the contract: neither channel is read and the client stops.
* **The format is read first (A.7).** Every document starts ``"format": 1`` and ``"outcome"``; a document of another format is a
  ``ContractError`` before any other member is looked at. Members this module does not name are ignored.
* **Closed outcome lists (A.5).** An outcome a command does not list is a ``ContractError``.

The client acts on ``reason`` words only, never on a sentence. It writes nothing anywhere: the manager is the writer. Standard
library only.
"""

from __future__ import annotations

import dataclasses
import json
import os
import pathlib
import re
import subprocess
import sys
from collections.abc import Callable, Sequence

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))  # python3 -I does not add the script folder
import common  # noqa: E402

FORMAT = 1

EXIT_DONE, EXIT_REFUSED, EXIT_USAGE, EXIT_CONFIRM = 0, 1, 2, 3

# A.5: the closed outcome lists, per command, with the exit status each outcome comes with.
OUTCOMES: dict[str, dict[str, int]] = {
    "profile new": {"created": 0, "replaced": 0},
    "profile delete": {"deleted": 0},
    "profile apply": {"dry-run": 0, "nothing": 0, "performed": 0, "plan-changed": 3, "confirm-needs-digest": 3},
    "status": {"reported": 0},
    "launch": {"started": 0, "needs-confirmation": 3},
}

# A.4: the refusal document's outcome word.
REFUSED = "refused"

# A.5 status: the closed values of `applied.state` and `game_state.state`.
APPLIED_STATES = ("profile", "nothing", "unknown")
GAME_STATES = ("running", "lingering", "not-running", "unknown")

# The built-in empty profile (CMM-011 item 3): "nothing applied" restored by name.
EMPTY_PROFILE = "none"

DIGEST_PROFILE = "profile:"
DIGEST_PLAN = "plan:"


class ManagerError(Exception):
    """The manager refused, or could not be run. ``reason`` is the refusal document's word (or the client's own word for a failure
    to run it), ``reply`` the reply when there is one. ``str()`` is the line the harness prints."""

    def __init__(self, message: str, reason: str, reply: Reply | None = None) -> None:
        super().__init__(message)
        self.reason = reason
        self.reply = reply


class ContractError(ManagerError):
    """The manager printed something outside the contract (an unknown format, an outcome the command does not list, a channel that
    holds what A.2 does not allow, an exit status A.3 does not name). The client stops and reads nothing more."""

    def __init__(self, message: str, reply: Reply | None = None) -> None:
        super().__init__(message, "contract", reply)


@dataclasses.dataclass(frozen=True)
class Reply:
    """One call of the manager: the command line (after the program), the exit status, and the documents of each channel (None when the
    channel held none). ``usage`` is the plain text of an exit-2 reply."""

    command: str
    args: tuple[str, ...]
    exit: int
    out: dict | None
    err: dict | None
    usage: str = ""

    @property
    def outcome(self) -> str | None:
        return (self.out or {}).get("outcome")

    @property
    def reason(self) -> str | None:
        return (self.err or {}).get("reason")

    def refusal_text(self) -> str:
        """The refusal document as the command line printed it, for a STOP line that reports it verbatim (A.6)."""
        return json.dumps(self.err, sort_keys=True) if self.err is not None else ""


def _documents(text: str, channel: str, command: str, reply_args: tuple[str, ...]) -> list[dict]:
    """Every line of ``text`` that is a JSON object; a line that starts with ``{`` and does not parse breaks the contract."""
    docs: list[dict] = []
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            doc = json.loads(line)
        except ValueError as exc:
            raise ContractError(f"civ4ml-manager {command}: a line on standard {channel} is not JSON ({exc}): {line[:200]}") from exc
        if not isinstance(doc, dict):
            raise ContractError(f"civ4ml-manager {command}: a document on standard {channel} is not an object")
        docs.append(doc)
    return docs


def _check_format(doc: dict, command: str, channel: str) -> None:
    fmt = doc.get("format")
    if fmt != FORMAT or isinstance(fmt, bool):
        raise ContractError(f"civ4ml-manager {command}: a document on standard {channel} is format {fmt!r}; this harness knows format "
                            f"{FORMAT} only (CMM-011 Appendix A.7): stop, nothing else of it is read")


def _command_of(args: Sequence[str]) -> str:
    if len(args) >= 2 and args[0] == "profile":
        return f"profile {args[1]}"
    return args[0] if args else ""


class _Closed(dict):
    """A command's closed outcome list. ``get`` answers None for an outcome that is not a string (a list or an object in a document is
    outside the contract, not a TypeError)."""

    def get(self, key, default=None):
        return super().get(key, default) if isinstance(key, str) else default


def _closed_outcomes(outcomes: dict[str, int]) -> _Closed:
    return _Closed(outcomes)


def parse(args: Sequence[str], exit_code: int, stdout: str, stderr: str) -> Reply:
    """A reply from the raw channels of one call, held to A.2, A.3 and A.5. Raises ``ContractError`` on anything outside them."""
    command = _command_of(args)
    targs = tuple(args)
    if command not in OUTCOMES:
        raise ContractError(f"civ4ml-manager {command}: not a command of the contract (CMM-011 Appendix A.1)")
    if exit_code == EXIT_USAGE:
        if stdout.strip():
            raise ContractError(f"civ4ml-manager {command}: exit 2 with something on standard output")
        return Reply(command, targs, exit_code, None, None, stderr.strip())
    if exit_code not in (EXIT_DONE, EXIT_REFUSED, EXIT_CONFIRM):
        raise ContractError(f"civ4ml-manager {command}: exit status {exit_code} is outside the contract (CMM-011 Appendix A.3): stop")
    outs = _documents(stdout, "output", command, targs)
    errs = _documents(stderr, "error", command, targs) if exit_code != EXIT_DONE else []
    for doc in outs:
        _check_format(doc, command, "output")
    for doc in errs:
        _check_format(doc, command, "error")
    if len(outs) > 1 or len(errs) > 1:
        raise ContractError(f"civ4ml-manager {command}: more than one document on one channel (CMM-011 Appendix A.2)")
    out = outs[0] if outs else None
    err = errs[0] if errs else None
    closed = _closed_outcomes(OUTCOMES[command])
    if exit_code == EXIT_DONE:
        if out is None:
            raise ContractError(f"civ4ml-manager {command}: exit 0 with no result document on standard output")
        if closed.get(out.get("outcome")) != EXIT_DONE:
            raise ContractError(f"civ4ml-manager {command}: outcome {out.get('outcome')!r} is not one of the command's exit-0 outcomes "
                                f"({', '.join(k for k, v in closed.items() if v == 0)})")
    elif exit_code == EXIT_REFUSED:
        if stdout.strip():
            raise ContractError(f"civ4ml-manager {command}: exit 1 with something on standard output (A.2: it is empty)")
        if err is None or err.get("outcome") != REFUSED or not isinstance(err.get("reason"), str):
            raise ContractError(f"civ4ml-manager {command}: exit 1 without a refusal document on standard error")
    else:   # EXIT_CONFIRM
        if out is None or closed.get(out.get("outcome")) != EXIT_CONFIRM:
            raise ContractError(f"civ4ml-manager {command}: exit 3 without a confirmation outcome on standard output")
        if err is None or err.get("outcome") != REFUSED or not isinstance(err.get("reason"), str):
            raise ContractError(f"civ4ml-manager {command}: exit 3 without a refusal document on standard error")
    return Reply(command, targs, exit_code, out, err)


# ------------------------------------------------------------------------------------------------------------------ the profile spec


@dataclasses.dataclass(frozen=True)
class ModuleSpec:
    """One ``--module`` of ``profile new`` (A.5): the module's stem, the stage it comes from (one of the profile's stages, or None), and
    its keys (``order`` and ``multiplayer`` are the reserved ones; every other key is an option). A value holds no ``,``."""

    name: str
    stage: str | None = None
    keys: tuple[tuple[str, str], ...] = ()

    def argument(self) -> str:
        text = self.name + (f"@{self.stage}" if self.stage else "")
        if self.keys:
            text += ":" + ",".join(f"{k}={v}" for k, v in self.keys)
        return text


_CONTENT_ID = re.compile(r"[a-z][a-z0-9_]{0,250}")
NAME_MAX_BYTES = 255   # a Windows file system's longest name (the manager's grammar.rs NAME_MAX_BYTES)


def is_device_name(component: str) -> bool:
    """A Windows device name (``CON``, ``PRN``, ``AUX``, ``NUL``, ``COM1``..``COM9``, ``LPT1``..``LPT9``), in any case, judged on the part
    before the first dot with trailing spaces removed, as the manager's ``is_device_name`` reads it (``CON .txt`` is the device too)."""
    stem = component.split(".")[0].rstrip(" ").upper()
    return stem in ("CON", "PRN", "AUX", "NUL") or (len(stem) == 4 and stem[:3] in ("COM", "LPT") and stem[3] in "123456789")


def is_content_id(text: str) -> bool:
    """The manager's content-id grammar (``is_content_id``, HOST-007 item 10; CMM-012):
    ``[a-z][a-z0-9_]{0,250}`` (1 to 251 bytes, so ``<id>.pyc`` fits a 255-byte name), and not a Windows device name."""
    return _CONTENT_ID.fullmatch(text) is not None and not is_device_name(text)


def is_mod_folder(text: str) -> bool:
    """The manager's mod-folder rule (``is_mod_folder``, PACK-001 item 15): 1 to 255 bytes of printable ASCII, the
    space included, except ``< > : " / \\ | ? *`` and ``,``; not starting with a space, not ending with a space or a dot (so ``.`` and
    ``..`` are out), and not a device name. A leading dot or hyphen is allowed."""
    return (1 <= len(text) <= NAME_MAX_BYTES and all(0x20 <= ord(c) <= 0x7E and c not in '<>:"/\\|?*,' for c in text)
            and not text.startswith(" ") and not text.endswith((" ", ".")) and not is_device_name(text))



@dataclasses.dataclass(frozen=True)
class ContentSpec:
    """One ``--content`` of ``profile new`` (A.5, CMM-012 item 3): a content id, the listed content stage that provides it (None: the
    manager finds the one that carries it) and the mod folder under ``Mods/`` that receives its ``mod/`` root (None: the id has none)."""

    id: str
    stage: str | None = None
    mod: str | None = None

    def argument(self) -> str:
        text = self.id + (f"@{self.stage}" if self.stage else "")
        if self.mod:
            text += f":mod={self.mod}"
        return text


@dataclasses.dataclass(frozen=True)
class PackSpec:
    """One ``--pack`` of ``profile new`` (A.5): the pack's id, whether it is listed ``load-only``, and its target filter (CMM-011 item 2:
    ``bts`` and ``mod:<Folder>`` words; none means every target). Each target is written as a ``--pack-target ID=TARGET``."""

    id: str
    load_only: bool = False
    targets: tuple[str, ...] = ()

    def problems(self) -> list[str]:
        out = []
        seen: set[str] = set()
        for t in self.targets:
            low = t.lower()
            if not (low == "bts" or (low.startswith("mod:") and len(t) > 4 and ":" not in t[4:] and "," not in t)):
                out.append(f"pack {self.id}: the target {t!r} is neither bts nor mod:FOLDER")
            if low in seen:
                out.append(f"pack {self.id}: the target {t!r} is given twice")
            seen.add(low)
        return out


@dataclasses.dataclass(frozen=True)
class ProfileSpec:
    """What the harness asks of a test profile: its stages, whether the loader is listed (and its options; every module implies the loader,
    CMM-014 item 12), the modules, the packs and
    the content ids. The manager decides placement, the ledger, the ini, the mod-tree writes and the order (CEF-007 item 3)."""

    stages: tuple[str, ...] = ()
    loader: bool = False
    loader_options: tuple[tuple[str, str], ...] = ()
    modules: tuple[ModuleSpec, ...] = ()
    packs: tuple[PackSpec, ...] = ()
    content: tuple[ContentSpec, ...] = ()

    def problems(self) -> list[str]:
        """What the manager would refuse that the harness can see first (empty: nothing)."""
        out = []
        for st in self.stages:
            if not os.path.isabs(st):
                out.append(f"a stage path must be absolute: {st}")
        for pk in self.packs:
            out.extend(pk.problems())
        seen_ids: set[str] = set()
        for c in self.content:
            if c.id in seen_ids:
                out.append(f"content {c.id}: listed twice (profile-invalid)")
            seen_ids.add(c.id)
            if c.stage is not None and c.stage not in self.stages:
                out.append(f"content {c.id}: its stage {c.stage} is not one of the profile's stages")
            if not is_content_id(c.id):
                out.append(f"content {c.id!r}: not a content id ([a-z][a-z0-9_]{{0,250}}, not a device name, CMM-012; the manager splits an argument at the first '@' or ':')")
            if c.mod is not None and not is_mod_folder(c.mod):
                out.append(f"content {c.id}: the mod folder {c.mod!r} is not a folder name under Mods (1 to 255 bytes of printable ASCII "
                           "except < > : \" / \\ | ? * and a comma, no leading space, no trailing space or dot, no device name)")
        for m in self.modules:
            if m.stage is not None and m.stage not in self.stages:
                out.append(f"module {m.name}: its stage {m.stage} is not one of the profile's stages")
            for k, v in m.keys:
                if "," in v or "=" in k or not k:
                    out.append(f"module {m.name}: the key {k}={v} cannot be written in a --module argument")
        return out

    def arguments(self) -> list[str]:
        """The ``profile new`` arguments after the name and purpose (A.5 grammar)."""
        argv: list[str] = []
        for st in self.stages:
            argv += ["--stage", st]
        if self.loader:
            argv.append("--loader")
        for k, v in self.loader_options:   # without --loader too: the loader a module pulls in takes them
            argv += ["--loader-option", f"{k}={v}"]
        for m in self.modules:
            argv += ["--module", m.argument()]
        for c in self.content:
            argv += ["--content", c.argument()]
        for pk in self.packs:
            argv += ["--pack", pk.id + (":load-only" if pk.load_only else "")]
        for pk in self.packs:   # after the packs: the manager reads `--pack-target ID=TARGET` for a pack given with `--pack`
            for t in pk.targets:
                argv += ["--pack-target", f"{pk.id}={t}"]
        return argv

    def to_json(self) -> dict:
        return {"stages": list(self.stages), "loader": self.loader, "loader_options": dict(self.loader_options),
                "modules": [{"name": m.name, "stage": m.stage, "keys": dict(m.keys)} for m in self.modules],
                "packs": [{"id": p.id, "load_only": p.load_only, "targets": list(p.targets)} for p in self.packs],
                "content": [{"id": c.id, "stage": c.stage, "mod": c.mod} for c in self.content]}


def parse_module(text: str, stages: Sequence[str]) -> ModuleSpec:
    """A ``MODULE[@STAGE][:KEY=VALUE[,KEY=VALUE]...]`` argument, read as the manager reads it (A.5): ``STAGE`` is the longest of
    ``stages`` the text after ``@`` begins with and that is followed by the end or ``:``. Raises ValueError."""
    name, at, rest = text.partition("@")
    stage = None
    keys_text = ""
    if at:
        best = None
        for st in stages:
            if rest.startswith(st) and (len(rest) == len(st) or rest[len(st)] == ":") and (best is None or len(st) > len(best)):
                best = st
        if best is None:
            raise ValueError(f"--module {text}: the stage after @ is not one of the profile's stages")
        stage = best
        keys_text = rest[len(best) + 1:] if len(rest) > len(best) else ""
    else:
        name, colon, keys_text = text.partition(":")
    if not name:
        raise ValueError(f"--module {text}: no module name")
    keys = []
    for item in [k for k in keys_text.split(",") if k] if keys_text else []:
        k, eq, v = item.partition("=")
        if not eq or not k:
            raise ValueError(f"--module {text}: {item!r} is not KEY=VALUE")
        keys.append((k, v))
    return ModuleSpec(name, stage, tuple(keys))


def parse_content(text: str, stages: Sequence[str]) -> ContentSpec:
    """A ``ID[@STAGE][:mod=FOLDER]`` argument, read as the manager reads it (A.5, CMM-012 item 3): ``STAGE`` is the longest of ``stages`` the
    text after ``@`` begins with and that is followed by the end or ``:``; ``mod`` is the only key. Raises ValueError."""
    name, at, rest = text.partition("@")
    stage = None
    tail, has_tail = "", False
    if at:
        best = None
        for st in stages:
            if rest.startswith(st) and (len(rest) == len(st) or rest[len(st)] == ":") and (best is None or len(st) > len(best)):
                best = st
        if best is None:
            raise ValueError(f"--content {text}: the stage after @ is not one of the profile's stages")
        stage = best
        has_tail = len(rest) > len(best)
        tail = rest[len(best) + 1:]
    else:
        name, colon, tail = text.partition(":")
        has_tail = bool(colon)
    if not name:
        raise ValueError(f"--content {text}: no content id")
    mod = None
    if has_tail:
        key, eq, value = tail.partition("=")
        if key != "mod" or not eq or not value:
            raise ValueError(f"--content {text}: after the id and stage only :mod=FOLDER is accepted")
        mod = value
    return ContentSpec(name, stage, mod)


# ------------------------------------------------------------------------------------------------------------------ the status view


@dataclasses.dataclass(frozen=True)
class ScriptView:
    """One script of a pack in ``status --json`` (``packs.packs[].scripts[]``): its name (the module name of its stub), its target word
    and its availability word (``available``, ``unavailable``, ``not-offered``, ``excluded-by-profile``) with the reasons."""

    id: str
    name: str
    target: str
    availability: str
    reasons: tuple[str, ...]
    requirements: tuple[dict, ...]

    def unmet(self) -> list[str]:
        """The requirements not met, as ``<module> (<level>)``."""
        return [f"{r.get('module')} ({r.get('level')})" for r in self.requirements if r.get("met") is not True]


@dataclasses.dataclass(frozen=True)
class PackView:
    """One pack of ``status --json``: its id, version, state word (``enabled``, ``load-only``, ``broken``), presence and scripts."""

    id: str
    version: str | None
    state: str | None
    presence: str
    scripts: tuple[ScriptView, ...]

    def script(self, name: str) -> ScriptView | None:
        return next((s for s in self.scripts if s.name == name), None)


def pack_views(entry: dict) -> list[PackView]:
    """The packs of one install's entry (``packs.packs[]``); a member that is not the documented shape is skipped, never guessed."""
    block = entry.get("packs")
    items = block.get("packs") if isinstance(block, dict) else None
    out: list[PackView] = []
    for p in items if isinstance(items, list) else []:
        if not isinstance(p, dict) or not isinstance(p.get("id"), str):
            continue
        scripts = tuple(ScriptView(str(s.get("id", "")), str(s.get("name", "")), str(s.get("target", "")), str(s.get("availability", "")),
                                   tuple(str(x) for x in (s.get("reasons") or [])), tuple(r for r in (s.get("requirements") or []) if isinstance(r, dict)))
                        for s in (p.get("scripts") or []) if isinstance(s, dict))
        out.append(PackView(p["id"], p.get("version"), p.get("state"), str(p.get("presence", "")), scripts))
    return out


@dataclasses.dataclass(frozen=True)
class InstallStatus:
    """The contract members of one install's entry in ``status --json`` (A.5): ``applied``, ``drift``, ``unmanaged``, ``ledger``,
    ``attention``, ``game_state``, ``test_build_installed``, ``developer_module_active``; and the documents folder (the report's
    ``install.docs_dir``, not a contract member: the harness uses it to find ``CivilizationIV.ini`` and stops when it is absent: ``launch_hold.ini_path``)."""

    entry: dict

    @property
    def applied(self) -> dict:
        return self.entry.get("applied") or {}

    @property
    def applied_state(self) -> str:
        return self.applied.get("state", "")

    @property
    def drift(self) -> list[dict]:
        return list(self.entry.get("drift") or [])

    @property
    def unmanaged(self) -> list[dict]:
        return list(self.entry.get("unmanaged") or [])

    @property
    def attention(self) -> list[dict]:
        return list(self.entry.get("attention") or [])

    @property
    def ledger(self) -> dict:
        return self.entry.get("ledger") or {}

    @property
    def game_state(self) -> str:
        return (self.entry.get("game_state") or {}).get("state", "unknown")

    @property
    def test_build_installed(self) -> bool:
        return self.entry.get("test_build_installed") is True

    @property
    def developer_module_active(self) -> bool:
        return self.entry.get("developer_module_active") is True

    @property
    def packs(self) -> list[PackView]:
        """The map-generator packs the install holds, with each script's availability (``status --json``, the manager's pack view)."""
        return pack_views(self.entry)

    @property
    def docs_dir(self) -> pathlib.Path | None:
        """The documents folder in the spelling on disk (the manager's own path does not look). Raises ``common.HarnessError`` when two
        folders differ only in letter case (``profile_run.status_of`` turns that into its refusal)."""
        d = (self.entry.get("install") or {}).get("docs_dir")
        return common.documents_spelling(d) if isinstance(d, str) and d else None

    @property
    def prefix(self) -> pathlib.Path | None:
        """The install's Wine prefix (``install.prefix``, not a contract member), for the game-visible path of a save the run writes."""
        d = (self.entry.get("install") or {}).get("prefix")
        return pathlib.Path(d) if isinstance(d, str) and d else None

    @property
    def applied_purpose(self) -> str | None:
        prof = self.applied.get("profile")
        return prof.get("purpose") if isinstance(prof, dict) else None

    def summary_lines(self) -> list[str]:
        a = self.applied
        if a.get("state") == "profile":
            purpose = self.applied_purpose
            line = f"applied: profile {a.get('name')} ({a.get('digest')}){f', purpose {purpose}' if purpose else ''}, at {a.get('at')}"
        elif a.get("state") == "nothing":
            line = "applied: nothing (no ledger, nothing placed)"
        else:
            line = f"applied: unknown ({a.get('reason')})"
        out = [line, f"game: {self.game_state}"]
        out.append("drift: " + ("none" if not self.drift else "; ".join(f"{d.get('reason')} {d.get('subject')}" for d in self.drift)))
        if self.unmanaged:
            out.append("unmanaged: " + "; ".join(f"{u.get('reason')} {u.get('path')}" for u in self.unmanaged))
        if self.attention:
            out.append("attention: " + "; ".join(f"{n.get('reason')} {n.get('path')}" for n in self.attention))
        if self.ledger.get("open_run"):
            out.append("ledger: an open run (recover-needed)")
        if self.test_build_installed:
            out.append("TEST BUILD INSTALLED")
        if self.developer_module_active:
            out.append("developer module active")
        return out


def _same_dir(a: str, b: str | os.PathLike[str]) -> bool:
    try:
        return os.path.realpath(a) == os.path.realpath(b)
    except (OSError, ValueError):
        return False


def install_entry(doc: dict, game_dir: str | os.PathLike[str]) -> InstallStatus:
    """The ``installs[]`` entry for ``game_dir`` (A.5: the one ``--game-dir G`` selects). Raises ContractError when there is none."""
    installs = doc.get("installs")
    if not isinstance(installs, list):
        raise ContractError("civ4ml-manager status: the report has no installs[] array")
    for entry in installs:
        if isinstance(entry, dict) and _same_dir(str((entry.get("install") or {}).get("game_dir", "")), game_dir):
            for key in ("applied", "drift", "unmanaged", "game_state"):
                if key not in entry:
                    raise ContractError(f"civ4ml-manager status: the install entry has no `{key}` member (CMM-011 Appendix A.5)")
            return InstallStatus(entry)
    raise ContractError(f"civ4ml-manager status: no install entry for the game folder {game_dir}")


# ------------------------------------------------------------------------------------------------------------------ the client


Runner = Callable[..., subprocess.CompletedProcess]


class Manager:
    """Runs the manager's binary and holds each reply to the contract. ``env`` is the environment the binary runs in (default: this
    process's). ``log`` receives one line per call (the command line), for the run folder."""

    def __init__(self, binary: str | os.PathLike[str], env: dict[str, str] | None = None, run: Runner = subprocess.run,
                 log: Callable[[str], None] | None = None) -> None:
        self.binary = str(binary)
        self.env = env
        self._run = run
        self._log = log

    def call(self, args: Sequence[str]) -> Reply:
        argv = [self.binary, *args]
        if self._log is not None:
            self._log("civ4ml-manager " + " ".join(args))
        try:
            # a session of its own: the terminal's Ctrl-C or hangup never stops the manager in the middle of an apply
            cp = self._run(argv, capture_output=True, text=True, check=False, env=self.env, start_new_session=True)
        except OSError as exc:
            raise ManagerError(f"civ4ml-manager could not be run ({self.binary}): {exc.strerror or exc}", "manager-not-runnable") from exc
        return parse(args, cp.returncode, cp.stdout or "", cp.stderr or "")

    # -- the five commands of the contract ---------------------------------------------------------------------------------------

    def profile_new(self, name: str, purpose: str, spec: ProfileSpec, replace: bool) -> Reply:
        args = ["profile", "new", name, "--purpose", purpose]
        if replace:
            args.append("--replace")
        return self.call([*args, *spec.arguments(), "--json"])

    def profile_delete(self, name: str) -> Reply:
        return self.call(["profile", "delete", name, "--json"])

    def apply(self, name: str, store: str, game_dir: str | os.PathLike[str], yes: str | None = None,
              prefix: str | os.PathLike[str] | None = None) -> Reply:
        """``prefix`` is the install's Wine prefix as ``status`` reports it (``InstallStatus.prefix``); None passes no ``--prefix`` and the
        manager decides whether the plan needs one (a plan that touches a pack does: ``root-unset``)."""
        args = ["profile", "apply", name, "--store", store, "--game-dir", str(game_dir)]
        if prefix is not None:
            args += ["--prefix", str(prefix)]
        args.append("--json")
        if yes is not None:
            args += ["--yes", yes]
        return self.call(args)

    def status(self, store: str, game_dir: str | os.PathLike[str]) -> tuple[Reply, InstallStatus]:
        reply = self.call(["status", "--store", store, "--game-dir", str(game_dir), "--json"])
        if reply.exit != EXIT_DONE:
            raise ManagerError(f"civ4ml-manager status refused: {reply.refusal_text() or reply.usage}", reply.reason or "usage", reply)
        return reply, install_entry(reply.out or {}, game_dir)

    def launch(self, name: str, store: str, game_dir: str | os.PathLike[str], mod: str | None = None,
               load_save: str | os.PathLike[str] | None = None, launch_anyway: bool = False) -> Reply:
        args = ["launch", "--profile", name, "--store", store, "--game-dir", str(game_dir)]
        if mod:
            args += ["--mod", mod]
        if load_save is not None:
            args += ["--load-save", str(load_save)]
        if launch_anyway:
            args.append("--launch-anyway")
        return self.call([*args, "--observe", "0", "--json"])   # fire and observe: the harness watches for the game itself (A.5)


def plan_digest(reply: Reply) -> str:
    """The plan digest of a dry-run or confirmation reply (``plan.digest``); ContractError when it is missing or malformed."""
    plan = (reply.out or {}).get("plan") or {}
    digest = plan.get("digest")
    if not isinstance(digest, str) or not digest.startswith(DIGEST_PLAN):
        raise ContractError(f"civ4ml-manager {reply.command}: the plan has no `plan:` digest")
    return digest


def profile_ref(reply: Reply) -> dict:
    """The ``profile`` (profile_ref) of an apply or launch reply: ``name``, ``purpose``, ``digest``."""
    ref = (reply.out or {}).get("profile")
    if not isinstance(ref, dict) or not isinstance(ref.get("digest"), str):
        raise ContractError(f"civ4ml-manager {reply.command}: the reply has no profile reference")
    return ref

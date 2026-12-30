"""A harness run as a client of civ4ml-manager's profiles (CEF-007): the run lock, the saved profile, the test profile, apply and restore.

The harness installs nothing. A run names a test profile, ``test-<runid>``, the manager applies it, and the run ends by re-applying the
profile that was applied before it (the guaranteed removal, CEF-007 item 6). This module holds steps 1 to 5 and 10 of CEF-007 item 5;
the launch (step 6) is ``launch_hold.py``'s, which checks here first that the run's profile is the one in place.

``civ4-test profile apply --run-dir D [--launch-anyway] [--restage] SPEC...``
    The first call on a run folder starts the run: (1) the run lock is created exclusively in the run root (``run-active``
    when another run holds it; a stale lock still refuses and names ``civ4-test profile restore --run-dir`` of that run); (2) the game
    must be down; (3) ``status --json`` is read and the profile applied now is saved in D as ``restore.json`` (its name, digest and the
    ``applied`` object verbatim). The run refuses to start when the applied profile has ``purpose`` test, when ``test_build_installed``
    is set, when ``applied.state`` is ``unknown``, or when the ledger has an open run. Then, on every call: (4) ``profile new test-<runid>
    --purpose test --replace`` with SPEC; (5) with ``--restage`` the producers' stage targets of the stages SPEC names (``make stage-play``,
    ``stage-test``, ``stage-automation`` here, the loader's ``stage-play``; they build and never touch a game folder), then the dry run
    (its document saved in D, notices included), then ``--yes DIGEST``. A later call on the same run folder replaces the test profile and
    applies again (a phase that needs another configuration).
``civ4-test profile restore --run-dir D``
    Step 10, and the recovery command of a run that did not finish: re-apply the profile of ``restore.json`` (refused, naming both, when
    it was deleted or its digest changed); when nothing was applied before the run, apply the built-in empty profile ``none`` only when
    the install's ledger has an ``applied`` line (``ledger-without-applied`` otherwise), except that a ledger with no ``applied`` line
    because the run's own apply was interrupted (``applied.json`` holds a null digest; the manager clears the line on the first write of an
    apply) is restored from ``restore.json`` like any other, to its profile or to ``none``. Then delete ``test-<runid>`` and release the
    run lock. Idempotent: a run already restored (``restored.json``) is left alone, and nothing is re-applied (the folder may hold another
    run's profile now). It also refuses, changing nothing, when the run lock is another run's or when the applied profile is neither
    this run's test profile nor the saved one, and while a launch's ini backup or this run's ``Saves`` backup is still open: it names
    the next command then (``recovery``: the ini, the saves, then this one). Every apply phase records the digest it left in place in ``applied.json`` (null while a
    phase is unfinished), which ``profile status --run-dir`` and the launch compare with the applied digest.
``civ4-test profile plan --out DIR [--target T] [--game-dir G] SPEC...``
    The plan only, for an install the run will not touch (``pack-phase5 --plan-only``): ``profile new test-plan-<id> --purpose test``, the
    dry-run ``profile apply`` without ``--yes`` (its document saved as ``DIR/plan-only.json``), then ``profile delete``. No run lock, no
    ``run.json``, nothing applied; the manager is chosen as for a new run (``CIV4ML_MANAGER_BIN`` first).
``civ4-test profile status [--run-dir D] [--expect-run]``
    Read only: the manager's ``status`` for the game folder (applied profile, drift, unmanaged files, attention notes, game state) and the
    run lock. With ``--run-dir D --expect-run`` it exits 4 unless the run's profile is applied with its digest and ``drift`` is empty.

SPEC is ``--stage DIR`` (repeatable; the words ``loader``, ``play``, ``test`` and ``automation`` name the producers' canonical stages:
the loader's ``stage/play-version`` and this repository's ``stage/play``, ``stage/test`` and ``stage/automation``), ``--loader``
(``--loader-option K=V``...), ``--module NAME[@STAGE][:K=V,...]`` (``@`` takes a stage word or a listed path) and ``--pack ID[:load-only][:target=bts|:target=mod:FOLDER]...``
(the target filter is passed on as ``--pack-target ID=TARGET``) and ``--content ID[@STAGE][:mod=FOLDER]`` (a content stage selected by its content id,
CMM-012 item 3: ``@`` takes a stage word or a listed path, ``mod=`` names the mod folder that receives the id's ``mod/`` root; a ``purpose=test``
profile only, the manager refuses a play one), the grammar of civ4ml-manager's ``profile new`` (CMM-011 Appendix A.5).

The harness asks for, records and checks no approval for a run (owner decision, 2026-12-14). ``--launch-anyway`` is recorded in ``run.json`` by the
run's first ``apply`` and every launch of the run reads it from there; a later ``apply`` that asks for it on a run that was started
without it is refused. A synthetic folder is one given with ``--game-dir`` that holds a ``civ4-test-synthetic`` file and is not a game
folder the harness resolves on this machine. The harness writes no file in the game folder and never writes a ``purpose=play`` profile. Standard library only.
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import os
import pathlib
import re
import secrets
import subprocess
import sys
import time
from collections.abc import Callable

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))  # python3 -I does not add the script folder

import common  # noqa: E402
import config  # noqa: E402
import install_record  # noqa: E402
import manager as mgr  # noqa: E402
import recovery  # noqa: E402
import run_lock  # noqa: E402
import saves_guard  # noqa: E402
import signal_hold  # noqa: E402

EXIT_OK, EXIT_USAGE, EXIT_RUNNING, EXIT_REFUSED, EXIT_IO, EXIT_CONTRACT = 0, 2, common.EXIT_RUNNING, 4, common.EXIT_IO, 6

RUN_FILE = "run.json"              # the run's identity: run id, test profile, store, game folder, real or synthetic
RESTORE_FILE = "restore.json"      # the profile applied before the run (CEF-007 item 5 step 3)
RESTORED_FILE = "restored.json"    # written when `profile restore` has finished
RESTORE_CHECK_FILE = "restore-check.json"   # the independent after-the-run compare against the baseline `restore.json` holds (H7)
INI_NAME = "CivilizationIV.ini"
APPLIED_FILE = "applied.json"      # the digest the last apply phase left in place; ``digest`` null while a phase is unfinished
LOG_FILE = "profile-run.log"
PLAN_ONLY_FILE = "plan-only.json"   # `profile plan`: the manager's dry-run document of a test profile that is never applied
RUN_SCHEMA, RESTORE_SCHEMA, APPLIED_SCHEMA = "civ4-profile-run", "civ4-profile-restore", "civ4-profile-applied"
VERSION = 1
SYNTHETIC_MARKER = "civ4-test-synthetic"
STORES = {"steam": "steam", "gog": "heroic"}   # --target -> the manager's --store
DEFAULT_TARGET = "steam"
PROFILE_PREFIX = "test-"


class RunError(Exception):
    def __init__(self, message: str, code: int = EXIT_REFUSED) -> None:
        super().__init__(message)
        self.code = code


# ------------------------------------------------------------------------------------------------------------------ places


def run_root(work: str | os.PathLike[str] | None = None) -> pathlib.Path:
    """``<work>/profile-runs`` (outside every repository): where the default run folders live, and, without ``work``, the run lock."""
    return config.work_dir(work) / "profile-runs"


def new_run_id(now: float | None = None) -> str:
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(time.time() if now is None else now))
    return f"{stamp}-{secrets.token_hex(2)}"


def profile_name(run_id: str) -> str:
    return PROFILE_PREFIX + run_id


def stage_words(loader_repo: pathlib.Path | None = None) -> dict[str, tuple[pathlib.Path, pathlib.Path | None, str]]:
    """The stage words: word -> (the canonical stage directory, the producer's checkout, its make target). ``loader`` exists only when a
    civ4-mod-loader checkout is configured (``CIV4ML_REPO``)."""
    ef = config.engine_fixes_root()
    words: dict[str, tuple[pathlib.Path, pathlib.Path | None, str]] = {
        "play": (ef / "stage" / "play", ef, "stage-play"),
        "test": (ef / "stage" / "test", ef, "stage-test"),
        "automation": (ef / "stage" / "automation", ef, "stage-automation"),
    }
    loader = loader_repo if loader_repo is not None else config.loader_repo()
    if loader is not None:
        words["loader"] = (pathlib.Path(loader) / "stage" / "play-version", pathlib.Path(loader), "stage-play")
    return words


PACK_STAGE_WORD = "pack:"


def pack_stage(pack_id: str, map_scripts: pathlib.Path | None = None) -> pathlib.Path:
    """The stage folder of a map-script pack: ``<civ4-map-scripts>/build/stage/<id>``. The checkout is configuration
    (``CIV4_MAP_SCRIPTS_REPO``, ``[paths] map_scripts_repo``); ValueError names the setting when it is missing."""
    repo = map_scripts if map_scripts is not None else config.map_scripts_repo()
    if repo is None:
        raise ValueError(f"--stage {PACK_STAGE_WORD}{pack_id}: no civ4-map-scripts checkout: set {config.ENV_MAP_SCRIPTS} or "
                         "`map_scripts_repo` under [paths] in local.ini")
    return pathlib.Path(repo) / "build" / "stage" / pack_id


PACK_PART = re.compile(r":(load-only|target=(?:bts|mod:[^:,=\s]+))", re.IGNORECASE)


def parse_pack(item: str) -> mgr.PackSpec:
    """A ``--pack ID[:load-only][:target=bts|:target=mod:FOLDER]...`` argument (``target=`` repeats; the pack-target filter of CMM-011
    item 2, passed to the manager as ``--pack-target ID=TARGET``). Raises ValueError."""
    pid, colon, rest = item.partition(":")
    load_only, targets, pos = False, [], 0
    tail = colon + rest
    while pos < len(tail):
        m = PACK_PART.match(tail, pos)
        if m is None:
            break
        word = m.group(1)
        if word.lower() == "load-only":
            load_only = True
        else:
            targets.append(word.split("=", 1)[1])
        pos = m.end()
    if not pid or pos != len(tail):
        raise ValueError(f"--pack wants ID[:load-only][:target=bts][:target=mod:FOLDER]..., got {item!r}")
    return mgr.PackSpec(pid, load_only, tuple(targets))


def build_spec(stages: list[str], loader: bool, loader_options: list[str], modules: list[str], packs: list[str],
               words: dict[str, tuple[pathlib.Path, pathlib.Path | None, str]] | None = None,
               content: list[str] | None = None) -> mgr.ProfileSpec:
    """The profile the arguments describe: stage words resolved to their canonical directories, ``@word`` in a module or a content id
    resolved the same way. Raises ValueError on anything the manager's grammar cannot carry."""
    words = stage_words() if words is None else words
    resolved: list[str] = []
    for st in stages:
        if st in words:
            path = str(words[st][0])
        elif st.startswith(PACK_STAGE_WORD) and st[len(PACK_STAGE_WORD):]:
            path = str(pack_stage(st[len(PACK_STAGE_WORD):]))
        elif os.path.isabs(st):
            path = os.path.normpath(st)
        else:
            raise ValueError(f"--stage {st}: not an absolute path or a stage word ({', '.join(sorted(words))})")
        if path not in resolved:
            resolved.append(path)
    opts = []
    for item in loader_options:
        k, eq, v = item.partition("=")
        if not eq or not k:
            raise ValueError(f"--loader-option wants KEY=VALUE, got {item!r}")
        opts.append((k, v))
    mods = []
    for text in modules:
        name, at, rest = text.partition("@")
        if at:
            word, colon, keys = rest.partition(":")
            if word in words:
                text = f"{name}@{words[word][0]}" + (f":{keys}" if colon else "")
        mods.append(mgr.parse_module(text, resolved))
    pk = [parse_pack(item) for item in packs]
    cont = []
    for text in content or []:
        name, at, rest = text.partition("@")
        if at:
            word, colon, tail = rest.partition(":")
            if word in words:
                text = f"{name}@{words[word][0]}" + (f":{tail}" if colon else "")
        cont.append(mgr.parse_content(text, resolved))
    spec = mgr.ProfileSpec(tuple(resolved), loader, tuple(opts), tuple(mods), tuple(pk), tuple(cont))
    problems = spec.problems()
    if problems:
        raise ValueError("; ".join(problems))
    return spec


# ------------------------------------------------------------------------------------------------------------------ what the stages hold

def _stage_value(path: pathlib.Path, key: str) -> str | None:
    """``key=value`` of a small INI file of a stage (``stage.ini``, a module sidecar); None when the file or the key is not there."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    found = re.search(rf"^{re.escape(key)}=(.*?)\s*$", text, re.M)
    return None if found is None else found.group(1)


def map_only_stage(stage: pathlib.Path) -> bool:
    """A map-only test stage: ``kind=test``, at least one ``civ4ml/pdbmaps/*.map``, no module DLL (CEF-006 item 4, EXT-005 item 19)."""
    return (_stage_value(stage / "stage.ini", "kind") == "test" and any((stage / "civ4ml" / "pdbmaps").glob("*.map"))
            and not any((stage / "civ4ml" / "modules").glob("*.dll")))


def modules_without_a_map(spec: mgr.ProfileSpec) -> list[tuple[str, pathlib.Path]]:
    """(module, its stage) for each module of a for-play stage whose sidecar needs a PDB map: a for-play stage carries none."""
    stages = [pathlib.Path(s) for s in spec.stages]
    out = []
    for module in spec.modules:
        held = [pathlib.Path(module.stage)] if module.stage else [s for s in stages if (s / "civ4ml" / "modules" / f"{module.name}.dll").is_file()]
        for stage in held:
            needs = _stage_value(stage / "civ4ml" / "modules" / f"{module.name}.module.ini", "needs") or ""
            if _stage_value(stage / "stage.ini", "kind") == "for-play" and "pdb-map" in needs.split(","):
                out.append((module.name, stage))
    return out


def spec_flags(spec: mgr.ProfileSpec) -> list[str]:
    """What a test profile would run without: ``modules_without_a_map`` in a profile with no map-only test stage. Flagged, never refused: that
    profile is the control that shows the module standing down. Only what the stage folders hold is read; whether a map matches the installed
    mod DLL is not checked here."""
    if any(map_only_stage(pathlib.Path(s)) for s in spec.stages):
        return []
    return [f"module {name} needs a PDB map, its for-play stage {stage} carries none and the profile lists no map-only "
            "test stage: the module will run without its map" for name, stage in modules_without_a_map(spec)]


def say_flags(spec: mgr.ProfileSpec, say: Callable[[str], None]) -> list[str]:
    """Say and return the flags; without one, say which map-only stage the modules that need a map rely on."""
    flags = spec_flags(spec)
    for flag in flags:
        say(f"FLAG: {flag}")
    relying = [] if flags else [name for name, _stage in modules_without_a_map(spec)]
    if relying:
        maps = ", ".join(s for s in spec.stages if map_only_stage(pathlib.Path(s)))
        say(f"PDB map: {', '.join(relying)} relies on the map-only test stage {maps} (whether its map matches the mod DLL is not checked here)")
    return flags


# ------------------------------------------------------------------------------------------------------------------ the target


@dataclasses.dataclass(frozen=True)
class Target:
    """The game folder a run applies to: the manager's store word, the folder, and whether it is the real one (not a synthetic folder)."""

    store: str
    game_dir: pathlib.Path
    real: bool


def real_game_dirs() -> list[pathlib.Path]:
    """The game folders the harness resolves on this machine (read only, from the files Steam and Heroic write): the Steam copy, and the
    GOG copy when a Heroic reader is configured. One that cannot be resolved is left out."""
    out: list[pathlib.Path] = []
    try:
        import launch as L  # noqa: PLC0415

        p = argparse.ArgumentParser()
        L.add_launch_arguments(p)
        out.append(L.resolve_launch(p.parse_args([])).game_dir)
    except Exception:  # noqa: BLE001 - any failure to resolve means: no Steam copy found here
        pass
    try:
        h = config.load_heroic()
        if getattr(h, "AVAILABLE", False):
            out.append(h.resolve(None, h.DEFAULT_APP_NAME, None).game_dir)
    except Exception:  # noqa: BLE001
        pass
    return out


def real_game_dir(store: str) -> pathlib.Path:
    """The real game folder of ``store`` (raises RunError when it cannot be resolved: pass ``--game-dir``)."""
    try:
        if store == "heroic":
            h = config.load_heroic()
            return h.resolve(None, h.DEFAULT_APP_NAME, None).game_dir
        import launch as L  # noqa: PLC0415

        p = argparse.ArgumentParser()
        L.add_launch_arguments(p)
        return L.resolve_launch(p.parse_args([])).game_dir
    except Exception as exc:  # noqa: BLE001
        raise RunError(f"the {store} game folder could not be resolved ({exc}); pass --game-dir", EXIT_USAGE) from exc


def is_synthetic(game_dir: pathlib.Path) -> bool:
    """A synthetic folder holds the ``civ4-test-synthetic`` file and is none of the game folders the harness resolves here."""
    if not (game_dir / SYNTHETIC_MARKER).is_file():
        return False
    here = os.path.realpath(game_dir)
    return all(os.path.realpath(r) != here for r in real_game_dirs())


def resolve_target(target: str, game_dir: str | os.PathLike[str] | None) -> Target:
    store = STORES[target]
    gd = pathlib.Path(os.path.abspath(game_dir)) if game_dir else real_game_dir(store)
    return Target(store, gd, not is_synthetic(gd))


# ------------------------------------------------------------------------------------------------------------------ files


def _write_json(path: pathlib.Path, data: dict, exclusive: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = (json.dumps(data, indent=2, sort_keys=True) + "\n").encode("utf-8")
    if exclusive:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o644)
        with os.fdopen(fd, "wb") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        return
    tmp = path.with_name(path.name + f".{os.getpid()}.part")
    with open(tmp, "wb") as fh:
        fh.write(text)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def _read_json(path: pathlib.Path, schema: str) -> dict:
    if path.is_symlink() or not path.is_file():
        raise RunError(f"{path} is missing or not a regular file", EXIT_IO)
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RunError(f"{path} cannot be read ({exc})", EXIT_IO) from exc
    if not isinstance(d, dict) or d.get("schema") != schema or d.get("version") != VERSION:
        raise RunError(f"{path} is not a version-{VERSION} {schema} file", EXIT_IO)
    return d


@dataclasses.dataclass
class Run:
    """One run folder: its identity (``run.json``) and the profile saved before it (``restore.json``)."""

    run_dir: pathlib.Path
    run_id: str
    profile: str
    target: Target
    root: pathlib.Path
    prefix: str | None = None   # the install's Wine prefix as `status` reported it at the start; passed as --prefix on every apply, None: none
    launch_anyway: bool = False  # the run's first `apply` was given --launch-anyway: every launch of the run may pass it on the manager's launch-warnings
    manager_bin: str | None = None     # the civ4ml-manager binary the run's first `apply` resolved (absolute path); every later call of the run reuses it
    manager_sha256: str | None = None  # that binary's sha256 at the time; a missing or changed binary refuses the run's later calls

    @classmethod
    def load(cls, run_dir: pathlib.Path) -> Run:
        d = _read_json(run_dir / RUN_FILE, RUN_SCHEMA)
        for key, kind in (("run_id", str), ("profile", str), ("store", str), ("game_dir", str), ("real", bool), ("run_root", str), ("launch_anyway", bool),
                          ("manager_bin", str), ("manager_sha256", str)):
            if not isinstance(d.get(key), kind):
                raise RunError(f"{run_dir / RUN_FILE}: `{key}` is missing or of the wrong type", EXIT_IO)
        if os.path.realpath(d.get("run_dir", "")) != os.path.realpath(run_dir):
            raise RunError(f"{run_dir / RUN_FILE} belongs to the run folder {d.get('run_dir')}, not this one", EXIT_IO)
        prefix = d.get("prefix")
        if prefix is not None and not isinstance(prefix, str):
            raise RunError(f"{run_dir / RUN_FILE}: `prefix` is of the wrong type", EXIT_IO)
        return cls(run_dir, d["run_id"], d["profile"], Target(d["store"], pathlib.Path(d["game_dir"]), d["real"]), pathlib.Path(d["run_root"]),
                   prefix, d["launch_anyway"], d["manager_bin"], d["manager_sha256"])

    def save(self) -> None:
        _write_json(self.run_dir / RUN_FILE, {"schema": RUN_SCHEMA, "version": VERSION, "run_id": self.run_id, "run_dir": str(self.run_dir),
                                              "profile": self.profile, "store": self.target.store, "game_dir": str(self.target.game_dir),
                                              "real": self.target.real, "run_root": str(self.root), "prefix": self.prefix,
                                              "launch_anyway": self.launch_anyway, "manager_bin": self.manager_bin,
                                              "manager_sha256": self.manager_sha256}, exclusive=True)

    def restore_record(self) -> dict:
        d = _read_json(self.run_dir / RESTORE_FILE, RESTORE_SCHEMA)
        applied = d.get("applied")
        if not isinstance(applied, dict) or applied.get("state") not in ("profile", "nothing"):
            raise RunError(f"{self.run_dir / RESTORE_FILE}: the saved `applied` object is not a profile or nothing", EXIT_IO)
        return d


class Log:
    """Each line to standard output and to the run folder's log."""

    def __init__(self, run_dir: pathlib.Path | None, out: Callable[[str], None] = print) -> None:
        self.run_dir = run_dir
        self.out = out

    def __call__(self, text: str) -> None:
        self.out(text)
        if self.run_dir is not None:
            try:
                self.run_dir.mkdir(parents=True, exist_ok=True)
                with open(self.run_dir / LOG_FILE, "a", encoding="utf-8") as fh:
                    fh.write(time.strftime("%H:%M:%S ") + text + "\n")
            except OSError:
                pass


# ------------------------------------------------------------------------------------------------------------------ the steps


def manager_client(binary: str | os.PathLike[str] | None, log: Callable[[str], None] | None = None,
                   run: mgr.Runner = subprocess.run) -> mgr.Manager:
    found = config.manager_bin(binary)
    if found is None:
        raise RunError("no civ4ml-manager: pass --manager-bin, set CIV4ML_MANAGER_BIN, set `manager_bin` under [paths], or put "
                       "civ4ml-manager on PATH", EXIT_USAGE)
    return mgr.Manager(found, run=run, log=log)


def file_sha256(path: str | os.PathLike[str]) -> str:
    h = hashlib.sha256()
    try:
        with open(path, "rb") as fh:
            for block in iter(lambda: fh.read(1 << 20), b""):
                h.update(block)
    except OSError as exc:
        raise RunError(f"{path} cannot be read ({exc.strerror or exc})", EXIT_REFUSED) from exc
    return h.hexdigest()


def _absolute(path: pathlib.Path) -> str:
    import shutil  # noqa: PLC0415

    if os.sep not in str(path):
        found = shutil.which(str(path))
        if found:
            return os.path.abspath(found)
    return os.path.abspath(path)


def new_run_manager(binary: str | os.PathLike[str] | None, say: Callable[[str], None] | None,
                    run: mgr.Runner = subprocess.run) -> tuple[mgr.Manager, str]:
    """The manager a NEW run uses: the option, ``CIV4ML_MANAGER_BIN``, ``[paths] manager_bin`` or, last, the installed CLI on ``PATH``. Says
    which it chose and where it came from (the installed fallback included); returns the client and the choice's text."""
    found, source = config.manager_choice(binary)
    if found is None:
        raise RunError("no civ4ml-manager: pass --manager-bin, set CIV4ML_MANAGER_BIN, set `manager_bin` under [paths], or put "
                       "civ4ml-manager on PATH", EXIT_USAGE)
    path = _absolute(found)
    digest = file_sha256(path)
    text = f"civ4ml-manager: {path} (sha256 {digest}, from {source})" + (
        "; CIV4ML_MANAGER_BIN is unset, so this is the installed binary" if source == "PATH" else "")
    if say is not None:
        say(text)
    return mgr.Manager(path, run=run, log=say), text


def run_manager(run: Run, explicit: str | os.PathLike[str] | None, log: Callable[[str], None] | None = None,
                run_cmd: mgr.Runner = subprocess.run) -> mgr.Manager:
    """The manager of an existing run: the binary the run recorded, never a fallback. A binary that is missing, or whose sha256 differs from
    the recorded one, is a refusal; so is an explicit ``--manager-bin`` or ``CIV4ML_MANAGER_BIN`` naming a different binary."""
    if not run.manager_bin or not run.manager_sha256:
        raise RunError(f"{run.run_dir / RUN_FILE} records no civ4ml-manager binary: the run cannot choose one now", EXIT_REFUSED)
    if not os.path.isfile(run.manager_bin):
        raise RunError(f"run {run.run_id} applied with {run.manager_bin} (sha256 {run.manager_sha256}), which is missing: the run is not "
                       "continued with another civ4ml-manager. Put that binary back, or end the run by hand", EXIT_REFUSED)
    now = file_sha256(run.manager_bin)
    if now != run.manager_sha256:
        raise RunError(f"run {run.run_id} applied with {run.manager_bin} (sha256 {run.manager_sha256}), but that file now hashes to {now}: the "
                       "run is not continued with a different civ4ml-manager. Put the recorded binary back", EXIT_REFUSED)
    named, source = config.manager_choice(explicit)
    if source in ("--manager-bin", config.ENV_MANAGER) and named is not None and file_sha256(_absolute(named)) != run.manager_sha256:
        raise RunError(f"run {run.run_id} recorded {run.manager_bin} (sha256 {run.manager_sha256}); {source} names {named}, a different binary. "
                       "A run keeps the binary it started with: unset it or name the recorded one", EXIT_REFUSED)
    return mgr.Manager(run.manager_bin, run=run_cmd, log=log)


# What ends a run the manager left open in the install's ledger (a dry run until `--yes` names the plan it printed).
RECOVER_HINT = ("the owner runs `civ4ml-manager loader recover --store S --game-dir G --prefix P`, reads its plan and runs it again with "
                "`--yes DIGEST`")


def refused(reply: mgr.Reply, what: str) -> RunError:
    """A STOP for a manager refusal (CMM-011 Appendix A.6): the document verbatim, plus the reaction the word asks for."""
    word = reply.reason or ""
    hint = {
        "game-running": "a game is running: the run stops and retries nothing (it never hides the game)",
        "recover-needed": f"the install's ledger has an open run: {RECOVER_HINT} first",
        "ledger-locked": "another civ4ml-manager process holds the ledger; nothing is retried",
        "ledger-without-applied": "the install's ledger has no `applied` line (an adopt-only ledger has none either): the owner applies a profile first",
        "unmanaged-module": "a module DLL the manager did not place is in the folder: the owner's decision",
        "unledgered-file": "a file the manager did not place is in the way: the owner's decision",
        "attention-open": "an attention note is open: the owner acknowledges it first",
        "profile-protected": "the name is not the harness's; never retried under another name",
    }.get(word, "the run's profile, stages or folder are not as the manager needs them")
    return RunError(f"{what}: civ4ml-manager refused ({word}): {hint}. Document: {reply.refusal_text() or reply.usage}", EXIT_REFUSED)


def _call(fn: Callable[[], mgr.Reply]) -> mgr.Reply:
    try:
        return fn()
    except mgr.ContractError as exc:
        raise RunError(str(exc), EXIT_CONTRACT) from exc
    except mgr.ManagerError as exc:
        raise RunError(str(exc), EXIT_USAGE if exc.reason == "manager-not-runnable" else EXIT_REFUSED) from exc


def status_of(client: mgr.Manager, target: Target) -> mgr.InstallStatus:
    try:
        st = client.status(target.store, target.game_dir)[1]
        st.docs_dir   # two folders that differ only in letter case are refused here, once, for every command
        return st
    except common.HarnessError as exc:
        raise RunError(str(exc), exc.code) from exc
    except mgr.ContractError as exc:
        raise RunError(str(exc), EXIT_CONTRACT) from exc
    except mgr.ManagerError as exc:
        raise RunError(str(exc), EXIT_REFUSED) from exc


def start_problems(st: mgr.InstallStatus) -> list[str]:
    """Why a run may not start on this install (CEF-007 item 5 step 3): empty when it may."""
    out = []
    a = st.applied
    if a.get("state") == "unknown" and a.get("reason") == "ledger-without-applied":
        out.append("the install's ledger has no `applied` line (applied.state unknown, reason ledger-without-applied; an adopt-only "
                   "ledger has none either): the manager could not restore it after the run. The owner applies a profile first")
    elif a.get("state") == "unknown":
        out.append(f"status cannot say what is applied (applied.state unknown, reason {a.get('reason')}): the owner's install is not one the "
                   "manager can restore to")
    elif a.get("state") == "profile" and (st.applied_purpose == "test" or str(a.get("name", "")).startswith(PROFILE_PREFIX)):
        out.append(f"the applied profile {a.get('name')} is a test profile: an earlier run did not finish. Tell the owner, or finish that run, "
                   + recovery.steps("<its run folder>"))
    if st.test_build_installed:
        out.append("status shows a test build installed: an earlier run did not finish. Tell the owner, or finish it, "
                   + recovery.steps("<its run folder>"))
    if st.ledger.get("open_run"):
        out.append(f"the install's ledger has an open run: {RECOVER_HINT} first")
    if a.get("state") not in ("profile", "nothing", "unknown"):
        out.append(f"applied.state {a.get('state')!r} is not one this harness knows")
    return out


def game_down(say: Callable[[str], None]) -> None:
    gs = common.game_state()
    if gs.state != common.STATE_ABSENT:
        raise RunError(f"a Civ4 game is {gs.state} ({gs.note}): the run stops (it never hides the game; wait or ask the owner)", EXIT_RUNNING)


def check_launch_anyway(run: Run, requested: bool) -> None:
    """``--launch-anyway`` is a property of the run, recorded in ``run.json`` by its first ``apply``. A later call that asks for it on a run
    that was started without it is refused: it is not added later (a run that means to pass it starts with it)."""
    if requested and not run.launch_anyway:
        raise RunError(f"--launch-anyway: {run.run_dir} was started without it, and it is not added later: a run that means to pass it "
                       "gives it to its first `civ4-test profile apply` (a new run folder)", EXIT_REFUSED)


def start_run(run_dir: pathlib.Path, root: pathlib.Path, target: Target, client: mgr.Manager,
              say: Callable[[str], None], now: float | None = None, launch_anyway: bool = False) -> Run:
    """CEF-007 item 5 steps 1 to 3. Nothing of the game folder is touched; a refusal after the lock is taken releases it. ``launch_anyway``
    is recorded in ``run.json``."""
    if os.path.lexists(run_dir / RUN_FILE):
        raise RunError(f"{run_dir} already holds a run ({RUN_FILE})", EXIT_REFUSED)
    run_id = new_run_id(now)
    try:
        run_lock.acquire(root, run_id, run_dir, now)
    except run_lock.RunLockError as exc:
        raise RunError(str(exc), EXIT_REFUSED) from exc
    try:
        game_down(say)
        st = status_of(client, target)
        problems = start_problems(st)
        left = recovery.ini_backups(st.docs_dir / INI_NAME) if st.docs_dir is not None else []
        if left:   # an earlier run's: this run would refuse to launch beside it, so it applies nothing
            problems.append(recovery.by_hand(st.docs_dir / INI_NAME, left))
        if problems:
            raise RunError("the run does not start: " + "; ".join(problems), EXIT_REFUSED)
        run = Run(run_dir, run_id, profile_name(run_id), target, root, str(st.prefix) if st.prefix is not None else None,
                  launch_anyway, _absolute(pathlib.Path(client.binary)), file_sha256(_absolute(pathlib.Path(client.binary))))
        run_dir.mkdir(parents=True, exist_ok=True)
        a = st.applied
        try:
            _write_json(run_dir / RESTORE_FILE, {"schema": RESTORE_SCHEMA, "version": VERSION, "run_id": run_id,
                                                 "name": a.get("name") if a.get("state") == "profile" else mgr.EMPTY_PROFILE,
                                                 "digest": a.get("digest"), "applied": a, "baseline": baseline(st, target, client.env)}, exclusive=True)
            run.save()
        except FileExistsError as exc:
            raise RunError(f"{exc.filename} is left in {run_dir} by an aborted start of an earlier run: a new run needs a new run folder",
                           EXIT_REFUSED) from exc
    except BaseException:
        run_lock.release(root, run_id)
        raise
    say(f"run {run_id}: lock {run_lock.lock_path(root)}; saved the applied profile ({a.get('state')}"
        f"{' ' + str(a.get('name')) if a.get('state') == 'profile' else ''}) in {run_dir / RESTORE_FILE}")
    return run


def _residue(entries: list[dict]) -> list[str]:
    """The manager's own list of files it does not own (``unmanaged``) or that differ from what it placed (``drift``), one stable text each.
    It covers the loader, module and pack files the manager manages, so a save or a log the game wrote is never in it (no false alarm on run churn)."""
    return sorted(json.dumps(e, sort_keys=True) for e in entries if isinstance(e, dict))


def baseline(st: mgr.InstallStatus, target: Target, env: dict[str, str] | None = None) -> dict:
    """What an independent compare after the run is made against (H7): the sha256 of ``CivilizationIV.ini`` (null when there is no documents
    folder or no such file; a symbolic link is followed and its target's hash taken, with ``resolved`` naming the target), the applied
    profile's state, name and digest, and the manager's ``unmanaged`` and ``drift`` lists (the files a run left that the manager does not own, or
    that no longer match what it placed) and the sha256 of each file the manager installed (``install_record``; ``env`` is the environment the
    manager runs in), all read here before anything is applied. The launch-hold guard puts its own ini backup back and removes it, so its own
    lines cannot say whether the ini really is what it was; this can."""
    ini = st.docs_dir / INI_NAME if st.docs_dir is not None else None
    a = st.applied
    resolved = os.path.realpath(ini) if ini is not None and os.path.lexists(ini) else None
    return {"ini": {"path": str(ini) if ini is not None else None,
                    "resolved": resolved,
                    "sha256": file_sha256(resolved) if resolved is not None and os.path.isfile(resolved) else None},
            "applied": {"state": a.get("state"), "name": a.get("name"), "digest": a.get("digest")},
            "residue": {"unmanaged": _residue(st.unmanaged), "drift": _residue(st.drift)},
            "installed": install_record.installed_files(target.store, target.game_dir, st.applied_state, env)}


def compare_baseline(before: dict, after: dict) -> list[str]:
    """What differs between two ``baseline`` documents, one line each ([] when nothing does). The applied profile may also be the manager's
    empty profile where the run began with nothing applied (the restore's own rule for that case)."""
    out: list[str] = []
    bi, ai = before["ini"], after["ini"]
    if bi["path"] != ai["path"]:
        out.append(f"the ini is now {ai['path']}, was {bi['path']}")
    elif bi["sha256"] != ai["sha256"]:
        out.append(f"{INI_NAME} changed: sha256 {bi['sha256'] or 'absent'} before the run, {ai['sha256'] or 'absent'} after")
    if bi.get("resolved") != ai.get("resolved"):
        out.append(f"the ini now resolves to {ai.get('resolved')}, was {bi.get('resolved')}")
    for key in ("unmanaged", "drift"):    # a baseline saved before the residue was recorded has none: not compared, not guessed
        rb, ra = (before.get("residue") or {}).get(key), (after.get("residue") or {}).get(key)
        if rb is not None and ra is not None and rb != ra:
            out.append(f"the manager's {key} list differs: {len(set(ra) - set(rb))} new, {len(set(rb) - set(ra))} gone since before the run")
    ba, aa = before["applied"], after["applied"]
    if ba["state"] == "profile":
        if (ba["name"], ba["digest"]) != (aa["name"], aa["digest"]):
            out.append(f"applied profile: {ba['name']} ({ba['digest']}) before the run, {aa['state']} {aa['name']} ({aa['digest']}) after")
    elif aa["state"] != "nothing" and aa["name"] != mgr.EMPTY_PROFILE:
        out.append(f"applied profile: {ba['state']} before the run, {aa['state']} {aa['name']} after")
    return out + install_record.differences(before, after)   # baselines without the hashes: the caller says so (``not_compared``)


def independent_restore_check(run: Run, rec: dict, client: mgr.Manager, say: Callable[[str], None]) -> None:
    """H7: after the restore, read the ini, the applied state and the installed files afresh and compare them with the baseline saved at the
    run's start, reporting on lines of their own (``independent restore check``) and in ``restore-check.json``, apart from the restore's and
    the launch guard's own lines. A run saved without a baseline, or without installed files in it, is reported as not compared, not guessed
    (``restore-check.json``: ``ok`` is null when nothing differs but the files were not compared). A difference raises (exit 5); the restore
    itself is already done and recorded. It compares the ini (a link followed), the applied profile's state, name and digest, the manager's
    unmanaged and drift lists, the sha256 of each file the manager's install record lists and of ``civ4ml.ini`` (``install_record``: nothing
    the game or loader writes), not every file of the game folder. The digest covers the profile's definition only, so it is the file
    hashes that show a stage folder changed between the run's start and its restore."""
    saved = rec.get("baseline")
    if not isinstance(saved, dict):
        say("independent restore check: not made, nothing compared: the run's restore.json holds no baseline (it was started before the "
            "check existed)")
        return
    now = baseline(status_of(client, run.target), run.target, client.env)
    diffs = compare_baseline(saved, now)
    skipped = install_record.not_compared(saved, now)
    _write_json(run.run_dir / RESTORE_CHECK_FILE, {"schema": "civ4-restore-check", "version": VERSION, "run_id": run.run_id, "before": saved,
                                                   "after": now, "differences": diffs, "ok": False if diffs else None if skipped else True,
                                                   "installed_files": "compared" if skipped is None else f"not compared: {skipped}"})
    if skipped is not None:
        say(f"independent restore check: installed files not compared: {skipped}")
    if diffs:
        for d in diffs:
            say(f"independent restore check: MISMATCH: {d}")
        raise RunError(f"independent restore check: {len(diffs)} difference(s) from the state before run {run.run_id} (see {RESTORE_CHECK_FILE}); "
                       "the owner decides", EXIT_IO)
    files = "" if skipped else f", and {sum(1 for sha in now['installed']['sha256'].values() if sha)} installed file(s),"
    say(f"independent restore check: {INI_NAME} sha256 {now['ini']['sha256'] or 'absent'} and the applied profile "
        f"({now['applied']['state']} {now['applied']['name']}){files} are as before the run")
    docs = pathlib.Path(now["ini"]["path"]).parent if now["ini"]["path"] else None
    if saved["ini"]["sha256"] is None and now["ini"]["sha256"] is None:   # both absent: say that no ini content was compared
        say(f"independent restore check: no {INI_NAME} before or after, so no ini was compared: "
            + ("the manager names no documents folder" if docs is None else f"no documents folder at {docs} (the game was never started)"
               if not docs.is_dir() else f"{docs} holds none"))


def check_lock_is_ours(run: Run) -> None:
    present, fields = run_lock.read_lock(run.root)
    if not present or fields is None or fields.get("run_id") != run.run_id:
        raise RunError(f"the run lock {run_lock.lock_path(run.root)} is not run {run.run_id}'s: the run has ended (or its lock was lost); a "
                       "new run needs a new run folder", EXIT_REFUSED)


def restage(spec: mgr.ProfileSpec, words: dict[str, tuple[pathlib.Path, pathlib.Path | None, str]], say: Callable[[str], None],
            run: mgr.Runner = subprocess.run) -> None:
    """Run the producers' stage targets for the stages the profile names (they only build; they never touch a game folder)."""
    by_path = {str(path): (repo, target) for path, repo, target in words.values()}
    for st in spec.stages:
        if st not in by_path:
            say(f"restage: {st} is not a producer's canonical stage here; not rebuilt")
            continue
        repo, target = by_path[st]
        say(f"restage: make -C {repo} {target}")
        try:
            cp = run(["make", "-C", str(repo), target], check=False)
        except OSError as exc:
            raise RunError(f"restage: `make -C {repo} {target}` could not be run ({exc.strerror or exc}); nothing was applied", EXIT_REFUSED) from exc
        if cp.returncode != 0:
            raise RunError(f"restage: `make -C {repo} {target}` failed (exit {cp.returncode}); nothing was applied", EXIT_REFUSED)


DRY_OUTCOMES = ("dry-run", "nothing")        # what an apply WITHOUT --yes may answer at exit 0 (A.5: `performed` is for --yes)
DONE_OUTCOMES = ("performed", "nothing")     # what an apply WITH --yes may answer at exit 0 (`dry-run` means it was not confirmed)


def _expect_outcome(reply: mgr.Reply, allowed: tuple[str, ...], what: str) -> None:
    """An exit-0 reply whose outcome does not say what the step meant (a manager that ignored ``--yes``, or performed without it) is a
    contract error: the run assumes nothing was applied."""
    if reply.outcome not in allowed:
        raise RunError(f"{what}: the manager answered outcome {reply.outcome!r}, expected {' or '.join(allowed)}; nothing is taken as applied",
                       EXIT_CONTRACT)


def _record_applied(run: Run, digest: str | None) -> None:
    """The digest this phase left in place (``None`` while a phase is unfinished). Overwritten, never removed, by every phase."""
    _write_json(run.run_dir / APPLIED_FILE, {"schema": APPLIED_SCHEMA, "version": VERSION, "run_id": run.run_id, "profile": run.profile,
                                             "digest": digest})


def apply_profile(run: Run, spec: mgr.ProfileSpec, client: mgr.Manager, say: Callable[[str], None], do_restage: bool = False,
                  words: dict[str, tuple[pathlib.Path, pathlib.Path | None, str]] | None = None,
                  run_cmd: mgr.Runner = subprocess.run) -> mgr.Reply:
    """CEF-007 item 5 steps 4 and 5: write the run's test profile, then the dry run (saved), then ``--yes`` with its digest."""
    check_lock_is_ours(run)
    if not run.profile.startswith(PROFILE_PREFIX):
        raise RunError(f"the run's profile {run.profile} is not a test profile of this harness", EXIT_REFUSED)
    new = _call(lambda: client.profile_new(run.profile, "test", spec, replace=True))
    if new.exit != mgr.EXIT_DONE:
        raise refused(new, f"profile new {run.profile}")
    record = {"spec": spec.to_json(), "profile": (new.out or {}).get("profile"), "flags": say_flags(spec, say)}
    _write_json(run.run_dir / "profile.json", record)
    _record_applied(run, None)   # the profile is replaced: whatever an earlier phase left in place is no longer the run's profile
    say(f"test profile {run.profile} {new.outcome}")
    if do_restage:
        restage(spec, words if words is not None else stage_words(), say, run_cmd)
        rebuilt = spec_flags(spec)   # the flags are read from the stages, which were just built again
        if rebuilt != record["flags"]:
            _write_json(run.run_dir / "profile.json", {**record, "flags": say_flags(spec, say)})
    game_down(say)
    prefix = run.prefix   # what status reported for the install at the start; None: pass none, the manager decides
    dry = _call(lambda: client.apply(run.profile, run.target.store, run.target.game_dir, prefix=prefix))
    if dry.exit != mgr.EXIT_DONE:
        raise refused(dry, f"profile apply {run.profile} (dry run)")
    _expect_outcome(dry, DRY_OUTCOMES, f"profile apply {run.profile} (dry run)")
    ref = mgr.profile_ref(dry)
    if ref.get("name") != run.profile:
        raise RunError(f"the dry run planned the profile {ref.get('name')}, not the run's {run.profile}", EXIT_CONTRACT)
    _write_json(run.run_dir / "plan-dry-run.json", dry.out or {})
    for n in (dry.out or {}).get("notices") or []:
        say(f"notice: {n.get('reason')} {n.get('subject')}: {n.get('sentence')}")
    if dry.outcome == "nothing":
        _record_applied(run, ref["digest"])
        say(f"profile {run.profile}: the game folder already matches it")
        return dry
    digest = mgr.plan_digest(dry)
    summary = ((dry.out or {}).get("plan") or {}).get("summary", "")
    say(f"plan {digest[:21]}...: {summary}")
    if signal_hold.asked() is not None:
        raise RunError(f"interrupted before the confirmation: the profile {run.profile} was not applied", signal_hold.EXIT_INTERRUPTED)
    game_down(say)
    done = _call(lambda: client.apply(run.profile, run.target.store, run.target.game_dir, yes=digest, prefix=prefix))
    if done.exit == mgr.EXIT_CONFIRM:
        _write_json(run.run_dir / "plan-changed.json", done.out or {})
        raise RunError(f"profile apply {run.profile} --yes: the plan changed between the dry run and the confirmation ({done.reason}); the new "
                       f"plan is saved in {run.run_dir / 'plan-changed.json'} and nothing was confirmed", EXIT_REFUSED)
    if done.exit != mgr.EXIT_DONE:
        raise refused(done, f"profile apply {run.profile} --yes")
    _expect_outcome(done, DONE_OUTCOMES, f"profile apply {run.profile} --yes")
    done_ref = mgr.profile_ref(done)
    if done_ref.get("name") != run.profile:
        raise RunError(f"the confirmation applied the profile {done_ref.get('name')}, not the run's {run.profile}", EXIT_CONTRACT)
    _write_json(run.run_dir / "plan-performed.json", done.out or {})
    _record_applied(run, done_ref["digest"])
    for w in (done.out or {}).get("warnings") or []:
        say(f"warning: {w}")
    say(f"profile {run.profile} {done.outcome} ({(done.out or {}).get('performed', 0)} actions)")
    return done


def check_run_applied(run: Run, client: mgr.Manager) -> list[str]:
    """Why the run's profile is not the one in place (CEF-007 item 5 step 6, before the launch): empty when ``applied`` names the run's
    profile with the digest it was applied at and ``drift`` is empty."""
    st = status_of(client, run.target)
    out = []
    a = st.applied
    if a.get("state") != "profile" or a.get("name") != run.profile:
        out.append(f"the applied profile is {a.get('name') if a.get('state') == 'profile' else a.get('state')}, not the run's {run.profile}")
    else:
        try:
            rec = _read_json(run.run_dir / APPLIED_FILE, APPLIED_SCHEMA)
        except RunError as exc:
            out.append(f"cannot compare the applied digest with the run's: {exc}")
        else:
            want = rec.get("digest")
            if rec.get("profile") != run.profile or not isinstance(want, str):
                out.append(f"the run's last apply phase did not finish ({APPLIED_FILE} holds no digest of {run.profile}): the digest in place "
                           "was not confirmed by this run")
            elif a.get("digest") != want:
                out.append(f"the applied digest {a.get('digest')} is not the one the run applied ({want})")
    if st.drift:
        out.append("drift: " + "; ".join(f"{d.get('reason')} {d.get('subject')}" for d in st.drift))
    return out


def _describe_applied(a: dict) -> str:
    return f"profile {a.get('name')}" if a.get("state") == "profile" else f"{a.get('state')}" + (f" ({a.get('reason')})" if a.get("reason") else "")


def apply_interrupted(run: Run) -> bool:
    """True when the run folder shows the run's own apply began and did not finish: ``applied.json`` exists and holds no digest (it is written
    null before each phase's dry run and set only after the confirmation). The manager clears the ledger's ``applied`` line on the first write
    of an apply (CMM-011 item 5), so such a run leaves a ledger without one. Anything unreadable or absent is not it."""
    try:
        rec = _read_json(run.run_dir / APPLIED_FILE, APPLIED_SCHEMA)
    except RunError:
        return False
    return rec.get("digest") is None


def _no_applied_line(st: mgr.InstallStatus) -> bool:
    return st.applied_state == "unknown" and st.applied.get("reason") == "ledger-without-applied"


def restore_problem(run: Run, saved: dict, st: mgr.InstallStatus) -> str | None:
    """Why a restore of ``run`` must not re-apply anything now (None: it may). What is in place must be the run's own test profile or what
    the run saved (a run that changed nothing, or a restore that was interrupted after its apply); anything else was put there by someone
    else, and applying the saved profile over it would clobber it."""
    a = st.applied
    if a.get("state") == "profile" and a.get("name") == run.profile:
        return None
    if saved["state"] == "profile" and a.get("state") == "profile" and a.get("name") == saved.get("name"):
        return None
    if saved["state"] == "nothing" and st.applied_state == "nothing":
        return None
    if _no_applied_line(st):
        if apply_interrupted(run):
            return None   # the run's own apply was interrupted: the restore applies what restore.json recorded (CEF-007 item 6)
        if saved["state"] == "nothing":
            return None   # refused below with its own, longer message
    return (f"the applied state is {_describe_applied(a)}, neither run {run.run_id}'s test profile {run.profile} nor what it saved "
            f"({_describe_applied(saved)})")


def launch_left_open(run: Run, st: mgr.InstallStatus) -> str | None:
    """What a launch left for its own recovery, with the next command, or None: this run's ini backup beside ``CivilizationIV.ini`` or its open
    ``Saves`` backup. The restore ends the run and compares the ini with the one from before it, so after it both would be found changed for
    good."""
    try:
        left = recovery.run_ini_backups(run.run_dir, st.docs_dir / INI_NAME) if st.docs_dir is not None else []
    except recovery.IniRecordError as exc:
        return f"the ini backups of this run cannot be judged ({exc})"
    try:
        saves = saves_guard.open_backup(run.run_dir)
    except saves_guard.SavesError as exc:
        return f"the Saves backup of this run cannot be judged ({exc})"
    if saves is not None and saves.held:
        return ("a harness command that is still running holds the launch of this run; it puts the ini and the Saves folder back when it ends. "
                "NEXT: wait for it, then run this again")
    open_now = [f"the ini backup {', '.join(b.name for b in left)}"] if left else []
    open_now += [f"the Saves backup {saves.folder}"] if saves is not None else []
    if not open_now:
        return None
    first = recovery.ini_cmd(run.run_dir) if left else recovery.saves_cmd(run.run_dir) + " --yes"
    return f"a launch of this run was not finished: {' and '.join(open_now)} must be put back first. NEXT: `{first}`"


def restore(run: Run, client: mgr.Manager, say: Callable[[str], None]) -> None:
    """CEF-007 item 6: re-apply the saved profile (or ``none`` under its rule), delete the test profile, release the lock. Refuses, changing
    nothing, when another run holds the lock, when the applied state is neither this run's profile nor the saved one, or while the ini or the
    ``Saves`` folder of a launch is not put back (``launch_left_open``); a run already restored is left alone."""
    if os.path.lexists(run.run_dir / RESTORED_FILE):
        say(f"restore: run {run.run_id} was already restored ({RESTORED_FILE}); nothing is touched")
        # restored.json is written before the independent check (H7), so a repeated call must not turn its mismatch into exit 0
        try:
            earlier = json.loads((run.run_dir / RESTORE_CHECK_FILE).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            earlier = None
        if not isinstance(earlier, dict):
            say(f"independent restore check: not made: no result of it is recorded for run {run.run_id} (no readable {RESTORE_CHECK_FILE})")
        elif earlier.get("ok") is None:
            say(f"independent restore check: the earlier check of run {run.run_id} did not compare the installed files")
        elif earlier.get("ok") is False:
            raise RunError(f"independent restore check: the earlier check of run {run.run_id} found {len(earlier.get('differences') or [])} difference(s) "
                           f"from the state before the run (see {RESTORE_CHECK_FILE}); the owner decides", EXIT_IO)
        return
    rec = run.restore_record()
    applied = rec["applied"]
    present, fields = run_lock.read_lock(run.root)
    if present and (fields is None or fields.get("run_id") != run.run_id):
        holder = f"run {fields.get('run_id')} ({fields.get('run_dir')})" if fields else "a lock that cannot be read"
        raise RunError(f"restore: the run lock {run_lock.lock_path(run.root)} is held by {holder}, not by run {run.run_id}: re-applying run "
                       f"{run.run_id}'s saved profile now would replace that run's profile. Nothing was changed; end the other run first", EXIT_REFUSED)
    game_down(say)
    st = status_of(client, run.target)
    why = restore_problem(run, applied, st)
    if why:
        raise RunError(f"restore: {why}. Nothing was changed; the owner decides", EXIT_REFUSED)
    why = launch_left_open(run, st)
    if why:
        raise RunError(f"restore: {why}. Nothing was changed", EXIT_REFUSED)
    if applied["state"] == "profile":
        name, digest = applied.get("name"), applied.get("digest")
        dry = _call(lambda: client.apply(name, run.target.store, run.target.game_dir, prefix=st.prefix))
        if dry.exit == mgr.EXIT_REFUSED and dry.reason == "profile-not-found":
            raise RunError(f"restore: the profile {name} that was applied before run {run.run_id} has been deleted; run {run.run_id}'s test "
                           f"profile {run.profile} stays applied. The owner decides what to apply (nothing was changed)", EXIT_REFUSED)
        if dry.exit != mgr.EXIT_DONE:
            raise refused(dry, f"restore: profile apply {name} (dry run)")
        _expect_outcome(dry, DRY_OUTCOMES, f"restore: profile apply {name} (dry run)")
        now = mgr.profile_ref(dry).get("digest")
        if now != digest:
            raise RunError(f"restore: the profile {name} has changed since run {run.run_id} saved it: saved digest {digest}, now {now}. It is "
                           f"not re-applied; run {run.run_id}'s test profile {run.profile} stays applied. The owner decides", EXIT_REFUSED)
        target = name
    else:
        if st.applied_state == "nothing":
            say("restore: nothing was applied before the run and nothing is applied now")
            target = None
            dry = None
        elif _no_applied_line(st) and apply_interrupted(run):
            say("restore: the ledger has no `applied` line because the run's own apply was interrupted; nothing was applied before the run")
            target = mgr.EMPTY_PROFILE
            dry = _call(lambda: client.apply(mgr.EMPTY_PROFILE, run.target.store, run.target.game_dir, prefix=st.prefix))
            if dry.exit != mgr.EXIT_DONE:
                raise refused(dry, f"restore: profile apply {mgr.EMPTY_PROFILE} (dry run)")
            _expect_outcome(dry, DRY_OUTCOMES, f"restore: profile apply {mgr.EMPTY_PROFILE} (dry run)")
        elif _no_applied_line(st):
            raise RunError("restore: nothing was applied before the run, and the install's ledger has no `applied` line "
                           "(ledger-without-applied; an adopt-only ledger has none either): the empty profile is not applied over it. "
                           "The owner applies a profile first", EXIT_REFUSED)
        elif st.applied_state != "profile":
            raise RunError(f"restore: status cannot say what is applied (applied.state {st.applied_state}, reason {st.applied.get('reason')})",
                           EXIT_REFUSED)
        else:
            target = mgr.EMPTY_PROFILE
            dry = _call(lambda: client.apply(mgr.EMPTY_PROFILE, run.target.store, run.target.game_dir, prefix=st.prefix))
            if dry.exit != mgr.EXIT_DONE:
                raise refused(dry, f"restore: profile apply {mgr.EMPTY_PROFILE} (dry run)")
            _expect_outcome(dry, DRY_OUTCOMES, f"restore: profile apply {mgr.EMPTY_PROFILE} (dry run)")
    if target is not None and dry is not None:
        _write_json(run.run_dir / "restore-dry-run.json", dry.out or {})
        if dry.outcome == "nothing":
            say(f"restore: the game folder already matches {target}")
        else:
            digest = mgr.plan_digest(dry)
            game_down(say)
            done = _call(lambda: client.apply(target, run.target.store, run.target.game_dir, yes=digest, prefix=st.prefix))
            if done.exit == mgr.EXIT_CONFIRM:
                _write_json(run.run_dir / "restore-plan-changed.json", done.out or {})
                raise RunError(f"restore: the plan of {target} changed between its dry run and the confirmation; nothing was confirmed. "
                               f"Run `{run_lock.restore_cmd(run.run_dir)}` again", EXIT_REFUSED)
            if done.exit != mgr.EXIT_DONE:
                raise refused(done, f"restore: profile apply {target} --yes")
            _expect_outcome(done, DONE_OUTCOMES, f"restore: profile apply {target} --yes")
            _write_json(run.run_dir / "restore-performed.json", done.out or {})
            say(f"restore: {target} {done.outcome}")
    gone = _call(lambda: client.profile_delete(run.profile))
    if gone.exit == mgr.EXIT_REFUSED and gone.reason == "profile-not-found":
        say(f"restore: the test profile {run.profile} is already gone")
    elif gone.exit != mgr.EXIT_DONE:
        raise refused(gone, f"restore: profile delete {run.profile}")
    else:
        say(f"restore: deleted the test profile {run.profile}")
    if run_lock.release(run.root, run.run_id):
        say(f"restore: released the run lock {run_lock.lock_path(run.root)}")
    else:
        say(f"restore: the run lock {run_lock.lock_path(run.root)} is not run {run.run_id}'s; left as it is")
    _write_json(run.run_dir / RESTORED_FILE, {"schema": "civ4-profile-restored", "version": VERSION, "run_id": run.run_id,
                                              "restored": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "profile": target})
    independent_restore_check(run, rec, client, say)


# ------------------------------------------------------------------------------------------------------------------ command line


def add_target_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument("--target", choices=sorted(STORES), help="the copy: steam (the default), or gog (the manager's --store heroic)")
    p.add_argument("--game-dir", help="the game folder (default: the copy's real folder); a synthetic folder holds a civ4-test-synthetic file")
    p.add_argument("--manager-bin", help="the civ4ml-manager command line (default: CIV4ML_MANAGER_BIN, [paths] manager_bin, PATH)")
    p.add_argument("--work-dir", help="the output root (default: CIV4_TEST_WORK, [paths] work, the state folder)")


def add_spec_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument("--stage", action="append", default=[], metavar="DIR|WORD",
                   help="a stage the profile lists (repeatable): a folder, or a word: loader (the loader's stage/play-version), play, "
                        "test, automation (this repository's stage/<word>), or pack:<id> (a map-script pack's build/stage/<id> in "
                        "the civ4-map-scripts checkout)")
    p.add_argument("--loader", action="store_true", help="install the loader (from the one listed stage that holds it)")
    p.add_argument("--loader-option", action="append", default=[], metavar="KEY=VALUE",
                   help="a key of the loader's [loader] section in the generated civ4ml.ini (repeatable)")
    p.add_argument("--module", action="append", default=[], metavar="NAME[@STAGE][:K=V,...]",
                   help="a module the profile lists (repeatable), from the named stage, with keys of its section (`enabled` is not a key the manager takes: a module is on when listed and off when not listed)")
    p.add_argument("--content", action="append", default=[], metavar="ID[@STAGE][:mod=FOLDER]",
                   help="a content id the profile selects (repeatable), provided by a listed content stage (the one that carries it when @STAGE "
                        "is left out); `:mod=Folder` names the mod under Mods/ that receives its mod/ root (required by the manager when the "
                        "stage carries one). Installed by civ4ml-manager only, never by the harness")
    p.add_argument("--pack", action="append", default=[], metavar="ID[:load-only][:target=T]...",
                   help="a map-script pack the profile lists (repeatable); `:target=bts` or `:target=mod:Folder` (repeatable) limits which of its "
                   "scripts are installed, as the manager's --pack-target does (for example rapid_rotator:target=mod:Caveman2Cosmos)")


def spec_from(opts: argparse.Namespace) -> mgr.ProfileSpec:
    return build_spec(opts.stage, opts.loader, opts.loader_option, opts.module, opts.pack, content=opts.content)


def say_recovery(run_dir: pathlib.Path | None, say: Callable[[str], None]) -> None:
    """The commands that end the run of ``run_dir``, when it holds one that was not restored."""
    if run_dir is not None and os.path.lexists(run_dir / RUN_FILE) and not os.path.lexists(run_dir / RESTORED_FILE):
        say(f"the run still holds its lock and its test profile; end it {recovery.steps(run_dir)}")


def cmd_apply(opts: argparse.Namespace, run_cmd: mgr.Runner = subprocess.run) -> int:
    """A signal is noted while this runs (``signal_hold``) and ends it before the confirmation, or after it: a run this call started is
    restored, a later apply of a run that goes on names the recovery command. Exit 130 then."""
    with signal_hold.hold():
        started = not (opts.run_dir and os.path.lexists(os.path.join(os.path.abspath(opts.run_dir), RUN_FILE)))
        say = Log(pathlib.Path(os.path.abspath(opts.run_dir)) if opts.run_dir else None)
        try:
            code = _apply(opts, say, run_cmd)
        except BaseException:
            say_recovery(say.run_dir, say)
            raise
        name = signal_hold.asked()
        if name is None:
            return code
        say(f"interrupted ({name})")
        run_dir = say.run_dir
        if run_dir is None or not os.path.lexists(run_dir / RUN_FILE):
            return signal_hold.EXIT_INTERRUPTED
        if not started:
            say_recovery(run_dir, say)
            return signal_hold.EXIT_INTERRUPTED
        ending = argparse.Namespace(**{**vars(opts), "run_dir": str(run_dir)})
        return cmd_restore(ending, run_cmd) or signal_hold.EXIT_INTERRUPTED


def _apply(opts: argparse.Namespace, say: Log, run_cmd: mgr.Runner) -> int:
    run_dir = say.run_dir
    try:
        spec = spec_from(opts)
    except ValueError as exc:
        print(f"profile apply: {exc}", file=sys.stderr)
        return EXIT_USAGE
    try:
        if run_dir is not None and (run_dir / RUN_FILE).exists():
            run = Run.load(run_dir)
            client = run_manager(run, opts.manager_bin, say, run_cmd)
            say(f"civ4ml-manager: {run.manager_bin} (sha256 {run.manager_sha256}, recorded by the run)")
            if (opts.target and STORES[opts.target] != run.target.store) or (
                    opts.game_dir and os.path.realpath(opts.game_dir) != os.path.realpath(run.target.game_dir)):
                raise RunError(f"{run_dir} is a run on {run.target.store} {run.target.game_dir}: --target and --game-dir do not move it "
                               "(a different folder needs a new run folder)", EXIT_USAGE)
            check_launch_anyway(run, opts.launch_anyway)
        else:
            client, _chosen = new_run_manager(opts.manager_bin, say, run_cmd)
            target = resolve_target(opts.target or DEFAULT_TARGET, opts.game_dir)
            root = run_root()   # the lock's one place whatever --work-dir says: a tool that is given no run folder looks there (own_game.drive_gate)
            if run_dir is None:
                run_dir = run_root(opts.work_dir) / new_run_id()
                say.run_dir = run_dir
            run = start_run(run_dir, root, target, client, say, launch_anyway=opts.launch_anyway)
        apply_profile(run, spec, client, say, opts.restage, run_cmd=run_cmd)
    except RunError as exc:
        say(f"STOP: {exc}")
        if signal_hold.asked() is None:   # else cmd_apply ends the run
            say_recovery(run_dir, say)
        return exc.code
    except config.ConfigError as exc:
        say(f"STOP: {exc}")
        if signal_hold.asked() is None:
            say_recovery(run_dir, say)
        return EXIT_USAGE
    say(f"run folder: {run.run_dir}; end the run with `{run_lock.restore_cmd(run.run_dir)}`")
    return EXIT_OK


def plan_only(spec: mgr.ProfileSpec, target: Target, client: mgr.Manager, out_dir: pathlib.Path, say: Callable[[str], None]) -> mgr.Reply:
    """The plan civ4ml-manager would perform for ``spec`` on ``target``, read and never confirmed: a test profile ``test-plan-<id>`` (``purpose``
    test, never ``--replace``: a name already taken is a refusal), its dry-run ``apply`` WITHOUT ``--yes`` (saved as ``plan-only.json`` in
    ``out_dir``), and the profile deleted again whatever happened. No run is started: no run lock, no ``run.json``, nothing applied and
    nothing written in the game folder. A reply that says something was performed is a contract error."""
    name = f"{PROFILE_PREFIX}plan-{new_run_id()}"
    prefix = status_of(client, target).prefix
    new = _call(lambda: client.profile_new(name, "test", spec, replace=False))
    if new.exit != mgr.EXIT_DONE:
        raise refused(new, f"profile new {name}")
    say(f"test profile {name} {new.outcome} (for its plan only; it is deleted again)")
    say_flags(spec, say)
    try:
        dry = _call(lambda: client.apply(name, target.store, target.game_dir, prefix=prefix))
        if dry.exit != mgr.EXIT_DONE:
            raise refused(dry, f"profile apply {name} (dry run)")
        _expect_outcome(dry, DRY_OUTCOMES, f"profile apply {name} (dry run)")
        out_dir.mkdir(parents=True, exist_ok=True)
        _write_json(out_dir / PLAN_ONLY_FILE, dry.out or {})
        summary = ((dry.out or {}).get("plan") or {}).get("summary", "")
        say(f"plan of {name} on {target.store} {target.game_dir}: {summary or dry.outcome} (not confirmed: nothing was applied)")
        return dry
    finally:
        gone = _call(lambda: client.profile_delete(name))
        say(f"test profile {name} deleted" if gone.exit == mgr.EXIT_DONE else
            f"test profile {name} could NOT be deleted ({gone.reason}): `civ4ml-manager profile delete {name}`")


def cmd_plan(opts: argparse.Namespace, run_cmd: mgr.Runner = subprocess.run) -> int:
    out_dir = pathlib.Path(os.path.abspath(opts.out))
    say = Log(out_dir)
    try:
        spec = spec_from(opts)
    except ValueError as exc:
        print(f"profile plan: {exc}", file=sys.stderr)
        return EXIT_USAGE
    try:
        client, _chosen = new_run_manager(opts.manager_bin, say, run_cmd)   # CIV4ML_MANAGER_BIN, [paths] manager_bin, PATH: as a new run
        plan_only(spec, resolve_target(opts.target or DEFAULT_TARGET, opts.game_dir), client, out_dir, say)
    except RunError as exc:
        say(f"STOP: {exc}")
        return exc.code
    except config.ConfigError as exc:
        say(f"STOP: {exc}")
        return EXIT_USAGE
    say(f"the plan is in {out_dir / PLAN_ONLY_FILE}")
    return EXIT_OK


def cmd_restore(opts: argparse.Namespace, run_cmd: mgr.Runner = subprocess.run) -> int:
    """A signal is noted and does not cut the restore or its independent check short (``signal_hold``); one that finished is exit 0."""
    run_dir = pathlib.Path(os.path.abspath(opts.run_dir))
    say = Log(run_dir)
    with signal_hold.hold() as held:
        before = len(held.pending)
        try:
            run = Run.load(run_dir)
            client = run_manager(run, opts.manager_bin, say, run_cmd)
            say(f"civ4ml-manager: {run.manager_bin} (sha256 {run.manager_sha256}, recorded by the run)")
            restore(run, client, say)
        except RunError as exc:
            say(f"STOP: {exc}")
            say_recovery(run_dir, say)
            return exc.code
        except BaseException:
            say_recovery(run_dir, say)
            raise
        finally:
            held.asked()
            if len(held.pending) > before:
                say("a signal came during the restore and did not cut it short")
        return EXIT_OK


def cmd_status(opts: argparse.Namespace, run_cmd: mgr.Runner = subprocess.run) -> int:
    try:
        if opts.run_dir:
            run = Run.load(pathlib.Path(os.path.abspath(opts.run_dir)))
            target = run.target
            root = run.root
            client = run_manager(run, opts.manager_bin, None, run_cmd)
        else:
            run = None
            target = resolve_target(opts.target or DEFAULT_TARGET, opts.game_dir)
            root = run_root()
            client = manager_client(opts.manager_bin, None, run_cmd)
        st = status_of(client, target)
        if opts.json:   # the machine-readable view a guided script reads: what is applied, and the packs with each script's availability
            print(json.dumps({"applied": st.applied, "packs": [dataclasses.asdict(p) for p in st.packs]}, indent=2))
            if run is not None and opts.expect_run and check_run_applied(run, client):
                return EXIT_REFUSED
            return EXIT_OK
        print(f"game folder: {target.game_dir} ({target.store}{', synthetic' if not target.real else ''})")
        for line in st.summary_lines():
            print(line)
        print(run_lock.describe(root))
        if run is not None:
            why = check_run_applied(run, client)
            print(f"run {run.run_id}: " + ("its profile " + run.profile + " is applied, no drift" if not why else "; ".join(why)))
            if opts.expect_run and why:
                return EXIT_REFUSED
    except RunError as exc:
        print(f"profile status: {exc}", file=sys.stderr)
        return exc.code
    except config.ConfigError as exc:
        print(f"profile status: {exc}", file=sys.stderr)
        return EXIT_USAGE
    return EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="civ4-test profile", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("apply", help="start a run (first call) and apply its test profile")
    add_target_arguments(a)
    add_spec_arguments(a)
    a.add_argument("--run-dir", help="the run folder (default: a new folder under the run root)")
    a.add_argument("--restage", action="store_true", help="run the producers' stage targets of the named stages first")
    a.add_argument("--launch-anyway", action="store_true",
                   help="recorded in run.json by the run's first apply: this run's launches may pass civ4ml-manager's --launch-anyway on "
                        "its pre-launch warnings (CEF-007 item 9). Refused on a later apply of a run started without it")
    pl = sub.add_parser("plan", help="the manager's plan for a test profile, never applied: no run, no lock (a dry run only)")
    add_target_arguments(pl)
    add_spec_arguments(pl)
    pl.add_argument("--out", required=True, help="the folder the plan (plan-only.json) and the log are written to")
    r = sub.add_parser("restore", help="re-apply the profile saved before the run, delete the test profile, release the lock")
    r.add_argument("--run-dir", required=True)
    r.add_argument("--manager-bin")
    s = sub.add_parser("status", help="the manager's status of the game folder, and the run lock (read only)")
    add_target_arguments(s)
    s.add_argument("--run-dir")
    s.add_argument("--expect-run", action="store_true", help="exit 4 unless the run's profile is applied with no drift")
    s.add_argument("--json", action="store_true", help="print what is applied and the packs (each script's availability and unmet requirements) as JSON, and nothing else")
    return ap


def main(argv: list[str] | None = None, run_cmd: mgr.Runner = subprocess.run) -> int:
    opts = build_parser().parse_args(argv)
    return {"apply": cmd_apply, "plan": cmd_plan, "restore": cmd_restore, "status": cmd_status}[opts.cmd](opts, run_cmd)


if __name__ == "__main__":
    raise SystemExit(main())

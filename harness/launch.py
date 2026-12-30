"""Shared launch and wait for Civ4 test runs (``civ4-test spike ...`` and the C2C census tools).

What lives here, and why it is one module: every tool that starts the game must replicate the owner's Steam launch
exactly. Getting it wrong has already cost a prefix (a wrong Proton). The game is never stopped from here. The unattended end is the
automation module's `quit` (`hung_quit.quit_game`; a relaunch from the menu is `guided/lifecycle.py`'s `quit_and_relaunch`); only
`hung_quit.py` may signal, and only after a requested quit failed to complete, to the game a run launched (CEF-005 item 15: 120 s after the
module's `accepted command=quit` line, 300 s without one, SIGTERM, 30 s, SIGKILL; always a FAIL `hung-quit`). Where the module refuses
`quit` or is absent or disabled, the operator quits (owner, 2026-12-03, "Operator exits") and a script waits on `civ4-test status`. So:

* **Launch resolution.** The compat tool Steam maps app 8800 to (``config.vdf`` ``CompatToolMapping``; GE-Proton11-11
  here, NOT Proton Experimental), the Steam Linux Runtime that Proton declares in its ``toolmanifest.vdf``
  (``require_tool_appid``, resolved across every library in ``libraryfolders.vdf``; never a hardcoded sniper), the mod
  argument in the form of the mod's own launcher, ``mod= mods\\<name>`` (one argv word; see ``mod_argument``).
  ``add_launch_arguments`` and ``resolve_launch`` give every tool the same options and the same answer. The game itself is
  started by civ4ml-manager's ``launch`` (CEF-007 item 5 step 6, ``launch_hold.py``); nothing here builds a launch command.
* **The ini guard.** ``IniGuard`` backs up ``CivilizationIV.ini`` (exclusive create, never overwrites a backup) before
  anything touches it and restores the untouched bytes afterwards, as often as asked; ``edit_ini_game`` changes only
  keys already present in ``[GAME]``.
* **Waiting.** ``wait_until`` polls a predicate until it holds, the launch process exits or the time runs out, with an
  injectable clock and sleep for tests.

Standard library only; Python 3.11+ like the other tools here. Nothing in this module attaches a debugger.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import pathlib
import re
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))  # python3 -I does not add the script folder
import common  # noqa: E402
import mods  # noqa: E402
import recovery  # noqa: E402
import run_record  # noqa: E402
import waits  # noqa: E402
from common import EXIT_IO, atomic_write, games_up, write_backup  # noqa: E402

# Exit codes shared by the launching tools (common holds 0, 3 and 5).
EXIT_USAGE = 2
EXIT_REFUSED = 4
EXIT_TIMEOUT = 6
EXIT_LAUNCH = 7
EXIT_EXITED = 8

APP_ID = "8800"
EXE_NAME = "civ4beyondsword.exe"

# Confirmed machine facts (2026-11-28), all overridable on the command line.
HOME = pathlib.Path(os.path.expanduser("~"))
DEFAULT_STEAM_ROOT = HOME / ".local/share/Steam"
DEFAULT_EXE = (
    DEFAULT_STEAM_ROOT
    / "steamapps/common/Sid Meier's Civilization IV Beyond the Sword/Beyond the Sword/Civ4BeyondSword.exe"
)
DEFAULT_COMPATDATA = DEFAULT_STEAM_ROOT / "steamapps/compatdata" / APP_ID
DEFAULT_CONFIG_VDF = HOME / ".steam/steam/config/config.vdf"
# The fallback when config.vdf cannot be read. GE-Proton11-11 is what the owner's Steam maps 8800 to -- NOT Proton
# Experimental, whose prefix layout differs and corrupted the 8800 prefix on a wrong launch.
FALLBACK_PROTON_TOOL = "GE-Proton11-11-x86_64"
# The game's Documents dir inside the Proton prefix, and the same place as the game sees it (drive C:).
PFX_DRIVE_C_REL = "pfx/drive_c"
# The spelling a Steam prefix has; the folder on disk is found in any letter case (``common.resolve_case``).
DOCS_REL = PFX_DRIVE_C_REL + "/users/steamuser/Documents/My Games/Beyond the Sword"
RUNTIME_CHAIN_MAX_DEPTH = 8

# The mod's registered name, from the mod target (mods.py; the C2C target is the default).
DEFAULT_MOD_NAME = mods.current().mod_name


class RunError(Exception):
    """A user-facing failure carrying its exit code."""

    def __init__(self, message: str, code: int):
        super().__init__(message)
        self.code = code


# ------------------------------------------------------------------------------------- proton / runtime resolution

def parse_compat_tool_name(vdf_text: str, app_id: str) -> str | None:
    """The compat-tool name Steam maps `app_id` to, from config.vdf's CompatToolMapping block.

    A small, forgiving reader: finds the CompatToolMapping section, then within it the `"<app_id>"` sub-block and its
    `"name"`. Not a general VDF parser -- just enough for this one lookup.
    """
    lines = vdf_text.splitlines()
    start = next((i for i, line in enumerate(lines) if '"CompatToolMapping"' in line), None)
    if start is None:
        return None
    key_re = re.compile(r'^\s*"(\d+)"\s*$')
    name_re = re.compile(r'^\s*"name"\s*"([^"]+)"')
    for i in range(start + 1, len(lines)):
        m = key_re.match(lines[i])
        if m and m.group(1) == app_id:
            for k in range(i + 1, min(i + 6, len(lines))):
                nm = name_re.match(lines[k])
                if nm:
                    return nm.group(1)
            return None
    return None


def resolve_proton(steam_root: pathlib.Path, app_id: str, config_vdf: pathlib.Path) -> pathlib.Path | None:
    """The proton script for the compat tool configured for `app_id`; None if it cannot be located.

    Looks the tool name up in config.vdf, then finds `<name>/proton` under compatibilitytools.d (user tools, where
    GE-Proton lives) or steamapps/common (Valve tools). Falls back to FALLBACK_PROTON_TOOL when the config cannot be
    read, so a known-good default still applies.
    """
    try:
        name = parse_compat_tool_name(config_vdf.read_text(errors="replace"), app_id)
    except OSError:
        name = None
    if not name:
        name = FALLBACK_PROTON_TOOL
    for base in (steam_root / "compatibilitytools.d", steam_root / "steamapps/common"):
        cand = base / name / "proton"
        if cand.exists():
            return cand
    cand = steam_root / "compatibilitytools.d" / FALLBACK_PROTON_TOOL / "proton"
    return cand if cand.exists() else None


def _vdf_first_value(text: str, key: str) -> str | None:
    """The value of the first `"key"  "value"` pair in a VDF text, or None."""
    m = re.search(r'"' + re.escape(key) + r'"\s*"([^"]*)"', text)
    return m.group(1) if m else None


def read_require_tool_appid(tool_dir: pathlib.Path) -> str | None:
    """The `require_tool_appid` a tool's `toolmanifest.vdf` declares, or None (no required runtime)."""
    try:
        text = (tool_dir / "toolmanifest.vdf").read_text(errors="replace")
    except OSError:
        return None
    return _vdf_first_value(text, "require_tool_appid")


def steam_libraries(steam_root: pathlib.Path) -> list[pathlib.Path]:
    """Every Steam library path from `libraryfolders.vdf`; always includes steam_root itself."""
    libs = [steam_root]
    try:
        text = (steam_root / "steamapps" / "libraryfolders.vdf").read_text(errors="replace")
    except OSError:
        return libs
    for m in re.finditer(r'"path"\s*"([^"]*)"', text):
        p = pathlib.Path(m.group(1))
        if p not in libs:
            libs.append(p)
    return libs


def find_app_installdir(libraries: list[pathlib.Path], app_id: str) -> pathlib.Path | None:
    """The install directory of `app_id`, searched across every library's `appmanifest_<id>.acf`."""
    for lib in libraries:
        try:
            text = (lib / "steamapps" / f"appmanifest_{app_id}.acf").read_text(errors="replace")
        except OSError:
            continue
        installdir = _vdf_first_value(text, "installdir")
        if installdir:
            return lib / "steamapps" / "common" / installdir
    return None


def runtime_chain(proton: pathlib.Path, steam_root: pathlib.Path,
                  max_depth: int = RUNTIME_CHAIN_MAX_DEPTH) -> list[pathlib.Path]:
    """The Steam Linux Runtime entry points Proton must run inside, OUTERMOST FIRST.

    Resolved from the Proton's `toolmanifest.vdf require_tool_appid`, following the chain if a runtime itself
    requires another. Each appid is located by its `appmanifest_<id>.acf` across all Steam libraries. Empty when
    Proton requires no runtime. Raises RunError on a cycle, an appid no library provides, a missing entry point, or
    exceeding max_depth -- never a silent wrong runtime (a wrong one corrupts the prefix or crashes Proton's python).
    """
    libs = steam_libraries(steam_root)
    resolved: list[pathlib.Path] = []
    seen: set[str] = set()
    tool_dir = proton.parent
    for _ in range(max_depth):
        req = read_require_tool_appid(tool_dir)
        if req is None:
            break
        if req in seen:
            raise RunError(f"runtime require_tool_appid cycle at appid {req}", EXIT_IO)
        seen.add(req)
        install = find_app_installdir(libs, req)
        if install is None:
            raise RunError(
                f"required runtime appid {req} is in no Steam library (searched "
                + ", ".join(str(lib) for lib in libs) + ")", EXIT_IO)
        entry = install / "_v2-entry-point"
        if not entry.exists():
            raise RunError(f"runtime entry point not found: {entry}", EXIT_IO)
        resolved.append(entry)
        tool_dir = install
    else:
        raise RunError(f"runtime require_tool_appid chain exceeded depth {max_depth}", EXIT_IO)
    return list(reversed(resolved))


# --------------------------------------------------------------------------------------------- ini

def edit_ini(text: str, section: str, values: dict[str, str | None],
             add_missing: bool = False) -> tuple[str, dict[str, str]]:
    """Return (new_text, replaced) with the given keys set inside `section`; keys match without regard to case and
    keep the file's own spelling.

    Line oriented so the rest of the file is byte-preserved. A missing key raises (the engine's own write is the
    authority on its spelling) unless `add_missing`, which appends it at the end of the section with the file's line
    ending -- only for a key whose spelling is known, such as AutoSaveInterval.
    """
    want = {k.lower(): (k, v) for k, v in values.items() if v is not None}
    replaced: dict[str, str] = {}
    out: list[str] = []
    current = None
    eol_default = "\r\n" if "\r\n" in text else "\n"
    key_re = re.compile(r"^(\s*)([A-Za-z0-9_]+)(\s*=\s*)(.*?)(\s*)$")
    target = section.upper()

    def add_rest() -> None:
        for low, (name, value) in want.items():
            if low not in {k.lower() for k in replaced}:
                if out and not out[-1].endswith(("\n", "\r")):
                    out[-1] += eol_default
                out.append(f"{name} = {value}{eol_default}")
                replaced[name] = value

    for line in text.splitlines(keepends=True):
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            if current == target and add_missing:
                add_rest()
            current = stripped[1:-1].strip().upper()
            out.append(line)
            continue
        if current == target:
            m = key_re.match(line.rstrip("\n").rstrip("\r"))
            if m and m.group(2).lower() in want:
                key, value = m.group(2), want[m.group(2).lower()][1]
                eol = line[len(line.rstrip("\r\n")):]
                out.append(f"{m.group(1)}{key}{m.group(3)}{value}{m.group(5)}" + eol)
                replaced[key] = value
                continue
        out.append(line)
    if current == target and add_missing:
        add_rest()
    missing = [name for low, (name, _v) in want.items() if low not in {k.lower() for k in replaced}]
    if missing:
        raise RunError(
            f"these [{target}] keys were not found in the ini, so nothing was changed: " + ", ".join(sorted(missing)),
            EXIT_IO,
        )
    return "".join(out), replaced


def edit_ini_game(text: str, values: dict[str, str]) -> tuple[str, dict[str, str]]:
    """``edit_ini`` on the [GAME] section (the engine's "last used" map settings); a missing key raises."""
    return edit_ini(text, "GAME", values)


# The engine's own autosave: [CONFIG] AutoSaveInterval (turns between autosaves into Saves/<type>/auto/, rotated by
# MaxAutoSaves). 0 turns it off [forum, unverified: the ini here carries no comments]. A test run sets it for its
# launches through IniGuard, so the owner's value comes back afterwards. It does NOT keep a launch away from the saves:
# with it at 0, two quickstart new games removed autosaves and rewrote the initial autosave and
# WorldBuilder/WBQuickSave [observed]. saves_guard.py protects the whole Saves folder; this key only limits what the
# run itself writes while it plays.
AUTOSAVE_OFF = ("CONFIG", {"AutoSaveInterval": "0"})


def saves_snapshot(saves: pathlib.Path) -> dict[str, tuple[int, int]]:
    """{relative path: (size, mtime_ns)} of every file under the game's Saves/ folder (read only)."""
    out: dict[str, tuple[int, int]] = {}
    if not saves.is_dir():
        return out
    for p in saves.rglob("*"):
        try:
            if p.is_file() and not p.is_symlink():
                st = p.stat()
                out[p.relative_to(saves).as_posix()] = (st.st_size, st.st_mtime_ns)
        except OSError:
            continue
    return out


def saves_changes(before: dict[str, tuple[int, int]], after: dict[str, tuple[int, int]]) -> dict[str, list[str]]:
    """What appeared, changed or went in Saves/ between two snapshots. Nothing is ever deleted by the tools."""
    return {"new": sorted(set(after) - set(before)),
            "changed": sorted(k for k in set(after) & set(before) if after[k] != before[k]),
            "removed": sorted(set(before) - set(after))}


PROFILE_HASHED = ("Saves", "Logs")   # the profile's folders whose every file is hashed (S7 compares them before and after)


def profile_listing(docs: pathlib.Path) -> list[str]:
    """A read-only listing of the game's profile folder (``docs``, the ``My Games/Beyond the Sword`` folder), sorted, one line a
    file: ``sha256 <hex> <relative path>`` for ``CivilizationIV.ini`` and every file under ``Saves/`` and ``Logs/``,
    ``stat <size> <mtime_ns> <relative path>`` for the rest, ``link <relative path>`` for a symbolic link (never followed).
    A folder that is not there or cannot be listed raises ``HarnessError``, never an empty list: two empty lists compare equal with nothing
    compared. A folder or file inside it that cannot be read is listed as ``unreadable <path>``."""
    out: list[str] = []
    try:
        os.listdir(docs)
    except OSError as exc:
        raise common.HarnessError(f"the game's documents folder cannot be listed ({docs}: {exc.strerror or exc}); a copy of the game that was "
                                  "never started has none", EXIT_IO) from exc
    found: list[pathlib.Path] = []
    unlisted: list[OSError] = []
    for folder, dirs, files in os.walk(docs, onerror=unlisted.append):
        found += [pathlib.Path(folder) / name for name in dirs + files]
    out += [f"unreadable {pathlib.Path(exc.filename).relative_to(docs).as_posix()}" for exc in unlisted]
    for p in sorted(found):
        rel = p.relative_to(docs).as_posix()
        try:
            if p.is_symlink():
                out.append(f"link {rel}")
            elif p.is_file():
                if rel == "CivilizationIV.ini" or rel.split("/", 1)[0] in PROFILE_HASHED:
                    out.append(f"sha256 {hashlib.sha256(p.read_bytes()).hexdigest()} {rel}")
                else:
                    st = p.stat()
                    out.append(f"stat {st.st_size} {st.st_mtime_ns} {rel}")
        except OSError:
            out.append(f"unreadable {rel}")
    return out


class IniGuard:
    """Back up ``CivilizationIV.ini`` once, restore those exact bytes on ``restore()`` and on exit.

    The backup is an exclusive-create file beside the ini (``common.write_backup``), never overwritten, so a
    crash at any point leaves the original recoverable by hand. ``restore()`` may run several times (once per launch
    of a multi-launch run); a failed restore prints a warning naming the backup and does not raise (``failed`` is then True, for the caller's exit status).

    When ``foreign()`` says that a game not proven to be the run's was seen, the ini may hold settings its player saved: content that is neither
    the original nor what the run last wrote is first copied to a new file (``common.keep_copy``) that ``tell`` names. No copy, no restore.
    """

    def __init__(self, ini: pathlib.Path, tag: str, log: Callable[[str], None] = print, keep_backup: Callable[[], bool] = lambda: False,
                 foreign: Callable[[], object] = lambda: False, tell: Callable[[str], None] | None = None,
                 run_dir: pathlib.Path | None = None):
        if tag == recovery.INI_TAG and run_dir is None:
            raise ValueError(f"a {tag} backup is a run's own: the guard needs the run folder to record its name in")
        self.run_dir = run_dir
        self.foreign = foreign
        self.tell = tell or log          # for what the player must see on the console
        self.written: bytes | None = None
        self.ini = ini
        self.keep_backup = keep_backup   # asked on exit: True keeps the backup after a verified restore (a launch's game was never seen)
        self.tag = tag
        self.log = log
        self.original: bytes | None = None
        self.backup: pathlib.Path | None = None
        self.left = False
        self.failed = False   # the last restore() could not write the ini back (the backup is the only copy left)

    def __enter__(self) -> IniGuard:
        try:
            self.original = self.ini.read_bytes()
        except OSError as exc:
            raise RunError(f"cannot read the ini: {exc}", EXIT_IO) from exc
        self.backup = write_backup(self.ini, self.original, time.strftime("%Y%m%d-%H%M%S"), tag=self.tag)
        if self.run_dir is not None:   # before any edit: a backup whose name the run does not hold is never put back
            try:
                recovery.record_ini_backup(self.run_dir, self.backup)
            except (recovery.IniRecordError, OSError) as exc:
                self.backup.unlink(missing_ok=True)   # the ini is still as it was
                raise RunError(f"cannot record the ini backup in the run folder, so the ini is not edited: {exc}", EXIT_IO) from exc
        self.log(f"backed up ini -> {self.backup}")
        return self

    def write(self, data: bytes) -> None:
        atomic_write(self.ini, data)
        self.written = data

    def _keep_players_settings(self) -> bool:
        """False when the ini holds content nobody else has and it could not be copied: it must not be overwritten."""
        if not self.foreign():
            return True
        try:
            now = self.ini.read_bytes()
        except FileNotFoundError:
            return True   # nothing to lose
        except OSError as exc:
            return self._not_kept(exc)
        if now in (self.original, self.written):
            return True
        try:
            kept = common.keep_copy(self.ini, now)
        except OSError as exc:
            return self._not_kept(exc)
        self.tell(f"{self.ini.name} was changed while a game that is not proven to be this run's ran, perhaps your own settings: that content is "
                  f"kept in {kept}")
        return True

    def _not_kept(self, exc: OSError) -> bool:
        self.failed = True
        print(f"WARNING the ini was NOT restored: {self.ini} was changed while a game that is not proven to be this run's ran, perhaps your own "
              f"settings, and that content could not be copied ({exc}), so it is left as it is. The bytes from before the launch are in "
              f"{self.backup}.", file=sys.stderr)
        return False

    def restore(self) -> bool:
        """Put back the bytes read at entry (not the backup file, which anyone could have changed)."""
        if self.original is None or self.backup is None or self.left:
            return True
        if not self._keep_players_settings():
            return False
        try:
            atomic_write(self.ini, self.original, mode_from=self.backup)
        except OSError as exc:
            self.failed = True
            where = "its folder is gone" if not self.ini.parent.is_dir() else "its folder exists"
            kept = "is there" if self.backup.exists() else "is NOT there either"
            print(f"WARNING the ini was NOT restored: could not write {self.ini} ({exc}). The owner's ini bytes are backed up in "
                  f"{self.backup} (the backup {kept}; {where}). The profile folder may have been moved or removed while the game ran "
                  f"(the exe's /altroot= option moves the whole profile into its alternate root): look for {self.ini.name} and "
                  f"{self.backup.name} there, and put the ini back by hand. Nothing was moved or recovered by this tool.", file=sys.stderr)
            return False
        self.log(f"restored ini ({self.ini.name}, the bytes backed up in {self.backup.name})")
        return True

    def leave(self, why: str = "the game is still running and rewrites it on exit") -> None:
        """A game is, or may be, up: do not restore, keep the backup."""
        self.left = True
        self.log(f"ini NOT restored ({why}); the backup is {self.backup}")

    def __exit__(self, *exc: object) -> None:
        if self.left or self.backup is None:
            return
        if self.restore():
            try:
                verified = self.ini.read_bytes() == self.original
            except OSError:
                verified = False
            if verified and self.keep_backup():   # a game may still come up and rewrite the ini
                self.log(f"the ini backup is kept, because a launch's game was never seen: {self.backup}")
            elif verified:  # a verified restore makes the backup redundant: do not litter the owner's folder
                self.backup.unlink(missing_ok=True)


# --------------------------------------------------------------------------------------------- wait

def stable_file(path: pathlib.Path, sleep: Callable[[float], None] = time.sleep) -> bool:
    """True once the file exists and its size has settled (two reads, 0.4s apart, agree and > 0)."""
    try:
        a = path.stat().st_size
    except OSError:
        return False
    if a == 0:
        return False
    sleep(0.4)
    try:
        b = path.stat().st_size
    except OSError:
        return False
    return a == b


def wait_until(
    check: Callable[[], str | None],
    timeout: float,
    launch_proc: subprocess.Popen | None,
    what: str,
    poll: float = 2.0,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> str:
    """Poll ``check`` until it returns a reason (a non-empty string), which is returned.

    Raises RunError(EXIT_EXITED) when the launch process ends first (after one last ``check``, since the awaited
    thing may race the process teardown) and RunError(EXIT_TIMEOUT) when ``timeout`` seconds pass. ``what`` names
    the awaited thing in those messages.
    """
    deadline = clock() + timeout
    while clock() < deadline:
        reason = check()
        if reason:
            return reason
        if launch_proc is not None and launch_proc.poll() is not None:
            reason = check()
            if reason:
                return reason
            raise RunError(
                f"the launch process exited (code {launch_proc.returncode}) before {what}", EXIT_EXITED)
        sleep(poll)
    raise RunError(f"timed out after {timeout:.0f}s waiting for {what}", EXIT_TIMEOUT)


# ------------------------------------------------------------------------------------------- launch

@dataclass
class Launch:
    """Everything resolved for one launch configuration (``resolve_launch``)."""

    exe: pathlib.Path
    proton: pathlib.Path
    runtime_entries: list[pathlib.Path]
    no_runtime: bool
    compatdata: pathlib.Path
    steam_root: pathlib.Path
    ini: pathlib.Path
    docs: pathlib.Path
    mod_arg: str
    notes: list[str] = field(default_factory=list)

    @property
    def game_dir(self) -> pathlib.Path:
        return self.exe.parent

    def runtime_note(self) -> str:
        if self.runtime_entries:
            return "Steam Linux Runtime: " + " -> ".join(e.parent.name for e in self.runtime_entries)
        if self.no_runtime:
            return "(--no-runtime: Proton invoked directly, not through a Steam Linux Runtime)"
        return "(Proton declares no required runtime; invoked directly)"


def add_launch_arguments(p: argparse.ArgumentParser) -> None:
    """The launch options every launching tool takes (same names, same defaults)."""
    p.add_argument("--exe", default=str(DEFAULT_EXE), help="path to Civ4BeyondSword.exe")
    p.add_argument("--proton", help="path to the proton script (default: the compat tool config.vdf maps 8800 to -- "
                                    "GE-Proton11-11 -- NOT Proton Experimental)")
    p.add_argument("--no-runtime", dest="no_runtime", action="store_true",
                   help="invoke Proton directly instead of through its required Steam Linux Runtime; for debugging")
    p.add_argument("--runtime", help="force a Steam Linux Runtime _v2-entry-point (default: the runtime the Proton's "
                                     "toolmanifest requires, located across all Steam libraries)")
    p.add_argument("--config-vdf", dest="config_vdf",
                   help="path to Steam's config.vdf (default: ~/.steam/steam/config/config.vdf); used to resolve the "
                        "compat tool for 8800")
    p.add_argument("--compatdata", default=str(DEFAULT_COMPATDATA), help="the app's compatdata dir (8800)")
    p.add_argument("--steam-root", dest="steam_root", default=str(DEFAULT_STEAM_ROOT), help="Steam client root")
    p.add_argument("--ini", help="path to CivilizationIV.ini (default: under the compatdata prefix)")
    p.add_argument("--mod-name", default=DEFAULT_MOD_NAME,
                   help=f"the mod's folder name; the mod arg becomes 'mod= mods\\<name>', one word, the form of "
                        f"a mod's own launcher batch file (default {DEFAULT_MOD_NAME or 'none'})")
    p.add_argument("--mod-arg", help=r"override the whole mod argument (default: 'mod= mods\<name>', "
                                     r"one word); "
                                     "empty string launches unmodded")


def check_game_exe(exe: pathlib.Path, steam_root: pathlib.Path) -> pathlib.Path:
    """The resolved exe, after checking that it is Civ4BeyondSword.exe inside app 8800's install folder (so a typo or
    an odd --exe never makes a tool install or launch beside some other file). RunError(EXIT_USAGE) otherwise."""
    real = exe.resolve()
    if real.name.lower() != EXE_NAME:
        raise RunError(f"--exe must be Civ4BeyondSword.exe, not {real.name}", EXIT_USAGE)
    install = find_app_installdir(steam_libraries(steam_root), APP_ID)
    if install is None or not real.is_relative_to(install.resolve()):
        raise RunError(f"{real} is not inside the install folder of app {APP_ID} "
                       f"({install if install is not None else 'no appmanifest_' + APP_ID + '.acf found'})", EXIT_USAGE)
    return real


def mod_argument(name: str) -> str:
    """The mod argument as ONE argv word in C2C's own form, ``mod= mods\\<name>`` (Caveman2Cosmos' published
    ``LaunchC2C.bat`` starts the game with ``"mod= mods\\Caveman2Cosmos"``). Wine quotes the word, because it has a
    space, and the quote ends the mod value. The earlier unquoted ``mod=\\<name>`` failed as soon as a quoted
    ``/FXSLOAD=<path with spaces>`` followed it: the game read the mod name up to that argument's opening quote and
    reported ``Mods\\Caveman2Cosmos \\ is an invalid mod directory`` (first real run, 2026-11-29; the reading rule is
    inferred from that message, not from the game's code)."""
    return "mod= mods\\" + name


def resolve_launch(args: argparse.Namespace) -> Launch:
    """Resolve the launch options into a ``Launch``; raises RunError on anything missing (before any change)."""
    exe = pathlib.Path(args.exe)
    compatdata = pathlib.Path(args.compatdata)
    steam_root = pathlib.Path(args.steam_root)
    config_vdf = pathlib.Path(args.config_vdf) if args.config_vdf else DEFAULT_CONFIG_VDF
    try:
        docs = common.resolve_case(compatdata, tuple(DOCS_REL.split("/")))
    except common.HarnessError as exc:
        raise RunError(str(exc), exc.code) from exc
    ini = pathlib.Path(args.ini) if args.ini else docs / "CivilizationIV.ini"
    if args.proton:
        proton = pathlib.Path(args.proton)
    else:
        found = resolve_proton(steam_root, APP_ID, config_vdf)
        if found is None:
            raise RunError(
                "could not resolve the Proton compat tool for appid 8800 from "
                f"{config_vdf} or the known GE-Proton path; pass --proton explicitly", EXIT_IO)
        proton = found
    runtime_entries: list[pathlib.Path] = []
    if not args.no_runtime:
        runtime_entries = [pathlib.Path(args.runtime)] if args.runtime else runtime_chain(proton, steam_root)
    if args.mod_arg is not None:
        mod_arg = args.mod_arg
    elif args.mod_name:
        mod_arg = mod_argument(args.mod_name)
    else:
        mod_arg = ""
    for label, p in (("exe", exe), ("proton", proton), ("ini", ini)):
        if not p.exists():
            raise RunError(f"{label} not found: {p}", EXIT_IO)
    if not compatdata.is_dir():
        raise RunError(f"compatdata dir not found: {compatdata}", EXIT_IO)
    exe = check_game_exe(exe, steam_root)
    return Launch(exe=exe, proton=proton, runtime_entries=runtime_entries, no_runtime=bool(args.no_runtime),
                  compatdata=compatdata, steam_root=steam_root, ini=ini, docs=docs, mod_arg=mod_arg)


GAME_WATCH_SECONDS = waits.GAME_WATCH   # 120 s: the game's process was recorded 4 to 7 s after the launch (n=28, warm); kept wide, it only costs time on a failed launch (waits.py)


def watch_game(run_dir: pathlib.Path, launcher_pid: int, launched_epoch: float, state_fn: Callable[[], object] | None = None,
               timeout: float = GAME_WATCH_SECONDS, poll: float = 1.0, sleep: Callable[[float], None] = time.sleep,
               clock: Callable[[], float] = time.monotonic, log: Callable[[str], None] | None = None) -> bool:
    """Wait for the game this launch started and record it in the run folder (``run_record.record_game``): the one running game, taken
    from the status detector (`civ4-test status`'s own), whose /proc start time is not before the launch. A game that was already running
    is never recorded (it started before the launch), and one that is gone at a second look (``common.games_up``: a passing zombie) is no
    game. True once recorded, False on a timeout; a relaunch of the same run records again."""
    import run_lock  # noqa: PLC0415

    log = log or (lambda m: print(m, file=sys.stderr, flush=True))
    run_dir = pathlib.Path(run_dir)
    watch_start = clock()
    deadline = watch_start + timeout
    others = False   # anything else seen up meanwhile: the saves guard then does not take the recorded game for the launch's own
    while clock() < deadline:
        games = games_up(state_fn)
        if len(games) == 1 and games[0][0]:
            pid, start = games[0]
            epoch = run_lock.pid_start_epoch(pid)
            if start is not None and epoch is not None and epoch >= launched_epoch:
                try:
                    run_record.record_game(run_dir, pid, start, launcher_pid, launched_epoch, others=others)
                except OSError as exc:
                    log(f"launch: the game's pid could not be recorded in {run_dir} ({exc}); a tool that needs the run's game will refuse")
                    return False
                log(f"launch: recorded the run's game, pid {pid} (start time {start}), in {run_record.game_path(run_dir)}; "
                    f"launcher to pid {clock() - watch_start:.0f} s (bound {timeout:.0f} s)")
                return True
            others = True
        elif games:
            others = True
        sleep(poll)
    log(f"launch: no game that started after the launch appeared in {timeout:.0f} s; the run's game is not recorded")
    return False


def shq(s: str) -> str:
    """Shell-quote one word for display."""
    return s if re.fullmatch(r"[A-Za-z0-9_@%+=:,./-]+", s) else "'" + s.replace("'", "'\\''") + "'"


def windows_path_for_game(path: pathlib.Path, compatdata: pathlib.Path,
                          visible_roots: list[pathlib.Path]) -> str | None:
    """The path the game (inside Proton and the runtime container) can open for a host file, or None.

    A file inside the prefix's ``drive_c`` becomes ``C:\\...``; a file under one of ``visible_roots`` (the
    directories the container shares, such as the home directory and PRESSURE_VESSEL_FILESYSTEMS_RW) becomes
    ``Z:\\...`` (Wine's drive for the host root). Anything else is not visible to the game: None.
    """
    p = pathlib.Path(os.path.abspath(path))
    drive_c = pathlib.Path(os.path.abspath(compatdata / PFX_DRIVE_C_REL))
    if p.is_relative_to(drive_c):
        return "C:\\" + "\\".join(p.relative_to(drive_c).parts)
    for root in visible_roots:
        r = pathlib.Path(os.path.abspath(root))
        if p.is_relative_to(r):
            return "Z:" + str(p).replace("/", "\\")
    return None

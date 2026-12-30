"""Where the harness finds things: an option first, then the environment, then the git-ignored ``harness/local.ini``.

The harness sets no machine default. A sibling checkout, the output folder, the installed mod and the owner's launch
options are all configuration, so nothing here names a path of one machine and the repository stands alone:

=====================  =====================  ==============================  =====================================
what                   option                 environment                     ``local.ini``
=====================  =====================  ==============================  =====================================
output root            ``--work-dir``         ``CIV4_TEST_WORK``              ``[paths] work``
civ4-mod-loader        ``--loader-repo``      ``CIV4ML_REPO``                 ``[paths] loader_repo``
civ4-debug-tools       ``--debug-tools``      ``CIV4DBG_REPO``                ``[paths] debug_tools``
civ4-map-scripts       (none)                 ``CIV4_MAP_SCRIPTS_REPO``       ``[paths] map_scripts_repo``
installed mod          ``--mod-root``         ``CIV4_MOD_ROOT``               ``[paths] mod_root``
save copy folder       ``--save-copy-dir``    ``CIV4_SAVE_COPY_DIR``          ``[paths] save_copy_dir``
optional Heroic reader ``--heroic-module``    ``CIV4_HEROIC_MODULE``          ``[paths] heroic_module``
civ4ml-manager binary  ``--manager-bin``      ``CIV4ML_MANAGER_BIN``          ``[paths] manager_bin``
=====================  =====================  ==============================  =====================================

``[protected]`` holds ``root = <path>`` lines for folders no test file may be
installed into (the installed mod's own folder is always protected); ``[mod] target = <name>`` picks the mod target of
``mods.py`` (default ``c2c``). The file is ``harness/local.ini`` or the one ``CIV4_HARNESS_INI`` names. A relative path
in it is relative to the folder holding the file. The output root defaults to a folder under the user's state
directory, never inside this repository; a root inside any git work tree is refused.

Standard library only.
"""

from __future__ import annotations

import configparser
import os
import pathlib

HARNESS = pathlib.Path(__file__).resolve().parent
ROOT = HARNESS.parent  # the civ4-engine-fixes checkout: this repository's own root

ENV_INI = "CIV4_HARNESS_INI"
ENV_WORK = "CIV4_TEST_WORK"
ENV_LOADER = "CIV4ML_REPO"
ENV_DEBUG_TOOLS = "CIV4DBG_REPO"
ENV_MAP_SCRIPTS = "CIV4_MAP_SCRIPTS_REPO"
ENV_MOD_ROOT = "CIV4_MOD_ROOT"
ENV_SAVE_COPY = "CIV4_SAVE_COPY_DIR"
ENV_HEROIC = "CIV4_HEROIC_MODULE"
ENV_MANAGER = "CIV4ML_MANAGER_BIN"
ENV_MOD_TARGET = "CIV4_MOD_TARGET"
ENV_SPIKES = "CIV4_SPIKES_DIR"
ENV_QUICK_SLOT_NAME = "CIV4_QUICK_SLOT_NAME"

EXIT_USAGE = 2


class ConfigError(Exception):
    """A missing or unusable setting, with the message the user sees (exit code 2)."""

    code = EXIT_USAGE


def ini_path() -> pathlib.Path:
    """The configuration file: ``CIV4_HARNESS_INI``, else ``harness/local.ini`` (it need not exist)."""
    given = os.environ.get(ENV_INI)
    return pathlib.Path(given) if given else HARNESS / "local.ini"


def read_ini(path: pathlib.Path | None = None) -> configparser.ConfigParser:
    """The parsed file (empty when absent). Names keep their case."""
    parser = configparser.ConfigParser(interpolation=None, allow_no_value=False)
    parser.optionxform = str  # type: ignore[assignment,method-assign]
    where = path or ini_path()
    try:
        with open(where, encoding="utf-8") as fh:
            parser.read_file(fh)
    except FileNotFoundError:
        return parser
    except (OSError, configparser.Error) as exc:
        raise ConfigError(f"cannot read {where}: {exc}") from exc
    return parser


def _from_ini(section: str, key: str) -> pathlib.Path | None:
    ini = read_ini()
    if not ini.has_option(section, key):
        return None
    text = ini.get(section, key).strip()
    if not text:
        return None
    path = pathlib.Path(os.path.expanduser(text))
    return path if path.is_absolute() else pathlib.Path(os.path.normpath(ini_path().resolve().parent / path))


def setting(explicit: str | os.PathLike[str] | None, env: str, key: str) -> pathlib.Path | None:
    """One path setting: the option, else the environment variable, else ``[paths] <key>``; None when none is set."""
    if explicit:
        return pathlib.Path(explicit)
    if os.environ.get(env):
        return pathlib.Path(os.environ[env])
    return _from_ini("paths", key)


def need(path: pathlib.Path | None, what: str, option: str, env: str, key: str) -> pathlib.Path:
    """``path`` or a ConfigError naming the three places to set it."""
    if path is None:
        raise ConfigError(f"no {what}: pass {option}, set {env}, or set `{key}` under [paths] in {ini_path().name}")
    return path


def loader_repo(explicit: str | os.PathLike[str] | None = None) -> pathlib.Path | None:
    return setting(explicit, ENV_LOADER, "loader_repo")


def debug_tools(explicit: str | os.PathLike[str] | None = None) -> pathlib.Path | None:
    return setting(explicit, ENV_DEBUG_TOOLS, "debug_tools")


def map_scripts_repo(explicit: str | os.PathLike[str] | None = None) -> pathlib.Path | None:
    """The civ4-map-scripts checkout, whose ``build/stage/<pack id>`` folders are the pack stages (``--stage pack:<id>``)."""
    return setting(explicit, ENV_MAP_SCRIPTS, "map_scripts_repo")


def mod_root(explicit: str | os.PathLike[str] | None = None) -> pathlib.Path | None:
    return setting(explicit, ENV_MOD_ROOT, "mod_root")


def save_copy_dir(explicit: str | os.PathLike[str] | None = None) -> pathlib.Path | None:
    """The save-copy folder, made absolute here once (against the cwd), so every path built from it (the launch's copy, the one the run records
    for its cleanup) is the same string."""
    path = setting(explicit, ENV_SAVE_COPY, "save_copy_dir")
    return None if path is None else pathlib.Path(os.path.abspath(path))


def spikes_dir(explicit: str | os.PathLike[str] | None = None) -> pathlib.Path | None:
    """Where `pack-spikes` keeps its placement ledger, run folders and captures (outside every repository)."""
    return setting(explicit, ENV_SPIKES, "spikes_dir")


def quick_slot_name(explicit: str | None = None) -> str | None:
    """The quick-save file's name inside the profile's `Saves/single/quick/` once S5 has observed it: the option, ``CIV4_QUICK_SLOT_NAME``,
    ``[quick_slot] name``; None while it is unknown. A plain name, not a path (``quick_slot.place`` refuses any separator)."""
    if explicit:
        return explicit
    if os.environ.get(ENV_QUICK_SLOT_NAME):
        return os.environ[ENV_QUICK_SLOT_NAME]
    ini = read_ini()
    if ini.has_option("quick_slot", "name") and ini.get("quick_slot", "name").strip():
        return ini.get("quick_slot", "name").strip()
    return None


def heroic_module(explicit: str | os.PathLike[str] | None = None) -> pathlib.Path | None:
    return setting(explicit, ENV_HEROIC, "heroic_module")


def manager_bin(explicit: str | os.PathLike[str] | None = None) -> pathlib.Path | None:
    """The civ4ml-manager command line the harness drives (CEF-007): the option, ``CIV4ML_MANAGER_BIN``, ``[paths] manager_bin``, else the
    ``civ4ml-manager`` found on ``PATH`` (the installed CLI); None when there is none."""
    return manager_choice(explicit)[0]


def manager_choice(explicit: str | os.PathLike[str] | None = None) -> tuple[pathlib.Path | None, str]:
    """``manager_bin`` and where it came from: ``--manager-bin``, ``CIV4ML_MANAGER_BIN``, ``[paths] manager_bin``, ``PATH`` (the installed
    CLI, the fallback a run must name), or ``none``."""
    if explicit:
        return pathlib.Path(explicit), "--manager-bin"
    if os.environ.get(ENV_MANAGER):
        return pathlib.Path(os.environ[ENV_MANAGER]), ENV_MANAGER
    ini = _from_ini("paths", "manager_bin")
    if ini is not None:
        return ini, "[paths] manager_bin"
    import shutil  # noqa: PLC0415

    on_path = shutil.which("civ4ml-manager")
    return (pathlib.Path(on_path), "PATH") if on_path else (None, "none")


def engine_fixes_root() -> pathlib.Path:
    """The civ4-engine-fixes checkout this harness lives in (its ``build/`` and ``stage/`` are read from here)."""
    return ROOT


def default_work() -> pathlib.Path:
    """The output root when nothing sets one: ``$XDG_STATE_HOME/civ4-test``, else ``~/.local/state/civ4-test``."""
    state = os.environ.get("XDG_STATE_HOME")
    base = pathlib.Path(state) if state else pathlib.Path(os.path.expanduser("~")) / ".local" / "state"
    return base / "civ4-test"


def inside_git_work_tree(path: pathlib.Path) -> pathlib.Path | None:
    """The nearest ancestor of ``path`` (or ``path``) holding a ``.git``, else None. A run's output never goes there."""
    here = path.resolve()
    for cand in (here, *here.parents):
        if os.path.lexists(cand / ".git"):
            return cand
    return None


def work_dir(explicit: str | os.PathLike[str] | None = None) -> pathlib.Path:
    """The output root (ledger, runs, records, captures): the option, ``CIV4_TEST_WORK``, ``[paths] work``, else a state
    folder outside this repository. Refused inside a git work tree: run output is never committed."""
    path = setting(explicit, ENV_WORK, "work") or default_work()
    repo = inside_git_work_tree(path)
    if repo is not None:
        raise ConfigError(f"the output root {path} is inside the git work tree {repo}: run output is never committed "
                          f"(set {ENV_WORK} or `work` under [paths] to a folder outside every repository)")
    return path


def protected_roots() -> list[pathlib.Path]:
    """``[protected] root = <path>`` lines (one or several): folders no test file is ever installed into."""
    ini = read_ini()
    if not ini.has_section("protected"):
        return []
    out: list[pathlib.Path] = []
    base = ini_path().resolve().parent
    for key, value in ini.items("protected"):
        if not key.startswith("root"):
            continue
        for line in value.splitlines():
            line = line.strip()
            if line:
                path = pathlib.Path(os.path.expanduser(line))
                out.append(path if path.is_absolute() else pathlib.Path(os.path.normpath(base / path)))
    return out


def mod_target_name() -> str:
    """The mod target (``mods.py``): ``CIV4_MOD_TARGET``, else ``[mod] target``, else ``c2c``."""
    if os.environ.get(ENV_MOD_TARGET):
        return os.environ[ENV_MOD_TARGET]
    ini = read_ini()
    if ini.has_option("mod", "target"):
        return ini.get("mod", "target").strip() or "c2c"
    return "c2c"


class _NoHeroic:
    """Stands in for the optional Heroic reader when none is configured: plain values still read, any use stops."""

    AVAILABLE = False
    DEFAULT_APP_NAME = ""

    def __getattr__(self, name: str):
        if name.startswith("__"):
            raise AttributeError(name)

        def refuse(*_a, **_k):
            raise ConfigError(
                f"the Heroic reader (heroic.{name}) is needed for the GOG paths (--target gog) and is not "
                f"configured: set {ENV_HEROIC} or `heroic_module` under [paths] in {ini_path().name} to a module "
                "that provides it (it is not part of this repository)")

        return refuse


def load_heroic(path: str | os.PathLike[str] | None = None):
    """The optional Heroic reader: the module file ``CIV4_HEROIC_MODULE`` / ``[paths] heroic_module`` names, loaded as
    ``heroic`` (it imports this harness's own ``launch`` and ``common``), else a stand-in that refuses on use."""
    where = heroic_module(path)
    if where is None:
        return _NoHeroic()
    import importlib.util  # noqa: PLC0415
    import sys  # noqa: PLC0415

    if str(HARNESS) not in sys.path:
        sys.path.insert(0, str(HARNESS))
    spec = importlib.util.spec_from_file_location("heroic", where)
    if spec is None or spec.loader is None or not pathlib.Path(where).is_file():
        raise ConfigError(f"the Heroic module {where} cannot be loaded")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["heroic"] = mod
    spec.loader.exec_module(mod)
    mod.AVAILABLE = True
    return mod


def saves_run_dir() -> pathlib.Path:
    """Where the FIX-001 saves-session driver writes its log, verdicts and view file: ``<work>/saves-prep/run``."""
    return work_dir() / "saves-prep" / "run"


def spike_saves_dir() -> pathlib.Path:
    """The records and marker lists ``spike make-save`` / ``place-markers`` write: ``<work>/spike-saves``."""
    return work_dir() / "spike-saves"


def captures_dir() -> pathlib.Path:
    """Screen captures of the saves session: ``<work>/ig-captures-saves``."""
    return work_dir() / "ig-captures-saves"

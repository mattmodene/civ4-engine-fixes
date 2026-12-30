"""The map script a new game starts with, as a run places it: the script named directly, the size probe, or a run-scoped wrapper.

``civ4-test new-game`` (and ``make-save`` on it) take any map script by name, an optional size and optional custom-option defaults:

* **direct** (no size, no option, no census): the ini's ``[GAME] Map`` is the script's own name and nothing is placed;
* **probe** (``SizeProbe``): the size probe copy with the size set (``probe_size.write_probe``), placed as ``SizeProbe.py``;
* **wrapper** (any other script with a size, an option or a census): ``probe/MapScriptWrapper.py`` with its settings filled in, placed as
  ``CefNewGame.py`` beside the mod's map scripts, and the ini's ``Map`` is ``CefNewGame``. The wrapper delegates every function to the
  target (it imports the installed mod's own script by its name through the game's importer, as the game itself does; if that fails it reads
  the file at the absolute path written into the copy) and pins only ``getGridSize`` (the size in cells of 4 plots) and
  ``getCustomMapOptionDefault`` (the named options). No line of the target is copied (a scan test holds it).
  With a ``Census`` (``civ4-test map-census``) the copy also carries civ4-map-scripts' own census module and the variables it reads: a
  pack stage never holds that file, and the manager's launch hands no environment on. It stays the one placed file.

The copy is written into the run folder first and placed through the per-file placement ledger (``placement.install``; a run-scoped
artefact of CEF-007 item 11), never over a file in the way, and removed after the launch or by ``civ4-test spike uninstall --ledger``.
The target is looked up only in the installed mod (``PrivateMaps``, then ``PublicMaps``). The wrapper never looks for it from its own
``__file__``: the game gives a map script ``assets/<name>.py``, which is not its place. A map script that does not load does not stop the
game, which starts a map of its own instead: ``GameLogs`` finds that in the game's Python logs. Standard library only.
"""

from __future__ import annotations

import dataclasses
import hashlib
import keyword
import os
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))  # python3 -I does not add the script folder
import probe_size as ps  # noqa: E402
from common import HarnessError  # noqa: E402

EXIT_USAGE, EXIT_REFUSED = 2, 4
WRAPPER_NAME = "CefNewGame"
WRAPPER_FILE = WRAPPER_NAME + ".py"
TEMPLATE = HERE / "probe" / "MapScriptWrapper.py"
MAP_FOLDERS = ("PrivateMaps", "PublicMaps")      # where an installed mod keeps its map scripts, in lookup order
OPTION_INDEX_MAX, OPTION_VALUE_MAX = 63, 255
NAME_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*")

# The setting lines of the template, each set exactly once (``wrapper_text``).
SETTINGS = {
    "TARGET": re.compile(r'^TARGET = ""$', re.MULTILINE),
    "TARGET_PATH": re.compile(r'^TARGET_PATH = ""$', re.MULTILINE),
    "TARGET_IMPORT": re.compile(r"^    pass  # import TARGET$", re.MULTILINE),
    "GRID_CELLS": re.compile(r"^GRID_CELLS = None$", re.MULTILINE),
    "OPTION_DEFAULTS": re.compile(r"^OPTION_DEFAULTS = \{\}$", re.MULTILINE),
    "CENSUS_ENV": re.compile(r"^CENSUS_ENV = \{\}$", re.MULTILINE),
    "CENSUS_MODULE": re.compile(r'^CENSUS_MODULE = ""$', re.MULTILINE),
    "CENSUS_SOURCE": re.compile(r'^CENSUS_SOURCE = ""$', re.MULTILINE),
}


@dataclasses.dataclass
class Census:
    """What the wrapper brings the target for a census: ``module`` (the full name the target imports), its source text, and the environment
    variables it reads (None: unset, whatever the game inherited)."""

    module: str
    source: str
    env: dict[str, str | None]

    def lines(self) -> dict[str, str]:
        """The three setting lines, as plain ASCII literals. The game's Python 2.4 reads a text as bytes, so nothing else is let through."""
        for text in (self.module, self.source, *self.env, *(v for v in self.env.values() if v is not None)):
            if not text.isascii():
                raise HarnessError(f"the census settings must be ASCII for the game's Python: {ascii(text)[:120]}", EXIT_REFUSED)
        source = "".join(line + "\n" for line in self.source.splitlines())   # 2.4's compile() takes only \n, and wants the last one
        return {"CENSUS_ENV": f"CENSUS_ENV = {dict(sorted(self.env.items()))!r}", "CENSUS_MODULE": f"CENSUS_MODULE = {self.module!r}",
                "CENSUS_SOURCE": f"CENSUS_SOURCE = {source!r}"}


@dataclasses.dataclass
class MapPlan:
    """What a new game's map script is: ``kind`` direct, probe or wrapper; ``ini_map`` the ``[GAME] Map`` value; ``target`` the script
    asked for; ``place`` the copy in the run folder to place (None: nothing is placed) as ``dest`` in the mod's ``PrivateMaps``."""

    kind: str
    ini_map: str
    target: str
    size: tuple[int, int] | None
    options: dict[int, int]
    place: pathlib.Path | None = None
    dest: str | None = None
    target_file: pathlib.Path | None = None
    census: bool = False

    def describe(self) -> str:
        size = f"{self.size[0]}x{self.size[1]} plots" if self.size else "the script's own size"
        opts = ", ".join(f"option {i} = {v}" for i, v in sorted(self.options.items())) or "the script's own option defaults"
        if self.kind == "direct":
            return f"map script {self.target} as it is ({size}, {opts}); nothing placed"
        if self.kind == "probe":
            return f"the size probe {ps.PROBE_FILE} with {size} set, placed into PrivateMaps through the ledger"
        extra = ", with the census" if self.census else ""
        return (f"the wrapper {WRAPPER_FILE} over {self.target} ({self.target_file}): {size}, {opts}{extra}; placed into PrivateMaps through "
                "the ledger")


def parse_options(items: list[str] | None) -> dict[int, int]:
    """``INDEX=VALUE`` strings (``--map-option``) to {index: value}; whole numbers only, one value per index."""
    out: dict[int, int] = {}
    for item in items or []:
        m = re.fullmatch(r"([0-9]+)=([0-9]+)", item.strip())
        if m is None:
            raise HarnessError(f"--map-option wants INDEX=VALUE (whole numbers, the option's index and the index of its value): {item!r}",
                               EXIT_USAGE)
        i, v = int(m.group(1)), int(m.group(2))
        if i > OPTION_INDEX_MAX or v > OPTION_VALUE_MAX:
            raise HarnessError(f"--map-option {item!r}: an index is at most {OPTION_INDEX_MAX} and a value at most {OPTION_VALUE_MAX}",
                               EXIT_USAGE)
        if i in out:
            raise HarnessError(f"--map-option names option {i} twice", EXIT_USAGE)
        out[i] = v
    return out


def check_name(name: str) -> str:
    if not NAME_RE.fullmatch(name or ""):
        raise HarnessError(f"--map-script must be a map script's module name (letters, digits, '_', '.', '-'): {name!r}", EXIT_USAGE)
    return name


def find_target(mod_root: pathlib.Path, name: str) -> pathlib.Path:
    """The installed mod's ``<folder>/<name>.py`` (PrivateMaps first). Read only; refuses a link or a missing file."""
    for folder in MAP_FOLDERS:
        path = mod_root / folder / f"{name}.py"
        if os.path.lexists(path):
            if path.is_symlink() or not path.is_file():
                raise HarnessError(f"the map script {path} is not a regular file", EXIT_REFUSED)
            return path
    raise HarnessError(f"no map script {name}.py in the installed mod ({' or '.join(str(mod_root / f) for f in MAP_FOLDERS)}); the "
                       "wrapper delegates only to a script of the installed mod", EXIT_REFUSED)


def game_path(path: pathlib.Path) -> str:
    """A host file as the game opens it: on ``Z:``, Wine's drive for the host's root, with every link resolved (the mod folder may be reached
    through one). Empty for a path the game's Python 2.4 could not read as plain text; the import by name does not need it."""
    text = "Z:" + str(path.resolve()).replace("/", "\\")
    return text if text.isascii() and text.isprintable() else ""


def wrapper_text(template: str, target: str, target_path: str, grid_cells: tuple[int, int] | None, options: dict[int, int],
                 census: Census | None = None) -> str:
    """The template with its settings set. Each setting line must be there exactly once, else nothing is made. The values are plain
    literals (a validated name, a path as ``game_path`` gives it, integers), so the copy stays Python 2.4."""
    check_name(target)
    values = {
        "TARGET": f'TARGET = "{target}"',
        "TARGET_PATH": f"TARGET_PATH = {target_path!r}",
        # a name that cannot stand in an import statement is loaded by its path
        **({"TARGET_IMPORT": f"    import {target}"} if target.isidentifier() and not keyword.iskeyword(target) else {}),
        "GRID_CELLS": "GRID_CELLS = None" if grid_cells is None else f"GRID_CELLS = ({int(grid_cells[0])}, {int(grid_cells[1])})",
        "OPTION_DEFAULTS": "OPTION_DEFAULTS = {" + ", ".join(f"{int(i)}: {int(v)}" for i, v in sorted(options.items())) + "}",
        **(census.lines() if census is not None else {}),
    }
    text = template
    for key, pattern in SETTINGS.items():
        if len(pattern.findall(text)) != 1:
            raise HarnessError(f"the wrapper template has no single {key} line to set; nothing placed", EXIT_REFUSED)
        if key in values:
            text = pattern.sub(lambda _m, v=values[key]: v, text, count=1)
    return text


def write_wrapper(template: pathlib.Path, target_file: pathlib.Path, size: tuple[int, int] | None, options: dict[int, int],
                  out_dir: pathlib.Path, census: Census | None = None) -> pathlib.Path:
    """The wrapper copy in the run's own folder ``out_dir`` (never the game folder)."""
    if template.is_symlink() or not template.is_file():
        raise HarnessError(f"the wrapper template {template} is not a regular file", EXIT_REFUSED)
    cells = (size[0] // 4, size[1] // 4) if size else None
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / WRAPPER_FILE
    out.write_text(wrapper_text(template.read_text(encoding="utf-8"), target_file.stem, game_path(target_file), cells, options, census),
                   encoding="utf-8")
    return out


def plan(map_script: str, size: tuple[int, int] | None, options: dict[int, int], mod_root: pathlib.Path, out_dir: pathlib.Path,
         probe_source: pathlib.Path = ps.DEFAULT_PROBE_SOURCE, template: pathlib.Path = TEMPLATE, write: bool = True,
         census: Census | None = None) -> MapPlan:
    """Decide the map script of a new game and write the copy to place into ``out_dir`` (``write=False``: decide only, for a dry run)."""
    name = check_name(map_script)
    if name in ps.PROBE_NAMES:
        if census is not None:
            raise HarnessError("the size probe has no census; name the map script to take it from", EXIT_USAGE)
        if options:
            raise HarnessError("the size probe takes its size from --size; --map-option does not apply to it", EXIT_USAGE)
        place = ps.write_probe(probe_source, size, out_dir) if write else None
        return MapPlan("probe", ps.PROBE_PROFILE, ps.PROBE_PROFILE, size, {}, place, ps.PROBE_FILE)
    if name == WRAPPER_NAME:
        raise HarnessError(f"{WRAPPER_NAME} is the wrapper's own name; name the script it should wrap", EXIT_USAGE)
    if size is None and not options and census is None:
        return MapPlan("direct", name, name, None, {})
    target_file = find_target(mod_root, name)
    place = write_wrapper(template, target_file, size, options, out_dir, census) if write else None
    return MapPlan("wrapper", WRAPPER_NAME, name, size, dict(options), place, WRAPPER_FILE, target_file, census is not None)


class GameLogs:
    """The game's Python logs, read for one thing: did this session's game fail to load its map script? Read only.

    Made before the launch. A log the game has not written since then holds older sessions only and is not read. The game starts its logs
    anew at every start, but that is observed, not promised: a log that still begins with all it held before counts from there on, unless
    another one shows that this session started them anew."""

    ERR, DBG = "PythonErr.log", "PythonDbg.log"

    def __init__(self, folder: pathlib.Path) -> None:
        self.folder = folder
        self.before = {name: self._state(name) for name in (self.ERR, self.DBG)}

    def _state(self, name: str, size: int | None = None) -> tuple[int, int, str] | None:
        """(time of the last write, size, sha256 of the first ``size`` bytes: all of them by default), or None for a file that is not there."""
        try:
            with open(self.folder / name, "rb") as fh:
                st = os.fstat(fh.fileno())
                left, digest = st.st_size if size is None else size, hashlib.sha256()
                while left > 0 and (block := fh.read(min(left, 1 << 20))):
                    digest.update(block)
                    left -= len(block)
                return st.st_mtime_ns, st.st_size, digest.hexdigest()
        except OSError:
            return None

    def _starts(self) -> dict[str, int]:
        """Where this session's lines begin, for each log it has written."""
        starts, anew = {}, False
        for name, old in self.before.items():
            now = self._state(name)
            if now is None or now == old:
                continue
            kept = old is not None and now[1] > old[1] and (self._state(name, old[1]) or now)[2] == old[2]
            starts[name] = old[1] if kept and old is not None else 0
            anew = anew or (old is not None and not kept)
        return dict.fromkeys(starts, 0) if anew else starts

    def _lines(self, name: str, start: int):
        with open(self.folder / name, "rb") as fh:
            fh.seek(start)
            for raw in fh:
                line = raw.decode("latin-1").strip()
                if line:
                    yield line

    def failure(self, script: str) -> str | None:
        """The lines that say this session's game could not load ``script``, or that the wrapper logged an error; None: there are none."""
        found: list[str] = []
        starts = self._starts()
        try:
            if self.DBG in starts:
                found += [line for line in self._lines(self.DBG, starts[self.DBG]) if line.startswith(f"[{WRAPPER_NAME}] ERROR")]
            last = ""
            for line in self._lines(self.ERR, starts[self.ERR]) if self.ERR in starts else ():
                if line == f"Failed to load python module {script}.":
                    found += [last, line] if re.match(r"(?!ERR:)[\w.]+: ", last) else [line]
                    break
                last = line
        except OSError:
            pass     # what could be read counts
        return " / ".join(f"`{line[:300]}`" for line in dict.fromkeys(found)) or None


def files(p: MapPlan, maps_dir: pathlib.Path) -> list[tuple[str, pathlib.Path, str]]:
    """The placement ``Files`` of a plan (none for a direct script), refusing anything in the way."""
    if p.place is None or p.dest is None:
        return []
    return ps.map_files(p.place, maps_dir, p.dest)

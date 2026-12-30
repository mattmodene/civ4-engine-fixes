"""The size probe map script (``probe/SizeProbe.py``) as a run places it: its names, the ``WxH`` sizes it takes, and the copy with the size set.

A game started through civ4ml-manager inherits no environment variable from the harness, so the size reaches the probe in the copy the
run places: ``probe_text`` sets the probe's ``FIXED_PLOTS`` line to ``"WxH"`` (``SIZEPROBE_PLOTS`` in the game's own environment still
wins, which is how ``probe/multi_maps.py`` switches sizes from inside the game). The copy goes into the installed mod's ``PrivateMaps/``
through the per-file ledger (``placement.install``; a run-scoped artefact of CEF-007), never over a file in the way, and is removed after
the run or by ``civ4-test spike uninstall --ledger``. Standard library only.
"""

from __future__ import annotations

import os
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))  # python3 -I does not add the script folder
from common import HarnessError  # noqa: E402
from saves import PART_SUFFIX, sha256_file  # noqa: E402

EXIT_USAGE, EXIT_REFUSED = 2, 4
PROBE_PROFILE, PROBE_FILE = "SizeProbe", "SizeProbe.py"
# Saves made before the probe was renamed store the old map script name (data, not code): still accepted wherever a save is identified.
PROBE_LEGACY_NAMES = ("C2C_SizeProbe",)
PROBE_NAMES = (PROBE_PROFILE, *PROBE_LEGACY_NAMES)
PROBE_SIZE_ENV = "SIZEPROBE_PLOTS"
DEFAULT_PROBE_SOURCE = HERE / "probe" / PROBE_FILE
PROBE_SIZE_MIN, PROBE_SIZE_MAX = 16, 512
FIXED_LINE = re.compile(r'^FIXED_PLOTS = ""(?P<rest>.*)$', re.MULTILINE)


def parse_probe_size(text: str) -> tuple[int, int]:
    """`WxH` in plots for the size probe: whole 4-plot cells, each side PROBE_SIZE_MIN to PROBE_SIZE_MAX."""
    m = re.fullmatch(r"([0-9]+)x([0-9]+)", text.strip().lower())  # [0-9], not \d: \d takes non-ASCII digits
    if m is None:
        raise HarnessError(f"--probe-size must look like 256x204 (width x height in plots): {text!r}", EXIT_USAGE)
    w, h = int(m.group(1)), int(m.group(2))
    for v in (w, h):
        if v % 4 or not PROBE_SIZE_MIN <= v <= PROBE_SIZE_MAX:
            raise HarnessError(f"--probe-size: each side must be a multiple of 4 from {PROBE_SIZE_MIN} to "
                               f"{PROBE_SIZE_MAX} plots: {text!r}", EXIT_USAGE)
    return w, h


def size_problem(size: tuple[int, int] | None, probe: dict[str, int]) -> str | None:
    """Why a loaded map is not the requested size (None: it is, or no size was requested)."""
    if size is None:
        return None
    got = (probe.get("grid_w"), probe.get("grid_h"))
    if got == size:
        return None
    return (f"the loaded map is {got[0]}x{got[1]} plots, not the requested {size[0]}x{size[1]} (was the map "
            f"`{PROBE_PROFILE}` picked on the setup screen?); not saving")


def probe_text(source: str, size: tuple[int, int] | None) -> str:
    """The probe's text with its ``FIXED_PLOTS`` line set to ``size`` (unchanged for None). Raises when the line is not there exactly once."""
    if size is None:
        return source
    found = FIXED_LINE.findall(source)
    if len(found) != 1:
        raise HarnessError('the size probe has no single `FIXED_PLOTS = ""` line to set the size in; not placed', EXIT_REFUSED)
    return FIXED_LINE.sub(lambda m: f'FIXED_PLOTS = "{size[0]}x{size[1]}"' + m.group("rest"), source, count=1)


def write_probe(source: pathlib.Path, size: tuple[int, int] | None, out_dir: pathlib.Path) -> pathlib.Path:
    """The copy to place, written into the run's own folder ``out_dir`` (never the game folder): ``SizeProbe.py`` with the size set."""
    if source.is_symlink() or not source.is_file():
        raise HarnessError(f"the size probe {source} is not a regular file", EXIT_REFUSED)
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / PROBE_FILE
    out.write_text(probe_text(source.read_text(encoding="utf-8"), size), encoding="utf-8")
    return out


def map_files(src: pathlib.Path, maps_dir: pathlib.Path, dest: str) -> list[tuple[str, pathlib.Path, str]]:
    """The one map script a run places (the copy ``src``, as ``dest`` in ``maps_dir``) as placement ``Files``, refusing anything already
    in its way (the file, its compiled siblings, an unfinished copy). Used for the size probe and for the map-script wrapper."""
    if src.is_symlink() or not src.is_file():
        raise HarnessError(f"the map script copy {src} is not a regular file", EXIT_REFUSED)
    if maps_dir.is_symlink() or not maps_dir.is_dir():
        raise HarnessError(f"{maps_dir} is not a folder (is --mod-root the installed mod?)", EXIT_REFUSED)
    in_way = [n for n in (dest, dest + "c", dest + "o", dest + PART_SUFFIX) if os.path.lexists(maps_dir / n)]
    if in_way:
        raise HarnessError(f"{', '.join(in_way)} already in {maps_dir} and not placed by this tool; it is never "
                           "overwritten or removed by this tool", EXIT_REFUSED)
    return [(sha256_file(src), src, dest)]


def probe_files(src: pathlib.Path, maps_dir: pathlib.Path) -> list[tuple[str, pathlib.Path, str]]:
    """The size probe copy ``src`` as placement ``Files`` (``map_files`` with the probe's own name)."""
    return map_files(src, maps_dir, PROBE_FILE)

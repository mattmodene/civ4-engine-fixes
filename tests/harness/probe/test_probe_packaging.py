"""Release packaging never takes a file from harness/probe/ (the latitude-rows probe and the size probe are test-only).

`make stage-play` copies only the files that tools/stage-manifest.txt names (tools/stage.sh and the loader's lib-stage.sh),
so the manifest is the whole selection. These tests hold that: no manifest line names the harness, and every source
the manifest names is a built module DLL or a module's default configuration, as its grammar allows (`file` lines name DLLs, `config` lines name default sections that are merged into one civ4ml.ini, `sidecar` lines name a module's metadata sidecar, which only `make stage-play` stages)."""

from __future__ import annotations

import pathlib
import re

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent.parent.parent  # the civ4-engine-fixes checkout
MANIFEST = ROOT / "tools" / "stage-manifest.txt"
PROBE_DIR = ROOT / "harness" / "probe"

LINE = re.compile(r"^(?:file|config|sidecar) (\S+) (\S+)$")
SOURCE_OK = re.compile(r"^(build/[A-Za-z0-9_-]+\.dll"
                       r"|(?:modules/[A-Za-z0-9_-]+|adapters/[A-Za-z0-9_-]+/[A-Za-z0-9_-]+)/[A-Za-z0-9_-]+(?:\.module)?\.ini)$")


def _file_lines():
    out = []
    for raw in MANIFEST.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line and not line.startswith("#"):
            out.append(line)
    return out


def test_the_manifest_has_file_lines_to_check():
    lines = _file_lines()
    assert lines, "the manifest names nothing: the check would pass vacuously"
    assert all(LINE.match(line) for line in lines), [line for line in lines if not LINE.match(line)]


def test_no_manifest_line_names_the_harness_or_the_probe():
    for line in _file_lines():
        assert "harness" not in line, line
        assert "probe" not in line.lower(), line


def test_every_manifest_source_is_a_built_dll_or_a_module_configuration():
    for line in _file_lines():
        source = LINE.match(line).group(1)
        assert SOURCE_OK.match(source), f"not a packaged source kind: {source}"
        assert not (ROOT / source).resolve().is_relative_to(PROBE_DIR.resolve()), source


def test_the_probe_scripts_are_present_and_outside_the_packaged_sources():
    scripts = sorted(p.name for p in PROBE_DIR.glob("*.py"))
    assert "LatitudeRowsProbe.py" in scripts
    packaged = {LINE.match(line).group(1) for line in _file_lines()}
    for name in scripts:
        assert f"harness/probe/{name}" not in packaged

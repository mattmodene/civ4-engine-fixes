"""The size probe (`harness/probe_size.py`): the size grammar, the placed copy with its size set in its `FIXED_PLOTS` line (a game
civ4ml-manager starts inherits no variable), the files it places in the mod's PrivateMaps, and that the driver's and the probe
script's limits agree. Synthetic files only.
"""

from __future__ import annotations

import hashlib
import re

import pytest

import probe_size as s  # noqa: E402


def test_the_placed_copy_holds_its_size_and_is_otherwise_the_source(tmp_path):
    src = s.DEFAULT_PROBE_SOURCE
    if not src.is_file():
        pytest.skip("the size probe is not beside this tool")
    text = s.probe_text(src.read_text(), (256, 204))
    assert 'FIXED_PLOTS = "256x204"' in text and 'FIXED_PLOTS = ""' not in text
    assert text.replace('FIXED_PLOTS = "256x204"', 'FIXED_PLOTS = ""') == src.read_text()
    copy = s.write_probe(src, (256, 204), tmp_path / "out")
    assert copy.name == s.PROBE_FILE and copy.read_text() == text


def test_a_source_without_the_line_is_refused(tmp_path):
    with pytest.raises(s.HarnessError):
        s.probe_text("def getGridSize(argsList):\n    return None\n", (256, 204))
    assert s.probe_text("anything", None) == "anything"


def test_the_probe_files_carry_their_hash_and_go_into_the_maps_folder(tmp_path):
    copy = tmp_path / s.PROBE_FILE
    copy.write_text("x\n")
    maps = tmp_path / "mod" / "PrivateMaps"
    maps.mkdir(parents=True)
    (sha, src, dest), = s.probe_files(copy, maps)
    assert sha == hashlib.sha256(b"x\n").hexdigest() and src == copy and dest == s.PROBE_FILE
    (maps / (s.PROBE_FILE + "c")).write_bytes(b"left by the game")
    with pytest.raises(s.HarnessError):
        s.probe_files(copy, maps)


@pytest.mark.parametrize("text,size", [("256x204", (256, 204)), (" 232X204 ", (232, 204)), ("16x512", (16, 512))])
def test_probe_size_parses(text, size):
    assert s.parse_probe_size(text) == size


@pytest.mark.parametrize("text", ["", "256", "256x", "250x204", "256x203", "8x204", "516x204", "256x204x1", "-4x204",
                                  "a x b", "٢٥٦x204", "２５６x204", "+256x204"])
def test_probe_size_refuses_a_non_ascii_or_signed_size(text):
    with pytest.raises(s.HarnessError) as e:
        s.parse_probe_size(text)
    assert e.value.code == s.EXIT_USAGE


@pytest.mark.parametrize("text", ["", "256", "256x", "250x204", "256x203", "8x204", "516x204", "256x204x1", "-4x204",
                                  "a x b"])
def test_probe_size_refuses_a_bad_size(text):
    with pytest.raises(s.HarnessError) as e:
        s.parse_probe_size(text)
    assert e.value.code == s.EXIT_USAGE

def test_probe_size_limits_match_the_probe_script():
    """The driver and the probe script parse the size in two interpreters (Python 3 and the game's 2.4), so the
    limits are written twice; this keeps the two copies equal (the probe lives in civ4-map-scripts)."""
    if not s.DEFAULT_PROBE_SOURCE.is_file():
        pytest.skip("the size probe is not beside this tool")
    text = s.DEFAULT_PROBE_SOURCE.read_text()
    def value(name):
        m = re.search(rf'^{name}\s*=\s*(\S+)\s*$', text, re.M)
        assert m, name
        return m.group(1).strip('"')
    assert value("SIZE_ENV") == s.PROBE_SIZE_ENV
    assert (int(value("ENV_MIN_PLOTS")), int(value("ENV_MAX_PLOTS"))) == (s.PROBE_SIZE_MIN, s.PROBE_SIZE_MAX)

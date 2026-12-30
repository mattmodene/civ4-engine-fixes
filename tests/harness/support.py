"""Helpers the harness tests share: the real sibling checkouts (skip when unset), and the panel pictures.

``LOADER_REPO`` stands for the civ4-mod-loader checkout the real-script tests (collect-logs.sh, the grader) run
against. It is read from ``CIV4ML_REPO``; when that is unset, any test that touches it is skipped, saying why.
"""

from __future__ import annotations

import os
import pathlib

import pytest

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent.parent  # the civ4-engine-fixes checkout


# The sibling checkouts as the caller (or harness/local.ini, through conftest) set them, taken when this module loads. The suite removes
# ``CIV4DBG_REPO`` from the environment of every test, so the harness cannot resolve civ4-debug-tools' real scripts on its own (they read the
# host's real process table); a test that needs a file of the checkout reads it from here.
ORIGINAL_ENV = {name: os.environ.get(name) for name in ("CIV4ML_REPO", "CIV4DBG_REPO", "CIV4ML_MANAGER_BIN")}


def original_env(name: str) -> str | None:
    return ORIGINAL_ENV[name] if name in ORIGINAL_ENV else os.environ.get(name)


def py24_file(name: str = "check_py24") -> pathlib.Path:
    """A file of civ4-debug-tools' Python 2.4 checks: the sibling checkout, or ``CIV4_PY24_CHECK`` (the path of its check_py24.py).
    Absent is a FAILURE, never a skip: the gate must not go green over nothing (mk/py24.mk)."""
    given = os.environ.get("CIV4_PY24_CHECK")
    found = pathlib.Path(given or ROOT.parent / "civ4-debug-tools" / "tools" / "check_py24.py").with_name(name + ".py")
    if not found.is_file():
        pytest.fail(f"the Python 2.4 check is missing ({found} not found); check out civ4-debug-tools beside this repository or set "
                    "CIV4_PY24_CHECK to its tools/check_py24.py", pytrace=False)
    return found


class _Sibling(os.PathLike):
    """A path that skips the test using it when its environment variable is unset, and fails at once, naming the expected checkout, when
    it is set to a folder that does not hold `marker` (a file only that checkout has): a wrong value would otherwise fail many tests
    later with assertions about missing logs."""

    def __init__(self, env: str, what: str, marker: str) -> None:
        self.env, self.what, self.marker = env, what, marker

    def _path(self) -> pathlib.Path:
        value = original_env(self.env)
        if not value or not pathlib.Path(value).is_dir():
            pytest.skip(f"{self.env} is not set to {self.what}; this test needs the real scripts")
        path = pathlib.Path(value)
        if not (path / self.marker).is_file():
            pytest.fail(f"{self.env}={value} is not {self.what}: it has no {self.marker}. Point {self.env} at "
                        f"{self.what} (the sibling folder of that name), not at another checkout", pytrace=False)
        return path

    def __fspath__(self) -> str:
        return str(self._path())

    def __str__(self) -> str:
        return str(self._path())

    def __truediv__(self, other):
        return self._path() / other


LOADER_REPO = _Sibling("CIV4ML_REPO", "a civ4-mod-loader checkout", "tools/collect-logs.sh")
DEBUG_TOOLS = _Sibling("CIV4DBG_REPO", "a civ4-debug-tools checkout", "ingame/AgentRepl.py")


FIXTURES = HERE / "fixtures"


def panel_png(name: str) -> bytes:
    """The PNG bytes of a panel crop fixture (``fixtures/<name>.rle.txt``).

    The crops are pictures of our own test maps, kept as text so the repository's no-bytes gate has nothing binary to
    judge: one line per pixel row, runs written ``<count>x<r>.<g>.<b>``. The PNG is built here, at test time, so the
    tests still read a real PNG through the harness's own reader.
    """
    import struct
    import zlib

    lines = (FIXTURES / f"{name}.rle.txt").read_text().splitlines()
    head, rows = lines[0], lines[1:]
    size = head.split(":")[1].split()[0]
    w, h = (int(v) for v in size.split("x"))
    raw = bytearray()
    for line in rows:
        row = bytearray()
        for tok in line.split():
            count, rgb = tok.split("x")
            row += bytes(int(v) for v in rgb.split(".")) * int(count)
        assert len(row) == w * 3, (name, len(row), w)
        raw += b"\0" + row
    assert len(rows) == h

    def chunk(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + chunk(b"IEND", b""))


def panel_file(folder: pathlib.Path, name: str) -> pathlib.Path:
    """Write the crop ``name`` as ``<folder>/<name>.png`` (for tools that read a picture from a path) and return the path."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{name}.png"
    path.write_bytes(panel_png(name))
    return path

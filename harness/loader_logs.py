"""The loader's own files a read-only check of a running game reads: its newest session log and ``civ4ml/civ4ml.ini`` (for ``attach``).

* **The session log** (HOST-004 item 5): the newest ``civ4ml/civ4ml-*.log`` of the game folder by the stamp in its name, read up to
  ``MAX_LOG_HEAD_BYTES``, and the fields of its ``header: loader ...`` line.
* **``civ4ml.ini``** (HOST-004 item 3), read as the loader's own code reads it, not by ``configparser``: no size or line limit (HOST-004 item 3: no 16 KiB
  ``too-big`` and no 1024-byte ``line-too-long``; this reader keeps only its own read bound, ``MAX_INI_READ_BYTES``); a UTF-8 BOM is skipped, a UTF-16 mark or a NUL byte is ``unsupported-encoding``; lines end at
  LF; blanks (space, TAB, CR) around a line, a header, a key, ``=`` and a value are trimmed; a blank line and a ``#`` line are skipped and
  nothing else is a comment; section and key names are matched without regard to case, values exactly; a module's ``enabled`` is exactly
  ``true`` or ``false`` (``bad-module-enabled``), given again with the same value it is one setting, with another it is
  ``conflicting-module-enabled``.

Every read is of a regular file that is not a link, of a bounded size. Nothing is written. Standard library only.
"""

from __future__ import annotations

import os
import pathlib
import re
import stat

LOG_DIR_REL = "civ4ml"
LOG_GLOB = "civ4ml-*.log"
MAX_INI_READ_BYTES = 16 * 1024 * 1024   # this reader's own bound on what it reads into memory; not a loader rule (the loader has no limit)
MAX_LOG_HEAD_BYTES = 256 * 1024   # the header is among the first lines of a session log
LOG_STAMP = re.compile(r"-(\d{8}T\d{6}Z)-(\d{10})\.log$")
HEADER_LINE = re.compile(r"^seq=\d{10} \S+ tid=\d+ (?:ERROR|WARN|INFO|DEBUG) \S+ header: loader (?P<fields>.*)$")
KEY_VALUE = re.compile(r"(?<!\S)([A-Za-z_][A-Za-z0-9_]*)=(\S*)")
BLANKS = " \t\r"
NAME = re.compile(r"[A-Za-z0-9._-]+")
Pair = tuple[str, str, str, int]   # section ("" before any section), key, value, 1-based line


class LogReadError(Exception):
    """A file of the loader's that cannot be read or parsed: the message names the file and the reason."""


def _read_regular(path: pathlib.Path, limit: int, what: str) -> bytes:
    """Up to `limit` bytes of a regular file that is not a link; None-like refusals are an LogReadError naming `what`."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as exc:
        raise LogReadError(f"{what} {path} cannot be read ({exc.strerror or exc})") from None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise LogReadError(f"{what} {path} is not a plain file")
        return os.read(fd, limit + 1)
    except OSError as exc:
        raise LogReadError(f"{what} {path} cannot be read ({exc.strerror or exc})") from None
    finally:
        os.close(fd)


class _Syntax(Exception):
    """The first line the loader's scanner cannot read."""

    def __init__(self, line: int) -> None:
        super().__init__(f"syntax-error at line {line}")
        self.line = line


def _scan(text: str) -> list[Pair]:
    """The loader's line scanner (support/ini.cpp `ini_parse_sections`): the pairs, in order, names as written. Raises `_Syntax` for the
    first line that is not blank, a `#` line, `[name]` or `name = value`."""
    section = ""
    pairs: list[Pair] = []
    for number, raw in enumerate(text.split("\n"), 1):
        line = raw.strip(BLANKS)
        if not line or line[0] == "#":
            continue
        if line[0] == "[":
            if line[-1] == "]" and NAME.fullmatch(line[1:-1]):
                section = line[1:-1]
                pairs.append((section, "", "", number))   # a header, so a section with no key is still seen
                continue
        else:
            key, eq, value = line.partition("=")
            key = key.rstrip(BLANKS)
            if eq and NAME.fullmatch(key):
                pairs.append((section, key, value.lstrip(BLANKS), number))
                continue
        raise _Syntax(number)
    return pairs


def _read_bounded(path: pathlib.Path, what: str) -> bytes:
    """The bytes of an ini file of at most MAX_INI_READ_BYTES (this reader's own bound); a LogReadError over it."""
    data = _read_regular(path, MAX_INI_READ_BYTES, what)
    if len(data) > MAX_INI_READ_BYTES:
        raise LogReadError(f"{what} {path} is over {MAX_INI_READ_BYTES} bytes, more than this reader reads")
    return data


def config_enabled(path: pathlib.Path, module: str) -> str | None:
    """`enabled` of `[module]` in `civ4ml.ini` as the loader reads it (module in the module docstring): "true", "false", or None when the
    file does not set it. An LogReadError for a file the loader rejects (or for a value that is neither `true` nor `false`)."""
    what = "the loader's configuration"
    data = _read_bounded(path, what)
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    if b"\0" in data or data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        raise LogReadError(f"{what} {path} cannot be parsed (unsupported-encoding)")
    try:
        pairs = _scan(data.decode("latin-1"))
    except _Syntax as exc:
        raise LogReadError(f"{what} {path} cannot be parsed ({exc})") from None
    found: str | None = None
    for section, key, value, number in pairs:
        if key.lower() != "enabled" or section.lower() != module.lower():
            continue
        if value not in ("true", "false"):
            raise LogReadError(f"{what} {path} cannot be parsed (bad-module-enabled at line {number}: {value!r})")
        if found is not None and found != value:
            raise LogReadError(f"{what} {path} cannot be parsed (conflicting-module-enabled at line {number})")
        found = value
    return found


def newest_log(game_dir: pathlib.Path) -> pathlib.Path | None:
    """The newest session log in `civ4ml/` by the stamp in its name (`civ4ml-<kind>-<UTC stamp>-<seq>.log`), a name without one
    sorting before any with one; the name breaks ties. Links and non-files are not logs."""
    folder = game_dir / LOG_DIR_REL
    if folder.is_symlink() or not folder.is_dir():
        return None
    logs = [p for p in folder.glob(LOG_GLOB) if p.is_symlink() or p.is_file()]
    if not logs:
        return None

    def key(p: pathlib.Path) -> tuple[str, str, str]:
        m = LOG_STAMP.search(p.name)
        return (m.group(1), m.group(2), p.name) if m else ("", "", p.name)

    return max(logs, key=key)


CLEAN_EXIT_LINE = "ledger: clean-exit marked=1"   # the loader's last line of a session that ended through its exit hook
LEDGER_NAME = "crash-ledger.txt"
LEDGER_SLOT = re.compile(r"^s\d+=([0-9a-fA-F]+):([0-9a-fA-F]+)$", re.M)
TAIL_BYTES = 64 * 1024


def _tail(path: pathlib.Path, limit: int) -> str:
    """The last ``limit`` bytes of a regular file that is not a link, as text."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError("not a plain file")
        size = os.fstat(fd).st_size
        os.lseek(fd, max(0, size - limit), os.SEEK_SET)
        return os.read(fd, limit).decode("utf-8", errors="replace")
    finally:
        os.close(fd)


def session_end(game_dir: pathlib.Path, since: float) -> tuple[str, str]:
    """How the loader session started at or after ``since`` (epoch seconds) ended: ``("clean", why)`` when the newest session log holds
    ``ledger: clean-exit marked=1``, ``("unclean", why)`` when that log was written since ``since`` and lacks it (the process died with no
    exit hook), ``("unknown", why)`` when there is no log written since ``since`` or it cannot be read (nothing is guessed). A non-zero slot
    in ``civ4ml/crash-ledger.txt`` is named in the ``why`` as supporting evidence only. Read only."""
    log = newest_log(game_dir)
    if log is None:
        return "unknown", f"no loader session log in {game_dir / LOG_DIR_REL}"
    try:
        if log.stat().st_mtime < since - 1.0:
            return "unknown", f"the newest loader log {log.name} was last written before this launch"
        text = _tail(log, TAIL_BYTES)
    except OSError as exc:
        return "unknown", f"the loader log {log.name} cannot be read ({exc.strerror or exc})"
    slots = ""
    try:
        used = [f"{m.group(1)}:{m.group(2)}" for m in LEDGER_SLOT.finditer(_tail(game_dir / LOG_DIR_REL / LEDGER_NAME, 4096))
                if int(m.group(1), 16) or int(m.group(2), 16)]
        slots = f"; the crash ledger holds {len(used)} non-zero slot(s)" if used else ""
    except OSError:
        pass
    if CLEAN_EXIT_LINE in text:
        return "clean", f"{log.name} holds `{CLEAN_EXIT_LINE}`"
    return "unclean", f"{log.name} has no `{CLEAN_EXIT_LINE}` line{slots}"


def read_log_head(path: pathlib.Path) -> str:
    """The first MAX_LOG_HEAD_BYTES of a session log as text (the loader writes its header and its module lines at start)."""
    return _read_regular(path, MAX_LOG_HEAD_BYTES, "the loader's session log").decode("utf-8", errors="replace")


def session_header(path: pathlib.Path) -> tuple[dict[str, str], str]:
    """The fields and the whole text of the first `header: loader` line of a session log; an LogReadError when there is none."""
    for line in read_log_head(path).splitlines():
        m = HEADER_LINE.match(line)
        if m is not None:
            return dict(KEY_VALUE.findall(m.group("fields"))), line
    raise LogReadError(f"{path} holds no `header: loader` line (the session ended before it was written, or it is not a session log)")

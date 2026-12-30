"""The digests of the two-run replay: ``digest-format`` 2 of AUT-006 (its "Digest format" section, the subsection that fixes the hash and
the field forms, and the subsection that adds a second line to each project). Version 1 dumps are still read. Pure text: no game, no console, no file of a run is opened here except by ``read_dump``.

A turn's four digests are the SHA-256 (64 lowercase hex digits) of four canonical texts, ``plots``, ``units``, ``cities`` and ``projects``.
A canonical text is ASCII, one line per record (a project has two), the fields in decimal separated by one space, each line ending in a line feed; a kind with no
records is the empty text. Nothing else is normalised: the bytes hashed are the bytes written.

``comparison_problem`` is the gate on every comparison: the record allows none until the subsections that fix these forms are accepted.
"""

from __future__ import annotations

import dataclasses
import hashlib
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))  # python3 -I does not add the script folder
import config  # noqa: E402
import map_dump as md  # noqa: E402

FORMAT = 2                    # the version the harness writes
READ_FORMATS = (1, FORMAT)    # the versions a dump may be read in; version 1 has one line a project
KINDS = ("plots", "units", "cities", "projects")
FIELDS: dict[str, tuple[str, ...]] = {   # the 17 fields of the first lines, in the order of the record; adding one is a new version
    "plots": ("type", "terrain", "feature", "improvement", "owner"),
    "units": ("type", "owner", "plot", "moves", "health"),
    "cities": ("owner", "plot", "population", "production"),
    "projects": ("pool", "progress", "state"),
}
RECORD = pathlib.Path("docs/architecture/adrs/aut/AUT-006-deterministic-two-run-replay.md")
AMENDMENT_MARK = "digest-format 1 forms"   # in the heading of the subsection that fixes the hash and the field forms
AMENDMENT_MARKS = (AMENDMENT_MARK, "digest-format 2 forms")   # and of the one that fixes a project's second line: both must be accepted
_UNSIGNED = r"(?:0|[1-9]\d*)"
_SIGNED = r"(?:0|-?[1-9]\d*)"
_SHARE = rf"{_UNSIGNED}(?::{_UNSIGNED}){{3}}"          # player:production:gold:labour
DETAIL = re.compile(rf"(?:{_SIGNED} )*(?:-|{_SHARE}(?:,{_SHARE})*)")   # a project's second line: its type's numbers, then the contributions
SOURCES = ("production", "gold", "labour")
CANAL_NUMBERS = ("mode", "direction", "holder of the first end", "holder of the last end")   # the names of four numbers (the record)
ACCEPTED_LINE = "Status of this amendment: Accepted"


class Unreadable(Exception):
    """A recorded dump that cannot be read or is incomplete: never a verdict."""


# ------------------------------------------------------------------------------------------------------------ canonical texts

def _text(records: list[tuple[object, ...]], kind: str) -> str:
    want = len(FIELDS[kind])
    lines = []
    for rec in records:
        if len(rec) != want:
            raise ValueError(f"a {kind} record has {len(rec)} fields, the record's forms have {want}: {rec!r}")
        lines.append(" ".join(str(v) for v in rec) + "\n")
    return "".join(lines)


def plots_text(dump: dict) -> str:
    """From a whole-map dump (``map_dump``): one line per plot, by row (0 is the southern row) and then column."""
    index = [md.field_index(name) for name in ("plot", "terrain", "feature", "improvement", "owner")]
    return _text([tuple(cell[i] for i in index) for row in dump["rows"] for cell in row], "plots")


def units_text(units: list[tuple[int, int, int, int, int, int]]) -> str:
    """``units`` as read: (owner, engine id, unit type, plot, moves, damage). Ordered by owner and then id; the id is not written."""
    ordered = sorted(units, key=lambda u: (u[0], u[1]))
    return _text([(utype, owner, plot, moves, damage) for owner, _id, utype, plot, moves, damage in ordered], "units")


def cities_text(cities: list[tuple[int, int, int, int, int]]) -> str:
    """``cities`` as read: (owner, engine id, plot, population, production). Ordered by owner and then id; the id is not written."""
    ordered = sorted(cities, key=lambda c: (c[0], c[1]))
    return _text([(owner, plot, pop, prod) for owner, _id, plot, pop, prod in ordered], "cities")


def parse_detail(line: str) -> tuple[list[int], dict[int, tuple[int, int, int]]]:
    """A project's second line: (its type's numbers, player -> (production, gold, labour)). ValueError when it is not of the record's form,
    the players of the contributions in ascending order among it."""
    if not DETAIL.fullmatch(line):
        raise ValueError(f"not a project's second line: {line!r}")
    *numbers, last = line.split(" ")
    shares = [] if last == "-" else [[int(v) for v in share.split(":")] for share in last.split(",")]
    players = [share[0] for share in shares]
    if players != sorted(set(players)):
        raise ValueError(f"the contributions are not in ascending player order: {line!r}")
    return [int(n) for n in numbers], {p: (production, gold, labour) for p, production, gold, labour in shares}


def projects_text(projects: list[tuple[int, int, tuple[int, ...], int, str]]) -> str:
    """``projects`` decoded: (project id, pool, progress of each segment in path order, state code, second line). Two lines a project,
    ordered by id; the id is not written. ``progress`` is the segments' numbers joined by commas, or ``-`` for none."""
    ordered = sorted(projects, key=lambda p: p[0])
    out = []
    for _id, pool, progress, state, detail in ordered:
        parse_detail(detail)
        out.append(_text([(pool, ",".join(str(n) for n in progress) or "-", state)], "projects") + detail + "\n")
    return "".join(out)


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("ascii")).hexdigest()


# ------------------------------------------------------------------------------------------------------------ the dump

@dataclasses.dataclass(frozen=True)
class Turn:
    """One turn's digests: kind -> (number of records, hex digest)."""

    turn: int
    digests: dict[str, tuple[int, str]]
    version: int = FORMAT


def turn_of(turn: int, texts: dict[str, str]) -> Turn:
    """The digests of a turn's canonical texts of the version the harness writes. The count is of records: a project has two lines."""
    lines = {kind: texts[kind].count("\n") for kind in KINDS}
    if lines["projects"] % 2:
        raise ValueError("the projects text does not hold two lines a project")
    lines["projects"] //= 2
    return Turn(turn, {kind: (lines[kind], digest(texts[kind])) for kind in KINDS})


def turn_block(turn: Turn) -> str:
    lines = [f"digest-format: {turn.version}", f"turn {turn.turn}"]
    lines += [f"{kind} {turn.digests[kind][0]} {turn.digests[kind][1]}" for kind in KINDS]
    return "\n".join(lines) + "\n"


def end_line(turns: int) -> str:
    """Written last: a dump without it broke off."""
    return f"end {turns}\n"


def parse_dump(data: bytes, where: str = "the dump") -> list[Turn]:
    def bad(why: str) -> Unreadable:
        return Unreadable(f"{where}: {why}")

    try:
        text = data.decode("ascii")
    except UnicodeDecodeError:
        raise bad("not ASCII") from None
    if not text.endswith("\n"):
        raise bad("the last line is not ended (the dump broke off)")
    lines = text[:-1].split("\n")
    turns: list[Turn] = []
    i = 0
    while i < len(lines) and not lines[i].startswith("end "):
        head = lines[i]
        version = next((v for v in READ_FORMATS if head == f"digest-format: {v}"), None)
        if version is None:
            if head.startswith("digest-format:"):
                raise bad(f"{head!r}: this harness reads versions {' and '.join(map(str, READ_FORMATS))} only")
            raise bad(f"line {i + 1}: expected a `digest-format:` line, got {head!r}")
        if turns and version != turns[0].version:
            raise bad(f"the dump states two versions ({turns[0].version} and {version})")
        block = lines[i + 1:i + 2 + len(KINDS)]
        m = re.fullmatch(r"turn (\d+)", block[0]) if block else None
        if m is None or len(block) != 1 + len(KINDS):
            raise bad(f"the turn block at line {i + 1} is cut short")
        got: dict[str, tuple[int, str]] = {}
        for kind, line in zip(KINDS, block[1:], strict=True):
            d = re.fullmatch(rf"{kind} (\d+) ([0-9a-f]{{64}})", line)
            if d is None:
                raise bad(f"expected the {kind} digest, got {line!r}")
            got[kind] = (int(d.group(1)), d.group(2))
        turns.append(Turn(int(m.group(1)), got, version))
        i += 2 + len(KINDS)
    if i != len(lines) - 1 or lines[i] != f"end {len(turns)}" or not turns:
        raise bad("no closing `end` line matching the turns (the run is incomplete)")
    return turns


def read_dump(path: pathlib.Path) -> list[Turn]:
    try:
        data = pathlib.Path(path).read_bytes()
    except OSError as exc:
        raise Unreadable(f"{path}: {exc.strerror or exc}") from exc
    return parse_dump(data, str(path))


@dataclasses.dataclass(frozen=True)
class Difference:
    step: int                  # 0 is the loaded save, before any turn
    turn: int                  # the game's turn number
    kinds: tuple[str, ...]
    version: int = FORMAT      # the digest format both dumps are of


def first_difference(a: list[Turn], b: list[Turn]) -> Difference | None:
    """The first turn at which any digest differs, or None. Dumps of different formats or of different turns are ``Unreadable``."""
    if {t.version for t in a} != {t.version for t in b}:
        raise Unreadable("the two dumps are of different digest formats")
    if [t.turn for t in a] != [t.turn for t in b]:
        raise Unreadable(f"the two runs do not cover the same turns ({[t.turn for t in a]} and {[t.turn for t in b]})")
    for step, (x, y) in enumerate(zip(a, b, strict=True)):
        kinds = tuple(k for k in KINDS if x.digests[k] != y.digests[k])
        if kinds:
            return Difference(step, x.turn, kinds, x.version)
    return None


# ------------------------------------------------------------------------------------------------------------ the gate

def comparison_problem(root: pathlib.Path | None = None) -> str | None:
    """Why no digest may be compared, or None: the record must hold the subsections that fix the hash and the field forms and a project's
    second line, both accepted."""
    path = (root or config.engine_fixes_root()) / RECORD
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        return f"{RECORD} cannot be read ({exc.strerror or exc}), so its amendment cannot be shown accepted"
    amendments = [s for s in re.split(r"^(?=#{2,3} )", text, flags=re.M) if s.startswith("### ")]
    for mark in AMENDMENT_MARKS:
        sections = [s for s in amendments if mark in s.split("\n", 1)[0]]
        if not sections:
            return f"{RECORD} has no amendment for the {mark}"
        if not any(line.startswith(ACCEPTED_LINE) for line in sections[-1].split("\n")):
            return (f"the amendment of {RECORD} that fixes the {mark} is not accepted; no digest is compared and no recording is kept "
                    "until the owner accepts it")
    return None

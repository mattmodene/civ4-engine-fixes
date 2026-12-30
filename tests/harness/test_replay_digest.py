"""replay_digest.py: the canonical texts of ``digest-format`` 2 against the worked vectors of the record's subsections
(computed outside the harness with ``sha256sum``), the pinned field counts, the dump grammar with its refusals, the first difference, and the gate on the record."""

from __future__ import annotations

import re

import pytest

import config
import replay_digest as rd

def record_vectors() -> dict[str, tuple[str, str]]:
    """The worked vectors as the record states them (computed there with `printf ... | sha256sum`, not with the code under test):
    kind -> (canonical text, digest). The digests are written in the record only."""
    table = (config.engine_fixes_root() / rd.RECORD).read_text(encoding="utf-8")
    found = {}
    for kind, cell, digest in re.findall(r"^\| (plots|units|cities|projects|any, empty) \| (.+?) \| `([0-9a-f]+)` \|$", table, re.M):
        found[kind] = ("".join(line + "\n" for line in re.findall(r"`([^`]+)`", cell)), digest)
    return found


def dump(cells):
    return {"rows": cells}


def test_the_encoders_give_the_worked_vectors():
    # map-dump cells are (plot, terrain, feature, bonus, river, improvement, route, owner, start): bonus, river, route and start are not digested
    texts = {
        "plots": rd.plots_text(dump([[[2, 1, -1, 5, 1, -1, 0, -1, 1], [3, 2, -1, -1, 0, -1, -1, -1, 0]]])),
        "units": rd.units_text([(1, 3, 8, 12, 60, 25), (0, 9, 5, 7, 0, 0)]),   # (owner, id, type, plot, moves, damage): ordered by owner, id
        "cities": rd.cities_text([(0, 4, 7, 3, 14)]),
    }
    vectors = record_vectors()
    assert set(vectors) == {*rd.KINDS, "any, empty"}
    for kind in texts:   # the version 1 vectors of the other kinds hold under version 2
        assert (texts[kind], rd.digest(texts[kind])) == vectors[kind], kind
    assert ("", rd.digest(rd.projects_text([]))) == vectors["any, empty"]


def test_the_projects_encoder_gives_the_worked_vector_of_version_2():
    """Item 7 of the record's version 2 subsection: two lines a project, ordered by id, and the count is of projects."""
    record = (config.engine_fixes_root() / rd.RECORD).read_text(encoding="utf-8")
    section = record[record.index("digest-format 2 forms"):]
    cell, count, digest = re.search(r"^\| (`.+?`) \| (\d+) \| `([0-9a-f]+)` \|$", section, re.M).groups()
    vector = "".join(line + "\n" for line in re.findall(r"`([^`]+)`", cell))
    text = rd.projects_text([(9, 0, (0, 0, 0), 0, "2 1 1 1 -"), (4, 40, (12, 0), 1, "0 0 0 -1 0:52:0:0,1:0:1250:0")])
    assert (text, rd.digest(text)) == (vector, digest) and len(digest) == 64
    turn = rd.turn_of(5, texts(projects=text))
    assert turn.digests["projects"] == (int(count), digest)
    assert f"\nprojects 2 {digest}\n" in rd.turn_block(turn) and rd.turn_block(turn).startswith("digest-format: 2\n")


@pytest.mark.parametrize("line, numbers, shares", [
    ("-", [], {}),                                                                  # a type with no numbers
    ("7 -", [7], {}),
    ("0 0 -1 -1 -", [0, 0, -1, -1], {}),
    ("1 2 3 4 5 6 0:130000:0:0", [1, 2, 3, 4, 5, 6], {0: (130000, 0, 0)}),
    ("0:1:2:3,10:0:0:4", [], {0: (1, 2, 3), 10: (0, 0, 4)}),
])
def test_a_second_line_of_the_records_form_is_read(line, numbers, shares):
    assert rd.parse_detail(line) == (numbers, shares)


@pytest.mark.parametrize("line", ["", "0 0", "0  -", "- 0", "01 -", "-0 -", "1.5 -", "x -", "0:1:2 -", "0 0:1:2", "0 0:1:2:3:4", "0 -1:1:2:3",
                                  "0 0:-1:2:3", "0 0:1:2:3, 1:1:1:1", "0 0:1:2:3,", "1:0:0:0,0:0:0:0", "0:0:0:0,0:1:0:0", "0 -\n", " -"])
def test_a_second_line_of_another_form_is_refused(line):
    with pytest.raises(ValueError):
        rd.parse_detail(line)


def test_the_encoder_refuses_a_second_line_of_another_form():
    with pytest.raises(ValueError, match="second line"):
        rd.projects_text([(1, 40, (12, 0), 1, "0 x")])


def test_the_field_counts_of_the_first_lines_are_pinned():
    """17 fields: a change of the count is a change of the format (a new version in the record), so this fails when one is added or dropped."""
    assert {k: len(v) for k, v in rd.FIELDS.items()} == {"plots": 5, "units": 5, "cities": 4, "projects": 3}
    assert sum(len(v) for v in rd.FIELDS.values()) == 17 and rd.FORMAT == 2 and rd.READ_FORMATS == (1, 2)
    assert rd.projects_text([(1, 40, (12, 0), 1, "-")]) == "40 12,0 1\n-\n"   # pool, progress, state; then the second line
    with pytest.raises(ValueError):
        rd._text([(1, 2, 3, 4)], "projects")


def test_units_order_is_by_owner_then_id_whatever_the_read_order():
    units = [(1, 1, 9, 0, 0, 0), (0, 2, 8, 0, 0, 0), (0, 1, 7, 0, 0, 0)]
    assert rd.units_text(units) == rd.units_text(units[::-1]) == "7 0 0 0 0\n8 0 0 0 0\n9 1 0 0 0\n"


def dump_bytes(*turns, end=True):
    out = "".join(rd.turn_block(rd.turn_of(t, texts)) for t, texts in turns)
    return (out + (rd.end_line(len(turns)) if end else "")).encode("ascii")


def texts(**over):
    return {"plots": "1\n", "units": "", "cities": "", "projects": "", **over}


def test_a_dump_round_trips_and_names_its_first_difference():
    a = rd.parse_dump(dump_bytes((5, texts()), (6, texts())))
    assert [t.turn for t in a] == [5, 6] and a[0].digests["units"] == (0, record_vectors()["any, empty"][1])
    assert rd.first_difference(a, a) is None
    b = rd.parse_dump(dump_bytes((5, texts()), (6, texts(cities="0 1 2 3\n", units="1 2 3 4 5\n"))))
    assert rd.first_difference(a, b) == rd.Difference(1, 6, ("units", "cities"))
    counted = rd.parse_dump(dump_bytes((5, texts()), (6, texts())).replace(b"units 0 ", b"units 1 "))
    assert rd.first_difference(a, counted) == rd.Difference(0, 5, ("units",))   # the record count is compared too


def version_1(*turns):
    """A dump as the harness of version 1 wrote it: the same block with one line a project, so the count is the lines'."""
    out = ""
    for turn, got in turns:
        out += f"digest-format: 1\nturn {turn}\n" + "".join(f"{kind} {got[kind].count(chr(10))} {rd.digest(got[kind])}\n" for kind in rd.KINDS)
    return (out + rd.end_line(len(turns))).encode("ascii")


def test_both_versions_are_read_and_a_project_counts_once():
    old = rd.parse_dump(version_1((5, texts(projects="40 12,0 1\n0 - 2\n"))))
    new = rd.parse_dump(dump_bytes((5, texts(projects="40 12,0 1\n-\n0 - 2\n-\n"))))
    assert [(t.version, t.digests["projects"][0]) for t in old + new] == [(1, 2), (2, 2)]
    later = rd.parse_dump(version_1((5, texts(projects="40 12,0 1\n"))))
    assert rd.first_difference(later, later) is None
    assert rd.first_difference(old, later) == rd.Difference(0, 5, ("projects",), 1)
    with pytest.raises(rd.Unreadable, match="different digest formats"):
        rd.first_difference(old, new)


@pytest.mark.parametrize("data, says", [
    (version_1((5, texts())).replace(b"digest-format: 1", b"digest-format: 3"), "reads versions 1 and 2 only"),
    (version_1((5, texts()), (6, texts())).replace(b"digest-format: 1\nturn 6", b"digest-format: 2\nturn 6"), "two versions"),
    (dump_bytes((5, texts()), (6, texts())).replace(b"digest-format: 2\nturn 6", b"digest-format: 1\nturn 6"), "two versions"),
])
def test_another_version_and_a_mixed_dump_are_unreadable(data, says):
    with pytest.raises(rd.Unreadable, match=says):
        rd.parse_dump(data)


@pytest.mark.parametrize("data", [
    b"", b"digest-format: 2\nturn 1\n",
    dump_bytes((5, texts()), end=False),                              # broke off before `end`
    dump_bytes((5, texts()))[:-1],                                    # the last line cut
    dump_bytes((5, texts())).replace(b"end 1", b"end 2"),             # fewer turns than it says
    dump_bytes((5, texts())).replace(b"units 0", b"units x"),
    dump_bytes((5, texts())).replace(b"projects 0 " + rd.digest("").encode() + b"\n", b""),
    b"end 0\n",
])
def test_an_unknown_version_or_a_cut_dump_is_unreadable(data):
    with pytest.raises(rd.Unreadable):
        rd.parse_dump(data)


def test_different_turn_sets_are_unreadable():
    one = rd.parse_dump(dump_bytes((5, texts())))
    with pytest.raises(rd.Unreadable):
        rd.first_difference(one, rd.parse_dump(dump_bytes((5, texts()), (6, texts()))))


# ---- the gate

ACCEPTED = "Status of this amendment: Accepted 2026-12-24, owner decision."
PROPOSED = "Status of this amendment: Proposed, pending owner review."


def record(tmp_path, first: str | None, second: str | None = ACCEPTED):
    path = tmp_path / rd.RECORD
    path.parent.mkdir(parents=True)
    body = "# AUT-006\n## Amendments\n\n### 2026-12-20: settled\n\nStatus of this amendment: Accepted 2026-12-20.\n"
    for mark, status in zip(rd.AMENDMENT_MARKS, (first, second), strict=True):
        if status is not None:
            body += f"\n### 2026-12-23: the {mark}\n\n{status}\n\nText.\n"
    path.write_text(body)
    return tmp_path


def test_the_gate_opens_only_for_accepted_amendments_of_both_forms(tmp_path):
    assert rd.AMENDMENT_MARKS == ("digest-format 1 forms", "digest-format 2 forms")
    assert "cannot be read" in rd.comparison_problem(tmp_path / "none")
    assert "no amendment for the digest-format 1" in rd.comparison_problem(record(tmp_path / "a", None))   # another accepted one does not count
    assert "no amendment for the digest-format 2" in rd.comparison_problem(record(tmp_path / "b", ACCEPTED, None))
    assert "digest-format 1 forms is not accepted" in rd.comparison_problem(record(tmp_path / "c", PROPOSED))
    assert "digest-format 2 forms is not accepted" in rd.comparison_problem(record(tmp_path / "d", ACCEPTED, PROPOSED))
    assert rd.comparison_problem(record(tmp_path / "e", ACCEPTED)) is None


@pytest.mark.parametrize("mark", rd.AMENDMENT_MARKS)
def test_the_real_record_is_dated_and_names_each_amendment(mark):
    """The repository's own record: the subsection is there, dated, and accepted, so the gate is open."""
    text = (config.engine_fixes_root() / rd.RECORD).read_text(encoding="utf-8")
    heading = next(line for line in text.splitlines() if line.startswith("### ") and mark in line)
    assert heading.startswith("### 2026-") and rd.comparison_problem() is None

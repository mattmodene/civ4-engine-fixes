#!/usr/bin/env python3
"""tools/check-pdb-requests.py

Purpose: the PDB request-list checker (CML-005 item 1, role `gate`; HOOK-004 items 1, A1, A2, C2, C3). A
         consumer's adapter ships a request list (the names the map tool `civml-pdbmap` resolves against the user's own
         PDB). This lints such a list against the grammar of HOOK-004 so that the consumer's `make check`
         fails on a bad list without a PDB: the map tool refuses the same lists, but only on a machine that holds the
         PDB. It reads the list as data and standard library only; it needs no PDB, no map and no loader build, and the
         refusal text carries no address, RVA or offset (HOOK-004 C4): a refusal names the file, the line number and the
         rule, never a value of the PDB.

Grammar (the map tool's own reading, core/pdbgen.cpp `pdbgen_parse_requests`):
  - the list is text, one request per line; a blank line and a line whose first non-blank character is `#` are ignored;
    spaces, tabs and a carriage return around a request are trimmed;
  - `field Class::member` asks for a member's offset and `data Name` for a global or static data member; the keyword is
    followed by one or more spaces or tabs and then the name; any other line is a decorated symbol name (`sym`). A line
    that is the keyword alone is a symbol of that name;
  - a name is 1 to 4096 printable ASCII characters (0x21 to 0x7E), no space, no tab, no control or non-ASCII byte;
  - a field name has a `::` with at least one character on each side (the class is everything before the last `::`)
    and is at least 4 characters long;
  - a name appears once per kind (`sym`, `field` and `data` are separate namespaces).
There is no limit on the size of the list, the number of requests or the bytes the names take together (CML-006, O5 Table S: the
map tool and the loader size their storage to the list). The one bound is the name's own length, 4096 characters (`kPdbMapNameLimit`
in core/pdbmap.h: the longest decorated name an MSVC image holds, the same bound as the PDB reader's `kPdbNameMax`).
A list that holds no request is refused too (the tool has nothing to resolve).

Usage: python3 -I -B tools/check-pdb-requests.py LIST [LIST ...]
Exit codes: 0 every list is clean; 1 a list breaks a rule (every finding is printed, one line each); 2 a usage error or an
unreadable file.
"""
import sys

# The one bound, as core/pdbmap.h holds it (tests/tools/test_check_pdb_requests.py compares it with the header).
MAX_NAME = 4096
FIELD_NAME_MIN = 4

SPACE = b" \t"


def field_name_ok(name):
    """`Class::member`: at least 4 characters, a `::` with a character on each side, the class before the LAST `::`."""
    if len(name) < FIELD_NAME_MIN:
        return False
    i = name.rfind(b"::")
    return i >= 1 and i + 2 < len(name)


def parse(data):
    """Returns (requests, findings): requests is [(line, kind, name)], findings is [(line or None, text)]."""
    findings = []
    requests = []
    seen = set()
    for lineno, raw in enumerate(data.split(b"\n"), 1):
        line = raw.strip(SPACE + b"\r")
        if not line or line.startswith(b"#"):
            continue
        kind = "sym"
        name = line
        if len(line) > 6 and line.startswith(b"field") and line[5:6] in (b" ", b"\t"):
            kind, name = "field", line[5:].lstrip(SPACE)
        elif len(line) > 5 and line.startswith(b"data") and line[4:5] in (b" ", b"\t"):
            kind, name = "data", line[4:].lstrip(SPACE)
        bad = None
        if len(name) > MAX_NAME:
            bad = "a name is over %d bytes" % MAX_NAME
        elif any(c < 0x21 or c > 0x7E for c in name):
            bad = "a name holds a character that is not printable ASCII without a space (the characters ! to ~)"
        elif kind == "field" and not field_name_ok(name):
            bad = "a field name is not `Class::member` (a `::` with a character on each side, at least %d characters)" % FIELD_NAME_MIN
        elif (kind, name) in seen:
            bad = "a %s name is repeated (a name appears once per kind)" % kind
        if bad is not None:
            findings.append((lineno, "%s request: %s" % (kind, bad)))
            continue
        seen.add((kind, name))
        requests.append((lineno, kind, name))
    if not requests and not findings:
        findings.append((None, "the list holds no request"))
    return requests, findings


def main(argv):
    if not argv or any(a.startswith("-") for a in argv):
        print("usage: check-pdb-requests.py LIST [LIST ...]", file=sys.stderr)
        return 2
    status = 0
    for path in argv:
        try:
            with open(path, "rb") as fh:
                data = fh.read()
        except OSError as exc:
            print("check-pdb-requests: cannot read %s: %s" % (path, exc.__class__.__name__), file=sys.stderr)
            return 2
        requests, findings = parse(data)
        for line, text in findings:
            print("check-pdb-requests: %s%s: %s" % (path, (" line %d" % line) if line is not None else "", text))
        if findings:
            status = 1
        else:
            kinds = {"sym": 0, "field": 0, "data": 0}
            for _line, kind, _name in requests:
                kinds[kind] += 1
            print("check-pdb-requests: %s ok (%d request(s): %d sym, %d field, %d data)"
                  % (path, len(requests), kinds["sym"], kinds["field"], kinds["data"]))
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

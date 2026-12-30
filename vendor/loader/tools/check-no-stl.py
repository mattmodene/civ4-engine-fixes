#!/usr/bin/env python3
"""tools/check-no-stl.py

Purpose: the standard-library include gate (docs/coding-standard.md, rules 5 and 6). Reads the C and
         C++ sources compiled into the DLLs and fails on any `#include <...>` of a header that is not
         on the allow-list below, and on any `std::` name other than the header-only ones the
         standard allows. It fails closed: an unknown standard header is a violation, so a new
         `<vector>`, `<string>`, `<iostream>`, `<functional>`, `<thread>`, `<cstdint>` or a C
         runtime header such as `<stdio.h>` needs a decision here and in the standard.
Authors: Matt Modene (@mattmodene)

Allow-list (ALLOWED_HEADERS), from rule 6 of the standard:
  - the freestanding C headers `<stdint.h>`, `<stddef.h>`, `<string.h>`;
  - the header-only `<span>`, `<array>`, `<optional>`;
  - the Windows headers `<windows.h>` and `<tlhelp32.h>` (rule 6 confines them to the platform
    sources; that confinement is held by the native build of the portable sources, not here).
Allowed `std::` names (ALLOWED_STD): span, array, optional, nullopt, nullopt_t, dynamic_extent.

Waivers (`--waive SUFFIX=HEADER[,HEADER...]`, repeatable): a named header in a named file, for a
deliberate negative control, given by the caller and never built in. The loader's Makefile passes
`--waive tests/gates/placeholder.cpp=stdio.h`: that file includes `<stdio.h>` under
`PLACEHOLDER_BAD_UCRT`, so that the import gate has a UCRT import to reject. A waiver is exact (path
suffix and header), never a directory.

What a scan cannot see: a header reached through a quoted include of a file outside the scanned
set, a `std::` name spelled through a macro, and an include inside a string or comment (comments
and string literals are blanked first, so they are ignored on purpose). The compiler flags and the
link (rules 11 to 14: no `operator new`, no C runtime) remain the net under this gate.

Usage: python3 -I -B tools/check-no-stl.py [--waive SUFFIX=HEADER[,HEADER...]]... PATH [PATH ...]
  PATH is a source file or a directory (walked for .c .cpp .cc .cxx .h .hpp .inl).
Exit codes: 0 clean, 1 a violation, 2 usage error, an unreadable file, or no source files found.
"""

import os
import re
import sys

ALLOWED_HEADERS = frozenset([
    "stdint.h", "stddef.h", "string.h",
    "span", "array", "optional",
    "windows.h", "tlhelp32.h",
])
ALLOWED_STD = frozenset(["span", "array", "optional", "nullopt", "nullopt_t", "dynamic_extent"])
EXTENSIONS = (".c", ".cpp", ".cc", ".cxx", ".h", ".hpp", ".inl")

INCLUDE_RE = re.compile(r"^[ \t]*#[ \t]*include[ \t]*<([^>\n]*)>", re.M)
STD_RE = re.compile(r"\bstd[ \t]*::[ \t]*([A-Za-z_]\w*)")
# Comments, string and character literals, in one pass so each hides what the others hold.
BLANK_RE = re.compile(r'//(?:\\\n|[^\n])*|/\*.*?\*/|"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'', re.S)


def blank(text):
    """Replace comments and literals by spaces, keeping newlines so line numbers stay true.
    An `#include <x>` is left alone: its `<x>` is not a literal, and `#include "x"` is not read."""
    return BLANK_RE.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)), text)


def scan_text(text, path, waivers=None):
    """Return the list of violation strings for one file's text. `waivers` maps a path suffix to the
    headers that file may include (none by default)."""
    out = []
    norm = path.replace(os.sep, "/")
    waived = frozenset()
    for suffix, headers in (waivers or {}).items():
        if norm == suffix or norm.endswith("/" + suffix):
            waived = headers
    clean = blank(text)
    for m in INCLUDE_RE.finditer(clean):
        header = m.group(1).strip()
        if header in ALLOWED_HEADERS or header in waived:
            continue
        line = clean.count("\n", 0, m.start()) + 1
        out.append("%s:%d: #include <%s> is not on the allow-list" % (path, line, header))
    for m in STD_RE.finditer(clean):
        if m.group(1) in ALLOWED_STD:
            continue
        line = clean.count("\n", 0, m.start()) + 1
        out.append("%s:%d: std::%s is not allowed" % (path, line, m.group(1)))
    return out


def collect(paths):
    files = []
    for p in paths:
        if os.path.isdir(p):
            for root, dirs, names in os.walk(p):
                dirs.sort()
                for n in sorted(names):
                    if n.endswith(EXTENSIONS):
                        files.append(os.path.join(root, n))
        else:
            files.append(p)
    return files


def parse_args(argv):
    """Return (waivers, paths), or None for a usage error."""
    waivers = {}
    paths = []
    i = 0
    while i < len(argv):
        if argv[i] == "--waive":
            if i + 1 >= len(argv) or "=" not in argv[i + 1]:
                return None
            suffix, _, headers = argv[i + 1].partition("=")
            names = [h for h in headers.split(",") if h]
            if not suffix or not names:
                return None
            waivers[suffix] = waivers.get(suffix, frozenset()) | frozenset(names)
            i += 2
        elif argv[i].startswith("--"):
            return None
        else:
            paths.append(argv[i])
            i += 1
    return (waivers, paths) if paths else None


def main(argv):
    parsed = None if not argv or argv[0] in ("-h", "--help") else parse_args(argv)
    if parsed is None:
        print(__doc__.split("Usage:")[1].strip(), file=sys.stderr)
        return 2
    waivers, paths = parsed
    files = collect(paths)
    if not files:
        print("check-no-stl: no source files found under: %s" % " ".join(paths), file=sys.stderr)
        return 2
    violations = []
    for f in files:
        try:
            with open(f, "r", encoding="utf-8", errors="replace") as fh:
                text = fh.read()
        except OSError as e:
            print("check-no-stl: cannot read %s: %s" % (f, e), file=sys.stderr)
            return 2
        violations.extend(scan_text(text, f, waivers))
    for v in violations:
        print("FAIL " + v)
    if violations:
        print("check-no-stl: %d violation(s) in %d file(s) scanned" % (len(violations), len(files)))
        return 1
    print("check-no-stl: %d file(s) clean" % len(files))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

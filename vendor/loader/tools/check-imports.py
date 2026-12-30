#!/usr/bin/env python3
"""tools/check-imports.py

Purpose: import allow-list gate (CML-003 items 6 and 7). Reads the import
         tables of our own built 32-bit PE DLLs (the regular and the delay-load
         import directories) and fails on any import that is not named in the
         allow-list file. It parses the PE headers as data; it never touches
         code bytes.
Authors: Matt Modene (@mattmodene)

The PE reading is tools/pereader.py, shared with check-no-spike.py.

Usage: python3 -I -B tools/check-imports.py --allow FILE [--list] DLL [DLL ...]

Allow-list format: one `dllname functionname` pair per line, `#` starts a
comment, DLL names are compared case-insensitively and function names exactly.
There is no wildcard and an import by ordinal is never allowed.

Besides the import allow-list it fails a DLL with a TLS section or a TLS
directory, a machine other than i386, or that is not marked as a DLL.

It does NOT catch a start-up or shutdown table: a static constructor (`.ctors`),
a destructor function (`.dtors`) or a `.CRT$*` initialiser entry. The linker folds
each of those input sections into `.rdata`, so the built DLL has none to find,
and under -nostdlib nothing runs them. tools/check-no-ctors.py holds that rule
(docs/coding-standard.md, rule 14) by reading the objects the DLL is linked from.
Those prefixes stay in the list below as a backstop only.

Exit codes: 0 every DLL is clean, 1 at least one violation, 2 usage error or a
file that is not a well-formed 32-bit x86 PE.
"""

import argparse
import os
import sys

# `python3 -I` puts no script directory on sys.path; the shared PE reader is beside this file.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from pereader import (  # noqa: E402
    CHAR_DLL, DIR_DELAY_IMPORT, DIR_IMPORT, DIR_TLS, MACHINE_I386, PE32_MAGIC, Pe, PeError)

# Sections that exist only when the CRT or the C++ runtime is present: constructor
# and destructor tables, the CRT's own tables, thread-local storage. None may appear
# in a CRT-free DLL (CML-003 item 6, the CRT-free link; docs/coding-standard.md rules
# 14 and 15). The linker folds `.ctors`, `.dtors` and `.CRT$*` into `.rdata` before
# this check sees the DLL, so those are held by tools/check-no-ctors.py instead and
# their prefixes here are a backstop; the TLS check is real.
FORBIDDEN_SECTION_PREFIXES = (".ctors", ".dtors", ".CRT", ".tls", ".init_array", ".fini_array")


def load_allow(path):
    allowed = set()
    with open(path, "r", encoding="ascii") as fh:
        for n, line in enumerate(fh, 1):
            text = line.split("#", 1)[0].strip()
            if not text:
                continue
            parts = text.split()
            if len(parts) != 2:
                raise PeError("%s:%d: expected `dll function`" % (path, n))
            allowed.add((parts[0].lower(), parts[1]))
    return allowed


def main(argv):
    ap = argparse.ArgumentParser(description="PE import allow-list gate")
    ap.add_argument("--allow", required=True, help="allow-list file")
    ap.add_argument("--list", action="store_true", help="print every import found")
    ap.add_argument("dlls", nargs="+", metavar="DLL")
    args = ap.parse_args(argv)

    try:
        allowed = load_allow(args.allow)
    except (OSError, PeError, UnicodeDecodeError) as exc:
        print("check-imports: cannot read allow-list: %s" % exc, file=sys.stderr)
        return 2

    status = 0
    for path in args.dlls:
        try:
            with open(path, "rb") as fh:
                pe = Pe(fh.read())
            found = pe.imports()
        except (OSError, PeError) as exc:
            print("check-imports: %s: %s" % (path, exc), file=sys.stderr)
            return 2
        problems = []
        for name in pe.section_names:
            if name.startswith(FORBIDDEN_SECTION_PREFIXES):
                problems.append("section %s: a CRT-free DLL has no constructor, CRT or TLS sections" % name)
        if pe.directory(DIR_TLS)[0] != 0:
            problems.append("has a TLS directory (thread-local storage is not allowed)")
        if pe.machine != MACHINE_I386:
            problems.append("machine 0x%04x is not i386" % pe.machine)
        if not pe.characteristics & CHAR_DLL:
            problems.append("not marked as a DLL")
        for dll, kind, sym in found:
            if args.list:
                print("  %s %s!%s" % (kind, dll.lower(), sym))
            if (dll.lower(), sym) not in allowed:
                problems.append("import not on the allow-list: %s!%s%s" % (
                    dll.lower(), sym, " (delay-load)" if kind == "delay" else ""))
        if problems:
            status = 1
            for p in problems:
                print("FAIL %s: %s" % (path, p))
        else:
            dlls = {d.lower() for d, _k, _s in found}
            print("OK   %s: %d imports from %d DLLs, all allowed" % (path, len(found), len(dlls)))
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

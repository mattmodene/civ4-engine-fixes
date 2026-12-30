#!/usr/bin/env python3
"""tools/check-memory.py

Purpose: the memory-budget gate of the build kit (CML-005 item 8b; CML-006
         item 1). For each module DLL a consumer builds it adds two figures and holds the sum to the module's line in the
         consumer's budget file:
           static memory   the writable data of the built DLL, read from its PE section table with the kit's own reader
                           (tools/pereader.py);
           arena budget    `arena_budget_bytes` of `[module]` in the module's sidecar `<stem>.module.ini` (SDK-004
                           item 4); an absent key, or an absent sidecar file, is 0 (the arena is off: a
                           module with static tables only declares nothing).
         It reads no byte of a game or a mod binary: only the consumer's own DLLs (their headers) and sidecars.
Authors: Matt Modene (@mattmodene)

WHICH SECTIONS COUNT. A section of the DLL counts when its section header says it is writable (IMAGE_SCN_MEM_WRITE) and neither
executable (IMAGE_SCN_MEM_EXECUTE) nor discardable (IMAGE_SCN_MEM_DISCARDABLE). That is `.data` and `.bss` as these links
produce them (initialised and zero-initialised static data, the module's per-plot tables among it), and it follows the flags
rather than the names, so a data section the linker names otherwise counts and a read-only one (`.rdata`, `.idata`, `.edata`,
`.rsrc`, `.reloc`) or the code never does. A section counts by its VIRTUAL size (what the loader maps; for `.bss` the file holds
nothing), or by its raw size when the header gives a virtual size of 0. The figure is not rounded to a page or to the section
alignment: it is the sum of the sizes the section headers state, so a budget line is a number a reader can reproduce from the
headers, and the page rounding the loader adds (below the section alignment per section) is inside the margin a budget is given.
The arena figure is added as the sidecar states it (SDK-004 counts it after the 64 KiB rounding of each block).

THE BUDGET FILE. One line `<module> <bytes>` per module, `#` starts a comment, a blank line is ignored; the module is the DLL's
file name without `.dll`. A line that is not that, a byte count that is not a decimal digit string or a module named twice is a
malformed file (exit 2): the gate cannot trust any of it.

IT FAILS (exit 1, one `FAIL` line each, naming the file) when
  - the sum is over the module's line;                                         (over budget)
  - a DLL given has no line in the budget file;                                (missing line)
  - a line of the budget file names none of the DLLs given;                    (stale line)
  - a sidecar's `arena_budget_bytes` is malformed: not a decimal digit string with no leading zero (`0` itself is valid) of at
    most 4294967295, or given twice with different values in `[module]`.      (malformed key)
A key of that name outside `[module]` is not this gate's business (the sidecar readers refuse it as an unknown key); the rest of
the sidecar is not checked here either (the sidecar check of the consumer does that). The key is read by the kit's sidecar reader
(`arena_budget` of tools/check-sidecars.py), so a sidecar that is not lexically a sidecar (a byte outside printable ASCII, a
byte-order mark, a line that is no section, comment or key) is malformed here too. The sidecar is looked for beside the DLL,
or in `--sidecar-dir`.

Usage: python3 -I -B tools/check-memory.py --budget FILE [--sidecar-dir DIR] DLL [DLL ...]
Exit codes: 0 every module is within its budget, 1 at least one failure, 2 a usage error, a budget file that is malformed or
unreadable, or a DLL that is not a well-formed 32-bit PE.
"""

import argparse
import importlib.util
import os
import re
import sys

# `python3 -I` puts no script directory on sys.path; the shared PE reader is beside this file.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from pereader import (  # noqa: E402
    SCN_MEM_DISCARDABLE, SCN_MEM_EXECUTE, SCN_MEM_WRITE, Pe, PeError)

COUNT_RE = re.compile(r"^[0-9]+$")
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.+-]*$")


class BudgetError(Exception):
    pass


def load_budget(path):
    """`<module> <bytes>` lines -> {module: bytes}. Raises BudgetError on anything malformed."""
    budget = {}
    with open(path, "r", encoding="ascii") as fh:
        for n, line in enumerate(fh, 1):
            text = line.split("#", 1)[0].strip()
            if not text:
                continue
            parts = text.split()
            if len(parts) != 2 or not NAME_RE.match(parts[0]) or not COUNT_RE.match(parts[1]):
                raise BudgetError("%s:%d: expected `<module> <bytes>`" % (path, n))
            if parts[0] in budget:
                raise BudgetError("%s:%d: module `%s` is named twice" % (path, n, parts[0]))
            budget[parts[0]] = int(parts[1])
    return budget


def static_memory(pe):
    """The sum of the virtual sizes of the writable, non-executable, non-discardable sections."""
    total = 0
    for _name, vsize, rawsize, flags in pe.section_info:
        if flags & SCN_MEM_WRITE and not flags & (SCN_MEM_EXECUTE | SCN_MEM_DISCARDABLE):
            total += vsize if vsize else rawsize
    return total


def arena_budget(text):
    """The `arena_budget_bytes` of `[module]` in sidecar TEXT: (value, None), or (None, reason) when malformed. Absent is 0. The reading is
    the kit's sidecar reader's own (`arena_budget` of tools/check-sidecars.py, a kit file beside this one), so the gate and the sidecar
    check cannot disagree on the grammar."""
    spec = importlib.util.spec_from_file_location("check_sidecars", os.path.join(os.path.dirname(os.path.abspath(__file__)), "check-sidecars.py"))
    reader = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(reader)
    return reader.arena_budget(text)


def sidecar_path(dll, sidecar_dir):
    stem = os.path.basename(dll)[:-4]
    return os.path.join(sidecar_dir if sidecar_dir else os.path.dirname(dll), stem + ".module.ini")


def main(argv):
    ap = argparse.ArgumentParser(description="static memory plus declared arena budget against a budget file")
    ap.add_argument("--budget", required=True, help="the consumer's tools/memory-budget.txt")
    ap.add_argument("--sidecar-dir", help="where the <stem>.module.ini files are (default: beside each DLL)")
    ap.add_argument("dlls", nargs="+", metavar="DLL")
    args = ap.parse_args(argv)

    try:
        budget = load_budget(args.budget)
    except (OSError, UnicodeDecodeError, BudgetError) as exc:
        print("check-memory: cannot use the budget file: %s" % exc, file=sys.stderr)
        return 2

    status = 0
    built = set()
    for path in args.dlls:
        if not path.lower().endswith(".dll"):
            print("check-memory: %s: not a .dll file name" % path, file=sys.stderr)
            return 2
        module = os.path.basename(path)[:-4]
        try:
            with open(path, "rb") as fh:
                pe = Pe(fh.read())
        except (OSError, PeError) as exc:
            print("check-memory: %s: %s" % (path, exc), file=sys.stderr)
            return 2
        built.add(module)
        static = static_memory(pe)

        arena = 0
        side = sidecar_path(path, args.sidecar_dir)
        if os.path.isfile(side):
            try:
                with open(side, "rb") as fh:
                    text = fh.read().decode("utf-8")
            except (OSError, UnicodeDecodeError) as exc:
                print("check-memory: %s: %s" % (side, exc), file=sys.stderr)
                return 2
            arena, why = arena_budget(text)
            if why:
                print("FAIL %s: malformed key in %s: %s" % (path, side, why))
                status = 1
                continue

        if module not in budget:
            print("FAIL %s: no memory budget for %s in %s" % (path, module, args.budget))
            status = 1
            continue
        total = static + arena
        if total > budget[module]:
            print("FAIL %s: %d bytes static + %d bytes arena = %d exceeds the budget of %d" % (path, static, arena, total, budget[module]))
            status = 1
        else:
            print("OK   %s: %d bytes static + %d bytes arena = %d, budget %d" % (path, static, arena, total, budget[module]))

    for module in sorted(set(budget) - built):
        print("FAIL %s: stale line: `%s` names none of the modules built" % (args.budget, module))
        status = 1
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

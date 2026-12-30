#!/usr/bin/env python3
"""tests/tools/test_check_memory.py

Purpose: prove tools/check-memory.py (CML-005 item 8b) accepts what it should and rejects each fault it claims to reject, over small
         synthetic PE32 files built here (no compiler, no game or mod bytes) and synthetic sidecars: the figure (writable sections
         only, by flag; virtual size, raw size when the virtual size is 0; read-only, executable and discardable sections never),
         within budget (at the line exactly, one over), a missing line, a stale line, a malformed `arena_budget_bytes` (every
         grammar fault), an absent key or sidecar counting 0, a present key adding to the sum, the key outside `[module]` ignored,
         a malformed budget file and a bad PE (exit 2, never a rejection). Every rejection must exit 1 and say why; a crash or a
         usage error (2) cannot pass for one. When the loader's sidecar corpus (tests/fixtures/sidecar-corpus) is present, every
         arena case of it is run through the gate's reader as well and a line says so; in a tree without the corpus (the kit-only
         tree of `make selftest-build-kit`) a SKIPPED line says that instead.
Authors: Matt Modene (@mattmodene)

Run: python3 -I -B tests/tools/test_check_memory.py   (from the repository root)
"""

import importlib.util
import io
import os
import struct
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "tools"))
spec = importlib.util.spec_from_file_location("check_memory", os.path.join(ROOT, "tools", "check-memory.py"))
cm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cm)

FAILURES = 0
CODE = 0x60000020      # code, executable, readable
RDATA = 0x40000040     # initialised data, readable
DATA = 0xC0000040      # initialised data, readable and writable
BSS = 0xC0000080       # uninitialised data, readable and writable
RELOC = 0x42000040     # discardable, readable
WX = 0xE0000020        # writable and executable: executable, so not data
WD = 0xC2000040        # writable and discardable: discardable, so not data (the one flag that alone keeps a writable section out)


def check(cond, what):
    global FAILURES
    if not cond:
        FAILURES += 1
        print("FAIL  " + what)
    else:
        print("ok    " + what)


def build_pe(sections):
    """sections: list of (name, virtual_size, raw_size, flags). A 32-bit PE with only a section table (no imports)."""
    raw = 0x400
    pe_off = 0x80
    opt_size = 224
    headers = bytearray(raw)
    headers[0:2] = b"MZ"
    struct.pack_into("<I", headers, 0x3C, pe_off)
    headers[pe_off:pe_off + 4] = b"PE\0\0"
    struct.pack_into("<HHIIIHH", headers, pe_off + 4, 0x014C, len(sections), 0, 0, 0, opt_size, 0x2102)
    opt = pe_off + 24
    struct.pack_into("<H", headers, opt, 0x010B)
    struct.pack_into("<I", headers, opt + 92, 16)
    sec = opt + opt_size
    for i, (name, vsize, rawsize, flags) in enumerate(sections):
        base = sec + 40 * i
        headers[base:base + 8] = name.encode("ascii").ljust(8, b"\0")
        struct.pack_into("<IIIIIIHHI", headers, base + 8, vsize, 0x1000 * (i + 1), rawsize, raw if rawsize else 0, 0, 0, 0, 0, flags)
    return bytes(headers)


def sidecar(*module_lines, other=""):
    return "[module]\nformat=1\nname=m\n" + "".join(l + "\n" for l in module_lines) + other


class Tree:
    def __init__(self, scratch, tag):
        self.dir = os.path.join(scratch, tag)
        os.makedirs(self.dir)

    def dll(self, stem, sections, side=None):
        with open(os.path.join(self.dir, stem + ".dll"), "wb") as fh:
            fh.write(build_pe(sections))
        if side is not None:
            with open(os.path.join(self.dir, stem + ".module.ini"), "w", encoding="utf-8", newline="") as fh:
                fh.write(side)
        return os.path.join(self.dir, stem + ".dll")

    def budget(self, text, name="memory-budget.txt"):
        path = os.path.join(self.dir, name)
        with open(path, "w", encoding="ascii") as fh:
            fh.write(text)
        return path


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    so, se = sys.stdout, sys.stderr
    sys.stdout, sys.stderr = out, err
    try:
        rc = cm.main(argv)
    finally:
        sys.stdout, sys.stderr = so, se
    return rc, out.getvalue(), err.getvalue()


STD = [(".text", 0x300, 0x200, CODE), (".rdata", 0x500, 0x200, RDATA), (".data", 0x100, 0x200, DATA), (".bss", 0x2000, 0, BSS), (".reloc", 0x40, 0x200, RELOC)]
STATIC = 0x100 + 0x2000   # .data + .bss


def test_figure(scratch):
    t = Tree(scratch, "figure")
    dll = t.dll("a", STD)
    with open(dll, "rb") as fh:
        check(cm.static_memory(cm.Pe(fh.read())) == STATIC, "the figure is .data plus .bss by their virtual sizes (read-only, code and discardable never)")
    pe = cm.Pe(build_pe([(".text", 10, 10, CODE), (".rdata", 20, 20, RDATA)]))
    check(cm.static_memory(pe) == 0, "a DLL with no writable section has static memory 0")
    pe = cm.Pe(build_pe([(".data", 0, 0x200, DATA)]))
    check(cm.static_memory(pe) == 0x200, "a virtual size of 0 counts the raw size")
    pe = cm.Pe(build_pe([(".weird", 0x80, 0x200, DATA), (".wx", 0x1000, 0x200, WX)]))
    check(cm.static_memory(pe) == 0x80, "a writable section counts by its flag, whatever its name; a writable and executable one is code")
    pe = cm.Pe(build_pe([(".data", 0x100, 0x200, DATA), (".init", 0x4000, 0x200, WD)]))
    check(cm.static_memory(pe) == 0x100, "a writable and discardable section never counts (discardable alone excludes it)")
    pe = cm.Pe(build_pe([(".text", 0x4000, 0x200, CODE), (".wx", 0x4000, 0x200, WX)]))
    check(cm.static_memory(pe) == 0, "a writable section that is also executable never counts (executable alone excludes it)")


def test_budget(scratch):
    t = Tree(scratch, "budget")
    dll = t.dll("a", STD)
    rc, out, _ = run(["--budget", t.budget("a %d\n" % STATIC), dll])
    check(rc == 0 and out.startswith("OK   ") and ("= %d, budget %d" % (STATIC, STATIC)) in out, "a module exactly at its line passes")
    rc, out, _ = run(["--budget", t.budget("# a comment\n\na %d  # why\n" % (STATIC + 1)), dll])
    check(rc == 0, "a module under its line passes, comments and blank lines in the budget file are ignored")
    rc, out, _ = run(["--budget", t.budget("a %d\n" % (STATIC - 1)), dll])
    check(rc == 1 and "FAIL" in out and "exceeds the budget" in out, "over budget by one byte fails (exit 1)")


def test_missing_and_stale(scratch):
    t = Tree(scratch, "lines")
    a = t.dll("a", STD)
    b = t.dll("b", STD)
    rc, out, _ = run(["--budget", t.budget("a 99999\n"), a, b])
    check(rc == 1 and "no memory budget for b" in out and "OK   " in out, "a built module with no line fails (the other is still judged)")
    rc, out, _ = run(["--budget", t.budget("a 99999\nb 99999\nc 5\n"), a, b])
    check(rc == 1 and "stale line" in out and "`c`" in out, "a line naming no built module fails as stale")
    rc, out, _ = run(["--budget", t.budget("a 99999\nb 99999\n"), a, b])
    check(rc == 0, "every module with a line and every line with a module passes")


def test_arena(scratch):
    t = Tree(scratch, "arena")
    budget = t.budget("m %d\n" % (STATIC + 1000))
    dll = t.dll("m", STD, sidecar("arena_budget_bytes=1000"))
    rc, out, _ = run(["--budget", budget, dll])
    check(rc == 0 and ("%d bytes static + 1000 bytes arena" % STATIC) in out, "the arena budget adds to the static memory; the sum at the line passes")
    dll = t.dll("m", STD, sidecar("arena_budget_bytes=1001"))
    rc, out, _ = run(["--budget", budget, dll])
    check(rc == 1 and "exceeds the budget" in out, "the arena budget alone pushes the sum over the line")
    dll = t.dll("m", STD, sidecar("arena_budget_bytes=0"))
    rc, _, _ = run(["--budget", budget, dll])
    check(rc == 0, "arena_budget_bytes=0 counts 0")
    dll = t.dll("m", STD, sidecar("title=x"))
    rc, out, _ = run(["--budget", budget, dll])
    check(rc == 0 and "+ 0 bytes arena" in out, "an absent key counts 0")
    dll = t.dll("m", STD)
    rc, out, _ = run(["--budget", budget, dll])
    check(rc == 0 and "+ 0 bytes arena" in out, "an absent sidecar counts 0")
    dll = t.dll("m", STD, sidecar(other="[option.x]\narena_budget_bytes=99999999\n"))
    rc, out, _ = run(["--budget", budget, dll])
    check(rc == 0 and "+ 0 bytes arena" in out, "the key outside [module] is not read (the sidecar readers refuse it as an unknown key)")
    dll = t.dll("m", STD, sidecar("arena_budget_bytes = 1000 "))
    rc, _, _ = run(["--budget", budget, dll])
    check(rc == 0, "blanks around the key and the value are trimmed")
    dll = t.dll("m", STD, sidecar("arena_budget_bytes=1000", "arena_budget_bytes=1000"))
    rc, _, _ = run(["--budget", budget, dll])
    check(rc == 0, "a repeated key with the same value is accepted")
    sdir = Tree(scratch, "arena-dir")
    dll = t.dll("m", STD)
    sdir.dll("unused", STD, None)
    with open(os.path.join(sdir.dir, "m.module.ini"), "w", encoding="utf-8") as fh:
        fh.write(sidecar("arena_budget_bytes=1001"))
    rc, out, _ = run(["--budget", budget, "--sidecar-dir", sdir.dir, dll])
    check(rc == 1 and "exceeds" in out, "--sidecar-dir reads the sidecar from there, not beside the DLL")


BAD_KEYS = ["", "01", "00", "+1", "-1", "1k", "4294967296", "99999999999999999999", "0x10", "1 0", "1.0"]


def test_malformed_key(scratch):
    t = Tree(scratch, "malformed")
    budget = t.budget("m 999999999999\n")
    for value in BAD_KEYS:
        dll = t.dll("m", STD, sidecar("arena_budget_bytes=" + value))
        rc, out, _ = run(["--budget", budget, dll])
        check(rc == 1 and "malformed key" in out, "arena_budget_bytes=%r fails as malformed (exit 1)" % value)
    dll = t.dll("m", STD, sidecar("arena_budget_bytes=1", "arena_budget_bytes=2"))
    rc, out, _ = run(["--budget", budget, dll])
    check(rc == 1 and "conflicting-key" in out and "repeated with another value" in out, "the key given twice with different values fails as malformed")
    dll = t.dll("m", STD, "\ufeff" + sidecar("arena_budget_bytes=1"))
    rc, out, _ = run(["--budget", budget, dll])
    check(rc == 1 and "malformed key" in out, "a sidecar that is not lexically a sidecar (a byte-order mark) fails as malformed, as the kit's sidecar reader refuses it")
    dll = t.dll("m", STD, sidecar("arena_budget_bytes=4294967295"))
    rc, out, _ = run(["--budget", budget, dll])
    check(rc == 0, "the largest valid value, 4294967295, is accepted (and is within this budget)")
    # A malformed key is a failure even for a module with a line, and does not hide the other modules.
    t2 = Tree(scratch, "malformed2")
    bad = t2.dll("m", STD, sidecar("arena_budget_bytes=01"))
    good = t2.dll("n", STD)
    rc, out, _ = run(["--budget", t2.budget("m 99999\nn 99999\n"), bad, good])
    check(rc == 1 and "FAIL" in out and "OK   " in out and "stale" not in out, "a malformed key fails its module, the others are still judged, and its line is not stale")


def test_usage_and_bad_input(scratch):
    t = Tree(scratch, "usage")
    dll = t.dll("a", STD)
    for text, why in (("a\n", "one field"), ("a 1 2\n", "three fields"), ("a x\n", "a non-numeric byte count"), ("a -1\n", "a negative count"),
                      ("a 1\na 2\n", "a module named twice"), ("bad name 1\n", "a name with a space")):
        rc, _, err = run(["--budget", t.budget(text), dll])
        check(rc == 2 and "cannot use the budget file" in err, "a malformed budget file (%s) is exit 2" % why)
    rc, _, err = run(["--budget", os.path.join(t.dir, "absent.txt"), dll])
    check(rc == 2, "an unreadable budget file is exit 2")
    path = os.path.join(t.dir, "junk.dll")
    with open(path, "wb") as fh:
        fh.write(b"not a pe file at all")
    rc, _, err = run(["--budget", t.budget("junk 1\n"), path])
    check(rc == 2 and "junk.dll" in err, "a file that is not a PE is exit 2")
    rc, _, err = run(["--budget", t.budget("a 1\n"), os.path.join(t.dir, "a.exe")])
    check(rc == 2, "a path that is not a .dll name is exit 2")
    rc, _, err = run(["--budget", t.budget("a 1\n"), os.path.join(t.dir, "gone.dll")])
    check(rc == 2, "a missing DLL is exit 2")


def test_corpus():
    corpus = os.path.join(ROOT, "tests", "fixtures", "sidecar-corpus", "cases")
    if not os.path.isdir(corpus):
        print("SKIPPED: the sidecar corpus is not in this tree (tests/fixtures/sidecar-corpus); the inline sidecars above hold the grammar")
        return
    seen = 0
    for name in sorted(os.listdir(corpus)):
        if "arena-budget" not in name or not name.endswith(".module.ini"):
            continue
        case = name[:-len(".module.ini")]
        with open(os.path.join(corpus, case + ".expect"), encoding="ascii") as fh:
            expect = dict(l.rstrip("\n").split("=", 1) for l in fh if "=" in l)
        with open(os.path.join(corpus, name), "rb") as fh:
            text = fh.read().decode("utf-8")
        value, why = cm.arena_budget(text)
        if case.startswith("unknown-key-"):
            check(value == 0 and why is None, "corpus %s: the key outside [module] reads as absent" % case)
        elif expect["verdict"] == "ok":
            check(why is None and value == int(expect.get("module.arena_budget_bytes", "0")), "corpus %s: reads %s" % (case, expect.get("module.arena_budget_bytes", "0")))
        else:
            check(value is None and expect.get("reason") == "bad-arena-budget" and why is not None, "corpus %s: malformed, as the corpus says" % case)
        seen += 1
    check(seen >= 12, "the corpus arena cases were found (%d)" % seen)


def main():
    with tempfile.TemporaryDirectory(prefix="check-memory-test-") as scratch:
        test_figure(scratch)
        test_budget(scratch)
        test_missing_and_stale(scratch)
        test_arena(scratch)
        test_malformed_key(scratch)
        test_usage_and_bad_input(scratch)
    test_corpus()
    print("%s: %d failed" % (os.path.basename(__file__), FAILURES))
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""tests/tools/test_check_signatures.py

Purpose: the negative controls of tools/check-signatures.py, the kit's cross-repository overlap check that a consumer's
         `make check-signatures` runs (CML-002 items 2, 3 and 6; CML-005 items 1 and 7; `make selftest-signatures`).
         A throwaway tree of synthetic windows is built, one rule is broken in it at a time, and
         tools/check-signatures.py must fail on each with the rule named: a window shorter than the
         minimum, a window that overlaps another in the same image, a window that overlaps a loader
         window (the cross-repository check), an image with no vendored loader windows, an
         unparseable file. The controls beside them must pass: windows that touch without
         overlapping, in the same image and against a loader window. (This repository has no pinned copy
         of its own windows, so there is no "real repository" control here.)
Authors: Matt Modene (@mattmodene)

Run through `make selftest-signatures` and `make test` (python3 -I -B tests/tools/test_check_signatures.py, from
the repository root). The windows are synthetic: bytes made up here and hashed by
`hash-signature.py generate`, in a directory under build/ that is git-ignored; nothing from a game
or a mod is read, and nothing but the hashed form is kept. Exit 0 when every case behaves as
expected, 1 otherwise.
"""

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DRIVER = os.path.join(ROOT, "tools", "check-signatures.py")
SIGTOOL = os.path.join(ROOT, "tools", "hash-signature.py")

failures = 0
cases = 0


def report(ok, what, detail=""):
    global failures, cases
    cases += 1
    if ok:
        print("ok    %s" % what)
    else:
        failures += 1
        print("FAIL  %s%s" % (what, (": " + detail) if detail else ""))


def run(cmd):
    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)
    return p.returncode, p.stdout


def make_window(path, rva, length=64, seed=1):
    """Write a committed .sighash holding one synthetic window (length bytes, all compared)."""
    raw = path + ".rawsig"
    data = bytes((seed * 31 + i * 7) % 256 for i in range(length))
    with open(raw, "w", encoding="ascii") as fh:
        fh.write("0x%x  %s ; synthetic window for the self-test\n" % (rva, " ".join("%02x" % b for b in data)))
    rc, out = run([sys.executable, "-I", "-B", SIGTOOL, "generate", raw, "-o", path])
    os.remove(raw)
    if rc != 0:
        raise RuntimeError("could not generate a synthetic window: %s" % out)


def make_masked_window(path, rva, length=64, seed=1, wildcard=7):
    """As make_window, with one wildcard position: the same bytes under another mask (another hash of the same span)."""
    raw = path + ".rawsig"
    data = bytes((seed * 31 + i * 7) % 256 for i in range(length))
    cells = ["??" if i == wildcard else "%02x" % b for i, b in enumerate(data)]
    with open(raw, "w", encoding="ascii") as fh:
        fh.write("0x%x  %s ; synthetic window with one wildcard\n" % (rva, " ".join(cells)))
    rc, out = run([sys.executable, "-I", "-B", SIGTOOL, "generate", raw, "-o", path])
    os.remove(raw)
    if rc != 0:
        raise RuntimeError("could not generate a synthetic window: %s" % out)


def make_short_window(path, rva):
    """A well-formed line with 20 compared bytes: below the minimum of 32 (CML-002 item 2)."""
    mask = "FF" * 20 + "00" * 20
    digest = hashlib.sha256(bytes(40)).hexdigest()
    with open(path, "w", encoding="ascii") as fh:
        fh.write("window rva=0x%08X length=40 mask=%s sha256=%s ; synthetic short window\n" % (rva, mask, digest))


def tree(base, name):
    root = os.path.join(base, name)
    os.makedirs(os.path.join(root, "signatures"))
    return root


def check(root):
    work = os.path.join(root, "work")
    return run([sys.executable, "-I", "-B", DRIVER, "--root", root, "--tool", SIGTOOL, "--work", work])


def expect(what, root, want_rc, want_text):
    rc, out = check(root)
    report(rc == want_rc and want_text in out, what,
           "exit %d, wanted %d with %r; output: %s" % (rc, want_rc, want_text, out.strip()[:400]))


def main():
    base_dir = os.path.join(os.environ.get("CIVML_BUILD") or os.path.join(ROOT, "build"), "selftest-signatures")   # this run's build directory (the Makefile sets it)
    os.makedirs(base_dir, exist_ok=True)
    base = tempfile.mkdtemp(prefix="case.", dir=base_dir)
    try:
        # The control: windows that touch (0x1000..0x103f and 0x1040..0x107f) without overlapping,
        # in the same image and against a loader window, and a far window in the loader's.
        ok = tree(base, "ok")
        for d in ("exe-tst-0000abcd", "loader/exe-tst-0000abcd"):
            os.makedirs(os.path.join(ok, "signatures", d))
        make_window(os.path.join(ok, "signatures/exe-tst-0000abcd/a.sighash"), 0x1000, seed=1)
        make_window(os.path.join(ok, "signatures/exe-tst-0000abcd/b.sighash"), 0x1040, seed=2)
        make_window(os.path.join(ok, "signatures/loader/exe-tst-0000abcd/l1.sighash"), 0x1080, seed=3)
        make_window(os.path.join(ok, "signatures/loader/exe-tst-0000abcd/l2.sighash"), 0x9000, seed=4)
        expect("control: touching windows, here and against the loader's, pass", ok, 0,
               "1 image(s) compared with the loader's windows")

        # A window shorter than the minimum.
        short = tree(base, "short")
        os.makedirs(os.path.join(short, "signatures/exe-tst-0000abcd"))
        os.makedirs(os.path.join(short, "signatures/loader/exe-tst-0000abcd"))
        make_short_window(os.path.join(short, "signatures/exe-tst-0000abcd/a.sighash"), 0x1000)
        make_window(os.path.join(short, "signatures/loader/exe-tst-0000abcd/l.sighash"), 0x9000)
        expect("a window below the minimum of unmasked bytes", short, 1, "only 20 unmasked bytes")

        # Two windows of one image that overlap (one byte).
        own = tree(base, "own")
        os.makedirs(os.path.join(own, "signatures/exe-tst-0000abcd"))
        os.makedirs(os.path.join(own, "signatures/loader/exe-tst-0000abcd"))
        make_window(os.path.join(own, "signatures/exe-tst-0000abcd/a.sighash"), 0x1000, seed=1)
        make_window(os.path.join(own, "signatures/exe-tst-0000abcd/b.sighash"), 0x103F, seed=2)
        make_window(os.path.join(own, "signatures/loader/exe-tst-0000abcd/l.sighash"), 0x9000, seed=3)
        expect("two windows of one image that overlap by one byte", own, 1, "overlaps")

        # A window of this repository that overlaps a loader window (by one byte): the cross-repository case.
        cross = tree(base, "cross")
        os.makedirs(os.path.join(cross, "signatures/exe-tst-0000abcd"))
        os.makedirs(os.path.join(cross, "signatures/loader/exe-tst-0000abcd"))
        make_window(os.path.join(cross, "signatures/exe-tst-0000abcd/a.sighash"), 0x1000, seed=1)
        make_window(os.path.join(cross, "signatures/loader/exe-tst-0000abcd/l.sighash"), 0x103F, seed=3)
        expect("a window that overlaps a loader window by one byte", cross, 1,
               "overlaps a window of the loader's")

        # O4 (CML-005, 2026-12-18): a window published identically by both repositories (same offset, length, mask and hash) is one
        # window; any other way of sharing a span is not.
        def shared_case(name, own_files, loader_files):
            case = tree(base, name)
            os.makedirs(os.path.join(case, "signatures/exe-tst-0000abcd"))
            os.makedirs(os.path.join(case, "signatures/loader/exe-tst-0000abcd"))
            for leaf, maker, args in own_files:
                maker(os.path.join(case, "signatures/exe-tst-0000abcd", leaf), *args[0], **args[1])
            for leaf, maker, args in loader_files:
                maker(os.path.join(case, "signatures/loader/exe-tst-0000abcd", leaf), *args[0], **args[1])
            return case

        same = shared_case("shared-identical", [("a.sighash", make_window, ((0x1000,), {"seed": 1}))],
                           [("l.sighash", make_window, ((0x1000,), {"seed": 1}))])
        expect("an identical window in both repositories is one shared window", same, 0, "1 shared window(s)")
        expect("the shared window is named in the output", same, 0, "shared window: ")
        disagree = shared_case("shared-disagree", [("a.sighash", make_window, ((0x1000,), {"seed": 1}))],
                               [("l.sighash", make_window, ((0x1000,), {"seed": 2}))])
        expect("the same span and mask with another hash is windows-disagree", disagree, 1, "windows-disagree")
        other_length = shared_case("shared-length", [("a.sighash", make_window, ((0x1000,), {"seed": 1}))],
                                   [("l.sighash", make_window, ((0x1000,), {"seed": 1, "length": 80}))])
        expect("the same start with another length is an overlap", other_length, 1, "overlaps a window of the loader's")
        other_mask = shared_case("shared-mask", [("a.sighash", make_window, ((0x1000,), {"seed": 1}))],
                                 [("l.sighash", make_masked_window, ((0x1000,), {"seed": 1}))])
        expect("the same span under another mask is an overlap", other_mask, 1, "overlaps a window of the loader's")
        partial = shared_case("shared-partial", [("a.sighash", make_window, ((0x1000,), {"seed": 1}))],
                              [("l.sighash", make_window, ((0x1020,), {"seed": 1}))])
        expect("a partial overlap of equal windows is an overlap", partial, 1, "overlaps a window of the loader's")
        twice = shared_case("shared-twice-own", [("a.sighash", make_window, ((0x1000,), {"seed": 1})),
                                                  ("b.sighash", make_window, ((0x1000,), {"seed": 1}))],
                            [("l.sighash", make_window, ((0x9000,), {"seed": 3}))])
        expect("an identical window in two files of one repository is still an overlap", twice, 1, "overlaps")
        both = shared_case("shared-and-own", [("a.sighash", make_window, ((0x1000,), {"seed": 1})),
                                               ("b.sighash", make_window, ((0x2000,), {"seed": 2}))],
                           [("l.sighash", make_window, ((0x1000,), {"seed": 1}))])
        expect("a shared window beside an own one passes", both, 0, "1 shared window(s)")

        # The same overlap where the loader window contains ours entirely.
        inside = tree(base, "inside")
        os.makedirs(os.path.join(inside, "signatures/exe-tst-0000abcd"))
        os.makedirs(os.path.join(inside, "signatures/loader/exe-tst-0000abcd"))
        make_window(os.path.join(inside, "signatures/exe-tst-0000abcd/a.sighash"), 0x1010, length=32, seed=1)
        make_window(os.path.join(inside, "signatures/loader/exe-tst-0000abcd/l.sighash"), 0x1000, length=128, seed=3)
        expect("a window inside a loader window", inside, 1, "overlaps a window of the loader's")

        # An image here with no vendored loader windows must not pass silently.
        noload = tree(base, "noload")
        os.makedirs(os.path.join(noload, "signatures/exe-tst-0000abcd"))
        make_window(os.path.join(noload, "signatures/exe-tst-0000abcd/a.sighash"), 0x1000)
        expect("an image with no vendored loader windows", noload, 1, "no vendored loader windows")

        # The loader's directory with a different image name does not satisfy the comparison.
        other = tree(base, "other")
        os.makedirs(os.path.join(other, "signatures/exe-tst-0000abcd"))
        os.makedirs(os.path.join(other, "signatures/loader/exe-oth-0000abcd"))
        make_window(os.path.join(other, "signatures/exe-tst-0000abcd/a.sighash"), 0x1000)
        make_window(os.path.join(other, "signatures/loader/exe-oth-0000abcd/l.sighash"), 0x1000)
        expect("a loader window of another image is not a stand-in", other, 1, "no vendored loader windows")

        # The reviewed list of images the loader has no windows for (FIX-002 item 2, owner decision of 2026-12-02).
        pin_a = "a" * 40
        pin_b = "b" * 40

        def listed_tree(name, lines, pin=pin_a, with_pins=True, own_image="dll-x-r1-0000abcd"):
            root = tree(base, name)
            os.makedirs(os.path.join(root, "signatures", own_image))
            make_window(os.path.join(root, "signatures", own_image, "w.sighash"), 0x1000, seed=1)
            if with_pins:
                os.makedirs(os.path.join(root, "vendor", "loader"))
                with open(os.path.join(root, "vendor", "loader", "pins.txt"), "w") as fh:
                    fh.write("# pins\nloader: civ4-mod-loader\nbase-commit: %s  # sha\ntag: none\n" % pin)
            with open(os.path.join(root, "signatures", "no-loader-windows.txt"), "w") as fh:
                fh.write("# the reviewed list\n" + "".join(l + "\n" for l in lines))
            return root

        good = "image dll-x-r1-0000abcd loader-pin %s" % pin_a
        expect("a listed image with no loader windows passes without a comparison",
               listed_tree("listed", [good]), 0, "1 listed without loader windows")
        expect("a trailing comment on a list line is allowed",
               listed_tree("listed-comment", [good + "  # reviewed 2026-12-02"]), 0,
               "0 image(s) compared with the loader's windows, 1 listed")
        expect("an unlisted image still fails beside a list that names another",
               listed_tree("listed-other", ["image dll-y-r1-0000abcd loader-pin %s" % pin_a]), 1, "no vendored loader windows")

        stale_gone = listed_tree("stale-gone", [good, "image dll-gone-r1-0000abcd loader-pin %s" % pin_a])
        expect("a stale line: the image has no window here", stale_gone, 1, "stale line")
        rc, out = check(stale_gone)
        report("image dll-gone-r1-0000abcd has no window" in out, "the stale line names the image and the reason", out.strip()[:300])

        stale_pin = listed_tree("stale-pin", [good], pin=pin_b)
        expect("a stale line: the pin is not the vendored loader commit", stale_pin, 1, "was reviewed at loader pin")

        stale_loader = listed_tree("stale-loader", [good])
        os.makedirs(os.path.join(stale_loader, "signatures/loader/dll-x-r1-0000abcd"))
        make_window(os.path.join(stale_loader, "signatures/loader/dll-x-r1-0000abcd/l.sighash"), 0x9000, seed=3)
        expect("a stale line: the loader now has windows for the image", stale_loader, 1, "now has vendored loader windows")

        empty_img = listed_tree("stale-empty", [good])
        os.remove(os.path.join(empty_img, "signatures/dll-x-r1-0000abcd/w.sighash"))
        expect("a stale line: the image directory is empty", empty_img, 1, "stale line")

        expect("a malformed list line fails", listed_tree("bad-line", [good, "image dll-x-r1-0000abcd"]), 1,
               "not `image <directory> loader-pin")
        expect("a short pin fails", listed_tree("bad-pin", ["image dll-x-r1-0000abcd loader-pin abc123"]), 1,
               "not `image <directory> loader-pin")
        expect("a duplicate image fails", listed_tree("dup", [good, good]), 1, "is listed twice")
        expect("a path in the image name fails", listed_tree("dotdot", [good, "image ../x loader-pin %s" % pin_a]), 1,
               "is not the name of an image directory")
        expect("a list with no readable loader pin is a usage error", listed_tree("nopins", [good], with_pins=False), 2,
               "no readable `base-commit:`")

        # A listed image keeps the per-image window rules: two overlapping windows of it still fail.
        overlap_listed = listed_tree("listed-overlap", [good])
        make_window(os.path.join(overlap_listed, "signatures/dll-x-r1-0000abcd/w2.sighash"), 0x103F, seed=2)
        expect("a listed image's own windows still may not overlap", overlap_listed, 1, "overlaps")

        # The image-name rule (CML-005 item 9): an image directory that is not exe-<store>-<8 hex>, dll-bts-<store>-<8 hex> or dll-<mod>-r<revision>-<8 hex> fails,
        # in this repository's signatures and in the vendored loader copy, even when the two spellings would pair.
        for bad_name in ("img", "c2c-dll", "c2c-dll-r11689", "dll-c2c", "dll-c2c-r11689", "dll-c2c-r11689-6B0E8F09", "exe-steam", "exe-steam-1234567",
                         "dll-c2c-fork-r11687-fde2efe", "dll-c2c-r11689-6b0e8f09-x", "dll-bts-steam", "dll-bts-steam-53674F83",
                         "dll-bts-steam-53674f8", "dll-bts-53674f83", "dll-steam-53674f83"):
            bn = tree(base, "badname-" + bad_name)
            os.makedirs(os.path.join(bn, "signatures", bad_name))
            os.makedirs(os.path.join(bn, "signatures/loader", bad_name))
            make_window(os.path.join(bn, "signatures", bad_name, "a.sighash"), 0x1000, seed=1)
            make_window(os.path.join(bn, "signatures/loader", bad_name, "l.sighash"), 0x9000, seed=3)
            expect("the image name %s breaks the naming rule" % bad_name, bn, 1, "image-name")
        loader_only = tree(base, "badname-loader-copy")
        for d in ("dll-c2c-r11689-6b0e8f09", "loader/c2c-dll-r11689"):
            os.makedirs(os.path.join(loader_only, "signatures", d))
        make_window(os.path.join(loader_only, "signatures/dll-c2c-r11689-6b0e8f09/a.sighash"), 0x1000, seed=1)
        make_window(os.path.join(loader_only, "signatures/loader/c2c-dll-r11689/l.sighash"), 0x9000, seed=3)
        expect("a badly named directory in the vendored loader copy fails too", loader_only, 1, "image-name")
        for good_name in ("exe-gog-4a0c27e6", "dll-c2c-r11689-6b0e8f09", "dll-c2c-fork-r11687-fde2efeb", "dll-bts-steam-r1-53674f83", "dll-bts-gog-4a0c246c", "dll-bts-steam-53674f83"):
            gn = tree(base, "goodname-" + good_name)
            os.makedirs(os.path.join(gn, "signatures", good_name))
            os.makedirs(os.path.join(gn, "signatures/loader", good_name))
            make_window(os.path.join(gn, "signatures", good_name, "a.sighash"), 0x1000, seed=1)
            make_window(os.path.join(gn, "signatures/loader", good_name, "l.sighash"), 0x9000, seed=3)
            expect("the image name %s follows the rule" % good_name, gn, 0, "no overlap")

        # A file that is not a window line.
        junk = tree(base, "junk")
        os.makedirs(os.path.join(junk, "signatures/exe-tst-0000abcd"))
        os.makedirs(os.path.join(junk, "signatures/loader/exe-tst-0000abcd"))
        with open(os.path.join(junk, "signatures/exe-tst-0000abcd/a.sighash"), "w") as fh:
            fh.write("this is not a window\n")
        make_window(os.path.join(junk, "signatures/loader/exe-tst-0000abcd/l.sighash"), 0x9000)
        expect("an unparseable file", junk, 1, "not a window line")

        # No signatures directory at all: a usage error, never a pass.
        none = os.path.join(base, "none")
        os.makedirs(none)
        rc, out = check(none)
        report(rc == 2, "no signatures directory is an error, exit 2", "exit %d: %s" % (rc, out.strip()[:200]))

        # --work is emptied on every run, so it must refuse anything this tool did not make: the user's own
        # directory, the repository itself, a directory that holds it, a symlink, a plain file. Each case
        # plants a witness file and requires it to survive and the exit to be 2 (never 0 or 1).
        counter = [0]

        def work_case(name, make_work, want_rc, want_text, witness_survives=True):
            counter[0] += 1
            case = tree(base, "work-case-%d" % counter[0])
            os.makedirs(os.path.join(case, "signatures/exe-tst-0000abcd"))
            os.makedirs(os.path.join(case, "signatures/loader/exe-tst-0000abcd"))
            make_window(os.path.join(case, "signatures/exe-tst-0000abcd/a.sighash"), 0x1000, seed=1)
            make_window(os.path.join(case, "signatures/loader/exe-tst-0000abcd/l.sighash"), 0x9000, seed=3)
            work, witness = make_work(case)
            rc, out = run([sys.executable, "-I", "-B", DRIVER, "--root", case, "--tool", SIGTOOL, "--work", work])
            alive = os.path.exists(witness)
            report(rc == want_rc and want_text in out and alive == witness_survives,
                   "--work: " + name, "exit %d (wanted %d), witness %s; output: %s" % (rc, want_rc, "kept" if alive else "GONE", out.strip()[:300]))
            return case

        def own_files(case):
            d = os.path.join(case, "mine")
            os.makedirs(d)
            w = os.path.join(d, "notes.txt")
            with open(w, "w") as fh:
                fh.write("mine\n")
            return d, w
        work_case("a directory holding the user's own files is refused and untouched", own_files, 2, "was not made by this tool")

        def source_dir(case):
            return case, os.path.join(case, "signatures/exe-tst-0000abcd/a.sighash")
        work_case("the repository itself is refused", source_dir, 2, "is the repository")

        def parent_dir(case):
            return os.path.dirname(case), os.path.join(case, "signatures/exe-tst-0000abcd/a.sighash")
        work_case("a directory that holds the repository is refused", parent_dir, 2, "is the repository or a directory that holds it")

        def signatures_dir(case):
            return os.path.join(case, "signatures"), os.path.join(case, "signatures/exe-tst-0000abcd/a.sighash")
        work_case("the signatures directory is refused", signatures_dir, 2, "was not made by this tool")

        def link_dir(case):
            d = os.path.join(case, "mine")
            os.makedirs(d)
            w = os.path.join(d, "notes.txt")
            with open(w, "w") as fh:
                fh.write("mine\n")
            link = os.path.join(case, "link")
            os.symlink(d, link)
            return link, w
        work_case("a symlink to a directory is refused and its target untouched", link_dir, 2, "is a symlink")

        def plain_file(case):
            w = os.path.join(case, "afile")
            with open(w, "w") as fh:
                fh.write("x\n")
            return w, w
        work_case("a plain file is refused", plain_file, 2, "is not a directory")

        def fresh(case):
            return os.path.join(case, "fresh-work"), os.path.join(case, "signatures/exe-tst-0000abcd/a.sighash")
        c = work_case("a directory that does not exist is made and used", fresh, 0, "1 image(s) compared")
        report(os.path.isfile(os.path.join(c, "fresh-work", ".check-signatures-work")), "--work: the directory it made carries the marker")

        def reuse(case):
            work = os.path.join(case, "fresh-work")
            rc, _out = run([sys.executable, "-I", "-B", DRIVER, "--root", case, "--tool", SIGTOOL, "--work", work])
            if rc != 0:
                raise RuntimeError("first run failed")
            stale = os.path.join(work, "exe-tst-0000abcd", "own--gone.sighash")
            shutil.copyfile(os.path.join(case, "signatures/exe-tst-0000abcd/a.sighash"), stale)
            return work, stale
        work_case("a directory it made earlier is emptied and refilled", reuse, 0, "1 image(s) compared", witness_survives=False)

        def empty_dir(case):
            d = os.path.join(case, "empty-work")
            os.makedirs(d)
            return d, d
        work_case("an empty directory is used", empty_dir, 0, "1 image(s) compared")

        def stranger(case):
            # Image directories holding a file that is not one of this tool's copies: not made by this tool.
            d = os.path.join(case, "old-work", "exe-tst-0000abcd")
            os.makedirs(d)
            w = os.path.join(d, "cef--old.sighash")
            shutil.copyfile(os.path.join(case, "signatures/exe-tst-0000abcd/a.sighash"), w)
            return os.path.join(case, "old-work"), w
        work_case("a directory of copies under another prefix is refused and untouched", stranger, 2, "was not made by this tool")

        # The default checker is the one beside the tool (the vendored copy finds the vendored sibling): no --tool.
        ok2 = tree(base, "default-tool")
        for d in ("exe-tst-0000abcd", "loader/exe-tst-0000abcd"):
            os.makedirs(os.path.join(ok2, "signatures", d))
        make_window(os.path.join(ok2, "signatures/exe-tst-0000abcd/a.sighash"), 0x1000, seed=1)
        make_window(os.path.join(ok2, "signatures/loader/exe-tst-0000abcd/l.sighash"), 0x9000, seed=3)
        rc, out = run([sys.executable, "-I", "-B", DRIVER, "--root", ok2, "--work", os.path.join(ok2, "work")])
        report(rc == 0 and "1 image(s) compared" in out, "no --tool: the checker beside the tool is used", out.strip()[-200:])

        # --pins names the record the reviewed list's pins are compared with.
        pinned = listed_tree("pins-arg", [good], with_pins=False)
        with open(os.path.join(pinned, "elsewhere.txt"), "w") as fh:
            fh.write("base-commit: %s\n" % pin_a)
        rc, out = run([sys.executable, "-I", "-B", DRIVER, "--root", pinned, "--tool", SIGTOOL, "--work", os.path.join(pinned, "work"),
                       "--pins", os.path.join(pinned, "elsewhere.txt")])
        report(rc == 0 and "1 listed without loader windows" in out, "--pins: another record is read", out.strip()[-200:])
    finally:
        shutil.rmtree(base, ignore_errors=True)
    print("%d case(s), %d failure(s)" % (cases, failures))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())

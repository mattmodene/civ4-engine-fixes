#!/usr/bin/env python3
"""tools/check-signatures.py

Purpose: a consumer repository's `make check-signatures` (a kit file, role `gate`; CML-005 items 1 and 7, moved
         here from civ4-engine-fixes). Checks the consumer's hashed windows by the rules of CML-002 items 2, 3
         and 6, with the kit's hash-signature.py (the one beside this file, so the vendored copy finds the
         vendored sibling), and does the cross-repository overlap check that CML-002 item 6 requires: no window of
         the consumer may overlap a window the loader publishes for the same image, taken from the pinned copy
         under `signatures/loader/`. It adds no rule of its own; it arranges the files so the checker applies its
         rules to them. The loader itself has no pinned copy of its own windows to compare with, so its own
         `make check-signatures` runs hash-signature.py alone; this tool is proved there on synthetic windows
         (tests/tools/test_check_signatures.py).
Authors: Matt Modene (@mattmodene)

Usage (from the repository root):
  python3 -I -B <kit>/tools/check-signatures.py [--root DIR] [--tool PATH] [--pins FILE] [--work DIR]

  --root DIR   the repository root (default: the current directory)
  --tool PATH  the checker (default: hash-signature.py in the directory of this file)
  --pins FILE  the pin record whose `base-commit:` line the reviewed list is compared with (default:
               vendor/loader/pins.txt under --root)
  --work DIR   scratch directory for the merged images (default: build/sigcheck under --root). It
               is emptied and refilled on every run, so it is refused (exit 2, nothing deleted) unless
               it is absent, empty, or one this tool made: it holds the marker file this tool writes
               into every scratch directory it creates, or (a directory made before the marker existed)
               nothing but `<image>/own--*.sighash` and `<image>/loader--*.sighash`. A directory that
               is, or contains, the repository, or a symlink, is refused whatever it holds.

What it runs:
  0. `hash-signature.py names signatures`: every image directory, the vendored copies under `signatures/loader/` included, is
     named `exe-<store>-<8 hex>`, `dll-bts-<store>-<8 hex>` or `dll-<mod>-r<revision>-<8 hex>` (CML-005 item 9).
  1. `hash-signature.py check signatures`: every committed `.sighash` file, the vendored loader
     copies under `signatures/loader/` included. The window rules hold per file (at least 32
     unmasked bytes, a well-formed line, a description with no bytes in it) and no two windows of
     one image (one directory) overlap.
  2. For each image directory of this repository (`signatures/<image>/`), the files of this
     repository and the loader's files for the same image (`signatures/loader/<image>/`) are
     placed together in one directory of the scratch area and checked as one image, so a window
     of this repository that overlaps a loader window fails exactly as two overlapping windows of
     one repository do. An image of this repository with no vendored loader directory is an
     error unless the reviewed list `signatures/no-loader-windows.txt` names it (3, below): otherwise
     vendor the loader's windows for it first (CML-005 item 3), and the pin record lists them.
  3. The reviewed list `signatures/no-loader-windows.txt` (a consumer's own list, reviewed by its owner): one
     line `image <directory> loader-pin <40 hex digits>` per image of this repository for which the loader
     publishes no windows (a game DLL: the loader holds windows for the exe only), the pin being the loader
     commit of the pin record at which that was reviewed. A line passes its image through step 2
     without a comparison, and a STALE line fails, as a stale line of tools/nobytes-digests.txt does:
       - the image has no window in this repository (no directory, or no .sighash in it);
       - the image now has vendored loader windows (the line is no longer true: remove it);
       - the pin is not the loader commit vendored now (a re-vendor needs the claim reviewed again);
       - a malformed line, a duplicate image, or a directory name that is not a plain name.
     `#` starts a comment. A missing list is an empty list; a list with no readable pin record
     base-commit is a usage error (exit 2).

Exit codes: 0 every rule holds; 1 a rule violation or an overlap; 2 a usage error or a missing
tool or directory.
"""

import argparse
import os
import re
import shutil
import subprocess
import sys

EXT = ".sighash"
LOADER_DIR = "loader"
MARKER = ".check-signatures-work"
EXEMPT_LIST = "no-loader-windows.txt"   # under signatures/


def run_tool(tool, path, cross_repo=False):
    flags = ["--cross-repo"] if cross_repo else []
    p = subprocess.run([sys.executable, "-I", "-B", tool, "check"] + flags + [path], stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT, universal_newlines=True)
    return p.returncode, p.stdout


def sighash_files(directory):
    return sorted(n for n in os.listdir(directory)
                  if n.endswith(EXT) and os.path.isfile(os.path.join(directory, n)))


def made_by_us(work):
    """True when WORK is a scratch directory of this tool: it holds the marker, or (made before the
    marker existed) holds only image directories that hold only the files this tool copies in."""
    if os.path.isfile(os.path.join(work, MARKER)):
        return True
    names = os.listdir(work)
    if not names:
        return False
    for image in names:
        d = os.path.join(work, image)
        if os.path.islink(d) or not os.path.isdir(d):
            return False
        for n in os.listdir(d):
            ours = n.endswith(EXT) and (n.startswith("own--") or n.startswith("loader--"))
            if not ours or not os.path.isfile(os.path.join(d, n)):
                return False
    return True


def refuse_work(work, root):
    """Return the reason WORK must not be emptied, or None when it may be (absent, empty or ours)."""
    if os.path.islink(work):
        return "%s is a symlink" % work
    real, real_root = os.path.realpath(work), os.path.realpath(root)
    if real == real_root or real_root.startswith(real + os.sep):
        return "%s is the repository or a directory that holds it" % work
    if not os.path.lexists(work):
        return None
    if not os.path.isdir(work):
        return "%s exists and is not a directory" % work
    if not os.listdir(work) or made_by_us(work):
        return None
    return "%s exists and was not made by this tool (no %s marker, and other files than the copies it makes)" % (work, MARKER)


def read_loader_pin(path):
    """The loader commit of the pin record (`base-commit: <40 hex>`), or None when it cannot be read."""
    try:
        with open(path, "r", encoding="utf-8") as fh:
            for line in fh:
                m = re.match(r"^base-commit:\s*([0-9a-f]{40})\b", line)
                if m:
                    return m.group(1)
    except OSError:
        return None
    return None


def read_exempt_list(path):
    """Parse the reviewed list. Returns (entries, errors): entries is {image: (pin, line number)}."""
    entries = {}
    errors = []
    try:
        with open(path, "r", encoding="utf-8") as fh:
            lines = fh.read().splitlines()
    except OSError as exc:
        return {}, ["cannot read %s: %s" % (path, exc)]
    for n, raw in enumerate(lines, 1):
        text = raw.split("#", 1)[0].strip()
        if not text:
            continue
        m = re.match(r"^image\s+(\S+)\s+loader-pin\s+([0-9a-f]{40})$", text)
        if not m:
            errors.append("line %d: not `image <directory> loader-pin <40 hex digits>`" % n)
            continue
        image, pin = m.group(1), m.group(2)
        if image in (".", "..", LOADER_DIR) or "/" in image or "\\" in image or image.startswith("."):
            errors.append("line %d: %r is not the name of an image directory of this repository" % (n, image))
            continue
        if image in entries:
            errors.append("line %d: image %s is listed twice (first at line %d)" % (n, image, entries[image][1]))
            continue
        entries[image] = (pin, n)
    return entries, errors


def main(argv):
    ap = argparse.ArgumentParser(description="check the hashed windows of this repository and their overlap with the loader's")
    ap.add_argument("--root", default=".")
    ap.add_argument("--tool", default=None)
    ap.add_argument("--pins", default=None)
    ap.add_argument("--work", default=None)
    args = ap.parse_args(argv)
    root = args.root
    tool = args.tool or os.path.join(os.path.dirname(os.path.abspath(__file__)), "hash-signature.py")
    pins = args.pins or os.path.join(root, "vendor", "loader", "pins.txt")
    work = args.work or os.path.join(root, "build", "sigcheck")
    sigs = os.path.join(root, "signatures")
    if not os.path.isfile(tool):
        print("check-signatures: no checker at %s" % tool, file=sys.stderr)
        return 2
    if not os.path.isdir(sigs):
        print("check-signatures: no signatures directory at %s" % sigs, file=sys.stderr)
        return 2

    why = refuse_work(work, root)
    if why:
        print("check-signatures: refused --work: %s; nothing was deleted (give a new or empty directory, or none)" % why,
              file=sys.stderr)
        return 2

    status = 0
    # The image-name rule (CML-005 item 9): one name per image in every repository, because the pairing below is by name.
    p = subprocess.run([sys.executable, "-I", "-B", tool, "names", sigs], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                       universal_newlines=True)
    sys.stdout.write(p.stdout)
    if p.returncode != 0:
        print("FAIL an image directory is not named exe-<store>-<8 hex>, dll-bts-<store>-<8 hex> or dll-<mod>-r<revision>-<8 hex> (the checker's output is above)")
        status = 1
    rc, out = run_tool(tool, sigs)
    sys.stdout.write(out)
    if rc != 0:
        print("FAIL the window rules or a per-image overlap (the checker's output is above)")
        status = 1

    own = sorted(d for d in os.listdir(sigs)
                 if d != LOADER_DIR and os.path.isdir(os.path.join(sigs, d)) and sighash_files(os.path.join(sigs, d)))
    if not own:
        print("check-signatures: no image of this repository has a window yet; nothing to compare with the loader's")
    # WORK is absent, empty or ours (refuse_work above): only then is it emptied.
    if os.path.isdir(work):
        shutil.rmtree(work)
    os.makedirs(work)
    with open(os.path.join(work, MARKER), "w", encoding="ascii") as fh:
        fh.write("scratch directory of tools/check-signatures.py; emptied and refilled on each run\n")
    compared = 0
    shared_total = 0
    listed_ok = 0
    vendored_pin = None
    exempt, exempt_errors = {}, []
    exempt_path = os.path.join(sigs, EXEMPT_LIST)
    if os.path.lexists(exempt_path):
        vendored_pin = read_loader_pin(pins)
        if vendored_pin is None:
            print("check-signatures: %s exists but %s has no readable `base-commit:` line to compare its pins with" %
                  (os.path.join("signatures", EXEMPT_LIST), pins), file=sys.stderr)
            return 2
        exempt, exempt_errors = read_exempt_list(exempt_path)
        for e in exempt_errors:
            print("FAIL signatures/%s: %s" % (EXEMPT_LIST, e))
            status = 1
        # A stale line fails (the image has no window here; the loader now publishes windows for it; the pin moved).
        for image in sorted(exempt):
            pin, n = exempt[image]
            where = "signatures/%s line %d" % (EXEMPT_LIST, n)
            theirs = os.path.join(sigs, LOADER_DIR, image)
            if image not in own:
                print("FAIL stale line (%s): image %s has no window in signatures/ (no directory, or no .sighash in it): "
                      "remove the line" % (where, image))
                status = 1
            elif os.path.isdir(theirs) and sighash_files(theirs):
                print("FAIL stale line (%s): image %s now has vendored loader windows (signatures/%s/%s): remove the line, "
                      "the image is compared with them" % (where, image, LOADER_DIR, image))
                status = 1
            elif pin != vendored_pin:
                print("FAIL stale line (%s): image %s was reviewed at loader pin %s but the vendored loader is %s: review "
                      "that the loader still publishes no windows for it, then update the pin" % (where, image, pin, vendored_pin))
                status = 1
    for image in own:
        theirs = os.path.join(sigs, LOADER_DIR, image)
        if not os.path.isdir(theirs) or not sighash_files(theirs):
            if image in exempt and exempt[image][0] == vendored_pin:
                print("image %s: %d file(s) here, listed in signatures/%s (no loader windows at loader pin %s), "
                      "nothing to compare" % (image, len(sighash_files(os.path.join(sigs, image))), EXEMPT_LIST, vendored_pin[:12]))
                listed_ok += 1
                continue
            if image in exempt:
                continue  # listed with a stale pin: already reported above
            print("FAIL image %s has windows here and no vendored loader windows (signatures/%s/%s): vendor the loader's "
                  "files for this image and record them in the pin record (CML-005 item 3), or, for an image the "
                  "loader publishes no windows for (a game DLL), list it in signatures/%s" % (image, LOADER_DIR, image, EXEMPT_LIST))
            status = 1
            continue
        merged = os.path.join(work, image)
        os.makedirs(merged)
        for name in sighash_files(os.path.join(sigs, image)):
            shutil.copyfile(os.path.join(sigs, image, name), os.path.join(merged, "own--" + name))
        for name in sighash_files(theirs):
            shutil.copyfile(os.path.join(theirs, name), os.path.join(merged, "loader--" + name))
        rc, out = run_tool(tool, merged, True)
        if rc != 0:
            print("FAIL image %s: a window of this repository overlaps a window of the loader's, or gives the same span with another hash "
                  "(windows-disagree); files named own--* and loader--* are the copies; the checker says:" % image)
            sys.stdout.write(out)
            status = 1
        else:
            n_own = len(sighash_files(os.path.join(sigs, image)))
            n_ld = len(sighash_files(theirs))
            shared_lines = [ln for ln in out.splitlines() if ln.startswith("shared window: ")]
            for ln in shared_lines:
                print(ln)   # a window both repositories publish, identical in rva, length, mask and hash: one window (CML-005)
            print("image %s: %d file(s) here and %d of the loader's, no overlap%s" %
                  (image, n_own, n_ld, (" (%d shared window(s))" % len(shared_lines)) if shared_lines else ""))
            shared_total += len(shared_lines)
            compared += 1
    if status == 0:
        print("check-signatures: ok (%d image(s) compared with the loader's windows, %d listed without loader windows, %d shared window(s))" %
              (compared, listed_ok, shared_total))
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

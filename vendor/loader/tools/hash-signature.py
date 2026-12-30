#!/usr/bin/env python3
"""tools/hash-signature.py

Purpose: turn a LOCAL raw signature into the committed hashed form (CML-002), and
         check committed hashed signatures against the window rules. The raw
         input is the only place literal bytes exist; it stays on the maker's
         machine (git-ignored: *.rawsig and *.sig) and is never written to the
         output or echoed.
Authors: Matt Modene (@mattmodene)

Usage (from the repository root):
  python3 -I -B tools/hash-signature.py generate IN.rawsig [-o OUT.sighash]
  python3 -I -B tools/hash-signature.py check PATH [PATH ...]
    PATH is a .sighash file or a directory (searched recursively). Every directory
    that holds .sighash files is ONE image: all of its files are checked together,
    so windows in different files of one directory must not overlap (CML-002 item 3).
    `make check` runs this over signatures/. The format is specified in
    docs/sighash-format.md.
  python3 -I -B tools/hash-signature.py names SIGNATURES_DIR [SIGNATURES_DIR ...]
    The image-name rule (CML-005 item 9): every directory directly under SIGNATURES_DIR that holds .sighash
    files, and every one under SIGNATURES_DIR/loader/ (a consumer's pinned copy of the loader's windows), is named
    `exe-<store>-<8 hex>`, `dll-bts-<store>-<8 hex>` (the stock game DLL) or `dll-<mod>[-<variant>...]-r<revision>-<8 hex>` (lower-case;
    the 8 hex digits are the image's PE time stamp, or the first 8 hex digits of its CodeView GUID while the image is not to hand). A directory named any other way fails (exit 1), naming it. The overlap check pairs
    images across repositories by this name, so one image must have one spelling everywhere.

Raw input (IN.rawsig or IN.sig), one window per line:
  RVA  BYTE BYTE BYTE ...  [; description in your own words]
  RVA is hexadecimal (0x prefix optional). A BYTE is two hex digits, or ?? for a
  masked (wildcard) position. Blank lines and lines starting with # are ignored.
  All windows in one file belong to one image and must not overlap.

Committed output (*.sighash), one window per line:
  window rva=0x00001234 length=40 mask=FF..00..FF sha256=<64 hex> [; description]
  mask has two hex digits per window byte: FF = compared, 00 = wildcard.
  sha256 is the SHA-256 of the window with every wildcard position set to zero,
  which is what core/sigmatch.h matches against.

Rules enforced here (CML-002 items 2 and 3):
  - at least 32 unmasked bytes per window,
  - those unmasked bytes take at least 16 distinct values (needs raw bytes, so it
    can only be checked at generation),
  - no two windows of one image overlap (one file at generation; every file of one
    directory together at check).
`check` enforces the first and third on committed files (the second cannot be
checked from a hash).

Exit status: 0 success; 1 a rule or format violation; 2 usage error.
"""

import argparse
import hashlib
import os
import re
import sys

MIN_UNMASKED = 32
MIN_DISTINCT = 16
RAW_EXTENSIONS = (".rawsig", ".sig")
OUT_EXTENSION = ".sighash"

_HEXBYTE = re.compile(r"^[0-9A-Fa-f]{2}$")
# Two or more adjacent two-hex-digit tokens look like bytes; one lone token is fine.
_BYTE_RUN = re.compile(r"(?:\b[0-9A-Fa-f]{2}\b[ ,:-]*){2,}")


class SigError(Exception):
    """A rule or format violation; the message never contains window bytes."""


def parse_raw_line(text, lineno):
    """Return (rva, data bytes, mask bytes, description) or None for a blank line."""
    body, _, desc = text.partition(";")
    body = body.strip()
    desc = desc.strip()
    if not body or body.startswith("#"):
        return None
    if _BYTE_RUN.search(desc):
        raise SigError("line %d: the description looks like it holds bytes; describe the site in words" % lineno)
    tokens = body.split()
    try:
        rva = int(tokens[0], 16)
    except ValueError:
        raise SigError("line %d: the first field must be a hexadecimal RVA" % lineno)
    if not 0 <= rva <= 0xFFFFFFFF:
        raise SigError("line %d: the RVA does not fit in 32 bits" % lineno)
    data = bytearray()
    mask = bytearray()
    for tok in tokens[1:]:
        if tok == "??":
            data.append(0)
            mask.append(0x00)
        elif _HEXBYTE.match(tok):
            data.append(int(tok, 16))
            mask.append(0xFF)
        else:
            raise SigError("line %d: a byte must be two hex digits or ??" % lineno)
    return rva, bytes(data), bytes(mask), desc


def check_window(rva, length, mask, lineno_label):
    """The window rules a hash can enforce. mask is bytes of 0x00/0xFF."""
    if length == 0 or len(mask) != length:
        raise SigError("%s: empty window or mask length mismatch" % lineno_label)
    unmasked = 0
    for m in mask:
        if m == 0xFF:
            unmasked += 1
        elif m != 0x00:
            raise SigError("%s: mask byte other than 00 or FF" % lineno_label)
    if unmasked < MIN_UNMASKED:
        raise SigError("%s: only %d unmasked bytes; the minimum is %d (CML-002 item 2)"
                       % (lineno_label, unmasked, MIN_UNMASKED))
    if rva + length > 0xFFFFFFFF:   # same limit as core/sigmatch.cpp (a window may not end at 2^32)
        raise SigError("%s: rva + length does not fit in 32 bits" % lineno_label)


OWN_COPY = "own--"       # the file copies tools/check-signatures.py makes of one repository's windows ...
LOADER_COPY = "loader--"  # ... and of the other's


def _origin(label):
    """The repository a window of a merged image came from: `own`, `loader` or None (a plain file)."""
    leaf = os.path.basename(label.rsplit(" line ", 1)[0])
    if leaf.startswith(OWN_COPY):
        return "own"
    if leaf.startswith(LOADER_COPY):
        return "loader"
    return None


def check_overlap(windows, cross_repo=False):
    """windows: list of (rva, length, label[, mask hex, sha256]). Raise on any overlap (CML-002 item 3).

    With `cross_repo` (the merged image of tools/check-signatures.py: files named own--* and loader--*), two windows of different
    origins that agree in rva, length, mask and sha256 are ONE published window, not an overlap (CML-005, O4 of 2026-12-18); the
    same rva, length and mask with another sha256 is `windows-disagree` (two repositories claim different bytes for one span); any
    other intersection is an overlap. Windows of one origin, and every window without `cross_repo`, follow the plain rule.
    Returns the shared pairs as (label, label)."""
    shared = []
    for i, win_i in enumerate(windows):
        rva_i, len_i, label_i = win_i[:3]
        for win_j in windows[:i]:
            rva_j, len_j, label_j = win_j[:3]
            if not (rva_i < rva_j + len_j and rva_j < rva_i + len_i):
                continue
            if cross_repo and len(win_i) >= 5 and len(win_j) >= 5:
                oi, oj = _origin(label_i), _origin(label_j)
                if oi is not None and oj is not None and oi != oj and (rva_i, len_i, win_i[3]) == (rva_j, len_j, win_j[3]):
                    if win_i[4] == win_j[4]:
                        shared.append((label_j, label_i))
                        continue
                    raise SigError("windows-disagree: %s and %s give the same span, mask and length with different hashes: two "
                                   "repositories claim different bytes for one span of one image (CML-005)" % (label_i, label_j))
            raise SigError("%s overlaps %s (CML-002 item 3)" % (label_i, label_j))
    return shared


def hash_window(data, mask):
    """SHA-256 of data with every masked position set to zero."""
    return hashlib.sha256(bytes(b if m else 0 for b, m in zip(data, mask))).hexdigest()


def generate(raw_text):
    """Raw file text -> list of committed-form lines (strings)."""
    windows = []
    out = []
    for lineno, text in enumerate(raw_text.splitlines(), 1):
        parsed = parse_raw_line(text, lineno)
        if parsed is None:
            continue
        rva, data, mask, desc = parsed
        label = "line %d" % lineno
        check_window(rva, len(data), mask, label)
        distinct = len({b for b, m in zip(data, mask) if m})
        if distinct < MIN_DISTINCT:
            raise SigError("%s: the unmasked bytes take only %d distinct values; the minimum is %d (CML-002 item 2)"
                           % (label, distinct, MIN_DISTINCT))
        windows.append((rva, len(data), label))
        line = "window rva=0x%08X length=%d mask=%s sha256=%s" % (
            rva, len(data), mask.hex().upper(), hash_window(data, mask))
        if desc:
            line += " ; " + desc
        out.append(line)
    if not out:
        raise SigError("no windows in the input")
    check_overlap(windows)
    return out


_WINDOW_LINE = re.compile(
    r"^window rva=0x([0-9A-F]{8}) length=([0-9]+) mask=([0-9A-F]*) sha256=([0-9a-f]{64})(?: ; .*)?$")


def parse_committed(text, source):
    """Committed text -> list of (rva, length, label); raises SigError on a violation of
    the per-window rules. `source` names the file in labels so a cross-file overlap
    message says which two files collide."""
    windows = []
    for lineno, line in enumerate(text.splitlines(), 1):
        if not line.strip() or line.startswith("#"):
            continue
        m = _WINDOW_LINE.match(line)
        if not m:
            raise SigError("line %d: not a window line" % lineno)
        rva = int(m.group(1), 16)
        length = int(m.group(2))
        mask_hex = m.group(3)
        if len(mask_hex) != 2 * length:
            raise SigError("line %d: mask length does not match length" % lineno)
        label = "%s line %d" % (source, lineno)
        check_window(rva, length, bytes.fromhex(mask_hex), label)
        _, _, desc = line.partition(" ; ")
        if _BYTE_RUN.search(desc):
            raise SigError("%s: the description looks like it holds bytes; describe the site in words" % label)
        windows.append((rva, length, label, mask_hex, m.group(4)))
    if not windows:
        raise SigError("%s: no windows in the file" % source)
    return windows


def check_committed(text, source="input"):
    """One committed file -> number of windows; raises SigError on any violation."""
    windows = parse_committed(text, source)
    check_overlap(windows)
    return len(windows)


def collect_files(paths):
    """Expand directories to their .sighash files (recursive, sorted). Returns a list of paths."""
    files = []
    for path in paths:
        if os.path.isdir(path):
            for dirpath, dirnames, filenames in os.walk(path):
                dirnames.sort()
                for name in sorted(filenames):
                    if name.endswith(OUT_EXTENSION):
                        files.append(os.path.join(dirpath, name))
        else:
            files.append(path)
    return files


# The image-name rule (CML-005 item 9; docs/sighash-format.md).
# Three forms: an exe, a stock game DLL (`dll-bts-<store>-<8 hex>`, no revision: it is the game's own DLL, not a mod build), and a
# mod DLL build (`-r<digits>-` before the build id). The 8 hex digits are the image's PE time stamp or, until the image is to hand,
# the first 8 hex digits of its CodeView GUID (the folder's INDEX says which; CML-005 item 9).
IMAGE_NAME = re.compile(r"^(?:exe-[a-z]+-[0-9a-f]{8}|dll-bts-[a-z]+-[0-9a-f]{8}|dll-[a-z0-9]+(?:-[a-z0-9]+)*-r[0-9]+-[0-9a-f]{8})$")
LOADER_COPY_DIR = "loader"


def check_image_names(sigs):
    """Names of the image directories under `sigs` (and under `sigs/loader`) that break the rule; only a directory holding a
    .sighash file is an image."""
    bad = []

    def holds_windows(d):
        return any(n.endswith(OUT_EXTENSION) for n in os.listdir(d))

    for base in (sigs, os.path.join(sigs, LOADER_COPY_DIR)):
        if not os.path.isdir(base):
            continue
        for name in sorted(os.listdir(base)):
            d = os.path.join(base, name)
            if not os.path.isdir(d) or (base == sigs and name == LOADER_COPY_DIR):
                continue
            if holds_windows(d) and not IMAGE_NAME.match(name):
                bad.append(os.path.relpath(d))
    return bad


def check_images(files, cross_repo=False, shared_out=None):
    """Check files grouped by image (the directory holding them): the window rules per
    file and the overlap rule across every file of one image. Returns {image: windows}.
    `cross_repo`: see check_overlap; the shared pairs are appended to `shared_out`."""
    images = {}
    for path in files:
        with open(path, "r", encoding="ascii") as fh:
            text = fh.read()
        windows = parse_committed(text, path)
        images.setdefault(os.path.dirname(os.path.abspath(path)), []).extend(windows)
    for windows in images.values():
        pairs = check_overlap(windows, cross_repo)
        if shared_out is not None:
            shared_out.extend(pairs)
    return images


def main(argv):
    ap = argparse.ArgumentParser(description="Hash a local raw signature, or check committed ones.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("generate")
    g.add_argument("raw")
    g.add_argument("-o", "--out")
    n = sub.add_parser("names")
    n.add_argument("dirs", nargs="+", metavar="SIGNATURES_DIR")
    c = sub.add_parser("check")
    c.add_argument("--cross-repo", action="store_true",
                   help="a merged image of own--* and loader--* files: identical windows of the two origins are one window")
    c.add_argument("files", nargs="+", metavar="PATH")
    args = ap.parse_args(argv)

    if args.cmd == "names":
        status = 0
        for d in args.dirs:
            if not os.path.isdir(d):
                print("hash-signature: %s: no such directory" % d, file=sys.stderr)
                return 2
            for bad in check_image_names(d):
                print("hash-signature: image-name: %s is not exe-<store>-<8 hex>, dll-bts-<store>-<8 hex> or dll-<mod>-r<revision>-<8 hex> (CML-005 item 9)" % bad)
                status = 1
        if status == 0:
            print("hash-signature: image names ok under %s" % ", ".join(args.dirs))
        return status

    try:
        if args.cmd == "generate":
            if not args.raw.endswith(RAW_EXTENSIONS):
                raise SigError("the raw input must be a git-ignored local file ending in .rawsig or .sig")
            with open(args.raw, "r", encoding="ascii") as fh:
                lines = generate(fh.read())
            text = "# Hashed signature (CML-002). Generated by tools/hash-signature.py. Authors: Matt Modene (@mattmodene).\n" + "\n".join(lines) + "\n"
            if args.out:
                if not args.out.endswith(OUT_EXTENSION):
                    raise SigError("the output must end in " + OUT_EXTENSION)
                with open(args.out, "w", encoding="ascii") as fh:
                    fh.write(text)
            else:
                sys.stdout.write(text)
            return 0
        files = collect_files(args.files)
        if not files:
            # A directory with no signatures yet is fine (nothing to check); a path that
            # does not exist (an unmatched glob left as typed) is an error.
            for path in args.files:
                if not os.path.isdir(path):
                    raise SigError("%s: no such file" % path)
            print("hash-signature: no .sighash files under %s" % ", ".join(args.files))
            return 0
        shared = []
        images = check_images(files, args.cross_repo, shared)
        for first, second in shared:
            print("shared window: %s = %s" % (first, second))
        for image in sorted(images):
            print("%s: %d window(s) in %d file(s) ok%s" % (
                os.path.relpath(image),
                len(images[image]),
                len([f for f in files if os.path.dirname(os.path.abspath(f)) == image]),
                (", %d shared" % len(shared)) if args.cross_repo else ""))
        return 0
    except SigError as exc:
        print("hash-signature: %s" % exc, file=sys.stderr)
        return 1
    except (OSError, UnicodeDecodeError) as exc:
        print("hash-signature: %s" % exc.__class__.__name__, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

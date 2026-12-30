#!/usr/bin/env python3
"""tools/check-vendor.py

Purpose: the pin verifier of the build kit (CML-005 item 3; moved here from civ4-engine-fixes, where it was
         written for CEF-001 item 6). It recomputes the SHA-256 of everything a consumer repository vendored from
         civ4-mod-loader and compares it with the consumer's pin record, `vendor/loader/pins.txt`. It reads files
         as data only, uses the standard library only, and is itself a kit file, so a consumer runs the vendored
         copy.

Usage (from the consumer's root):
  python3 -I -B tools/check-vendor.py [--root DIR] [--list] [--kit-dir D] [--vendor-dir D] [--windows-dir D]
                                   [--record FILE]
  --root DIR         the consumer's root (default: the current directory); every other path is relative to it
  --kit-dir D        where the kit is vendored (default vendor/loader); the vendored list is D/tools/build-kit.txt
  --vendor-dir D     the tree policed for strays (default vendor): every file under it must be recorded
  --windows-dir D    where the loader's hashed windows are vendored (default signatures/loader), policed likewise
  --record FILE      the pin record (default <kit-dir>/pins.txt)
  --list             also print each file with its recorded hash

Record format, one item per line, `#` starts a comment:
  loader: <name of the repository the files come from>
  base-commit: <40 hex digits, the loader commit the files were taken from>
  tag: <the loader release tag, or `none` until it has one>
  build-kit-version: <the kit version the files were taken at, an integer from 1>
  sha256  <64 hex digits>  <path from the consumer's root>  <source>  [<role>]
(the word `sha256` on each line is the label the no-bytes gate requires beside a digest). `make build-kit` in the
loader prints the version line and the `kit` lines in this form.
`source` is `base-commit` when the file is byte-identical to that commit's blob, or `working-tree` when it was taken
from the loader's work tree and differs from it (not yet committed there): the hash is the identity either way.
`role` defaults to `kit`:
  kit             a file of the kit list: its path is under the kit directory, and the rest of it is a path that
                  the vendored list of the stated kit version names;
  loader-windows  a hashed window file, `<windows-dir>/<image>/<name>.sighash` (the no-bytes gate takes a
                  `.sighash` only under `signatures/`); the kit holds no signature (CML-005 item 6);
  extra           a named non-kit loader file, under the vendor directory, with its reason in a comment on the
                  same line (a line without one is a malformed record); it must not be a file of the kit list.

The verifier fails (exit 1) on: a recorded file whose hash differs or that is missing or not a regular file; a file
under the vendor directory or the windows directory that the record does not list (an `INDEX.md` of a directory
that holds a recorded file is the consumer's own documentation: not hashed, but policed by location and as a
regular file); a symlink anywhere in a vendored tree, in a component of a recorded path or of the record's path;
a `kit` line whose path the stated kit version does not list; a kit file of that version with no line; a vendored
list whose own version line differs from the record's `build-kit-version`. A record that cannot be read or is
malformed (an unknown role or header key, a repeated file or header, a path outside its role's directory, a role
`extra` line with no reason, a missing header) is exit 2.

Exit codes: 0 every recorded file matches and nothing else is vendored; 1 a problem; 2 a usage error or a record
that cannot be read.
"""

import argparse
import hashlib
import os
import re
import sys

EXEMPT_NAMES = ("INDEX.md",)
SOURCES = ("base-commit", "working-tree")
ROLES = ("kit", "loader-windows", "extra")
HEADER_KEYS = ("loader", "base-commit", "tag", "build-kit-version")
LIST_NAME = "tools/build-kit.txt"

_SHA = re.compile(r"^[0-9a-f]{64}$")
_COMMIT = re.compile(r"^[0-9a-f]{40}$")
_VERSION_LINE = re.compile(r"^build-kit-version:\s*([0-9]+)\s*$")


class RecordError(Exception):
    pass


class Layout:
    def __init__(self, kit_dir, vendor_dir, windows_dir, record):
        self.kit = kit_dir.strip("/")
        self.vendor = vendor_dir.strip("/")
        self.windows = windows_dir.strip("/")
        self.record = record or (self.kit + "/pins.txt")
        for p in (self.kit, self.vendor, self.windows, self.record):
            if not p or p.startswith("/") or ".." in p.split("/") or "\\" in p:
                raise RecordError("%r is not a relative path inside the repository" % p)
        if not (self.kit + "/").startswith(self.vendor + "/"):
            raise RecordError("the kit directory %s is not under the vendor directory %s" % (self.kit, self.vendor))
        self.policed = sorted({self.vendor, self.windows})

    def role_dirs_ok(self, role, rel):
        if role == "kit":
            return rel.startswith(self.kit + "/")
        if role == "extra":
            return rel.startswith(self.vendor + "/")
        return (rel.startswith(self.windows + "/") and rel.endswith(".sighash")
                and rel[len(self.windows) + 1:].count("/") == 1)


def parse_record(path, layout):
    """Return (header dict, [(sha, relpath, source, role, line number)])."""
    header = {}
    entries = []
    seen = set()
    try:
        with open(path, "r", encoding="utf-8") as fh:
            lines = fh.read().splitlines()
    except (OSError, UnicodeDecodeError) as exc:
        raise RecordError("cannot read %s: %s" % (path, exc))
    for n, raw in enumerate(lines, 1):
        text, _, comment = raw.partition("#")
        text = text.strip()
        if not text:
            continue
        m = re.match(r"^([a-z-]+):\s*(\S.*)$", text)
        if m:
            key, val = m.group(1), m.group(2).strip()
            if key not in HEADER_KEYS:
                raise RecordError("%s:%d: unknown header key %r" % (path, n, key))
            if key in header:
                raise RecordError("%s:%d: header key %r given twice" % (path, n, key))
            header[key] = val
            continue
        parts = text.split()
        if len(parts) not in (4, 5) or parts[0] != "sha256":
            raise RecordError("%s:%d: expected `sha256  <64 hex digits>  <path>  <source>  [<role>]`" % (path, n))
        sha, rel, source = parts[1:4]
        role = parts[4] if len(parts) == 5 else "kit"
        if not _SHA.match(sha):
            raise RecordError("%s:%d: %r is not 64 lower-case hex digits" % (path, n, sha))
        if source not in SOURCES:
            raise RecordError("%s:%d: source must be one of %s" % (path, n, ", ".join(SOURCES)))
        if role not in ROLES:
            raise RecordError("%s:%d: role must be one of %s" % (path, n, ", ".join(ROLES)))
        if rel.startswith("/") or ".." in rel.split("/") or "\\" in rel or "//" in rel:
            raise RecordError("%s:%d: path %r must be relative, inside the repository" % (path, n, rel))
        if not layout.role_dirs_ok(role, rel):
            raise RecordError("%s:%d: path %r is outside the directory of role %s" % (path, n, rel, role))
        if role == "extra" and not comment.strip():
            raise RecordError("%s:%d: a role `extra` line needs its reason in a comment on the same line" % (path, n))
        if rel in seen:
            raise RecordError("%s:%d: %s is recorded twice" % (path, n, rel))
        seen.add(rel)
        entries.append((sha, rel, source, role, n))
    for key in HEADER_KEYS:
        if key not in header:
            raise RecordError("%s: header key %r is missing" % (path, key))
    if not _COMMIT.match(header["base-commit"]):
        raise RecordError("%s: base-commit is not 40 lower-case hex digits" % path)
    if not re.match(r"^[1-9][0-9]*$", header["build-kit-version"]):
        raise RecordError("%s: build-kit-version is not a positive integer" % path)
    if not entries:
        raise RecordError("%s: the record lists no file" % path)
    return header, entries


def parse_list(path):
    """Return (version, set of loader-relative paths) of a vendored kit list."""
    try:
        with open(path, "r", encoding="utf-8") as fh:
            lines = fh.read().splitlines()
    except (OSError, UnicodeDecodeError) as exc:
        raise RecordError("cannot read the vendored kit list %s: %s" % (path, exc))
    version = None
    files = set()
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if version is None:
            m = _VERSION_LINE.match(line)
            if not m:
                raise RecordError("%s: the first line is not `build-kit-version: N`" % path)
            version = int(m.group(1))
            continue
        parts = line.split()
        if len(parts) != 2:
            raise RecordError("%s: malformed line: %s" % (path, line))
        files.add(parts[0])
    if version is None:
        raise RecordError("%s: no version line" % path)
    return version, files


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def symlink_component(root, rel):
    """The first component of REL (relative to ROOT) that is a symlink, or None."""
    path = root
    parts = rel.split("/")
    for i, part in enumerate(parts):
        path = os.path.join(path, part)
        if os.path.islink(path):
            return "/".join(parts[:i + 1])
    return None


def index_dirs(recorded):
    """The directories that may hold an INDEX.md: every directory on the path of a recorded file."""
    dirs = set()
    for rel in recorded:
        d = os.path.dirname(rel)
        while d and d not in dirs:
            dirs.add(d)
            d = os.path.dirname(d)
    return dirs


def strays(root, recorded, layout):
    """Return the problems with what is under the policed directories besides the recorded files."""
    found = []
    allowed_index = index_dirs(recorded)
    for d in layout.policed:
        base = os.path.join(root, d)
        if not os.path.lexists(base):
            continue
        link = symlink_component(root, d)
        if link:
            found.append("%s: a symlink where a vendored directory is expected" % link)
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames.sort()
            for name in list(dirnames):
                if os.path.islink(os.path.join(dirpath, name)):
                    rel = os.path.relpath(os.path.join(dirpath, name), root).replace(os.sep, "/")
                    found.append("%s: a symlink to a directory in a vendored tree (the files behind it are not checked)" % rel)
                    dirnames.remove(name)
            for name in sorted(filenames):
                full = os.path.join(dirpath, name)
                rel = os.path.relpath(full, root).replace(os.sep, "/")
                if rel == layout.record:
                    continue
                if name in EXEMPT_NAMES:
                    if os.path.islink(full):
                        found.append("%s: an index that is a symlink" % rel)
                    elif os.path.dirname(rel) not in allowed_index:
                        found.append("%s: an index in a directory the record does not vendor into" % rel)
                    continue
                if rel not in recorded:
                    found.append("%s: vendored but not recorded in %s" % (rel, layout.record))
    return found


def kit_problems(root, header, entries, layout):
    """The comparison of the record's kit lines with the vendored list of the stated version."""
    problems = []
    list_rel = layout.kit + "/" + LIST_NAME
    kit_lines = {rel[len(layout.kit) + 1:]: n for _sha, rel, _src, role, n in entries if role == "kit"}
    extra = {rel[len(layout.kit) + 1:] for _sha, rel, _src, role, _n in entries
             if role == "extra" and rel.startswith(layout.kit + "/")}
    if LIST_NAME not in kit_lines:
        problems.append("%s: the kit list is not recorded as a kit file, so the stated kit version cannot be compared"
                        % list_rel)
        return problems
    path = os.path.join(root, list_rel)
    if symlink_component(root, list_rel) or not os.path.isfile(path):
        return problems  # already reported as a missing or linked recorded file
    version, listed = parse_list(path)
    stated = int(header["build-kit-version"])
    if version != stated:
        problems.append("%s: its version line says %d but the record states build-kit-version %d"
                        % (list_rel, version, stated))
    for rel in sorted(kit_lines):
        if rel not in listed:
            problems.append("%s/%s: recorded at %s:%d as a kit file but kit version %d does not list it"
                            % (layout.kit, rel, layout.record, kit_lines[rel], stated))
    for rel in sorted(listed):
        if rel in extra:
            problems.append("%s/%s: recorded as role extra but kit version %d lists it" % (layout.kit, rel, stated))
        elif rel not in kit_lines:
            problems.append("%s/%s: a file of kit version %d with no line in %s" % (layout.kit, rel, stated, layout.record))
    return problems


def main(argv):
    ap = argparse.ArgumentParser(description="verify the files vendored from the loader against their recorded SHA-256")
    ap.add_argument("--root", default=".", help="the consumer's root (default: the current directory)")
    ap.add_argument("--list", action="store_true", help="print every recorded file")
    ap.add_argument("--kit-dir", default="vendor/loader", help="where the kit is vendored")
    ap.add_argument("--vendor-dir", default="vendor", help="the tree policed for strays")
    ap.add_argument("--windows-dir", default="signatures/loader", help="where the loader's hashed windows are vendored")
    ap.add_argument("--record", default=None, help="the pin record (default <kit-dir>/pins.txt)")
    try:
        args = ap.parse_args(argv)
    except SystemExit as e:
        return 2 if e.code else 0
    root = args.root
    try:
        layout = Layout(args.kit_dir, args.vendor_dir, args.windows_dir, args.record)
    except RecordError as exc:
        print("check-vendor: %s" % exc, file=sys.stderr)
        return 2
    link = symlink_component(root, layout.record)
    if link:
        # The record is the root of trust: a link would let it live outside the repository (or be swapped
        # for another file without a change under vendor/ showing it).
        print("FAIL %s: a symlink where the pin record is expected (the record must be a regular file in this repository)"
              % link)
        print("check-vendor: 1 problem(s); the record %s must be a regular file (CML-005 item 3)" % layout.record)
        return 1
    try:
        header, entries = parse_record(os.path.join(root, layout.record), layout)
    except RecordError as exc:
        print("check-vendor: %s" % exc, file=sys.stderr)
        return 2

    problems = []
    for sha, rel, _source, _role, n in entries:
        path = os.path.join(root, rel)
        if os.path.islink(path) or not os.path.isfile(path):
            problems.append("%s: recorded at %s:%d but is not a regular file here" % (rel, layout.record, n))
            continue
        try:
            got = sha256_of(path)
        except OSError as exc:
            print("check-vendor: cannot read %s: %s" % (rel, exc), file=sys.stderr)
            return 2
        if got != sha:
            problems.append("%s: SHA-256 MISMATCH (recorded %s, actual %s)" % (rel, sha, got))
        elif args.list:
            print("  %s  %s" % (sha, rel))
    for sha, rel, _source, _role, n in entries:
        link = symlink_component(root, rel)
        if link and link != rel:
            problems.append("%s: recorded at %s:%d but %s is a symlink" % (rel, layout.record, n, link))
    try:
        problems.extend(kit_problems(root, header, entries, layout))
    except RecordError as exc:
        print("check-vendor: %s" % exc, file=sys.stderr)
        return 2
    problems.extend(strays(root, {e[1] for e in entries}, layout))
    if problems:
        for p in problems:
            print("FAIL %s" % p)
        print("check-vendor: %d problem(s); a vendored file is changed only by re-vendoring it from the loader "
              "and recording the new hash (CML-005 item 3)" % len(problems))
        return 1
    print("check-vendor: %d vendored files match %s (loader %s, base commit %s, tag %s, build-kit-version %s)"
          % (len(entries), layout.record, header["loader"], header["base-commit"][:12], header["tag"],
             header["build-kit-version"]))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

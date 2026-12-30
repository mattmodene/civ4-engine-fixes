#!/usr/bin/env python3
"""tools/gen-sigtable.py

Purpose: the build step that compiles a repository's committed hashed windows into a const table, so that no
         module reads a `.sighash` file or a directory at run time (SDK-001). A kit file (role `signature-tool`;
         CML-005 items 1 and 7, moved here from civ4-engine-fixes). It reads `signatures/<image>/*.sighash` and
         writes one C++ source that defines `civml_sig_table` and `civml_sig_table_count` (declared in
         lib/sigtable/sigtable.h), each entry keyed by the build label the loader reports. mk/sigtable.mk drives
         it, one table per image set.
Authors: Matt Modene (@mattmodene)

Usage (from the repository root):
  python3 -I -B tools/gen-sigtable.py [--signatures DIR] --out FILE --images PATTERN... [--tool PATH]

  --signatures DIR  the signatures directory (default: signatures)
  --out FILE        the C++ source to write (the build uses build/gen/sigtable_<set>.cpp, which is
                    git-ignored; the generated file is a build product and is never committed)
  --images PATTERN  one or more fnmatch patterns on the image directory name (`exe-*`, `dll-c2c-*`): the
                    table holds only the windows of the matching directories, so each module links the
                    windows of the images it uses and no others (mk/sigtable.mk has one table per set). Every
                    directory is still read and checked; a pattern that matches no directory is an error.
  --names PATTERN   optional: one or more fnmatch patterns on the window file's stem; only matching files give
                    entries (a module's own table is `--images exe-* --names <prefix>-*`)
  --exclude-names PATTERN
                    optional: one or more fnmatch patterns on the window file's stem; matching files give no
                    entry (a set's table can leave another module's windows out). Every file is still
                    read and checked whichever filter is given.
  --tool PATH       the checker whose parser is used (default: hash-signature.py in the directory of this file)

The committed `.sighash` stays the source of truth and the input to `make check-signatures`. This
step applies the same parser and window rules to every file (an unparseable or rule-breaking file
fails the build with the file and line named) and then emits:

  - the image directory `exe-<label>` becomes the build label `<label>` (for example
    `exe-gog-4a0c27e6` becomes `gog-4a0c27e6`, which is what the loader reports as
    `exe_build_label`) and the image kind CIVML_IMAGE_EXE. The image directory `dll-<label>` (a game
    DLL: one directory per build, for example `dll-c2c-r11687-6af40fb9`, or the stock game DLL `dll-bts-gog-4a0c246c`) becomes the
    label `<label>` and the image kind CIVML_IMAGE_MOD_DLL; a DLL has no label the loader reports, the
    adapter that owns it names its own. Two directories may not give one label. A directory with another
    name (other than `loader`, the pinned copy of the loader's windows, which are not the consumer's own and are skipped) is an
    error: the table has no key for it.
  - the window name: the file stem when the file holds one window, `<stem>#<n>` (n from 1, in file
    order) when it holds several.
  - the entries in a fixed order (directory name, file name, window order), so the output is a
    pure function of the committed windows and a build is reproducible.
  - the mask, the length, the RVA and the SHA-256 of each window as constants. Only what is
    already committed in hashed form is written; there is no byte of any image in the output.

The windows of one image are also checked for overlap here, with the checker's rule.

Exit codes: 0 written; 1 a window rule or format violation in a named file, or a directory that
cannot be a build label; 2 a usage error or an unreadable path.
"""

import argparse
import fnmatch
import importlib.util
import os
import sys

IMAGE_PREFIXES = (("exe-", "CIVML_IMAGE_EXE"), ("dll-", "CIVML_IMAGE_MOD_DLL"))
LOADER_DIR = "loader"
EXT = ".sighash"
TEST_PREFIX = "testbuild-"   # a window file with this prefix is compiled in only with --include-test-windows


def load_checker(path):
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location("hash_signature_checker", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def c_bytes(data, per_line=16):
    lines = []
    for i in range(0, len(data), per_line):
        lines.append("    " + ", ".join("0x%02X" % b for b in data[i:i + per_line]) + ",")
    return "\n".join(lines)


def name_selected(stem, names, exclude_names):
    """True when the window file `stem` gives entries under the --names / --exclude-names filters."""
    if names and not any(fnmatch.fnmatchcase(stem, p) for p in names):
        return False
    return not any(fnmatch.fnmatchcase(stem, p) for p in exclude_names or ())


def collect(sigs, hs, patterns, include_test=False, names=None, exclude_names=None):
    """Return [(label, name, rva, length, mask bytes, sha256 bytes, image kind constant)] in the fixed order.

    Every image directory is read and checked (names, labels, window rules, overlap), so a bad file fails the
    build of every table; only the directories whose name matches one of `patterns` (fnmatch) give entries.
    A pattern that matches no directory is an error: a misspelt set would otherwise be an empty table."""
    entries = []
    labels = {}
    matched = set()
    for image in sorted(os.listdir(sigs)):
        directory = os.path.join(sigs, image)
        if image == LOADER_DIR or not os.path.isdir(directory):
            continue
        selected = [p for p in patterns if fnmatch.fnmatchcase(image, p)]
        matched.update(selected)
        files = sorted(n for n in os.listdir(directory) if n.endswith(EXT))
        if not files:
            continue
        kind = None
        label = ""
        for prefix, const in IMAGE_PREFIXES:
            if image.startswith(prefix) and len(image) > len(prefix):
                kind = const
                label = image[len(prefix):]
        if kind is None:
            raise hs.SigError("%s: the image directory is not named exe-<build label> or dll-<build label>, so the table has no key for it" % directory)
        if label in labels:
            raise hs.SigError("%s: the build label %r is also the label of %s, so a lookup would be ambiguous" % (directory, label, labels[label]))
        labels[label] = directory
        if not all(c.isalnum() or c in "-_." for c in label):
            raise hs.SigError("%s: the build label %r has a character a C string should not need" % (directory, label))
        spans = []
        for name in files:
            path = os.path.join(directory, name)
            with open(path, "r", encoding="ascii") as fh:
                text = fh.read()
            try:
                hs.parse_committed(text, path)   # the window rules
            except hs.SigError as exc:
                # A rule message already names `<file> line N`; a format message names only the line.
                raise hs.SigError(str(exc) if path in str(exc) else "%s: %s" % (path, exc))
            stem = name[:-len(EXT)]
            rows = []
            for lineno, line in enumerate(text.splitlines(), 1):
                if not line.strip() or line.startswith("#"):
                    continue
                m = hs._WINDOW_LINE.match(line)
                rows.append((int(m.group(1), 16), int(m.group(2)), bytes.fromhex(m.group(3)),
                             bytes.fromhex(m.group(4)), "%s line %d" % (path, lineno)))
            for i, (rva, length, mask, sha, where) in enumerate(rows, 1):
                wname = stem if len(rows) == 1 else "%s#%d" % (stem, i)
                if not all(c.isalnum() or c in "-_.#" for c in wname):
                    raise hs.SigError("%s: the file name gives the window a name with a character a C string should not need" % path)
                # A window whose file starts with TEST_PREFIX belongs to test builds only: checked like any other
                # (format, rules, overlap) but compiled in only when asked, so a release DLL holds no row and no name for it.
                if selected and (include_test or not stem.startswith(TEST_PREFIX)) and \
                        name_selected(stem, names, exclude_names):
                    entries.append((label, wname, rva, length, mask, sha, kind))
                spans.append((rva, length, where))
        hs.check_overlap(spans)                  # one image, every file together
    for p in patterns:
        if p not in matched:
            raise hs.SigError("%s: the image pattern %r matches no image directory" % (sigs, p))
    return entries


def render(entries):
    out = []
    out.append("// Generated by tools/gen-sigtable.py from signatures/<image>/*.sighash. A build product: never")
    out.append("// committed, never edited. The windows are the committed hashed ones (mask, length, RVA, SHA-256);")
    out.append("// there is no byte of any image here, and no path: a module reads no file at run time for them.")
    out.append("")
    out.append('#include "lib/sigtable/sigtable.h"')
    out.append("")
    out.append("namespace {")
    # One array per distinct mask, in first-use order: the same site on two builds has the same mask, so a second build
    # costs a table row, not another copy of the mask (the size budget counts every byte of the DLL).
    mask_index = {}
    for e in entries:
        if e[4] not in mask_index:
            mask_index[e[4]] = len(mask_index)
            out.append("const uint8_t kMask%d[%d] = {" % (mask_index[e[4]], e[3]))
            out.append(c_bytes(e[4]))
            out.append("};")
    out.append("}  // namespace")
    out.append("")
    out.append('extern "C" {')
    out.append("")
    out.append("const CivmlSigEntry civml_sig_table[] = {")
    for (label, name, rva, length, mask, sha, kind) in entries:
        out.append('    {"%s", "%s", %s,' % (label, name, kind))
        out.append("     {kMask%d, %du, 0x%08Xu, {" % (mask_index[mask], length, rva))
        out.append(c_bytes(sha))
        out.append("     }}},")
    out.append("    {nullptr, nullptr, 0u, {nullptr, 0u, 0u, {0}}},  // terminator")
    out.append("};")
    out.append("")
    out.append("const uint32_t civml_sig_table_count = %du;" % len(entries))
    out.append("")
    out.append('}  // extern "C"')
    out.append("")
    return "\n".join(out)


def main(argv):
    ap = argparse.ArgumentParser(description="compile the committed hashed windows into a const table")
    ap.add_argument("--signatures", default="signatures")
    ap.add_argument("--out", required=True)
    ap.add_argument("--images", required=True, nargs="+", metavar="PATTERN",
                    help="the image directories whose windows this table holds, as fnmatch patterns on the directory "
                         "name (exe-*, dll-c2c-*): one table per module or image set, so a module links only its own windows")
    ap.add_argument("--include-test-windows", action="store_true",
                    help="also compile in the windows of files named testbuild-*.sighash (a test build, make TEST_BUILD=1)")
    ap.add_argument("--names", nargs="+", metavar="PATTERN", default=None,
                    help="only the window files whose stem matches one of these fnmatch patterns give entries")
    ap.add_argument("--exclude-names", nargs="+", metavar="PATTERN", default=None,
                    help="the window files whose stem matches one of these fnmatch patterns give no entry")
    ap.add_argument("--tool", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "hash-signature.py"))
    args = ap.parse_args(argv)
    try:
        hs = load_checker(args.tool)
    except (OSError, ImportError, SyntaxError) as exc:
        print("gen-sigtable: cannot load the checker %s: %s" % (args.tool, exc.__class__.__name__), file=sys.stderr)
        return 2
    if not os.path.isdir(args.signatures):
        print("gen-sigtable: no signatures directory at %s" % args.signatures, file=sys.stderr)
        return 2
    try:
        entries = collect(args.signatures, hs, args.images, args.include_test_windows, args.names, args.exclude_names)
    except hs.SigError as exc:
        print("gen-sigtable: %s" % exc, file=sys.stderr)
        return 1
    except (OSError, UnicodeDecodeError) as exc:
        print("gen-sigtable: cannot read a signature file: %s" % exc.__class__.__name__, file=sys.stderr)
        return 2
    text = render(entries)
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    # Rewritten only on a change, so an unchanged set leaves the object and the DLL alone.
    try:
        with open(args.out, "r", encoding="ascii") as fh:
            if fh.read() == text:
                print("gen-sigtable: %s unchanged (%d window(s))" % (args.out, len(entries)))
                return 0
    except OSError:
        pass
    with open(args.out, "w", encoding="ascii") as fh:
        fh.write(text)
    print("gen-sigtable: wrote %s (%d window(s))" % (args.out, len(entries)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

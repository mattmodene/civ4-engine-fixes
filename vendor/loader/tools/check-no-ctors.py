#!/usr/bin/env python3
"""tools/check-no-ctors.py

Purpose: never-run start-up and shutdown table gate (docs/coding-standard.md, rules
         14 and 19). Reads the objects and archives linked into a DLL and fails on
         any section that holds a table of functions for the C runtime to call at
         load or unload: `.ctors`, `.dtors`, `.init_array`, `.fini_array`,
         `.preinit_array` or any `.CRT$*` (a priority suffix included). It also
         fails on an object that refers to the CPU-detection data of the compiler's
         builtins (`__cpu_model`, `__cpu_features2`, `__cpu_indicator_init`: what
         `__builtin_cpu_supports`, `__builtin_cpu_is` and `__builtin_cpu_init`
         compile to), because that data is filled by a constructor in the builtins
         library which never runs either.
Authors: Matt Modene (@mattmodene)

Why objects and not the DLL: under the `-nostdlib` link nothing walks these
tables, and the linker folds them into `.rdata`. The built DLL then has no such
section, so `check-imports.py` passes it, and the code is in the DLL but never
runs. The object still carries the section, so this gate reads the link inputs.

Not scanned: the compiler's builtins archive (`LIB_BUILTINS` in mk/common.mk),
which every DLL links. It holds a member with its own constructor table (the CPU
model initialiser), so scanning it whole would always fail; nothing pulls that
member in unless an object refers to the symbols above, which this gate fails.

Usage: python3 -I -B tools/check-no-ctors.py [--tc-bin DIR | --readobj PATH [--ar PATH]]
                                           [--lock FILE] [--dir DIR] FILE [FILE ...]
  FILE is a COFF object or an archive of them (every member is read).
  The two tools are llvm-readobj and llvm-ar of the pinned toolchain; a system tool is never
  used. Where they are is found, in this order: --readobj (and --ar, which defaults to the
  directory of --readobj), else --tc-bin DIR (the toolchain's bin directory, as mk/common.mk's
  TC_BIN names it: a caller that has it passes it, and the lookup then does not depend on where
  this script sits), else `toolchain.sh bindir`, the script beside this one, run with --lock and
  --dir when they are given (the defaults of that script otherwise: the loader's own layout).

Exit codes: 0 no input holds such a section or reference, 1 at least one does,
2 usage error, a missing tool, or an input the tool cannot read whole (any
warning from llvm-readobj, or an archive whose member count differs from the
objects read, such as an LTO bitcode member), that is not 32-bit x86 COFF, or
that is a linked image rather than an object. A failed read, or a DLL handed over
by mistake, can never pass for a clean object.
"""

import argparse
import os
import subprocess
import sys

# Sections that hold a list of function pointers for a start-up or shutdown routine to
# call. Under -nostdlib nothing calls them. `.ctors`/`.dtors` are what the pinned clang
# and gcc emit for i686-w64-mingw32 (a constructor or destructor attribute included);
# `.CRT$XC*`/`.CRT$XI*`/`.CRT$XT*`... are the MSVC-style tables; the `_array` ones the
# ELF-style spelling. A priority suffix (`.ctors.65434`) is still the same table.
TABLE_SECTION_PREFIXES = (".ctors", ".dtors", ".init_array", ".fini_array", ".preinit_array", ".CRT$")

# The builtins' CPU-detection data, filled by a constructor that never runs here (rule 19).
# The builtin names carry two leading underscores (`__cpu_model`), plus the one the i386 C name
# decoration adds (`___cpu_model`); at least two are required, so a user's own `cpu_model`
# (decorated `_cpu_model`) is not mistaken for it.
CPU_MODEL_SYMBOLS = ("cpu_model", "cpu_features2", "cpu_indicator_init")

ARCHIVE_MAGIC = (b"!<arch>\n", b"!<thin>\n")

HERE = os.path.dirname(os.path.abspath(__file__))


def is_table_section(name):
    return name.startswith(TABLE_SECTION_PREFIXES)


def is_cpu_model_symbol(name):
    return name.startswith("__") and name.lstrip("_") in CPU_MODEL_SYMBOLS


def default_bindir(lock=None, tcdir=None):
    cmd = ["bash", os.path.join(HERE, "toolchain.sh")]
    if lock:
        cmd += ["--lock", lock]
    if tcdir:
        cmd += ["--dir", tcdir]
    try:
        return subprocess.run(cmd + ["bindir"], check=True, capture_output=True, text=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError) as exc:
        raise RuntimeError("cannot locate the pinned toolchain: %s" % exc)


def is_archive(path):
    with open(path, "rb") as fh:
        return fh.read(8) in ARCHIVE_MAGIC


def archive_members(ar, path):
    proc = subprocess.run([ar, "t", path], capture_output=True, text=True)
    if proc.returncode != 0 or proc.stderr.strip():
        raise RuntimeError("%s: llvm-ar t failed (exit %d): %s" % (path, proc.returncode, proc.stderr.strip()))
    return [m for m in proc.stdout.splitlines() if m.strip()]


def read_units(readobj, path):
    """Return [{member, format, image, sections, undefined}] for one object or archive.

    Any output on stderr (llvm-readobj warns and skips a member it cannot parse, then
    exits 0) is a failure: the input was not read whole."""
    proc = subprocess.run([readobj, "--file-headers", "--sections", "--symbols", path],
                          capture_output=True, text=True)
    if proc.returncode != 0 or proc.stderr.strip():
        raise RuntimeError("%s: llvm-readobj could not read it whole (exit %d): %s"
                           % (path, proc.returncode, proc.stderr.strip()))
    units = []
    block = None        # "sections" or "symbols": the top-level list being read
    symbol = None       # the current symbol's name, until its Section line
    for line in proc.stdout.splitlines():
        text = line.strip()
        if line.startswith("File: "):
            units.append({"member": text[len("File: "):], "format": None, "image": False,
                          "sections": [], "undefined": []})
            block = None
        elif not units:
            continue
        elif line.startswith("Format: "):
            units[-1]["format"] = text[len("Format: "):]
        elif line.startswith("ImageOptionalHeader"):
            # Only a linked image (DLL, exe) has an optional header; an object has none.
            units[-1]["image"] = True
        elif line.startswith("Sections ["):
            block = "sections"
        elif line.startswith("Symbols ["):
            block = "symbols"
        elif line.startswith("    Name: "):
            # `Name: .ctors (...)` in a section: the name, then its raw bytes in parentheses.
            name = text[len("Name: "):]
            if block == "sections":
                units[-1]["sections"].append(name.split(" (", 1)[0])
            elif block == "symbols":
                symbol = name
        elif line.startswith("    Section: ") and block == "symbols" and symbol is not None:
            if text.startswith("Section: IMAGE_SYM_UNDEFINED"):
                units[-1]["undefined"].append(symbol)
            symbol = None
    return units


def main(argv):
    ap = argparse.ArgumentParser(description="never-run start-up table gate over link inputs")
    ap.add_argument("--readobj", help="llvm-readobj to use (default: the pinned toolchain's)")
    ap.add_argument("--ar", help="llvm-ar to use (default: beside --readobj, else the pinned toolchain's)")
    ap.add_argument("--tc-bin", help="the pinned toolchain's bin directory, holding llvm-readobj and llvm-ar")
    ap.add_argument("--lock", help="toolchain lock for the default lookup (passed to toolchain.sh)")
    ap.add_argument("--dir", help="toolchain directory for the default lookup (passed to toolchain.sh)")
    ap.add_argument("files", nargs="+", metavar="FILE")
    args = ap.parse_args(argv)

    try:
        bindir = None if args.readobj else (args.tc_bin or default_bindir(args.lock, args.dir))
    except RuntimeError as exc:
        print("check-no-ctors: %s" % exc, file=sys.stderr)
        return 2
    readobj = args.readobj or os.path.join(bindir, "llvm-readobj")
    ar = args.ar or os.path.join(os.path.dirname(readobj), "llvm-ar")
    for tool in (readobj, ar):
        if not os.access(tool, os.X_OK):
            print("check-no-ctors: %s is not an executable; run `make toolchain`" % tool, file=sys.stderr)
            return 2

    status = 0
    for path in args.files:
        try:
            units = read_units(readobj, path)
            if is_archive(path):
                members = archive_members(ar, path)
                if len(members) != len(units):
                    raise RuntimeError("%s: the archive has %d member(s) but %d were read as COFF objects "
                                       "(an LTO bitcode or foreign member?)" % (path, len(members), len(units)))
        except (OSError, RuntimeError) as exc:
            print("check-no-ctors: %s" % exc, file=sys.stderr)
            return 2
        if not units:
            print("check-no-ctors: %s: llvm-readobj read no object from it" % path, file=sys.stderr)
            return 2
        bad = []
        for unit in units:
            member = unit["member"]
            if unit["format"] != "COFF-i386":
                print("check-no-ctors: %s: format %s is not 32-bit x86 COFF" % (member, unit["format"]),
                      file=sys.stderr)
                return 2
            if unit["image"]:
                # The linker has already folded the tables away: a DLL would always pass.
                print("check-no-ctors: %s: a linked image, not an object; give the gate the "
                      "objects and archives the DLL is linked from" % member, file=sys.stderr)
                return 2
            for name in unit["sections"]:
                if is_table_section(name):
                    bad.append("FAIL %s: section %s: a start-up or shutdown table (a global with a dynamic "
                               "initialiser or destructor, or a constructor/destructor function), which never "
                               "runs in a CRT-free DLL (coding standard rule 14)" % (member, name))
            for name in unit["undefined"]:
                if is_cpu_model_symbol(name):
                    bad.append("FAIL %s: refers to %s: __builtin_cpu_* reads data a never-run constructor "
                               "fills (coding standard rule 19)" % (member, name))
        if bad:
            status = 1
            for line in bad:
                print(line)
        else:
            print("OK   %s: %d object(s), no start-up table section" % (path, len(units)))
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

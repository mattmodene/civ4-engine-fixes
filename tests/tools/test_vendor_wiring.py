#!/usr/bin/env python3
"""tests/tools/test_vendor_wiring.py

Purpose: the positive control of this repository's wiring of the vendored build kit (CEF-001 items 3 and 6; CML-005 items 3 and 5;
         the verification obligation "a deliberately altered file must fail the build"). The pin verifier itself
         (vendor/loader/tools/check-vendor.py) and its fault-by-fault tests are the loader's (CML-005 item 7); what is proved here is
         what only this repository can: that its Makefile runs the verifier before it builds or runs anything that depends on a
         vendored file, and that its own pin record is read as the verifier's grammar says. A copy of the real tree is altered in each
         way that matters and the real Makefile, run on the copy, must stop on it; the unaltered copy must pass.
Authors: Matt Modene (@mattmodene)

Run through `make selftest-vendor` (python3 -I -B tests/tools/test_vendor_wiring.py, from the repository root). Everything is written
under build/selftest-vendor/ and removed at the end. Exit 0 when every case behaves as expected, 1 otherwise.
"""

import os
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RECORD = "vendor/loader/pins.txt"
# What the planted copies of the Makefile need in order to be parsed.
COPY_ITEMS = ("Makefile", "mk", "tools", "vendor", "signatures", "lib", "modules", "adapters", "tests")

failures = 0
cases = 0
with open(os.path.join(ROOT, RECORD), encoding="utf-8") as _fh:
    RECORD_VERSION = int(re.search(r"^build-kit-version: (\d+)$", _fh.read(), re.M).group(1))   # the record's own, whichever kit version it states


def report(ok, what, detail=""):
    global failures, cases
    cases += 1
    if ok:
        print("ok    %s" % what)
    else:
        failures += 1
        print("FAIL  %s%s" % (what, (": " + detail) if detail else ""))


def run(cmd, cwd=None):
    p = subprocess.run(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                       universal_newlines=True)
    return p.returncode, p.stdout


def copy_tree(dst):
    for item in COPY_ITEMS:
        src = os.path.join(ROOT, item)
        out = os.path.join(dst, item)
        os.makedirs(os.path.dirname(out), exist_ok=True)
        if os.path.isdir(src):
            shutil.copytree(src, out, symlinks=True, ignore=shutil.ignore_patterns("__pycache__"))
        elif os.path.exists(src):
            shutil.copy2(src, out)
    # `make build` on a planted copy needs the pinned toolchain; the copy links the fetched one (a read-only
    # use) rather than fetching a second copy of it.
    toolchain = os.path.join(ROOT, ".toolchain")
    if os.path.isdir(toolchain):
        os.symlink(toolchain, os.path.join(dst, ".toolchain"))


def main():
    base = os.path.join(ROOT, "build", "selftest-vendor")
    os.makedirs(base, exist_ok=True)
    work = tempfile.mkdtemp(prefix="case.", dir=base)
    try:
        good = os.path.join(work, "good")
        copy_tree(good)
        rc, out = run(["make", "-C", good, "verify-vendor"])
        report(rc == 0 and "match vendor/loader/pins.txt" in out and "build-kit-version" in out,
               "control: make verify-vendor passes on the unaltered copy and names the kit version", out.strip()[-300:])

        def planted(name, edit):
            case = os.path.join(work, name)
            copy_tree(case)
            edit(case)
            return case

        def append(rel):
            def edit(case):
                with open(os.path.join(case, rel), "ab") as fh:
                    fh.write(b"\n")
            return edit

        # A changed vendored file stops the target that builds or runs anything from it before it does.
        for name, rel, target in (
                ("mk-header", "vendor/loader/sdk/civml_sdk.h", "build"),
                ("mk-fixkit", "vendor/loader/lib/fixkit/text.h", "build"),
                ("mk-sigtable", "vendor/loader/lib/sigtable/sigtable.cpp", "build"),
                ("mk-generator", "vendor/loader/tools/gen-sigtable.py", "build"),
                ("mk-gate", "vendor/loader/tools/check-nobytes.py", "check-nobytes"),
                ("mk-signatures", "vendor/loader/tools/check-signatures.py", "check-signatures"),
                ("mk-testkit", "vendor/loader/tests/native/testkit.h", "test"),
                ("mk-toolchain", "vendor/loader/tools/toolchain.sh", "toolchain-verify")):
            case = planted(name, append(rel))
            rc, out = run(["make", "-C", case, target])
            report(rc != 0 and "SHA-256 MISMATCH" in out and rel in out,
                   "make %s fails on a changed %s" % (target, rel),
                   "exit %d; output: %s" % (rc, out.strip()[-300:]))

        # The record's own faults, read through the Makefile's target.
        def stray(case):
            with open(os.path.join(case, "vendor/loader/tools/stray.py"), "w", encoding="utf-8") as fh:
                fh.write("# not recorded\n")

        def drop_kit_line(case):
            path = os.path.join(case, RECORD)
            with open(path, encoding="utf-8") as fh:
                lines = fh.read().splitlines(True)
            keep = [l for l in lines if " vendor/loader/lib/fixkit/text.h " not in l]
            assert len(keep) == len(lines) - 1
            with open(path, "w", encoding="utf-8") as fh:
                fh.writelines(keep)

        def wrong_version(case):
            path = os.path.join(case, RECORD)
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
            # whatever kit version the record states, plant the next one (the version is the record's, not this test's)
            version = int(re.search(r"^build-kit-version: (\d+)$", text, re.M).group(1))
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(text.replace("build-kit-version: %d\n" % version, "build-kit-version: %d\n" % (version + 1)))

        def missing_file(case):
            os.remove(os.path.join(case, "vendor/loader/lib/fixkit/bytes.h"))

        for name, edit, want in (
                ("rec-stray", stray, "vendor/loader/tools/stray.py"),
                ("rec-dropped-kit-line", drop_kit_line, "vendor/loader/lib/fixkit/text.h"),
                ("rec-wrong-version", wrong_version, "its version line says %d but the record states build-kit-version %d" % (RECORD_VERSION, RECORD_VERSION + 1)),
                ("rec-missing-file", missing_file, "vendor/loader/lib/fixkit/bytes.h")):
            case = planted(name, edit)
            rc, out = run(["make", "-C", case, "verify-vendor"])
            report(rc != 0 and want in out, "make verify-vendor fails on %s" % name,
                   "exit %d; output: %s" % (rc, out.strip()[-300:]))

        rc, out = run(["make", "-C", good, "build"])
        report(rc == 0, "control: make build passes on the unaltered copy", out.strip()[-300:])
    finally:
        shutil.rmtree(work, ignore_errors=True)
    print("%d case(s), %d failure(s)" % (cases, failures))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())

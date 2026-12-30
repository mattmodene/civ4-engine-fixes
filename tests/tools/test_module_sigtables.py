#!/usr/bin/env python3
"""tests/tools/test_module_sigtables.py

Purpose: the part of the signature-table tests that only this repository can run. The table's generator, its lookup, its
         header and their fault-by-fault tests are the loader's build kit (CML-005 items 1 and 7; the loader proves them on
         synthetic windows). What remains here is this repository's wiring of that kit: each module links the windows of its
         own images and no others. The built release DLLs (`make selftest-sigtable` builds them first) are read for the
         build labels of the committed images. A label is a C string of the table (and of nothing else a module of another
         image set holds), so a module that links another module's windows holds that module's label here. The per-set
         patterns themselves are in mk/sigtable.mk.
Authors: Matt Modene (@mattmodene)

Run through `make selftest-sigtable` (python3 -I -B tests/tools/test_module_sigtables.py, from the repository root). It reads
build/*.dll and the image directory names of signatures/ and writes nothing. Exit 0 when every case behaves as expected, 1
otherwise.
"""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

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


def main():
    sigs = os.path.join(ROOT, "signatures")
    # (DLL under build/, image directory prefix, window-name prefix or None for every window). The minimap's exe table leaves
    # out the automation-* and testbuild-trace-* windows, so its own images are all the exe images; the automation module's table
    # holds only the automation-* windows and the reset-trace test module's only the testbuild-trace-* windows, the pak-mapping module's only the pak-mapping-pakmap-* windows (mk/sigtable.mk,
    # mk/automation-sigtable.mk, mk/reset-trace-sigtable.mk, mk/pak-mapping-sigtable.mk), so a label is its own only where an image holds such a window and
    # every other label, the Steam exe included, must be absent.
    modules = (("minimap.dll", "exe-", None), ("c2c-latitude.dll", "dll-c2c-", None), ("bts-latitude.dll", "dll-bts-", None),
               ("automation/automation.dll", "exe-", "automation-"), ("test/reset-trace.dll", "exe-", "testbuild-trace-"),
               ("pak-mapping.dll", "exe-", "pak-mapping-"))
    images = sorted(i for i in os.listdir(sigs) if i != "loader" and os.path.isdir(os.path.join(sigs, i))
                    and any(n.endswith(".sighash") for n in os.listdir(os.path.join(sigs, i))))
    # The label of an image is the part after `exe-` or `dll-`.
    for dll_name, prefix, stem in modules:
        path = os.path.join(ROOT, "build", dll_name)
        if not os.path.isfile(path):
            report(False, "%s is built (the release DLLs build before this test)" % dll_name)
            continue
        with open(path, "rb") as fh:
            data = fh.read()
        def holds(image):
            return stem is None or any(n.startswith(stem) and n.endswith(".sighash")
                                       for n in os.listdir(os.path.join(sigs, image)))
        own = [i[4:] for i in images if i.startswith(prefix) and holds(i)]
        other = [i[4:] for i in images if not (i.startswith(prefix) and holds(i))]
        report(len(own) >= 1 and all(l.encode("ascii") + b"\0" in data for l in own),
               "%s holds the windows of its own images (%s)" % (dll_name, ", ".join(own)))
        leaked = [l for l in other if l.encode("ascii") in data]
        report(len(other) >= 1 and not leaked,
               "%s holds no window of another module's images (%d checked)" % (dll_name, len(other)), "found: %s" % leaked)
    print("%d case(s), %d failure(s)" % (cases, failures))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
# tools/check-no-oracle.py
#
# Purpose: the gate that keeps the test-build-only oracle (modules/minimap/core/oracle.h) out of a release, and the test stage's
#          positive requirement (CEF-006 items 3 and 5).
#          Default: fails (exit 1) when a built DLL holds the oracle's marker string or one of its log strings, as ASCII
#          or as UTF-16LE; exit 0 when none does; exit 2 on a file it cannot read. The oracle's code is compiled
#          only under CIV4CEF_TEST_BUILD, and any DLL that holds that code also holds its strings, so the strings
#          are what the gate looks for. Positive control: `make selftest-oracle-gate` builds an oracle-bearing DLL
#          and a clean one and requires this tool to reject the first and accept the second.
#          --require: the opposite, for `make check-test-stage`: fails (exit 1) unless every DLL holds the oracle marker
#          CIV4CEF-TEST-ORACLE, so a stage that claims to be a test stage but holds a release DLL is refused.
#          The strings are tools/stagelib.py's ORACLE_NEEDLES, the one list release.py reads too.
# Authors: Matt Modene (@mattmodene)

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # python3 -I puts no script directory on sys.path
from stagelib import ORACLE_MARKER, oracle_hits  # noqa: E402


def main(argv):
    require = bool(argv) and argv[0] == "--require"
    paths = argv[1:] if require else argv
    if not paths:
        print("usage: check-no-oracle.py [--require] DLL...", file=sys.stderr)
        return 2
    bad = 0
    for path in paths:
        try:
            with open(path, "rb") as f:
                data = f.read()
        except OSError as e:
            print("check-no-oracle: cannot read %s: %s" % (path, e), file=sys.stderr)
            return 2
        if require:
            if not any(n == ORACLE_MARKER for n, _enc in oracle_hits(data)):
                print("check-no-oracle: %s does not hold the oracle marker %r: it is not a test build" % (path, ORACLE_MARKER))
                bad += 1
            continue
        for needle, encoding in oracle_hits(data):
            print("check-no-oracle: %s holds the oracle string %r (%s)" % (path, needle, encoding))
            bad += 1
    if bad:
        return 1
    if require:
        print("check-no-oracle: %d DLL(s) hold the oracle marker (test builds)" % len(paths))
    else:
        print("check-no-oracle: %d DLL(s) hold no oracle code or string" % len(paths))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

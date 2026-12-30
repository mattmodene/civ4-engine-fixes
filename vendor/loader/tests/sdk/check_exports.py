#!/usr/bin/env python3
"""tests/sdk/check_exports.py

Purpose: read the export table of a built probe DLL with tools/pereader.py and fail unless it is
         exactly the four undecorated module exports of SDK-001 11.3 (a `_name@N` or `_name`
         spelling would mean CIVML_MODULE_EXPORT produced the wrong linkage).
Authors: Matt Modene (@mattmodene)

Usage: python3 -I tests/sdk/check_exports.py DLL
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "tools"))
from pereader import Pe, PeError  # noqa: E402

WANTED = ["module_describe", "module_init", "module_on_phase", "module_shutdown"]


def main(argv):
    if len(argv) != 2:
        print("usage: check_exports.py DLL", file=sys.stderr)
        return 2
    try:
        with open(argv[1], "rb") as f:
            names = sorted(Pe(f.read()).exports())
    except (OSError, PeError) as e:
        print("check_exports: %s: %s" % (argv[1], e), file=sys.stderr)
        return 1
    if names != WANTED:
        print("check_exports: %s exports %r, expected exactly %r" % (argv[1], names, WANTED), file=sys.stderr)
        return 1
    print("check_exports: %s exports exactly the four undecorated names" % argv[1])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

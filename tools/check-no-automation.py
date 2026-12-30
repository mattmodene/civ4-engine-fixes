#!/usr/bin/env python3
# tools/check-no-automation.py
#
# Purpose: the gate that keeps the agent-automation module (modules/automation/, CEF-005) out of every default artefact: a release.
#          Fails (exit 1) when a given file, any file under a given directory (a staged tree), or any member of a given
#          .zip archive (the default bundle archive, CEF-005 item 5), holds the automation marker, as ASCII or as UTF-16LE; exit 0 when none does; exit 2 on a path it cannot read.
#          The marker is defined in modules/automation/marker.h; `--check-header HEADER` also requires this tool's
#          needle to equal the header's (exit 2 when they differ). Same shape as check-no-oracle.py: the module
#          embeds the string, so any DLL holding the module's code holds it. Positive control:
#          `make selftest-automation-gate`.
# Authors: Matt Modene (@mattmodene)

import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # python3 -I puts no script directory on sys.path
from stagelib import MARKER, blobs, marker_encodings  # noqa: E402  (equals CIV4CEF_AUTOMATION_MARKER in modules/automation/marker.h; --check-header proves it)


def main(argv):
    if argv and argv[0] == "--require":
        # the module's own DLL must hold the marker (the linker did not drop it): exit 1 when a file lacks it
        paths = argv[1:]
        if not paths:
            print("usage: check-no-automation.py --require FILE...", file=sys.stderr)
            return 2
        rc = 0
        for p in paths:
            try:
                with open(p, "rb") as f:
                    data = f.read()
            except OSError as e:
                print("check-no-automation: cannot read %s: %s" % (p, e), file=sys.stderr)
                return 2
            if MARKER.encode("ascii") not in data:
                print("check-no-automation: %s does not hold the automation marker (dropped at link time?)" % p)
                rc = 1
        return rc
    if len(argv) >= 2 and argv[0] == "--check-header":
        try:
            with open(argv[1], "r", encoding="utf-8") as f:
                m = re.search(r'#define\s+CIV4CEF_AUTOMATION_MARKER\s+"([^"]*)"', f.read())
        except OSError as e:
            print("check-no-automation: cannot read %s: %s" % (argv[1], e), file=sys.stderr)
            return 2
        if not m or m.group(1) != MARKER:
            print("check-no-automation: the header's marker differs from this tool's needle", file=sys.stderr)
            return 2
        argv = argv[2:]
        if not argv:
            return 0
    if not argv:
        print("usage: check-no-automation.py [--check-header HEADER] PATH...", file=sys.stderr)
        return 2
    bad = 0
    count = 0
    for path in argv:
        if not os.path.exists(path):
            print("check-no-automation: cannot read %s: no such file or directory" % path, file=sys.stderr)
            return 2
        for label, data in blobs(path):
            if data is None:
                print("check-no-automation: cannot read %s" % label, file=sys.stderr)
                return 2
            count += 1
            for encoding in marker_encodings(data):
                print("check-no-automation: %s holds the automation marker %r (%s)" % (label, MARKER, encoding))
                bad += 1
    if bad:
        return 1
    print("check-no-automation: %d file(s) hold no automation marker" % count)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

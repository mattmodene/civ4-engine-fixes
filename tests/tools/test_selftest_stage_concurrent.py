#!/usr/bin/env python3
"""tests/tools/test_selftest_stage_concurrent.py

Purpose: two runs of tools/selftest-stage.sh at once (two `make check` in one checkout) must both pass.
         The script once shared build/stage-selftest between runs, so one run's planted test-oracle DLL
         and its start-up cleanup broke the other. Each run now has its own work directory.
Authors: Matt Modene (@mattmodene)

Run through `make selftest-stage` (python3 -I -B tests/tools/test_selftest_stage_concurrent.py INI_CHECK DLL...,
from the repository root). Exit 0 when both runs pass and leave nothing behind, 1 otherwise.
"""

import os
import subprocess
import sys


def main():
    if len(sys.argv) < 3:
        print("usage: test_selftest_stage_concurrent.py INI_CHECK DLL [DLL ...]", file=sys.stderr)
        return 2
    env = dict(os.environ, INI_CHECK=sys.argv[1])
    cmd = ["bash", "tools/selftest-stage.sh"] + sys.argv[2:]
    procs = [subprocess.Popen(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
             for _ in range(2)]
    ok = True
    for i, p in enumerate(procs):
        out, _ = p.communicate()
        if p.returncode != 0:
            ok = False
            print("run %d exited %d:\n%s" % (i, p.returncode, out))
    # Only the two children's own work directories (the script names its directory by its shell pid, which is the
    # Popen pid): another live `make check` or a stale directory of a killed run is not this test's business.
    left = [d for d in ("build/stage-selftest.%d" % p.pid for p in procs) if os.path.exists(d)]
    if left:
        ok = False
        print("left behind: %s" % left)
    print("PASS two concurrent selftest-stage runs" if ok else "FAIL two concurrent selftest-stage runs")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())

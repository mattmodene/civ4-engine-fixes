#!/usr/bin/env python3
"""tests/tools/test_selftest_folders.py

Purpose: two gate runs at once (two `make check` in one checkout) must not write into one another's self-test folder.
         It asks make (`-n`, nothing is run or built) twice for the commands of the self-tests that write scratch files
         and requires each target to name a scratch path, and no path of one run to be a path of the other.
Authors: Matt Modene (@mattmodene)

Run: python3 -I -B tests/tools/test_selftest_folders.py   (part of `make selftest-gates`)
"""

from __future__ import annotations

import os
import re
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# target -> what a scratch path of its own looks like
TARGETS = {
    "selftest-oracle-gate": r"build/selftest/[^\s'\";>]*\.bin",
    "selftest-signatures": r"build/selftest-signatures-kit[^\s'\";>/]*",
    "selftest-sidecars-repo": r"build/sidecars/selftest[^\s'\";>/]*",
    "selftest-option-reads-repo": r"build/sidecars/option-reads-selftest[^\s'\";>/]*",
    "selftest-automation-gate": r"build/selftest/automation-gate[^\s'\";>/]*|build/automation/selftest[^\s'\";>/]*",
}


def paths(target: str, pattern: str) -> set[str]:
    env = {k: v for k, v in os.environ.items() if k not in ("MAKEFLAGS", "MFLAGS", "MAKELEVEL", "TEST_BUILD")}
    p = subprocess.run(["make", "-n", "--no-print-directory", "-C", REPO, target], capture_output=True, text=True, env=env)
    if p.returncode != 0:
        raise SystemExit(f"test_selftest_folders: make -n {target} failed:\n{p.stdout[-2000:]}{p.stderr[-2000:]}")
    # the automation gate's shell-side name holds the shell's own $$, which make -n prints as it stands
    return {m.replace(REPO + "/", "") for m in re.findall(pattern, p.stdout)}


def main() -> int:
    failed = 0
    for target, pattern in TARGETS.items():
        first, second = paths(target, pattern), paths(target, pattern)
        shared = {s for s in first & second if not s.endswith("$$")}
        ok = bool(first) and bool(second) and not shared
        failed += not ok
        print(f"{'ok  ' if ok else 'FAIL'} {target}: two runs write into folders of their own"
              + ("" if ok else f" (found {sorted(first)[:3]}, shared {sorted(shared)[:3]})"))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

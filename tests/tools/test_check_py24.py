#!/usr/bin/env python3
"""tests/tools/test_check_py24.py

Purpose: the positive control of `make check-py24`: civ4-debug-tools' checker must reject a file
         with Python 2.4-invalid syntax (a with statement, an f-string) and accept a clean one, and every
         path in tools/py24-files.txt must exist. Without it the gate could go green over nothing. The test
         writes only into a temporary directory and reads no game file.
Authors: Matt Modene (@mattmodene)

Run: python3 -I -B tests/tools/test_check_py24.py CHECKER   (from the repository root)
"""

import os
import subprocess
import sys
import tempfile

FAILURES = 0


def check(cond, what):
    global FAILURES
    print(("ok    " if cond else "FAIL  ") + what)
    if not cond:
        FAILURES += 1


def run(checker, path):
    return subprocess.run([sys.executable, "-I", "-B", checker, path], capture_output=True, text=True).returncode


def listed(path):
    out = []
    with open(path, "r", encoding="utf-8") as fh:
        for raw in fh:
            text = raw.split("#", 1)[0].strip()
            if text:
                out.append(text)
    return out


def main():
    if len(sys.argv) != 2:
        print("usage: test_check_py24.py CHECKER", file=sys.stderr)
        return 2
    checker = sys.argv[1]
    with tempfile.TemporaryDirectory() as tmp:
        bad = os.path.join(tmp, "bad.py")
        good = os.path.join(tmp, "good.py")
        with open(bad, "w", encoding="utf-8") as fh:
            fh.write("def f(x):\n    with open(x) as h:\n        return f\"{h}\"\n")
        with open(good, "w", encoding="utf-8") as fh:
            fh.write("def f(x):\n    return x + 1\n")
        check(run(checker, bad) == 1, "a file with a with statement and an f-string is rejected (exit 1)")
        check(run(checker, good) == 0, "a clean file is accepted (exit 0)")
    files = listed(os.path.join("tools", "py24-files.txt"))
    check(len(files) >= 2, "tools/py24-files.txt names at least the two game-run probes (%d)" % len(files))
    for rel in files:
        check(os.path.isfile(rel), "%s exists" % rel)
    print("%d failure(s)" % FAILURES)
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())

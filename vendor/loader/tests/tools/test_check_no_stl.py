#!/usr/bin/env python3
"""tests/tools/test_check_no_stl.py

Purpose: prove tools/check-no-stl.py rejects what it claims to reject, on small synthetic sources
         held in memory: container, string, iostream, thread and C runtime headers, a C++ wrapper
         header the standard does not list, a `std::` name outside the allowed three, spacing
         variants of the include, and the controls (allowed headers, banned words in comments and
         string literals, the exact waiver). Also runs the tool as a process for its exit codes.
Authors: Matt Modene (@mattmodene)

Run: python3 -I -B tests/tools/test_check_no_stl.py   (from the repository root)
"""

import importlib.util
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, "..", "..", "tools", "check-no-stl.py")
spec = importlib.util.spec_from_file_location("check_no_stl", TOOL)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

FAILURES = 0


def check(cond, what):
    global FAILURES
    if not cond:
        FAILURES += 1
        print("FAIL  " + what)
    else:
        print("ok    " + what)


def bad(src, what, path="core/x.cpp", waivers=None):
    check(len(m.scan_text(src, path, waivers)) > 0, "rejects " + what)


def good(src, what, path="core/x.cpp", waivers=None):
    r = m.scan_text(src, path, waivers)
    check(r == [], "accepts " + what + (" (got %r)" % r if r else ""))


for h in ("vector", "string", "iostream", "functional", "thread", "map", "memory", "algorithm",
          "cstdint", "cstring", "stdio.h", "stdlib.h", "atomic", "chrono", "new", "sanitizer/asan_interface.h"):
    bad("#include <%s>\n" % h, "#include <%s>" % h)
bad("#  include <vector>\n", "an include with a space after the hash")
bad("#include <stdint.h>\n#include <map>\n", "a bad include after a good one")
bad("int x; std::string s;\n", "std::string with no include")
bad("auto f = std::move(x);\n", "std::move (not on the allowed names)")
bad("std :: vector<int> v;\n", "std :: with spaces")
good("#include <stdint.h>\n#include <stddef.h>\n#include <string.h>\n", "the freestanding C headers")
good("#include <span>\n#include <array>\n#include <optional>\n", "span, array and optional")
good("#include <windows.h>\n#include <tlhelp32.h>\n", "the Windows headers")
good("std::span<int> a; std::array<int,2> b; std::optional<int> c = std::nullopt;\n", "the allowed std names")
good('#include "core/log.h"\n', "a quoted project include")
good("// #include <vector>\n/* #include <map> std::string */\n", "banned words in comments")
good('const char* k = "#include <iostream> std::vector";\n', "banned words in a string literal")
good("int x = 1; /* std::vector\n#include <map>\n*/ int y;\n", "a block comment over several lines")
WAIVE = {"tests/gates/placeholder.cpp": frozenset(["stdio.h"])}
good("#include <stdio.h>\n", "the exact waiver (placeholder.cpp, stdio.h)", "tests/gates/placeholder.cpp", WAIVE)
good("#include <stdio.h>\n", "the waiver for a file in a nested vendored directory", "vendor/loader/tests/gates/placeholder.cpp", WAIVE)
bad("#include <stdlib.h>\n", "another header in the waived file", "tests/gates/placeholder.cpp", WAIVE)
bad("#include <stdio.h>\n", "stdio.h in a file the waiver does not name", "tests/gates/other.cpp", WAIVE)
bad("#include <stdio.h>\n", "stdio.h in the formerly built-in waived file when no waiver is given", "tests/gates/placeholder.cpp")

r = m.scan_text("#include <stdint.h>\n\n#include <vector>\n", "a.cpp")
check(len(r) == 1 and r[0].startswith("a.cpp:3:"), "reports the right line number")
r = m.scan_text("/* a\nb */\n#include <vector>\n", "a.cpp")
check(len(r) == 1 and r[0].startswith("a.cpp:3:"), "line numbers survive a block comment")


def run(*args):
    return subprocess.run([sys.executable, "-I", TOOL] + list(args), capture_output=True, text=True).returncode


with tempfile.TemporaryDirectory() as d:
    p = os.path.join(d, "bad.cpp")
    with open(p, "w") as f:
        f.write("#include <vector>\n")
    q = os.path.join(d, "good.h")
    with open(q, "w") as f:
        f.write("#include <stdint.h>\n")
    check(run(p) == 1, "exit 1 on a violation")
    check(run(q) == 0, "exit 0 on a clean file")
    check(run(d) == 1, "a directory is walked and the violation found")
    check(run(os.path.join(d, "missing.cpp")) == 2, "exit 2 on an unreadable file")
    check(run() == 2, "exit 2 with no arguments")
    e = os.path.join(d, "empty")
    os.mkdir(e)
    check(run(e) == 2, "exit 2 when no source file is found (no vacuous pass)")
    w = os.path.join(d, "tests", "gates")
    os.makedirs(w)
    wp = os.path.join(w, "placeholder.cpp")
    with open(wp, "w") as f:
        f.write("#include <stdio.h>\n")
    check(run(wp) == 1, "exit 1 on stdio.h without a waiver")
    check(run("--waive", "tests/gates/placeholder.cpp=stdio.h", wp) == 0, "exit 0 with the waiver given")
    check(run("--waive", "tests/gates/placeholder.cpp=stdlib.h", wp) == 1, "exit 1 when the waiver names another header")
    check(run("--waive", "tests/gates/placeholder.cpp", wp) == 2, "exit 2 on a waiver with no header")
    check(run("--waive", "=stdio.h", wp) == 2, "exit 2 on a waiver with no path")
    check(run("--waive") == 2, "exit 2 on --waive with nothing after it")
    check(run("--nonsense", wp) == 2, "exit 2 on an unknown option")

print("%d failure(s)" % FAILURES)
sys.exit(1 if FAILURES else 0)

#!/usr/bin/env python3
# tools/check-automation-no-exit.py
#
# Purpose: the static check behind CEF-005 item 14 and the architect's decision of 2026-12-07: the agent-automation module
#          has no way to end the process. A process ended synchronously gives the other modules no shutdown phase, so
#          quitting goes through the game's own `SetDone(true)` and nothing else. The check reads every C and C++ source
#          and header under the given directories (default modules/automation), removes comments, and fails (exit 1) on
#          any of the names below as a whole word (Win32, Nt and Rtl process and thread ends, raised faults and traps, window messages that
#          close a program, Python's `exit`, `_exit`, `abort`, `interrupt_main`, and inline assembly or a raw `syscall`, which reach any of
#          them without a name), anywhere in the remaining text, string literals included: a Python name
#          handed to `python_call` (`sys.exit`, `os._exit`) is as much an exit path as a Win32 call. `SetDone` is the one
#          permitted name for ending the game and is not listed. Exit 0 when none is found, 2 on bad usage or an
#          unreadable path (including a directory with no source to read: an empty scan proves nothing).
#          Positive control: `make selftest-automation-gate` plants each name, in code and in a string, and a comment-only
#          mention that must pass.
# Authors: Matt Modene (@mattmodene)

import os
import re
import sys

FORBIDDEN = (
    "exit", "_exit", "_Exit", "quick_exit", "abort", "terminate", "raise", "kill",
    "ExitProcess", "ExitThread", "TerminateProcess", "TerminateThread", "NtTerminateProcess",
    "FatalExit", "FatalAppExit", "FatalAppExitA", "FatalAppExitW", "PostQuitMessage", "__fastfail",
    # the rest of the ways a process or its threads end, by the Win32, Nt and Rtl names, a raised fault or a trap
    "RtlExitUserProcess", "RtlExitUserThread", "NtTerminateThread", "NtTerminateJobObject", "TerminateJobObject",
    "ExitWindowsEx", "RaiseException", "RaiseFailFastException", "DebugBreak", "DebugBreakProcess", "__builtin_trap",
    "__builtin_debugtrap", "GenerateConsoleCtrlEvent", "DestroyWindow", "PostMessageA", "PostMessageW", "SendMessageA",
    "SendMessageW", "PostThreadMessageA", "PostThreadMessageW", "TerminateThread", "interrupt_main",
    # resolving a name at run time, or walking the PEB by hand to find one, reaches any of the above without spelling it: the DLL
    # imports nothing (its own empty import list), so none of these has a use here either
    "GetProcAddress", "GetModuleHandleA", "GetModuleHandleW", "GetModuleHandleExA", "GetModuleHandleExW", "LoadLibraryA",
    "LoadLibraryW", "LoadLibraryExA", "LoadLibraryExW", "LdrLoadDll", "LdrGetProcedureAddress", "NtCurrentTeb", "__readfsdword",
    "__readfsword", "__readfsbyte", "__readgsqword", "__readgsdword",
    # inline assembly or a raw system call reaches any of them without a name
    "asm", "__asm", "__asm__", "syscall", "int3",
)
WORD = re.compile(r"(?<![A-Za-z0-9_])(" + "|".join(re.escape(n) for n in FORBIDDEN) + r")(?![A-Za-z0-9_])")
SUFFIXES = (".c", ".cc", ".cpp", ".h", ".hpp", ".inl")


def strip_comments(text):
    """Remove // and /* */ comments, keeping string and character literals (a name inside one still counts)."""
    out = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c == "/" and i + 1 < n and text[i + 1] == "/":
            j = text.find("\n", i)
            i = n if j < 0 else j       # keep the newline, so line numbers stay right
        elif c == "/" and i + 1 < n and text[i + 1] == "*":
            j = text.find("*/", i + 2)
            end = n if j < 0 else j + 2
            out.append("\n" * text.count("\n", i, end))
            i = end
        elif c in "\"'":
            j = i + 1
            while j < n and text[j] != c:
                j += 2 if text[j] == "\\" else 1
            out.append(text[i:j + 1])
            i = j + 1
        else:
            out.append(c)
            i += 1
    return "".join(out)


def sources(path):
    if os.path.isfile(path):
        yield path
        return
    for root, _dirs, names in os.walk(path):
        for name in sorted(names):
            if name.endswith(SUFFIXES):
                yield os.path.join(root, name)


def main(argv):
    paths = argv or ["modules/automation"]
    found = 0
    scanned = 0
    for p in paths:
        if not os.path.exists(p):
            print("check-automation-no-exit: cannot read %s: no such file or directory" % p, file=sys.stderr)
            return 2
        for f in sources(p):
            try:
                with open(f, "r", encoding="utf-8", errors="replace") as fh:
                    code = strip_comments(fh.read())
            except OSError as e:
                print("check-automation-no-exit: cannot read %s: %s" % (f, e), file=sys.stderr)
                return 2
            scanned += 1
            for lineno, line in enumerate(code.split("\n"), 1):
                for m in WORD.finditer(line):
                    print("check-automation-no-exit: %s:%d: %r is a way to end the process; quitting goes through SetDone only"
                          % (f, lineno, m.group(1)))
                    found += 1
    if scanned == 0:
        print("check-automation-no-exit: no source file under %s; an empty scan proves nothing" % ", ".join(paths), file=sys.stderr)
        return 2
    if found:
        return 1
    print("check-automation-no-exit: %d source file(s) hold no exit path" % scanned)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

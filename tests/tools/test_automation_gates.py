#!/usr/bin/env python3
# tests/tools/test_automation_gates.py
#
# Purpose: the negative and positive controls of the two source and stage checks of the agent-automation module (CEF-005
#          item 5): tools/check-automation-package.py over a developer stage, and tools/check-automation-no-exit.py over the
#          module's sources. The package cases start from a REAL stage (the one `make selftest-automation-package` wrote
#          from the built DLL) copied into a scratch directory, change one thing, refresh the manifest so that only that one
#          thing is wrong, and require the check to fail naming it; the unchanged copy must pass. The marker gate is
#          shown to reject the marker in a stage-play-shaped tree. Everything is written under SCRATCH; nothing in the real
#          tree changes.
#          Usage: test_automation_gates.py SCRATCH REAL_STAGE DESCRIBE_FILE VERSION_FILE
# Authors: Matt Modene (@mattmodene)

import hashlib
import os
import shutil
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PACKAGE = os.path.join(REPO, "tools", "check-automation-package.py")
NOEXIT = os.path.join(REPO, "tools", "check-automation-no-exit.py")
NOAUTO = os.path.join(REPO, "tools", "check-no-automation.py")
sys.path.insert(0, os.path.join(REPO, "tools"))
from stagelib import MARKER as MARKER_TEXT, read_version  # noqa: E402

MARKER = MARKER_TEXT.encode("ascii")
VERSION = ""
failures = 0


def run(tool, *args):
    p = subprocess.run([sys.executable, "-I", "-B", tool, *args], capture_output=True, text=True, check=False)
    return p.returncode, p.stdout + p.stderr


def check(cond, what):
    global failures
    if cond:
        print("ok    " + what)
    else:
        failures += 1
        print("FAIL  " + what)


def fresh(scratch, real, name):
    d = os.path.join(scratch, name)
    if os.path.exists(d):
        shutil.rmtree(d)
    shutil.copytree(real, d)
    return d


def remanifest(d):
    lines = []
    for root, _dirs, names in os.walk(d):
        for n in names:
            rel = os.path.relpath(os.path.join(root, n), d).replace(os.sep, "/")
            if rel == "MANIFEST.sha256":
                continue
            with open(os.path.join(d, rel), "rb") as f:
                lines.append("%s  ./%s\n" % (hashlib.sha256(f.read()).hexdigest(), rel))
    with open(os.path.join(d, "MANIFEST.sha256"), "w") as f:
        f.write("".join(sorted(lines, key=lambda s: s.split("  ", 1)[1])))


def edit(d, rel, fn, binary=False):
    p = os.path.join(d, rel)
    with open(p, "rb" if binary else "r") as f:
        data = f.read()
    with open(p, "wb" if binary else "w") as f:
        f.write(fn(data))


def package_cases(scratch, real, describe, version):
    rc, out = run(PACKAGE, real, describe, version)
    check(rc == 0, "the real developer stage passes (exit %d)" % rc)
    d = fresh(scratch, real, "control")
    remanifest(d)
    rc, out = run(PACKAGE, d, describe, version)
    check(rc == 0, "a copy with a rewritten manifest passes (exit %d)" % rc)

    def case(name, mutate, needle, refresh=True):
        d = fresh(scratch, real, name)
        mutate(d)
        if refresh:
            remanifest(d)
        rc, out = run(PACKAGE, d, describe, version)
        check(rc == 1 and needle in out, "%s: rejected naming %r (exit %d)" % (name, needle, rc))

    def second_dll(d):
        with open(os.path.join(d, "civ4ml/modules/other.dll"), "wb") as f:
            f.write(b"MZ")
    case("second-dll", second_dll, "exactly one DLL")

    def strip_marker(d):
        edit(d, "civ4ml/modules/automation.dll", lambda b: b.replace(MARKER, b"X" * len(MARKER)), binary=True)
    case("marker-stripped", strip_marker, "does not hold the automation marker")

    case("kind-for-play", lambda d: edit(d, "stage.ini", lambda t: t.replace("kind=developer", "kind=for-play")), "kind must be developer")
    case("kind-missing-word", lambda d: edit(d, "stage.ini", lambda t: t.replace("kind=developer", "kind=")), "kind must be developer")
    case("producer", lambda d: edit(d, "stage.ini", lambda t: t.replace("producer=civ4-engine-fixes", "producer=other")), "producer must be")
    case("producer-version-differs", lambda d: edit(d, "stage.ini", lambda t: t.replace("producer_version=%s" % VERSION, "producer_version=9.9.9")),
         "differs from the version source")
    case("producer-version-not-semver", lambda d: edit(d, "stage.ini", lambda t: t.replace("producer_version=%s" % VERSION, "producer_version=one")),
         "not SemVer")
    case("module-disabled", lambda d: edit(d, "civ4ml/civ4ml.ini", lambda t: t.replace("enabled=true", "enabled=false")), "enabled must be true")
    case("enabled-missing", lambda d: edit(d, "civ4ml/civ4ml.ini", lambda t: t.replace("enabled=true\n", "")), "enabled must be true")
    case("a-key-beyond-enabled", lambda d: edit(d, "civ4ml/civ4ml.ini", lambda t: t.replace("enabled=true", "enabled=true\nmenu_pump=false")),
         "menu_pump is not a key the module reads")
    case("a-second-section", lambda d: edit(d, "civ4ml/civ4ml.ini", lambda t: t + "\n[minimap]\nenabled=true\n"), "the only section is [automation]")
    case("sidecar-name", lambda d: edit(d, "civ4ml/modules/automation.module.ini", lambda t: t.replace("name=automation", "name=automaton")),
         "sidecar: name is")
    case("sidecar-abi", lambda d: edit(d, "civ4ml/modules/automation.module.ini", lambda t: t.replace("abi_required=1.3", "abi_required=1.0")),
         "abi_required")
    case("sidecar-needs", lambda d: edit(d, "civ4ml/modules/automation.module.ini", lambda t: t.replace("needs=python-ready,session-gate", "needs=python-ready")),
         "sidecar: needs is")
    case("sidecar-effect", lambda d: edit(d, "civ4ml/modules/automation.module.ini", lambda t: t.replace("effect=gamestate", "effect=presentation")),
         "sidecar: effect is")
    case("sidecar-declares-an-option", lambda d: edit(d, "civ4ml/modules/automation.module.ini",
                                                      lambda t: t + "\n[option.extra]\ntype=bool\ndefault=false\ntitle=x\nexposure=hidden\n"),
         "option extra declared; the module has no options")
    case("stage-ini-extra-key", lambda d: edit(d, "stage.ini", lambda t: t + "extra=1\n"), "its keys are exactly")
    case("producer-odd", lambda d: edit(d, "stage.ini", lambda t: t.replace("producer=civ4-engine-fixes", "producer=civ4 engine fixes")), "producer must be")
    case("a-link-in-the-stage", lambda d: os.symlink(os.path.join(d, "stage.ini"), os.path.join(d, "civ4ml", "alias.ini")), "holds a link")
    case("loader-file", lambda d: open(os.path.join(d, "version.dll"), "wb").write(b"MZ"), "not part of the developer stage")

    # Every loader-level file the for-play layout puts in a loader stage (HOST-007 item 5) is refused in the developer
    # stage: the loader's consumer-side check is `developer-loader-file`, and this is its producer-side twin.
    def loader_level(rel):
        def plant(d):
            full = os.path.join(d, rel)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "wb") as f:
                f.write(b"MZ")
        return plant
    for rel in ("d3d9.dll", "civ4ml/core.dll", "civ4ml/loader-set.ini", "tools/linux-x86_64/civml-ini-check"):
        case("loader-level-" + rel.replace("/", "-"), loader_level(rel), "not part of the developer stage: " + rel)
    case("missing-sidecar", lambda d: os.remove(os.path.join(d, "civ4ml/modules/automation.module.ini")), "the stage lacks")
    case("manifest-hash", lambda d: edit(d, "civ4ml/civ4ml.ini", lambda t: t + "# changed after the manifest\n"),
         "does not match", refresh=False)
    case("manifest-missing-file", lambda d: edit(d, "MANIFEST.sha256", lambda t: "\n".join(t.splitlines()[1:]) + "\n"),
         "does not list", refresh=False)

    # the marker gate over a stage-play-shaped tree: a for-play tree holding the marker is rejected
    t = os.path.join(scratch, "stage-play-shape")
    if os.path.exists(t):
        shutil.rmtree(t)
    os.makedirs(os.path.join(t, "civ4ml", "modules"))
    with open(os.path.join(t, "civ4ml", "modules", "minimap.dll"), "wb") as f:
        f.write(b"MZ clean module")
    rc, out = run(NOAUTO, t)
    check(rc == 0, "check-no-automation accepts a clean for-play-shaped tree (exit %d)" % rc)
    with open(os.path.join(t, "civ4ml", "modules", "automation.dll"), "wb") as f:
        f.write(b"MZ" + MARKER)
    rc, out = run(NOAUTO, t)
    check(rc == 1, "check-no-automation rejects the marker inside a for-play-shaped tree (exit %d)" % rc)
    rc, out = run(NOAUTO, real)
    check(rc == 1, "check-no-automation rejects the developer stage itself, as it must in a default tree (exit %d)" % rc)


def noexit_cases(scratch):
    base = os.path.join(scratch, "noexit")
    if os.path.exists(base):
        shutil.rmtree(base)
    os.makedirs(base)

    def src(name, text):
        d = os.path.join(base, name)
        os.makedirs(d)
        with open(os.path.join(d, "m.cpp"), "w") as f:
            f.write(text)
        return d

    rc, out = run(NOEXIT, os.path.join(REPO, "modules", "automation"))
    check(rc == 0, "the real module has no exit path (exit %d)" % rc)
    rc, out = run(NOEXIT, src("clean", "int f() { return 0; }\nint exit_code = 1; void shutdown_now(); void SetDone(bool);\n"))
    check(rc == 0, "clean source, longer names that contain a forbidden word, and SetDone pass (exit %d)" % rc)
    rc, out = run(NOEXIT, src("comments", "// never call exit or os._exit or ExitProcess\n/* abort()\n   raise */\nint f();\n"))
    check(rc == 0, "a mention in a comment passes (exit %d)" % rc)
    bad = {
        "exit": "void f() { exit(0); }\n",
        "_exit": "void f() { _exit(0); }\n",
        "_Exit": "void f() { _Exit(0); }\n",
        "abort": "void f() { abort(); }\n",
        "quick_exit": "void f() { quick_exit(1); }\n",
        "terminate": "void f() { std::terminate(); }\n",
        "raise": "void f() { raise(15); }\n",
        "kill": "void f() { kill(1, 9); }\n",
        "ExitProcess": "void f() { ExitProcess(0); }\n",
        "TerminateProcess": "void f() { TerminateProcess(h, 0); }\n",
        "ExitThread": "void f() { ExitThread(0); }\n",
        "PostQuitMessage": "void f() { PostQuitMessage(0); }\n",
        "py-sys-exit": 'const char* kModule = "sys"; const char* kFunction = "exit";\n',
        "py-os-exit": 'const char* kFunction = "_exit";\n',
        "dotted": 'const char* k = "sys.exit";\n',
        "RtlExitUserProcess": "void f() { RtlExitUserProcess(0); }\n",
        "RtlExitUserThread": "void f() { RtlExitUserThread(0); }\n",
        "NtTerminateProcess": "void f() { NtTerminateProcess(h, 0); }\n",
        "NtTerminateThread": "void f() { NtTerminateThread(h, 0); }\n",
        "TerminateJobObject": "void f() { TerminateJobObject(h, 0); }\n",
        "RaiseException": "void f() { RaiseException(1, 0, 0, 0); }\n",
        "DebugBreak": "void f() { DebugBreak(); }\n",
        "builtin-trap": "void f() { __builtin_trap(); }\n",
        "ExitWindowsEx": "void f() { ExitWindowsEx(0, 0); }\n",
        "GenerateConsoleCtrlEvent": "void f() { GenerateConsoleCtrlEvent(0, 0); }\n",
        "PostMessageW": "void f() { PostMessageW(h, 0x12, 0, 0); }\n",
        "DestroyWindow": "void f() { DestroyWindow(h); }\n",
        "thread-exit-string": 'const char* kM = "thread"; const char* kF = "exit";\n',
        "interrupt_main": 'const char* kF = "interrupt_main";\n',
        "asm": 'void f() { asm volatile("int $0x2c"); }\n',
        "__asm__": 'void f() { __asm__("ud2"); }\n',
        "syscall": "void f() { syscall(60); }\n",
        "GetProcAddress": "void f() { GetProcAddress(h, n); }\n",
        "GetModuleHandleW": "void f() { GetModuleHandleW(0); }\n",
        "GetModuleHandleExA": "void f() { GetModuleHandleExA(0, 0, &h); }\n",
        "LoadLibraryW": "void f() { LoadLibraryW(n); }\n",
        "LoadLibraryExA": "void f() { LoadLibraryExA(n, 0, 0); }\n",
        "LdrGetProcedureAddress": "void f() { LdrGetProcedureAddress(h, 0, 0, &p); }\n",
        "NtCurrentTeb": "void f() { void* t = NtCurrentTeb(); }\n",
        "__readfsdword": "void f() { auto p = __readfsdword(0x30); }\n",
        "__readgsqword": "void f() { auto p = __readgsqword(0x60); }\n",
        "split-name-string": 'const char* k = "GetProcAddress";\n',
        "after-comment": "int a; /* ok */ void f() { exit(1); } // tail\n",
        "multi-line": "/* a\n b */\nvoid f() {\n    abort();\n}\n",
    }
    for name, text in bad.items():
        rc, out = run(NOEXIT, src("bad-" + name, text))
        check(rc == 1, "%s is rejected (exit %d)" % (name, rc))
    rc, out = run(NOEXIT, src("bad-line", "int a;\n\nvoid f() { exit(1); }\n"))
    check(rc == 1 and "m.cpp:3:" in out, "the line number is reported (%s)" % out.strip()[:80])
    empty = os.path.join(base, "empty")
    os.makedirs(empty)
    rc, out = run(NOEXIT, empty)
    check(rc == 2, "a directory with no source is exit 2, not a pass (exit %d)" % rc)
    rc, out = run(NOEXIT, os.path.join(base, "absent"))
    check(rc == 2, "an unreadable path is exit 2 (exit %d)" % rc)


def main(argv):
    if len(argv) != 4:
        print("usage: test_automation_gates.py SCRATCH REAL_STAGE DESCRIBE_FILE VERSION_FILE", file=sys.stderr)
        return 2
    scratch, real, describe, version = (os.path.abspath(a) for a in argv)
    global VERSION
    VERSION = read_version(version)
    os.makedirs(scratch, exist_ok=True)
    noexit_cases(scratch)
    package_cases(scratch, real, describe, version)
    print("%d failure(s)" % failures)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

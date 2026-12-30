#!/usr/bin/env python3
"""tests/tools/test_fresh_build.py

Purpose: every stage goal builds its DLLs a second time from nothing (tools/fresh-build.sh), over real builds in a scratch copy of the
         tree: a source file that changed but carries an old time leaves `make build` content with the old DLL, and `make stage-play`,
         `stage-test` and `stage-automation` must each refuse to stage it; with the build's objects removed they stage it.
Authors: Matt Modene (@mattmodene)

Usage: test_fresh_build.py BUILD-DIRECTORY LOADER_SRC
"""

import glob
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if len(sys.argv) != 3:
    sys.exit("usage: test_fresh_build.py BUILD-DIRECTORY LOADER_SRC")
BUILD, LOADER = (os.path.abspath(a) for a in sys.argv[1:])
# a log literal of a source each stage's DLL is built from, and the text it is changed to
PLAY = ("modules/minimap/module.cpp", '"map-rows refused"', '"map-rows REFUSED"')
AUTOMATION = ("modules/automation/module.cpp", '"tick-register-refused"', '"tick-register-REFUSED"')
STAGES = (("stage-play", (), PLAY, "minimap.dll", "build"), ("stage-test", (), PLAY, "minimap.dll", "build/test"),
          ("stage-automation", (), AUTOMATION, "automation/automation.dll", "build"))
failures = 0


def report(ok, name, detail=""):
    global failures
    failures += 0 if ok else 1
    print("%s  %s%s" % ("ok  " if ok else "FAIL", name, "" if ok else ": " + detail))


def main():
    base = os.path.join(BUILD, "test-tmp")
    os.makedirs(base, exist_ok=True)
    tree = tempfile.mkdtemp(prefix="fresh.", dir=base)

    def path(name):
        return os.path.join(tree, name)

    def read(name):
        with open(path(name), "rb") as fh:
            return fh.read()

    def write(name, data, when=None):
        with open(path(name), "wb") as fh:
            fh.write(data)
        if when is not None:
            os.utime(path(name), (when, when))

    def make(*args):
        dropped = ("MAKEFLAGS", "MFLAGS", "MAKELEVEL", "MAKEOVERRIDES", "CXX", "CC", "AR")
        env = {k: v for k, v in os.environ.items() if k not in dropped}
        p = subprocess.run(["make", "--no-print-directory", "LOADER_SRC=" + LOADER, *args], cwd=tree, env=env,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        return p.returncode, p.stdout

    try:
        for name in ("adapters", "lib", "mk", "modules", "signatures", "tests", "tools", "vendor"):
            shutil.copytree(os.path.join(ROOT, name), path(name))
        for name in ("ENGINE_FIXES_VERSION", "Makefile"):
            shutil.copy(os.path.join(ROOT, name), tree)
        os.symlink(os.path.join(ROOT, ".toolchain"), path(".toolchain"))

        # another run's folder, under the name one shared folder had: no goal may empty it
        os.makedirs(path("build/fresh"))
        write("build/fresh/other-run", b"in use")

        for goal, args, (source, old, new), name, build in STAGES:
            dll, out = build + "/" + name, "OUT=" + path("stage/" + goal)
            text = read(source)
            assert old.encode() in text, "%s does not hold %s" % (source, old)
            rc, said = make(goal, out, *args)
            report(rc == 0, "%s: stages a build of the source" % goal, said[-2000:])
            built = read(dll)

            # The changed file keeps a time before the objects': make sees nothing to do.
            write(source, text.replace(old.encode(), new.encode()), when=1)
            shutil.rmtree(path("stage/" + goal), ignore_errors=True)
            rc, said = make(goal, out, *args)
            report(rc != 0 and "is not what the source builds" in said and not os.path.exists(path("stage/" + goal)) and read(dll) == built,
                   "%s: a DLL older than its source is not staged" % goal, "exit %d\n%s" % (rc, said[-2000:]))
            for folder in ("obj", "lib", "gen", "automation"):
                shutil.rmtree(path(build + "/" + folder), ignore_errors=True)
            rc, said = make(goal, out, *args)
            report(rc == 0 and read(dll) != built, "%s: and is staged once rebuilt as the message says" % goal, said[-2000:])
            write(source, text)

        # A BUILD= override: tools/stage.sh stages build/ by name, so what that goal built and compared is not what it would stage.
        for goal, args in [(s[0], s[1]) for s in STAGES] + [("release", ("RELEASE_OUT=" + path("stage/release"), "ALLOW_DIRTY=1"))]:
            out = path("stage/override-" + goal)
            rc, said = make(goal, "OUT=" + out, "BUILD=build/other", *args)
            report(rc != 0 and "BUILD=build/other" in said and "refused" in said and not os.path.exists(out)
                   and not os.path.exists(path("build/other")), "%s: refused under a BUILD= override, before anything is built" % goal,
                   "exit %d\n%s" % (rc, said[-1500:]))
        report(os.path.exists(path("build/fresh/other-run")), "a goal writes to a fresh folder of its own", "build/fresh was removed")
        left = [p for pattern in ("build/fresh.*", "build/test/fresh.*", "build/automation/fresh.*") for p in glob.glob(path(pattern))]
        report(not left, "no fresh build is left behind", repr(left))
    finally:
        shutil.rmtree(tree, ignore_errors=True)
    print("%d failure(s)" % failures)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())

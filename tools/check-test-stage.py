#!/usr/bin/env python3
# tools/check-test-stage.py
#
# Purpose: `make check-test-stage` (CEF-006 items 3 and 5): the check of the test stage `make stage-test` writes (stage/test by default). It fails
#          (exit 1, one line per fault) unless:
#            1. `stage.ini` holds exactly [stage] with format 1, kind `test`, producer `civ4-engine-fixes` and a `producer_version` equal to
#               the repository's version source (ENGINE_FIXES_VERSION, tools/stagelib.py);
#            2. the file set is exactly what the test manifest (tools/stage-manifest-test.txt) stages, plus the marker and `MANIFEST.sha256`:
#               each test module's DLL and sidecar in civ4ml/modules/, the default configuration at civ4ml/civ4ml.ini, no loader file, no
#               second module, no other tree; and `MANIFEST.sha256` matches the files;
#            3. every DLL holds the test build's oracle marker (tools/check-no-oracle.py --require), so a stage that claims to be a test stage
#               but holds a release DLL fails, and none holds the automation marker (tools/check-no-automation.py);
#            4. every staged sidecar agrees with its source and the module's descriptor (vendor/loader/tools/check-sidecars.py --stage, the kit's);
#            5. the loader's own stage checker (--stage-check, the loader's tools/civml-stage-check.cpp) accepts the stage under the test mask and refuses it
#               under the for-play mask and the developer mask as `wrong-kind` (HOST-007 item 10: only a test profile reads a test stage).
#          Usage: check-test-stage.py STAGE --stage-check BIN --describe-dir DIR --manifest FILE
#          Exit 0 ok, 1 a fault, 2 bad usage or an unreadable input.
# Authors: Matt Modene (@mattmodene)

import argparse
import os
import subprocess
import sys

TOOLS = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, TOOLS)   # python3 -I puts no script directory on sys.path
from release import manifest_faults, stage_ini_faults, stage_tree, Usage  # noqa: E402
from stagelib import ORACLE_MARKER, MARKER, SEMVER, oracle_hits, marker_encodings, read_version  # noqa: E402,F401

ROOT = os.path.dirname(TOOLS)


def run(*cmd):
    p = subprocess.run(list(cmd), capture_output=True, text=True, check=False)
    return p.returncode, p.stdout + p.stderr


def manifest_names(path):
    """The module names of the test manifest's `file build/test/<name>.dll civ4ml/modules/<name>.dll` lines."""
    names = []
    with open(path, "r", encoding="ascii") as f:
        for raw in f:
            parts = raw.split()
            if len(parts) == 3 and parts[0] == "file" and parts[2].startswith("civ4ml/modules/") and parts[2].endswith(".dll"):
                names.append(parts[2][len("civ4ml/modules/"):-len(".dll")])
    return names


def faults_of(stage, stage_check, describe_dir, manifest, root=ROOT):
    links = [os.path.relpath(os.path.join(r, n), stage).replace(os.sep, "/") for r, ds, ns in os.walk(stage) for n in ns + ds if os.path.islink(os.path.join(r, n))]
    if links:   # a link is never in a stage (HOST-007 item 6); reported as a fault, not as an unreadable input
        return ["test stage: holds a link: %s" % ", ".join(sorted(links))]
    files = stage_tree(stage)
    version = read_version()
    faults = stage_ini_faults(files, "test", version, "test stage")
    faults += ["test stage: " + f for f in manifest_faults(files)]
    names = manifest_names(manifest)
    if not names:
        faults.append("the test manifest %s stages no module" % manifest)
    want = {"stage.ini", "MANIFEST.sha256", "civ4ml/civ4ml.ini"}
    for n in names:
        want |= {"civ4ml/modules/%s.dll" % n, "civ4ml/modules/%s.module.ini" % n}
    for extra in sorted(set(files) - want):
        faults.append("test stage: %s is not part of the test stage (loader files, a second module and other trees are never in it)" % extra)
    for lost in sorted(want - set(files)):
        faults.append("test stage: %s is missing" % lost)
    for name in sorted(files):
        if name.lower().endswith(".dll"):
            hits = {n for n, _enc in oracle_hits(files[name])}
            if ORACLE_MARKER not in hits:
                faults.append("test stage: %s does not hold the oracle marker %s: it is not a test build" % (name, ORACLE_MARKER))
            if marker_encodings(files[name]):
                faults.append("test stage: %s holds the automation marker (the automation module is never in a test stage)" % name)
    rc, text = run(sys.executable, "-I", "-B", os.path.join(root, "vendor", "loader", "tools", "check-sidecars.py"), "--manifest", manifest, "--describe-dir", describe_dir,
                   "--root", root, "--stage", stage)
    if rc != 0:
        faults += ["sidecar check: " + line for line in text.splitlines() if line.strip()] or ["sidecar check failed (exit %d)" % rc]
    rc, text = run(stage_check, "--accept", "test", stage)
    if rc != 0:
        faults.append("the loader's stage checker refuses the stage under the test mask: " + text.strip())
    for mask in ("for-play", "developer"):
        rc, text = run(stage_check, "--accept", mask, stage)
        if rc != 1 or "wrong-kind" not in text:
            faults.append("the loader's stage checker must refuse a test stage under the %s mask as wrong-kind (exit %d: %s)" % (mask, rc, text.strip()))
    return faults


def main(argv):
    ap = argparse.ArgumentParser(prog="check-test-stage.py", add_help=False)
    ap.add_argument("stage")
    ap.add_argument("--stage-check", required=True)
    ap.add_argument("--describe-dir", required=True)
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--root", default=ROOT)
    try:
        a = ap.parse_args(argv)
        faults = faults_of(a.stage, a.stage_check, a.describe_dir, a.manifest, a.root)
    except SystemExit:
        print("check-test-stage: bad usage", file=sys.stderr)
        return 2
    except (Usage, ValueError, OSError) as e:
        print("check-test-stage: %s" % e, file=sys.stderr)
        return 2
    if faults:
        for f in faults:
            print("check-test-stage: " + f)
        return 1
    print("check-test-stage: %s is a kind=test stage: the oracle marker in every DLL, the sidecars agree with the descriptors, accepted under the test "
          "mask and refused under the for-play and developer masks" % a.stage)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

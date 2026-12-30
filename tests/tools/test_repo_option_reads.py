#!/usr/bin/env python3
# tests/tools/test_repo_option_reads.py
#
# Purpose: `make selftest-option-reads-repo` (CEF-004 part A item 5, "Options against the module's reads"): what only this repository can
#          prove of the option-reads check. The check and its recorder are the loader's kit files (vendor/loader/tools/check-option-reads.py
#          and vendor/loader/tools/option-reads.cpp; the kit's own test, vendor/loader/tests/tools/test_check_option_reads.py over fake
#          recorders, proves the tool and is run by `make selftest-option-reads`). This test runs the vendored check with the REAL recorders
#          `make check-option-reads` built (each module's for-play sources and the loader's module host, compiled in place) over scratch
#          copies of the REAL sidecars and the for-play manifest, and requires each planted fault to fail (exit 1, naming the module and the
#          key) with the unmodified copy passing (exit 0):
#            - an undeclared key read: the minimap's `[option.divider]` removed, so the key the module reads in init is undeclared;
#            - a declared option never read: an option added to the minimap's sidecar, and one added to an adapter's (whose run reads
#              nothing, so a zero-option adapter that gained a declaration is caught as well);
#            - a grammar case missing: a case list with no malformed value of the minimap's `allow-unconfirmed-build`;
#            - the test sidecar (modules/minimap/test/minimap.module.ini, which adds the test-only `probe-scan`) checked against the
#              for-play run: `probe-scan` is declared and never read, which is why the check runs on the for-play configuration and the
#              test build is excluded (CEF-004 item 1: the option is read only by a test build and is not declared for play).
#          The clean run also states what it proves of each module: the minimap reads exactly `divider` and
#          `allow-unconfirmed-build`, and each latitude adapter's module_init ran and asked for no key, against no declared option.
#          Usage: test_repo_option_reads.py SCRATCH_DIR BIN_DIR   (BIN_DIR holds the real option-reads-<stem> recorders)
# Authors: Matt Modene (@mattmodene)

import importlib.util
import json
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
CHECK = os.path.join(REPO, "vendor", "loader", "tools", "check-option-reads.py")   # the kit's tool, vendored (CML-005 item 8d)
MANIFEST = "tools/stage-manifest.txt"
MINIMAP = "modules/minimap/minimap.module.ini"
C2C = "adapters/c2c/latitude/c2c-latitude.module.ini"
RESULTS = []


def read(p):
    with open(p, "r", encoding="latin-1") as f:
        return f.read()


def write(p, text):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="latin-1", newline="") as f:
        f.write(text)


def fresh(scratch, name):
    """A scratch root with the for-play manifest and a copy of every sidecar it names."""
    root = os.path.join(scratch, name)
    shutil.rmtree(root, ignore_errors=True)
    man = read(os.path.join(REPO, MANIFEST))
    write(os.path.join(root, MANIFEST), man)
    for line in man.splitlines():
        parts = line.split()
        if len(parts) == 3 and parts[0] == "sidecar":
            write(os.path.join(root, parts[1]), read(os.path.join(REPO, parts[1])))
    return root


def run(root, bin_dir, *extra):
    p = subprocess.run([sys.executable, "-I", "-B", CHECK, "--manifest", os.path.join(root, MANIFEST), "--bin-dir", bin_dir,
                        "--root", root, "--work", os.path.join(root, "work")] + list(extra), capture_output=True, text=True)
    return p.returncode, p.stdout + p.stderr


def expect(label, rc, out, want_rc, needles):
    ok = rc == want_rc and all(n in out for n in needles)
    RESULTS.append((label, ok))
    if not ok:
        print("FAIL %s: exit %d (want %d), wanted %r in:\n%s" % (label, rc, want_rc, needles, out))


def main(argv):
    if len(argv) != 2:
        print("usage: test_repo_option_reads.py SCRATCH_DIR BIN_DIR", file=sys.stderr)
        return 2
    scratch, bin_dir = argv

    root = fresh(scratch, "clean")
    rc, out = run(root, bin_dir)
    expect("the real sidecars pass against the for-play runs", rc, out, 0, [
        "minimap: ", "allow-unconfirmed-build, divider read, 2 option(s) declared",
        "c2c-latitude: 2 run(s), no key read, 0 option(s) declared",
        "bts-latitude: 2 run(s), no key read, 0 option(s) declared"])

    root = fresh(scratch, "undeclared")
    text = read(os.path.join(root, MINIMAP))
    head, rest = text.split("[option.divider]", 1)
    write(os.path.join(root, MINIMAP), head + rest[rest.index("[option."):])
    rc, out = run(root, bin_dir)
    expect("the minimap's divider without its declaration is an undeclared read", rc, out, 1,
           ["minimap: undeclared-read: the module asks option_get for 'divider'"])

    root = fresh(scratch, "never-minimap")
    write(os.path.join(root, MINIMAP), read(os.path.join(root, MINIMAP)) +
          "\n[option.never-read]\ntype=bool\ndefault=false\ntitle=Never read\nexposure=hidden\n")
    rc, out = run(root, bin_dir)
    expect("an option declared in the minimap's sidecar and never read fails", rc, out, 1,
           ["minimap: never-read: [option.never-read] is declared and no run read it"])

    root = fresh(scratch, "never-adapter")
    write(os.path.join(root, C2C), read(os.path.join(root, C2C)) +
          "\n[option.rows]\ntype=int\ndefault=0\nmin=0\nmax=9\ntitle=Rows\nexposure=advanced\n")
    rc, out = run(root, bin_dir)
    expect("an option declared in an adapter's sidecar, whose run reads nothing, fails", rc, out, 1,
           ["c2c-latitude: never-read: [option.rows] is declared and no run read it"])

    root = fresh(scratch, "missing-case")
    spec = importlib.util.spec_from_file_location("kit_check_option_reads", CHECK)
    chk = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(chk)
    cases_path = os.path.join(root, "cases.jsonl")
    subprocess.run([sys.executable, "-I", "-B", CHECK, "--manifest", os.path.join(root, MANIFEST), "--bin-dir", bin_dir, "--root", root,
                    "--write-cases", cases_path], check=True)
    model, _ = chk.sidecars.read_sidecar(read(os.path.join(root, MINIMAP)), "minimap")
    opt = model["options"]["allow-unconfirmed-build"]
    kept = []
    for line in read(cases_path).splitlines():
        c = json.loads(line)
        cfg = c["config"] or {}
        if c["module"] == "minimap" and "allow-unconfirmed-build" in cfg and chk.classify(opt, cfg["allow-unconfirmed-build"]) == "malformed":
            continue
        kept.append(line)
    write(cases_path, "\n".join(kept) + "\n")
    rc, out = run(root, bin_dir, "--cases", cases_path)
    expect("a case list with no malformed value of allow-unconfirmed-build fails", rc, out, 1,
           ["minimap: grammar-case-missing: option allow-unconfirmed-build: no run read a value of class malformed"])

    root = fresh(scratch, "test-sidecar")
    man = read(os.path.join(root, MANIFEST)).replace(MINIMAP, "modules/minimap/test/minimap.module.ini")
    write(os.path.join(root, MANIFEST), man)
    write(os.path.join(root, "modules/minimap/test/minimap.module.ini"), read(os.path.join(REPO, "modules/minimap/test/minimap.module.ini")))
    rc, out = run(root, bin_dir)
    expect("the test sidecar against the for-play run: probe-scan is declared and never read (the test build is excluded)", rc, out, 1,
           ["minimap: never-read: [option.probe-scan] is declared and no run read it"])

    bad = [label for label, ok in RESULTS if not ok]
    print("test_repo_option_reads: %d case(s), %d failed%s" % (len(RESULTS), len(bad), "".join("\n  FAILED: " + b for b in bad)))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

#!/usr/bin/env python3
# tests/tools/test_release.py
#
# Purpose: the negative and positive controls of the release (CEF-005 items 5, 6 and 30): tools/release.py builds the two archives
#          from one version source and cross-checks them, and tools/check-no-automation.py reads an archive member by member.
#          The inputs are the module's REAL developer stage (the one `make selftest-automation-package` wrote from the built DLL)
#          and a synthetic for-play stage (a real one needs the whole build; the controls here are about the archives). Each case copies them into a scratch directory, plants one fault, refreshes the manifest so that only that
#          fault is wrong, and requires release.py to fail naming it and to leave no archive; the clean pair must pass, give
#          the same archive bytes twice and a `sha256sum -c` file that verifies. Everything is written under SCRATCH.
#          Usage: test_release.py SCRATCH REAL_DEV_STAGE VERSION_FILE
# Authors: Matt Modene (@mattmodene)

import hashlib
import io
import os
import shutil
import subprocess
import sys
import zipfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "tools"))
from stagelib import MARKER, ORACLE_MARKER, ORACLE_NEEDLES, SEMVER, read_version  # noqa: E402

RELEASE = os.path.join(REPO, "tools", "release.py")
NOAUTO = os.path.join(REPO, "tools", "check-no-automation.py")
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


def remanifest(d):
    lines = []
    for root, _dirs, names in os.walk(d):
        for n in names:
            rel = os.path.relpath(os.path.join(root, n), d).replace(os.sep, "/")
            if rel != "MANIFEST.sha256":
                with open(os.path.join(d, rel), "rb") as f:
                    lines.append("%s  ./%s\n" % (hashlib.sha256(f.read()).hexdigest(), rel))
    with open(os.path.join(d, "MANIFEST.sha256"), "w") as f:
        f.write("".join(sorted(lines, key=lambda s: s.split("  ", 1)[1])))


def put(d, rel, data):
    full = os.path.join(d, rel)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "wb" if isinstance(data, bytes) else "w") as f:
        f.write(data)


def edit(d, rel, fn):
    with open(os.path.join(d, rel)) as f:
        text = f.read()
    put(d, rel, fn(text))


def write_bundle_stage(d, version):
    """A synthetic for-play stage in the HOST-007 item 9 form: one clean module, the default configuration, the marker file."""
    put(d, "civ4ml/modules/minimap.dll", b"MZ clean module")
    put(d, "civ4ml/civ4ml.ini", "[minimap]\nenabled=true\n")
    put(d, "stage.ini", "[stage]\nformat=1\nkind=for-play\nproducer=civ4-engine-fixes\nproducer_version=%s\n" % version)
    remanifest(d)


def main(argv):
    if len(argv) != 3:
        print("usage: test_release.py SCRATCH REAL_DEV_STAGE VERSION_FILE", file=sys.stderr)
        return 2
    scratch, real_dev, version_file = (os.path.abspath(a) for a in argv)
    version = read_version(version_file)
    if os.path.exists(scratch):
        shutil.rmtree(scratch)
    os.makedirs(scratch)
    files = {}
    for name, text in (("LICENSE", "licence text\n"), ("README.md", "readme\n"), ("README-DEV.md", "readme dev\n")):
        files[name] = os.path.join(scratch, name)
        put(scratch, name, text)
    n = [0]

    def attempt(mutate_bundle=None, mutate_dev=None, after_bundle=None, after_dev=None, version_path=version_file, out=None, expect=None, what=""):
        """Build the stages, apply the plants, run release.py; with EXPECT the run must exit 1 and print it, leave no archive."""
        n[0] += 1
        base = os.path.join(scratch, "case%02d" % n[0])
        bundle, dev = os.path.join(base, "bundle"), os.path.join(base, "dev")
        write_bundle_stage(bundle, version)
        shutil.copytree(real_dev, dev)
        if mutate_bundle:
            mutate_bundle(bundle)
            remanifest(bundle)
        if mutate_dev:
            mutate_dev(dev)
            remanifest(dev)
        if after_bundle:   # a change made after the manifest was written: the manifest is then wrong
            after_bundle(bundle)
        if after_dev:
            after_dev(dev)
        out = out or os.path.join(base, "out")
        rc, text = run(RELEASE, "--version-file", version_path, "--out", out, "--bundle-stage", bundle, "--dev-stage", dev,
                       "--license", files["LICENSE"], "--readme", files["README.md"], "--readme-dev", files["README-DEV.md"],
                       "--commit", "0" * 40)
        if expect is None:
            return rc, text, out
        left = [x for x in (os.listdir(out) if os.path.isdir(out) else []) if x.endswith(".zip")]
        check(rc == 1 and expect in text and not left, "%s: rejected naming %r, no archive left (exit %d, %d zip)" % (what, expect, rc, len(left)))
        return rc, text, out

    # the clean pair: passes, names both archives from the version source, publishes a verifying SHA-256, is reproducible
    rc, text, out = attempt()
    names = ["civ4-engine-fixes-%s.zip" % version, "civ4-engine-fixes-%s-dev-automation.zip" % version]
    check(rc == 0 and all(os.path.isfile(os.path.join(out, x)) for x in names), "the clean pair builds both archives, named from ENGINE_FIXES_VERSION (exit %d)" % rc)
    for x in names:
        with open(os.path.join(out, x), "rb") as f:
            digest = hashlib.sha256(f.read()).hexdigest()
        with open(os.path.join(out, x + ".sha256")) as f:
            check(f.read() == "%s  %s\n" % (digest, x), "%s.sha256 holds the archive's SHA-256 in sha256sum form" % x)
    check(open(os.path.join(out, "release-info.txt")).read() == "version=%s\ncommit=%s\ntree=clean\n" % (version, "0" * 40), "release-info.txt names version, commit, tree")
    with zipfile.ZipFile(os.path.join(out, names[1])) as z:
        dev_names = sorted(z.namelist())
    check(dev_names == sorted(["LICENSE", "README-DEV.md"] + ["stage/" + p for p in (
        "MANIFEST.sha256", "stage.ini", "civ4ml/civ4ml.ini", "civ4ml/modules/automation.dll", "civ4ml/modules/automation.module.ini")]),
        "the developer archive holds exactly the stage, README-DEV.md and the licence")
    rc2, _t, out2 = attempt()
    same = all(open(os.path.join(out, x), "rb").read() == open(os.path.join(out2, x), "rb").read() for x in names)
    check(rc2 == 0 and same, "the same inputs give the same archive bytes")
    rc3, text3, _o = attempt(out=out)
    check(rc3 == 2 and "overwrites nothing" in text3, "an output that exists is refused, nothing is overwritten (exit %d)" % rc3)
    rc, text = run(RELEASE, "--version-file", version_file, "--check-out", out)
    check(rc == 2 and "overwrites nothing" in text, "--check-out refuses an output directory that holds the first release's files (exit %d)" % rc)
    fresh = os.path.join(scratch, "check-out-fresh")
    rc, text = run(RELEASE, "--version-file", version_file, "--check-out", fresh)
    check(rc == 0 and not os.path.exists(fresh), "--check-out accepts a directory that does not exist and creates nothing (exit %d)" % rc)
    for leftover in (names[0] + ".sha256", "release-info.txt", names[1]):
        part = os.path.join(scratch, "check-out-part-" + leftover)
        put(part, leftover, "x")
        rc, text = run(RELEASE, "--version-file", version_file, "--check-out", part)
        check(rc == 2 and leftover in text, "--check-out refuses a directory that holds only %s (exit %d)" % (leftover, rc))
    rc, text, _o = attempt(out=part)
    check(rc == 2 and os.listdir(part) == [leftover], "a release into a directory holding only %s is refused and leaves it as it was" % leftover)

    # the SemVer grammar has no length limit (HOST-007 item 9 and PACK-001 item 15): a numeric part of any length, a long
    # pre-release or build string; no leading zero in a numeric part or a numeric pre-release identifier; no trailing newline slips in
    for good in ("1.2.3", "0.0.0", "1" + "0" * 20 + ".0.0", "0.1.0-" + "a" * 100, "0.1.0+" + "b" * 100, "1.0.0-0.3.7", "1.0.0-x.7.z.92", "1.0.0-01a"):
        check(SEMVER.match(good) is not None, "SemVer accepts %d bytes: %s" % (len(good), good[:30]))
    for bad in ("1.2", "01.2.3", "1.02.3", "1.2.03", "1.0.0-01", "1.0.0-", "1.0.0+", "1.0.0-a..b", "v1.0.0", "1.0.0\n", ""):
        check(SEMVER.match(bad) is None, "SemVer refuses %r" % bad)

    # the version source: one line, SemVer; a stage that disagrees with it is rejected
    bad_ver = os.path.join(scratch, "ENGINE_FIXES_VERSION-bad")
    for label, content in (("not-semver", "one\n"), ("two-lines", "0.1.0\n0.1.1\n"), ("no-newline", "0.1.0"), ("empty", "")):
        put(scratch, "ENGINE_FIXES_VERSION-bad", content)
        rc, text, _o = attempt(version_path=bad_ver)
        check(rc == 2 and "version" in text.lower(), "a version source that is %s is refused (exit %d)" % (label, rc))
    rc, text, _o = attempt(version_path=os.path.join(scratch, "ENGINE_FIXES_VERSION-absent"))
    check(rc == 2, "an absent version source is refused (exit %d)" % rc)
    put(scratch, "ENGINE_FIXES_VERSION-other", "9.8.7\n")
    attempt(version_path=os.path.join(scratch, "ENGINE_FIXES_VERSION-other"), expect="differs from the version source", what="stages built for another version than ENGINE_FIXES_VERSION")
    attempt(mutate_bundle=lambda d: edit(d, "stage.ini", lambda t: t.replace("producer_version=" + version, "producer_version=9.9.9")),
            expect="bundle stage: stage.ini producer_version", what="bundle stage with a producer_version that differs from ENGINE_FIXES_VERSION")
    attempt(mutate_dev=lambda d: edit(d, "stage.ini", lambda t: t.replace("producer_version=" + version, "producer_version=9.9.9")),
            expect="developer stage: stage.ini producer_version", what="developer stage with a producer_version that differs from ENGINE_FIXES_VERSION")

    # a stage whose manifest does not match its files is rejected before anything is archived
    attempt(after_bundle=lambda d: put(d, "civ4ml/civ4ml.ini", "[minimap]\nenabled=false\n"), expect="bundle stage: MANIFEST.sha256: the hash of civ4ml/civ4ml.ini does not match",
            what="a bundle stage changed after its manifest was written")
    attempt(after_dev=lambda d: put(d, "civ4ml/civ4ml.ini", "[automation]\nenabled=false\n"), expect="developer stage: MANIFEST.sha256: the hash of civ4ml/civ4ml.ini does not match",
            what="a developer stage changed after its manifest was written")
    attempt(after_bundle=lambda d: put(d, "civ4ml/extra.ini", "x"), expect="MANIFEST.sha256 does not list civ4ml/extra.ini", what="a bundle stage file the manifest does not list")

    # no release holds a test stage or the test build's oracle (CEF-006 item 5, the second layer): a kind=test stage or an oracle string in
    # the bundle and in the developer archive is rejected, each needle as ASCII and as UTF-16, nested archives included
    test_ini = "[stage]\nformat=1\nkind=test\nproducer=civ4-engine-fixes\nproducer_version=%s\n" % version
    attempt(mutate_bundle=lambda d: edit(d, "stage.ini", lambda t: t.replace("kind=for-play", "kind=test")),
            expect="a test stage is never part of a release", what="the bundle's stage marked kind=test")
    attempt(mutate_dev=lambda d: edit(d, "stage.ini", lambda t: t.replace("kind=developer", "kind=test")),
            expect="a test stage is never part of a release", what="the developer stage marked kind=test")

    def test_stage_in(d):
        put(d, "test/stage.ini", test_ini)
        put(d, "test/civ4ml/modules/minimap.dll", b"MZ clean module")
    attempt(mutate_bundle=test_stage_in, expect="holds a kind=test stage", what="a kind=test stage inside the bundle")
    attempt(mutate_dev=test_stage_in, expect="holds a kind=test stage", what="a kind=test stage inside the developer archive")
    def into_dll(d, extra):
        """Append EXTRA to the stage's one DLL (the bundle's synthetic module, or the developer stage's real automation DLL)."""
        rel = "civ4ml/modules/minimap.dll" if os.path.exists(os.path.join(d, "civ4ml/modules/minimap.dll")) else "civ4ml/modules/automation.dll"
        with open(os.path.join(d, rel), "rb") as f:
            data = f.read()
        put(d, rel, data + extra)
    for who, key in (("bundle", "mutate_bundle"), ("developer archive", "mutate_dev")):
        attempt(**{key: lambda d: into_dll(d, ORACLE_MARKER.encode("ascii"))},
                expect="holds the test build's oracle string", what="the oracle marker in a %s DLL (ASCII)" % who)
        attempt(**{key: lambda d: into_dll(d, ORACLE_MARKER.encode("utf-16-le"))},
                expect="holds the test build's oracle string", what="the oracle marker in a %s DLL (UTF-16)" % who)

        def nested_oracle(d):
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
                z.writestr("inner.bin", b"x" * 100 + ORACLE_MARKER.encode("ascii"))
            put(d, "civ4ml/payload.zip", buf.getvalue())
        attempt(**{key: nested_oracle}, expect="holds the test build's oracle string", what="the oracle marker inside a compressed archive nested in the %s" % who)
    for needle in ORACLE_NEEDLES[1:]:
        attempt(mutate_bundle=lambda d, n=needle: into_dll(d, n.encode("ascii")),
                expect="holds the test build's oracle string", what="the oracle string %r in a bundle DLL" % needle)
        attempt(mutate_dev=lambda d, n=needle: into_dll(d, n.encode("utf-16-le")),
                expect="holds the test build's oracle string", what="the oracle string %r in the developer archive's DLL (UTF-16)" % needle)

    # the bundle must not hold the module or its stage
    attempt(mutate_bundle=lambda d: put(d, "civ4ml/modules/minimap.dll", b"MZ" + MARKER.encode("ascii")),
            expect="holds the automation marker", what="the marker in a bundle DLL (ASCII)")
    attempt(mutate_bundle=lambda d: put(d, "civ4ml/modules/minimap.dll", b"MZ" + MARKER.encode("utf-16-le")),
            expect="holds the automation marker", what="the marker in a bundle DLL (UTF-16)")

    def nested_zip(d):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("inner.bin", b"x" * 100 + MARKER.encode("ascii"))
        put(d, "civ4ml/payload.zip", buf.getvalue())
    attempt(mutate_bundle=nested_zip, expect="holds the automation marker", what="the marker inside a compressed archive nested in the bundle")
    attempt(mutate_bundle=lambda d: put(d, "civ4ml/modules/automation.module.ini", "[module]\nname=automation\n"),
            expect="names an automation path", what="an automation path in the bundle")
    attempt(mutate_bundle=lambda d: put(d, "civ4ml/Automation/readme.txt", "x"), expect="names an automation path", what="an automation directory in the bundle (any case)")

    def dev_stage_in_bundle(d):
        put(d, "dev/stage.ini", "[stage]\nformat=1\nkind=developer\nproducer=civ4-engine-fixes\nproducer_version=%s\n" % version)
        put(d, "dev/MANIFEST.sha256", "")
    attempt(mutate_bundle=dev_stage_in_bundle, expect="holds the other archive's stage", what="the developer stage inside the bundle")
    attempt(mutate_bundle=lambda d: edit(d, "stage.ini", lambda t: t.replace("kind=for-play", "kind=developer")),
            expect="bundle stage: stage.ini kind must be for-play", what="the bundle's stage marked kind=developer")
    attempt(mutate_bundle=lambda d: os.remove(os.path.join(d, "stage.ini")), expect="stage.ini is missing", what="a bundle stage with no stage.ini")

    # the developer archive: exactly the module's one stage, kind=developer, one DLL, the marker, nothing of the bundle
    attempt(mutate_dev=lambda d: put(d, "civ4ml/modules/other.dll", b"MZ"), expect="exactly one DLL", what="a second DLL in the developer stage")

    def strip(d):
        full = os.path.join(d, "civ4ml/modules/automation.dll")
        with open(full, "rb") as f:
            data = f.read()
        put(d, "civ4ml/modules/automation.dll", data.replace(MARKER.encode("ascii"), b"X" * len(MARKER)))
    attempt(mutate_dev=strip, expect="exactly its one DLL must hold the automation marker", what="the marker stripped from the developer DLL")
    attempt(mutate_dev=lambda d: edit(d, "stage.ini", lambda t: t.replace("kind=developer", "kind=for-play")),
            expect="developer stage: stage.ini kind must be developer", what="the developer stage marked kind=for-play")

    def for_play_in_dev(d):
        put(d, "play/stage.ini", "[stage]\nformat=1\nkind=for-play\nproducer=civ4-engine-fixes\nproducer_version=%s\n" % version)
        put(d, "play/civ4ml/modules/minimap.dll", b"MZ clean module")
    attempt(mutate_dev=for_play_in_dev, expect="holds the other archive's stage", what="a for-play stage inside the developer archive")

    def second_dev_stage(d):
        put(d, "second/stage.ini", "[stage]\nformat=1\nkind=developer\nproducer=civ4-engine-fixes\nproducer_version=%s\n" % version)
    attempt(mutate_dev=second_dev_stage, expect="holds a second stage", what="a second developer stage in the developer archive")
    attempt(mutate_dev=lambda d: put(d, "d3d9.dll", b"MZ"), expect="exactly one DLL", what="a loader DLL in the developer stage")
    attempt(mutate_dev=lambda d: put(d, "tools/readme.txt", "x"), expect="exactly its five files", what="a stray file in the developer stage")

    # the marker gate over an archive: a bundle archive built clean passes, one holding the marker in any member fails
    clean_zip = os.path.join(out, names[0])
    rc, text = run(NOAUTO, clean_zip)
    check(rc == 0, "check-no-automation accepts the clean bundle archive, member by member (exit %d)" % rc)
    rc, text = run(NOAUTO, os.path.join(out, names[1]))
    check(rc == 1 and "automation.dll" in text, "check-no-automation rejects the developer archive itself, as it must in a default tree (exit %d)" % rc)
    planted = os.path.join(scratch, "planted-bundle.zip")
    with zipfile.ZipFile(planted, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("stage/civ4ml/modules/minimap.dll", b"MZ" + b"padding " * 50 + MARKER.encode("ascii"))
    rc, text = run(NOAUTO, planted)
    check(rc == 1 and "planted-bundle.zip!stage/civ4ml/modules/minimap.dll" in text, "check-no-automation rejects a bundle archive with the marker in a compressed member (exit %d)" % rc)
    broken = os.path.join(scratch, "broken.zip")
    put(scratch, "broken.zip", b"PK\x03\x04 not really a zip")
    rc, text = run(NOAUTO, broken)
    check(rc == 2, "check-no-automation refuses an archive it cannot read, never passing it as clean (exit %d)" % rc)

    # the read-back of a finished archive, called directly on hand-built archives (release.py itself writes only the two top-level
    # entries it should, so a stray one can only be planted here)
    import release
    for label, extra, top, kind, other in (("bundle", "evil.txt", release.BUNDLE_TOP, "for-play", "developer"),
                                           ("developer archive", "notes.txt", release.DEV_TOP, "developer", "for-play")):
        src = os.path.join(out, names[0 if label == "bundle" else 1])
        tampered = os.path.join(scratch, "tampered-%s.zip" % kind)
        with zipfile.ZipFile(src) as zin, zipfile.ZipFile(tampered, "w") as zout:
            for info in zin.infolist():
                zout.writestr(info, zin.read(info))
            zout.writestr(extra, b"unlisted")
        faults = release.archive_faults(label, tampered, top, kind, other)
        check(any("which is not part of it" in f and extra in f for f in faults), "a read-back of a %s with a stray top-level %s names it" % (label, extra))
        short = os.path.join(scratch, "short-%s.zip" % kind)
        with zipfile.ZipFile(src) as zin, zipfile.ZipFile(short, "w") as zout:
            for info in zin.infolist():
                if info.filename != "LICENSE":
                    zout.writestr(info, zin.read(info))
        faults = release.archive_faults(label, short, top, kind, other)
        check(any("lacks LICENSE" in f for f in faults), "a read-back of a %s with no LICENSE names it" % label)
        faults = release.archive_faults(label, src, top, kind, other)
        check(faults == [], "a read-back of the untouched %s has no fault (%s)" % (label, faults))

    # a failure while writing leaves none of what this run wrote, and never touches a file that was there before
    base = os.path.join(scratch, "fail-late")
    bundle, dev = os.path.join(base, "bundle"), os.path.join(base, "dev")
    write_bundle_stage(bundle, version)
    shutil.copytree(real_dev, dev)
    late_out = os.path.join(base, "out")
    put(late_out, "unrelated.txt", "keep")
    real_sha_line = release.sha_line
    def broken_sha_line(path):
        raise OSError("disk full (planted)")
    release.sha_line = broken_sha_line
    try:
        rc = release.main(["--version-file", version_file, "--out", late_out, "--bundle-stage", bundle, "--dev-stage", dev,
                           "--license", files["LICENSE"], "--readme", files["README.md"], "--readme-dev", files["README-DEV.md"], "--commit", "0" * 40])
    finally:
        release.sha_line = real_sha_line
    check(rc == 2 and sorted(os.listdir(late_out)) == ["unrelated.txt"], "a write failure after both archives exist removes them and nothing else (exit %d, %s)" % (rc, sorted(os.listdir(late_out))))

    print("%d failure(s)" % failures)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

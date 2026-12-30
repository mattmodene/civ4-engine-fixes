#!/usr/bin/env python3
# tools/release.py
#
# Purpose: `make release` (CEF-005 items 5, 6 and 30): build the two archives of a release from one version source and one
#          commit, then read them back and fail unless neither holds the other's stage. Nothing is published and nothing is
#          installed; the archives and their published SHA-256 files are written into a new output directory.
#            civ4-engine-fixes-<ver>.zip                the fixes bundle: the for-play stage (stage-play), LICENSE, README.md
#            civ4-engine-fixes-<ver>-dev-automation.zip the developer package: the developer stage, LICENSE, README-DEV.md
#            <archive>.sha256                           the published SHA-256 of each archive (`sha256sum -c` form)
#            release-info.txt                           version, commit and whether the tree was clean (not in any archive)
#          Each archive holds the stage under `stage/` with the licence notice and the readme beside it at the archive's root
#          (HOST-007 open question 4: the root of a stage holds install paths only, a notice travels beside the stage). Entries
#          are written in byte order with fixed timestamps and modes, so the same inputs give the same archive bytes.
#          The cross-checks (CEF-005 item 5, last bullet) read each finished archive: the bundle holds no developer stage, no
#          automation path and no automation marker (also nested and compressed); the developer archive holds exactly one stage,
#          of kind developer, with exactly one DLL, and no for-play stage. Neither archive holds a stage of kind test, or any of the test
#          build's oracle strings (tools/stagelib.py ORACLE_NEEDLES, nested archives included; CEF-006 item 5, second layer).
#          Plants for each: tests/tools/test_release.py.
#          The version is read from the ENGINE_FIXES_VERSION file (tools/stagelib.py), the one source, and each stage's `producer_version`
#          must equal it.
# Authors: Matt Modene (@mattmodene)
#
# Usage: release.py --out DIR --bundle-stage DIR --dev-stage DIR --license FILE --readme FILE --readme-dev FILE
#                   [--version-file FILE] [--commit ID] [--dirty]
#        release.py --print-version [--version-file FILE]
#        release.py --check-out DIR [--version-file FILE]   (exit 2 when DIR already holds a file this tool would write; creates nothing;
#                                                            `make release` runs it before building anything, so a second release into
#                                                            one RELEASE_OUT is refused at once and not after a full build)
# Exit codes: 0 built and cross-checked, 1 a check failed (every fault is printed, none of the archives is left behind), 2 usage
# error or an unreadable input or an output that would overwrite a file.

import argparse
import hashlib
import os
import re
import sys
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # python3 -I puts no script directory on sys.path
from stagelib import MARKER, VERSION_FILE, blobs, marker_encodings, oracle_hits, parse_ini, read_version  # noqa: E402

PRODUCER = "civ4-engine-fixes"
DEV_SUFFIX = "-dev-automation"
BUNDLE_TOP = {"stage", "LICENSE", "README.md"}
DEV_TOP = {"stage", "LICENSE", "README-DEV.md"}
DEV_FILES = {"stage.ini", "MANIFEST.sha256", "civ4ml/modules/automation.dll", "civ4ml/modules/automation.module.ini", "civ4ml/civ4ml.ini"}
ZIP_TIME = (1980, 1, 1, 0, 0, 0)


class Usage(Exception):
    pass


def stage_tree(path):
    """{relative path: bytes} of every file of a stage directory; a link or an unreadable file is a usage error."""
    if not os.path.isdir(path):
        raise Usage("%s is not a directory" % path)
    out = {}
    for root, dirs, names in os.walk(path):
        for n in names + dirs:
            if os.path.islink(os.path.join(root, n)):
                raise Usage("%s holds a link: %s" % (path, os.path.join(root, n)))
        for n in names:
            full = os.path.join(root, n)
            try:
                with open(full, "rb") as f:
                    out[os.path.relpath(full, path).replace(os.sep, "/")] = f.read()
            except OSError as e:
                raise Usage("cannot read %s: %s" % (full, e))
    return out


def read_file(path):
    try:
        with open(path, "rb") as f:
            return f.read()
    except OSError as e:
        raise Usage("cannot read %s: %s" % (path, e))


def manifest_faults(files):
    """Faults of a stage's MANIFEST.sha256 against its files (an unlisted file, a listed absent one, a wrong hash)."""
    try:
        text = files["MANIFEST.sha256"].decode("ascii")
    except (KeyError, UnicodeDecodeError):
        return ["MANIFEST.sha256 is missing or not text"]
    listed, faults = {}, []
    for line in text.splitlines():
        m = re.match(r"^([0-9a-f]{64})  (?:\./)?(.+)$", line)
        if not m:
            faults.append("MANIFEST.sha256: unreadable line %r" % line)
        elif m.group(2) in listed:
            faults.append("MANIFEST.sha256: %s listed twice" % m.group(2))
        else:
            listed[m.group(2)] = m.group(1)
    for rel in sorted(set(files) - {"MANIFEST.sha256"} - set(listed)):
        faults.append("MANIFEST.sha256 does not list %s" % rel)
    for rel, h in sorted(listed.items()):
        if rel not in files:
            faults.append("MANIFEST.sha256 lists %s, which is not in the stage" % rel)
        elif hashlib.sha256(files[rel]).hexdigest() != h:
            faults.append("MANIFEST.sha256: the hash of %s does not match" % rel)
    return faults


def stage_ini_faults(files, kind, version, where):
    """Faults of a stage's stage.ini: the [stage] section only, format 1, the given kind, this producer, this version."""
    try:
        sections, faults = parse_ini(files["stage.ini"].decode("ascii"))
    except (KeyError, UnicodeDecodeError):
        return ["%s: stage.ini is missing or not text" % where]
    faults = ["%s: stage.ini: %s" % (where, f) for f in faults]
    s = sections.get("stage", {})
    if set(sections) != {"stage"} or set(s) != {"format", "kind", "producer", "producer_version"}:
        faults.append("%s: stage.ini holds exactly [stage] with format, kind, producer and producer_version" % where)
    if s.get("format") != "1":
        faults.append("%s: stage.ini format must be 1" % where)
    if s.get("kind") != kind:
        faults.append("%s: stage.ini kind must be %s, it is %r" % (where, kind, s.get("kind")))
    if s.get("producer") != PRODUCER:
        faults.append("%s: stage.ini producer must be %s, it is %r" % (where, PRODUCER, s.get("producer")))
    if s.get("producer_version") != version:
        faults.append("%s: stage.ini producer_version %r differs from the version source %r" % (where, s.get("producer_version"), version))
    return faults


def input_faults(bundle, dev, version):
    """Faults of the two input stages before anything is archived."""
    faults = []
    for where, files in (("bundle stage", bundle), ("developer stage", dev)):
        if kind_of(files) == "test":
            faults.append("%s: stage.ini says kind=test: a test stage is never part of a release (CEF-006 item 5)" % where)
    faults += stage_ini_faults(bundle, "for-play", version, "bundle stage") + [f"bundle stage: {f}" for f in manifest_faults(bundle)]
    faults += stage_ini_faults(dev, "developer", version, "developer stage") + [f"developer stage: {f}" for f in manifest_faults(dev)]
    return faults


def write_zip(path, entries):
    """A zip of {archive name: bytes}, entries in byte order, timestamps and modes fixed. Never overwrites."""
    with zipfile.ZipFile(path, "x", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for name in sorted(entries):
            info = zipfile.ZipInfo(name, ZIP_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            info.create_system = 3
            z.writestr(info, entries[name])


def output_names(version):
    """The two archive names and every file one release writes, from the version."""
    names = ["civ4-engine-fixes-%s.zip" % version, "civ4-engine-fixes-%s%s.zip" % (version, DEV_SUFFIX)]
    return names, names + [n + ".sha256" for n in names] + ["release-info.txt"]


def refuse_existing(out, outputs):
    """Usage error naming the first output that already exists in OUT: a release overwrites nothing."""
    for n in outputs:
        if os.path.lexists(os.path.join(out, n)):
            raise Usage("refused: %s already exists in %s (this tool overwrites nothing; use a new output directory or remove it yourself)" % (n, out))


def read_archive(path):
    """{member name: bytes} of a zip archive, files only."""
    try:
        with zipfile.ZipFile(path) as z:
            return {i.filename: z.read(i) for i in z.infolist() if not i.is_dir()}
    except (OSError, zipfile.BadZipFile) as e:
        raise Usage("cannot read %s: %s" % (path, e))


def stages_in(members):
    """{stage dir prefix: its files} for every `stage.ini` member found anywhere in an archive (a stage is the directory that
    holds one). The expected stage is at `stage/`; any other is a second stage."""
    out = {}
    for name in members:
        if name == "stage.ini" or name.endswith("/stage.ini"):
            prefix = name[:-len("stage.ini")]
            out[prefix] = {n[len(prefix):]: b for n, b in members.items() if n.startswith(prefix)}
    return out


def kind_of(files):
    try:
        return parse_ini(files["stage.ini"].decode("ascii"))[0].get("stage", {}).get("kind")
    except (KeyError, UnicodeDecodeError):
        return None


def archive_faults(label, path, top_allowed, want_kind, other_kind):
    """The cross-checks of one finished archive. WANT_KIND is the kind of the one stage it must hold, OTHER_KIND the other
    archive's kind, which it must never hold."""
    members = read_archive(path)
    faults = []
    tops = {n.split("/", 1)[0] for n in members}
    for extra in sorted(tops - top_allowed):
        faults.append("%s holds %s, which is not part of it" % (label, extra))
    for lost in sorted(top_allowed - tops):
        faults.append("%s lacks %s" % (label, lost))
    stages = stages_in(members)
    for prefix, files in sorted(stages.items()):
        k = kind_of(files)
        if k == "test":
            faults.append("%s holds a kind=test stage (%s): a test stage is never part of a release (CEF-006 item 5)" % (label, prefix or "./"))
        elif k == other_kind:
            faults.append("%s holds the other archive's stage (%s, kind=%s)" % (label, prefix or "./", k))
        elif prefix != "stage/":
            faults.append("%s holds a second stage at %s (kind=%s)" % (label, prefix or "./", k))
    if "stage/" not in stages:
        faults.append("%s holds no stage at stage/" % label)
    elif kind_of(stages["stage/"]) != want_kind:
        faults.append("%s: its stage is kind=%s, not kind=%s" % (label, kind_of(stages["stage/"]), want_kind))
    for lab, data in blobs(path):
        if data is None:
            if want_kind == "developer":   # the bundle's own scan below reports an unreadable member; the developer archive had none
                faults.append("%s cannot be scanned: %s" % (label, lab))
            continue
        for needle, enc in oracle_hits(data):
            faults.append("%s holds the test build's oracle string %r (%s) in %s (CEF-006 item 5)" % (label, needle, enc, lab))
    dlls = sorted(n for n in members if n.lower().endswith(".dll"))
    marked = [n for n in dlls if marker_encodings(members[n])]
    if want_kind == "developer":
        if len(dlls) != 1:
            faults.append("%s must hold exactly one DLL, it holds %d (%s)" % (label, len(dlls), ", ".join(dlls) or "none"))
        if len(marked) != 1 or marked != dlls:
            faults.append("%s: exactly its one DLL must hold the automation marker, the DLLs holding it are %s" % (label, marked or "none"))
        if "stage/" in stages and set(stages["stage/"]) != DEV_FILES:
            faults.append("%s: the developer stage must hold exactly its five files" % label)
    else:
        for n in sorted(members):
            if "automation" in n.lower():
                faults.append("%s names an automation path: %s" % (label, n))
        for lab, data in blobs(path):
            if data is None:
                faults.append("%s cannot be scanned: %s" % (label, lab))
            else:
                for enc in marker_encodings(data):
                    faults.append("%s holds the automation marker %r (%s) in %s" % (label, MARKER, enc, lab))
    return faults


def sha_line(path):
    with open(path, "rb") as f:
        return "%s  %s\n" % (hashlib.sha256(f.read()).hexdigest(), os.path.basename(path))


def main(argv):
    ap = argparse.ArgumentParser(prog="release.py", add_help=True)
    ap.add_argument("--version-file", default=VERSION_FILE)
    ap.add_argument("--print-version", action="store_true")
    ap.add_argument("--check-out")
    ap.add_argument("--out")
    ap.add_argument("--bundle-stage")
    ap.add_argument("--dev-stage")
    ap.add_argument("--license")
    ap.add_argument("--readme")
    ap.add_argument("--readme-dev")
    ap.add_argument("--commit", default="unknown")
    ap.add_argument("--dirty", action="store_true")
    try:
        a = ap.parse_args(argv)
    except SystemExit as e:
        return 2 if e.code else 0
    try:
        version = read_version(a.version_file)
        if a.print_version:
            print(version)
            return 0
        if a.check_out:
            refuse_existing(a.check_out, output_names(version)[1])
            return 0
        need = [a.out, a.bundle_stage, a.dev_stage, a.license, a.readme, a.readme_dev]
        if not all(need):
            raise Usage("--out, --bundle-stage, --dev-stage, --license, --readme and --readme-dev are all required")
        bundle, dev = stage_tree(a.bundle_stage), stage_tree(a.dev_stage)
        licence, readme, readme_dev = read_file(a.license), read_file(a.readme), read_file(a.readme_dev)
        if not re.match(r"^[0-9a-f]{40}$|^unknown$", a.commit):
            raise Usage("--commit must be a 40-digit hex id")
        names, outputs = output_names(version)
        os.makedirs(a.out, exist_ok=True)
        refuse_existing(a.out, outputs)
    except (Usage, ValueError) as e:
        print("release: %s" % e, file=sys.stderr)
        return 2

    faults = input_faults(bundle, dev, version)
    if faults:
        for f in faults:
            print("release: " + f)
        return 1

    bundle_zip, dev_zip = (os.path.join(a.out, n) for n in names)
    written = []   # every file this run created, removed again on any failure (the output directory held none of them before)
    try:
        for path, entries in ((bundle_zip, {**{"stage/" + k: v for k, v in bundle.items()}, "LICENSE": licence, "README.md": readme}),
                              (dev_zip, {**{"stage/" + k: v for k, v in dev.items()}, "LICENSE": licence, "README-DEV.md": readme_dev})):
            written.append(path)
            write_zip(path, entries)
        faults = (archive_faults("the fixes bundle", bundle_zip, BUNDLE_TOP, "for-play", "developer")
                  + archive_faults("the developer archive", dev_zip, DEV_TOP, "developer", "for-play"))
        if faults:
            _discard(written)
            for f in faults:
                print("release: " + f)
            return 1
        for p in (bundle_zip, dev_zip):
            written.append(p + ".sha256")
            with open(p + ".sha256", "w") as f:
                f.write(sha_line(p))
        written.append(os.path.join(a.out, "release-info.txt"))
        with open(written[-1], "w") as f:
            f.write("version=%s\ncommit=%s\ntree=%s\n" % (version, a.commit, "dirty" if a.dirty else "clean"))
    except (OSError, Usage) as e:
        _discard(written)
        print("release: failed while writing %s: %s (nothing it wrote is left)" % (a.out, e), file=sys.stderr)
        return 2
    for p in (bundle_zip, dev_zip):
        print("release: " + sha_line(p).strip())
    print("release: both archives built from version %s at commit %s (%s tree) and cross-checked: neither holds the other's stage"
          % (version, a.commit, "dirty" if a.dirty else "clean"))
    return 0


def _discard(paths):
    """Remove the files this run wrote (only those; the refusal above guarantees none existed before)."""
    for p in paths:
        try:
            os.remove(p)
        except FileNotFoundError:
            pass


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

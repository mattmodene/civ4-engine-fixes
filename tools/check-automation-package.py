#!/usr/bin/env python3
# tools/check-automation-package.py
#
# Purpose: `make check-automation-package` (CEF-005 item 5): the check over the agent-automation module's developer stage,
#          the one stage `make stage-automation` writes (tools/stage-automation.sh). It fails (exit 1, one line per fault,
#          the first fault named first) unless:
#            1. stage.ini parses in the HOST-007 item 9 form and says `kind=developer`, `producer=civ4-engine-fixes`, and a
#               `producer_version` that is a SemVer string equal to the repository's version source (the ENGINE_FIXES_VERSION file);
#            2. the file set is exactly the module's DLL, its sidecar, the default-configuration input (civ4ml/civ4ml.ini),
#               stage.ini and MANIFEST.sha256: no loader file, no second module, no other tree;
#            3. there is exactly one DLL and it holds the marker (CIV4CEF-TEST-AUTOMATION);
#            4. the default configuration holds exactly the section [automation] with `enabled=true` and no other key (the
#               module has no options, owner decision 2026-12-08: the loader's `enabled` is the only switch);
#            5. the sidecar agrees with the module's descriptor, field for field (the lines `tools/automation-describe`
#               prints from the module's own sources), declares no option (no `[option.*]` section), and `abi_required` is
#               the ABI the module needs (1.3, the map watch);
#            6. MANIFEST.sha256 lists every other file once and every hash matches.
#          Usage: check-automation-package.py STAGE_DIR DESCRIBE_FILE VERSION_FILE
#          DESCRIBE_FILE holds the `key=value` output of tools/automation-describe. Exit 0 ok, 1 a fault, 2 bad usage or an
#          unreadable path. The loader's vendored `check-sidecars` (CEF-004 part A item 5, `make check-sidecars`) compares the sidecars of
#          the release and test modules; it does not read this module's, so this is that check's descriptor comparison for the automation
#          module's sidecar.
# Authors: Matt Modene (@mattmodene)

import hashlib
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # python3 -I puts no script directory on sys.path
from stagelib import MARKER as MARKER_TEXT, SEMVER, parse_ini, read_version  # noqa: E402

MARKER = MARKER_TEXT.encode("ascii")
DLL_REL = "civ4ml/modules/automation.dll"
SIDECAR_REL = "civ4ml/modules/automation.module.ini"
CONFIG_REL = "civ4ml/civ4ml.ini"
EXPECTED_FILES = {"stage.ini", "MANIFEST.sha256", DLL_REL, SIDECAR_REL, CONFIG_REL}
ABI_NEEDED = "1.3"


def read(path):
    with open(path, "rb") as f:
        return f.read()


def main(argv):
    if len(argv) != 3:
        print("usage: check-automation-package.py STAGE_DIR DESCRIBE_FILE VERSION_FILE", file=sys.stderr)
        return 2
    stage, describe_path, version_path = argv
    try:
        version = read_version(version_path)
    except ValueError as e:
        print("check-automation-package: %s" % e, file=sys.stderr)
        return 2
    if not os.path.isdir(stage):
        print("check-automation-package: cannot read %s: not a directory" % stage, file=sys.stderr)
        return 2
    try:
        desc_text = read(describe_path).decode("ascii")
    except (OSError, UnicodeDecodeError) as e:
        print("check-automation-package: cannot read %s: %s" % (describe_path, e), file=sys.stderr)
        return 2
    desc = {}
    for line in desc_text.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            desc[k] = v
    faults = []

    # 2. the file set (first, so that later reads of a missing file say what is wrong)
    present = set()
    for root, dirs, names in os.walk(stage):
        for name in names + dirs:
            full = os.path.join(root, name)
            if os.path.islink(full):
                faults.append("the stage holds a link: %s" % os.path.relpath(full, stage).replace(os.sep, "/"))
        for name in names:
            present.add(os.path.relpath(os.path.join(root, name), stage).replace(os.sep, "/"))
    for extra in sorted(present - EXPECTED_FILES):
        faults.append("the stage holds a file that is not part of the developer stage: %s" % extra)
    for lost in sorted(EXPECTED_FILES - present):
        faults.append("the stage lacks %s" % lost)
    dlls = sorted(p for p in present if p.lower().endswith(".dll"))
    if len(dlls) != 1:
        faults.append("the stage must hold exactly one DLL, it holds %d (%s)" % (len(dlls), ", ".join(dlls) or "none"))

    def text_of(rel):
        try:
            return read(os.path.join(stage, rel)).decode("ascii")
        except (OSError, UnicodeDecodeError):
            return None

    # 3. the marker, on the one DLL
    if DLL_REL in present:
        if MARKER not in read(os.path.join(stage, DLL_REL)):
            faults.append("%s does not hold the automation marker" % DLL_REL)

    # sidecar (read first: the package's other files are compared with it)
    side, side_text = {}, text_of(SIDECAR_REL)
    if side_text is not None:
        side, sf = parse_ini(side_text)
        faults += ["sidecar: " + f for f in sf]
    mod = side.get("module", {})

    # 1. stage.ini
    st_text = text_of("stage.ini")
    if st_text is not None:
        st, sf = parse_ini(st_text)
        faults += ["stage.ini: " + f for f in sf]
        s = st.get("stage", {})
        if set(st) != {"stage"}:
            faults.append("stage.ini: the only section is [stage]")
        if s.get("format") != "1":
            faults.append("stage.ini: format must be 1")
        if s.get("kind") != "developer":
            faults.append("stage.ini: kind must be developer, it is %r" % s.get("kind"))
        if s.get("producer") != "civ4-engine-fixes":
            faults.append("stage.ini: producer must be civ4-engine-fixes, it is %r" % s.get("producer"))
        pv = s.get("producer_version", "")
        if not SEMVER.match(pv):
            faults.append("stage.ini: producer_version %r is not SemVer" % pv)
        elif pv != version:
            faults.append("stage.ini: producer_version %r differs from the version source %r" % (pv, version))
        if set(s) != {"format", "kind", "producer", "producer_version"}:
            faults.append("stage.ini: its keys are exactly format, kind, producer and producer_version")

    # 4. the default configuration
    cfg_text = text_of(CONFIG_REL)
    cfg = {}
    if cfg_text is not None:
        cs, cf = parse_ini(cfg_text)
        faults += ["civ4ml.ini: " + f for f in cf]
        if set(cs) != {"automation"}:
            faults.append("civ4ml.ini: the only section is [automation], it holds %s" % sorted(cs))
        cfg = cs.get("automation", {})
        if cfg.get("enabled") != "true":
            faults.append("civ4ml.ini: enabled must be true (the default configuration is the module's section with enabled=true, CEF-005 item 8), it is %r" % cfg.get("enabled"))
        for k in cfg:
            if k != "enabled":
                faults.append("civ4ml.ini: %s is not a key the module reads (it has no options; only enabled is set)" % k)

    # 5. the sidecar against the descriptor
    if side_text is not None:
        if mod.get("format") != "1":
            faults.append("sidecar: format must be 1")
        for key in ("name", "version", "abi_required", "target_kind", "effect", "state", "needs", "mod_scope"):
            if mod.get(key) != desc.get(key):
                faults.append("sidecar: %s is %r, the descriptor says %r" % (key, mod.get(key), desc.get(key)))
        if mod.get("file") != "automation.dll":
            faults.append("sidecar: file must be automation.dll")
        if mod.get("abi_required") != ABI_NEEDED:
            faults.append("sidecar: abi_required must be %s (the map watch, ABI 1.3), it is %r" % (ABI_NEEDED, mod.get("abi_required")))
        if mod.get("capabilities") != "none":
            faults.append("sidecar: the module announces no capability, capabilities must be none")
        for k in side:
            if k.startswith("option."):
                faults.append("sidecar: option %s declared; the module has no options (owner, 2026-12-08)" % k[len("option."):])
            elif k != "module":
                faults.append("sidecar: unexpected section [%s]" % k)

    # 6. the manifest
    man_text = text_of("MANIFEST.sha256")
    if man_text is not None:
        listed = {}
        for line in man_text.splitlines():
            m = re.match(r"^([0-9a-f]{64})  \./?(.+)$", line) or re.match(r"^([0-9a-f]{64})  (.+)$", line)
            if not m:
                faults.append("MANIFEST.sha256: unreadable line %r" % line)
                continue
            rel = m.group(2)
            if rel in listed:
                faults.append("MANIFEST.sha256: %s listed twice" % rel)
            listed[rel] = m.group(1)
        for rel in sorted((present - {"MANIFEST.sha256"}) - set(listed)):
            faults.append("MANIFEST.sha256: does not list %s" % rel)
        for rel, h in sorted(listed.items()):
            if rel not in present:
                faults.append("MANIFEST.sha256: lists %s, which is not in the stage" % rel)
            elif hashlib.sha256(read(os.path.join(stage, rel))).hexdigest() != h:
                faults.append("MANIFEST.sha256: the hash of %s does not match" % rel)

    if faults:
        for f in faults:
            print("check-automation-package: " + f)
        return 1
    print("check-automation-package: %s is a developer stage: kind=developer, one DLL with the marker, module "
          "enabled=true, no options, sidecar agrees with the descriptor, manifest matches" % stage)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

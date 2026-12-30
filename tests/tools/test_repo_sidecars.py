#!/usr/bin/env python3
# tests/tools/test_repo_sidecars.py
#
# Purpose: `make selftest-sidecars-repo` (CEF-004 part A item 5, "A selftest of the check"): what only this repository can prove of the
#          sidecar check. The check and its reader are the loader's kit files (vendor/loader/tools/check-sidecars.py; the kit's own tests,
#          vendor/loader/tests/tools/test_check_sidecars.py over a synthetic tree and test_sidecar_corpus.py over the corpus, prove the
#          tool itself and are run by `make selftest-sidecars` and `make test-sidecar-corpus`). This test plants each fault the check must
#          reject in a scratch copy of the REAL sidecars, default sections, module makefiles and sources, signature-image directory names
#          and the real descriptor files `make check-sidecars` read back through the loader's module host, and requires the vendored tool to
#          fail on it (exit 1, naming the module and the key), with the unmodified copy passing (exit 0): the real ABI rules (the map watch
#          of the latitude adapters, the `mod_folder` gate and each module's `kMods` list), the real identities of the two adapters, the
#          real capability announcements and the real default sections. Both directions are planted: the sidecar changes while the
#          descriptor stays, and the descriptor changes while the sidecar stays.
#          Usage: test_repo_sidecars.py SCRATCH_DIR DESCRIBE_DIR   (DESCRIBE_DIR holds the real <name>.describe files)
# Authors: Matt Modene (@mattmodene)

import os
import re
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
CHECK = os.path.join(REPO, "vendor", "loader", "tools", "check-sidecars.py")   # the kit's tool, vendored (CML-005 item 8c)
SIDECARS = {
    "minimap": "modules/minimap/minimap.module.ini",
    "c2c-latitude": "adapters/c2c/latitude/c2c-latitude.module.ini",
    "bts-latitude": "adapters/bts/latitude/bts-latitude.module.ini",
    "pak-mapping": "modules/pak-mapping/pak-mapping.module.ini",
}
RESULTS = []


def read(p):
    with open(p, "r", encoding="latin-1") as f:
        return f.read()


def write(p, text):
    with open(p, "w", encoding="latin-1", newline="") as f:
        f.write(text)


def fresh(scratch, describe_dir):
    """A scratch root: the real sidecars, default sections, module.mk files and manifest, the real signature-image directory names
    (the check reads only the names), and a copy of the real describe files. Returns (root, describe_dir)."""
    root = os.path.join(scratch, "root")
    shutil.rmtree(scratch, ignore_errors=True)
    os.makedirs(root)
    man = read(os.path.join(REPO, "tools", "stage-manifest.txt"))
    os.makedirs(os.path.join(root, "tools"))
    write(os.path.join(root, "tools", "stage-manifest.txt"), man)
    for line in man.splitlines():
        parts = line.split()
        if len(parts) == 3 and parts[0] in ("sidecar", "config"):
            os.makedirs(os.path.dirname(os.path.join(root, parts[1])), exist_ok=True)
            shutil.copy(os.path.join(REPO, parts[1]), os.path.join(root, parts[1]))
            mk = os.path.join(os.path.dirname(parts[1]), "module.mk")
            shutil.copy(os.path.join(REPO, mk), os.path.join(root, mk))
            mdir = os.path.dirname(parts[1])   # the module's sources and the libraries it includes: the announced capabilities are read from them
            for n in os.listdir(os.path.join(REPO, mdir)):
                if n.endswith((".cpp", ".h")):
                    shutil.copy(os.path.join(REPO, mdir, n), os.path.join(root, mdir, n))
            if os.path.isdir(os.path.join(REPO, mdir, "core")):   # the minimap's HostApi calls that decide its ABI are in core/
                shutil.copytree(os.path.join(REPO, mdir, "core"), os.path.join(root, mdir, "core"), dirs_exist_ok=True)
    os.makedirs(os.path.join(root, "lib"), exist_ok=True)
    shutil.copytree(os.path.join(REPO, "lib", "latitude"), os.path.join(root, "lib", "latitude"), ignore=shutil.ignore_patterns("*.inc"), dirs_exist_ok=True)
    shutil.copytree(os.path.join(REPO, "lib", "pdbgate"), os.path.join(root, "lib", "pdbgate"), dirs_exist_ok=True)
    os.makedirs(os.path.join(root, "signatures"))
    for name in os.listdir(os.path.join(REPO, "signatures")):
        if os.path.isdir(os.path.join(REPO, "signatures", name)):
            os.makedirs(os.path.join(root, "signatures", name))
    desc = os.path.join(scratch, "describe")
    os.makedirs(desc)
    for name in SIDECARS:
        shutil.copy(os.path.join(describe_dir, name + ".describe"), os.path.join(desc, name + ".describe"))
    return root, desc


def run(root, desc, extra=()):
    p = subprocess.run([sys.executable, "-I", "-B", CHECK, "--manifest", os.path.join(root, "tools", "stage-manifest.txt"),
                        "--describe-dir", desc, "--root", root, *extra], capture_output=True, text=True)
    return p.returncode, p.stdout + p.stderr


def edit(path, old, new, count=1):
    text = read(path)
    assert old in text, "plant text %r not in %s" % (old, path)
    write(path, text.replace(old, new, count))


def case(scratch, describe_dir, label, plant, expect):
    """Plant one fault; require exit 1 and `expect` (a regex) in the output."""
    root, desc = fresh(scratch, describe_dir)
    plant(root, desc)
    rc, out = run(root, desc)
    ok = rc == 1 and re.search(expect, out) is not None
    RESULTS.append((label, ok))
    if not ok:
        print("FAIL %s: exit %d, expected exit 1 and /%s/\n%s" % (label, rc, expect, out))


def case_passes(scratch, describe_dir, label, plant):
    """Plant one change; require exit 0."""
    root, desc = fresh(scratch, describe_dir)
    plant(root, desc)
    rc, out = run(root, desc)
    RESULTS.append((label, rc == 0))
    if rc != 0:
        print("FAIL %s: exit %d\n%s" % (label, rc, out))


def main(argv):
    if len(argv) != 2:
        print("usage: test_repo_sidecars.py SCRATCH_DIR DESCRIBE_DIR", file=sys.stderr)
        return 2
    scratch, describe_dir = argv
    for name in SIDECARS:
        if not os.path.isfile(os.path.join(describe_dir, name + ".describe")):
            print("test_repo_sidecars: no %s.describe in %s (run make check-sidecars)" % (name, describe_dir), file=sys.stderr)
            return 2
    sc = lambda root, n: os.path.join(root, SIDECARS[n])                 # noqa: E731
    dc = lambda desc, n: os.path.join(desc, n + ".describe")             # noqa: E731

    # the control: the real files pass
    root, desc = fresh(scratch, describe_dir)
    rc, out = run(root, desc)
    RESULTS.append(("the unmodified sidecars pass (the stock identities carry an empty mod)", rc == 0 and "4 sidecar(s) agree" in out and "mod=\n" in read(sc(root, "bts-latitude"))))
    if rc != 0:
        print("FAIL control: exit %d\n%s" % (rc, out))

    # The minimap requires 1.7 because it calls data_claim and data_write. The cases about the lower rules take those calls
    # out of the scratch sources and put sidecar and descriptor back to 1.0 first (`at10`), and then plant on top.
    def at10(r, d):
        for unit in ("modules/minimap/core/shell.cpp", "modules/minimap/core/takeover.cpp"):
            path = os.path.join(r, unit)
            write(path, read(path).replace("->data_claim", "->no_data_claim").replace("->data_write", "->no_data_write"))
        edit(sc(r, "minimap"), "\nabi_required=1.7\n", "\nabi_required=1.0\n")
        edit(dc(d, "minimap"), "abi_required=1.7", "abi_required=1.0")
    case_passes(scratch, describe_dir, "a minimap without the data calls, at 1.0 in both, passes", at10)

    # sidecar disagrees with the descriptor, one field at a time (the descriptor is the host's read-back)
    case(scratch, describe_dir, "a wrong version", lambda r, d: edit(sc(r, "minimap"), "version=0.1.0", "version=0.1.1"), r"minimap: version is '0\.1\.1'")
    case(scratch, describe_dir, "a version that differs only in build metadata", lambda r, d: edit(sc(r, "minimap"), "version=0.1.0", "version=0.1.0+x"), r"minimap: version")
    case(scratch, describe_dir, "a wrong abi_required", lambda r, d: edit(sc(r, "minimap"), "\nabi_required=1.7\n", "\nabi_required=1.6\n"), r"minimap: abi_required")
    case(scratch, describe_dir, "abi_required 1.6 in sidecar and descriptor alike for the minimap (they agree; the rule is 1.7)", lambda r, d: (edit(sc(r, "minimap"), "\nabi_required=1.7\n", "\nabi_required=1.6\n"), edit(dc(d, "minimap"), "abi_required=1.7", "abi_required=1.6")), r"minimap: abi_required is '1\.6', the module calls the host's data_claim, so it requires 1\.7")
    case(scratch, describe_dir, "abi_required 1.6 in sidecar and descriptor alike for pak-mapping (they agree; the rule is 1.7)", lambda r, d: (edit(sc(r, "pak-mapping"), "\nabi_required=1.7\n", "\nabi_required=1.6\n"), edit(dc(d, "pak-mapping"), "abi_required=1.7", "abi_required=1.6")), r"pak-mapping: abi_required")
    case(scratch, describe_dir, "abi_required 1.1 in sidecar and descriptor alike for a module that does not call mod_folder (they agree; the rule is 1.0)", lambda r, d: (at10(r, d), edit(sc(r, "minimap"), "\nabi_required=1.0\n", "\nabi_required=1.1\n"), edit(dc(d, "minimap"), "abi_required=1.0", "abi_required=1.1")), r"minimap: abi_required is '1\.1', the module does not call the host's mod_folder, so it requires 1\.0")
    case(scratch, describe_dir, "abi_required 1.1 in sidecar and descriptor alike for the PDB-located adapter (they agree; the rule is 1.6)", lambda r, d: (edit(sc(r, "c2c-latitude"), "\nabi_required=1.6\n", "\nabi_required=1.1\n"), edit(dc(d, "c2c-latitude"), "abi_required=1.6", "abi_required=1.1")), r"c2c-latitude: abi_required is '1\.1', the module calls the host's field_info, so it requires 1\.6")
    case(scratch, describe_dir, "the bts adapter's abi_required back to 1.1", lambda r, d: edit(sc(r, "bts-latitude"), "\nabi_required=1.3\n", "\nabi_required=1.1\n"), r"bts-latitude: abi_required")
    # the map-watch detection reads code only: a comment or a string naming `map_watch` / `map_state` is not a call (ABI 1.3)
    mm = lambda r: os.path.join(r, "modules/minimap/module.cpp")        # noqa: E731
    app = lambda r, t: write(mm(r), read(mm(r)) + t)                    # noqa: E731
    app10 = lambda r, d, t: (at10(r, d), app(r, t))                     # noqa: E731
    case_passes(scratch, describe_dir, "map_watch and map_state named only in comments do not raise the ABI", lambda r, d: app10(r, d, "\n// self->host->map_watch(); map_state(x);\n/* a block comment\n   that says map_state and map_watch // too */\n"))
    case_passes(scratch, describe_dir, "map_watch and map_state named only in string literals (and a // inside one) do not raise the ABI", lambda r, d: app10(r, d, '\nstatic const char* const kMapNote = "map_state // is not a call"; static const char kMapQuote[] = "\\"map_watch\\"";\n'))
    case(scratch, describe_dir, "a real map_state call in code raises the ABI to 1.3, even with a comment on the line", lambda r, d: app10(r, d, "\nstatic void probe_map(const void* h) { map_state(h); }  // a comment after it\n"), r"minimap: abi_required is '1\.0', the module calls the host's map watch, so it requires 1\.3 \(ABI 1\.3 appended it\)")
    case(scratch, describe_dir, "mods that differs from the module's kMods list (c2c)", lambda r, d: edit(sc(r, "c2c-latitude"), "mods=Caveman2Cosmos", "mods=Caveman2Cosmos,Other"), r"c2c-latitude: mods is 'Caveman2Cosmos,Other' in the sidecar, the module's kMods lists 'caveman2cosmos'")
    case_passes(scratch, describe_dir, "a mod name that differs only in case is the same mod", lambda r, d: edit(sc(r, "c2c-latitude"), "mods=Caveman2Cosmos", "mods=caveman2cosmos"))
    case(scratch, describe_dir, "a module that stands down on other mods and a sidecar with mods=any", lambda r, d: edit(sc(r, "bts-latitude"), "mods=base", "mods=any"), r"bts-latitude: the module stands down on a mod it does not suit")
    case(scratch, describe_dir, "a sidecar that restricts mods for a module with no mod_gate (the module would apply on any mod)", lambda r, d: edit(sc(r, "minimap"), "\ncapabilities=map-rows/1\n", "\ncapabilities=map-rows/1\nmods=base\n"), r"minimap: mods is 'base' in the sidecar and the module has no mod_gate")
    case(scratch, describe_dir, "a module whose mod_gate call is gone but whose sidecar still restricts mods", lambda r, d: edit(os.path.join(r, "adapters/bts/latitude/module.cpp"), "mod_gate(", "mod_gate_removed("), r"bts-latitude: mods is 'base' in the sidecar and the module has no mod_gate")
    case(scratch, describe_dir, "a wrong target_kind", lambda r, d: edit(sc(r, "minimap"), "target_kind=exe", "target_kind=mod-dll"), r"minimap: target_kind")
    case(scratch, describe_dir, "a wrong effect", lambda r, d: edit(sc(r, "minimap"), "effect=presentation", "effect=gamestate"), r"minimap: effect")
    case(scratch, describe_dir, "a wrong state", lambda r, d: edit(sc(r, "bts-latitude"), "state=derived", "state=none"), r"bts-latitude: state")
    case(scratch, describe_dir, "a wrong needs list", lambda r, d: edit(sc(r, "bts-latitude"), "needs=gamedll-ready,session-gate", "needs=gamedll-ready"), r"bts-latitude: needs")
    case(scratch, describe_dir, "a wrong mod_scope", lambda r, d: edit(sc(r, "c2c-latitude"), "mod_scope=any", "mod_scope=identities"), r"c2c-latitude: mod_scope")
    case(scratch, describe_dir, "a wrong mod_scope the other way (bts is an identity set)", lambda r, d: edit(sc(r, "bts-latitude"), "mod_scope=identities", "mod_scope=any"), r"bts-latitude: mod_scope")
    case(scratch, describe_dir, "a wrong name", lambda r, d: edit(sc(r, "minimap"), "name=minimap", "name=minimap2"), r"minimap: name")
    # the descriptor changes while the sidecar stays (what a changed module source gives)
    case(scratch, describe_dir, "a descriptor version that the sidecar lacks", lambda r, d: edit(dc(d, "minimap"), "version=0.1.0", "version=0.2.0"), r"minimap: version is '0\.1\.0' in the sidecar, the descriptor says '0\.2\.0'")
    case(scratch, describe_dir, "a descriptor that needs more", lambda r, d: edit(dc(d, "c2c-latitude"), "needs=gamedll-ready,pdb-map,session-gate,mod-adapter", "needs=gamedll-ready,pdb-map,python-ready,session-gate,mod-adapter"), r"c2c-latitude: needs")
    # the adapter of whatever mod DLL loads (needs `mod-adapter`, SDK-004 item 4), in both directions
    case(scratch, describe_dir, "a descriptor without the mod-adapter bit", lambda r, d: edit(dc(d, "c2c-latitude"), "needs=gamedll-ready,pdb-map,session-gate,mod-adapter", "needs=gamedll-ready,pdb-map,session-gate"), r"c2c-latitude: needs")
    case(scratch, describe_dir, "a sidecar without the mod-adapter word", lambda r, d: edit(sc(r, "c2c-latitude"), "needs=gamedll-ready,pdb-map,session-gate,mod-adapter", "needs=gamedll-ready,pdb-map,session-gate"), r"c2c-latitude: needs")
    case(scratch, describe_dir, "a sidecar that has lost pdb-map", lambda r, d: edit(sc(r, "c2c-latitude"), "needs=gamedll-ready,pdb-map,session-gate,mod-adapter", "needs=gamedll-ready,session-gate,mod-adapter"), r"c2c-latitude: needs")
    case(scratch, describe_dir, "needs words out of bit order (mod-adapter first)", lambda r, d: edit(sc(r, "c2c-latitude"), "needs=gamedll-ready,pdb-map,session-gate,mod-adapter", "needs=mod-adapter,gamedll-ready,pdb-map,session-gate"), r"c2c-latitude: sidecar bad-needs")
    case(scratch, describe_dir, "an unknown needs word", lambda r, d: edit(sc(r, "c2c-latitude"), "needs=gamedll-ready,pdb-map,session-gate,mod-adapter", "needs=gamedll-ready,pdb-map,session-gate,mod-adapters"), r"c2c-latitude: sidecar bad-needs")
    case(scratch, describe_dir, "mod-adapter with an identity section", lambda r, d: write(sc(r, "c2c-latitude"), read(sc(r, "c2c-latitude")) + "\n[identity.r11687]\nguid=54aca6cd-5547-4bd9-b332-2c9c23d82eec\nage=1\nmod=Caveman2Cosmos\n"), r"c2c-latitude: sidecar inconsistent: line \d+: (needs holds mod-adapter, which excludes|mod_scope=any with 1 identity)")
    case(scratch, describe_dir, "mod-adapter with mod_scope=identities and an identity section", lambda r, d: write(sc(r, "c2c-latitude"), read(sc(r, "c2c-latitude")).replace("mod_scope=any", "mod_scope=identities") + "\n[identity.r11687]\nguid=54aca6cd-5547-4bd9-b332-2c9c23d82eec\nage=1\nmod=Caveman2Cosmos\n"), r"c2c-latitude: sidecar inconsistent: line \d+: needs holds mod-adapter, which excludes mod_scope=identities")
    # `after-code-ready` (loader ABI 1.2, SDK-001 11.5): no adapter role beside it, and abi_required 1.2 at least
    case(scratch, describe_dir, "after-code-ready beside mod-adapter", lambda r, d: edit(sc(r, "c2c-latitude"), "needs=gamedll-ready,pdb-map,session-gate,mod-adapter", "needs=gamedll-ready,pdb-map,session-gate,mod-adapter,after-code-ready"), r"c2c-latitude: sidecar inconsistent: line \d+: needs holds after-code-ready, which excludes mod-adapter")
    case(scratch, describe_dir, "after-code-ready with abi_required 1.0", lambda r, d: (at10(r, d), edit(sc(r, "minimap"), "\nneeds=none\n", "\nneeds=after-code-ready\n")), r"minimap: sidecar inconsistent: line \d+: needs holds after-code-ready, which needs abi_required 1\.2")
    case(scratch, describe_dir, "after-code-ready in sidecar and descriptor alike at abi 1.0 (they agree; the rule is 1.2)", lambda r, d: (at10(r, d), edit(sc(r, "minimap"), "\nneeds=none\n", "\nneeds=after-code-ready\n"), edit(dc(d, "minimap"), "needs=none", "needs=after-code-ready")), r"minimap: abi_required is '1\.0', the module needs after-code-ready, so it requires 1\.2 \(ABI 1\.2 appended it\)")
    # `mods` on the shipped sidecars (SDK-004 item 4): the C2C adapter names its mod folder, the stock adapter `base`
    root, desc = fresh(scratch, describe_dir)
    RESULTS.append(("c2c-latitude carries mods=Caveman2Cosmos", "\nmods=Caveman2Cosmos\n" in read(sc(root, "c2c-latitude"))))
    RESULTS.append(("bts-latitude carries mods=base", "\nmods=base\n" in read(sc(root, "bts-latitude"))))
    RESULTS.append(("minimap carries neither requires nor mods", "\nmods=" not in read(sc(root, "minimap")) and "\nrequires=" not in read(sc(root, "minimap"))))
    case(scratch, describe_dir, "mods with a duplicate", lambda r, d: edit(sc(r, "c2c-latitude"), "mods=Caveman2Cosmos", "mods=Caveman2Cosmos,Caveman2Cosmos"), r"c2c-latitude: sidecar bad-mods")
    case(scratch, describe_dir, "mods with any mixed with a name", lambda r, d: edit(sc(r, "c2c-latitude"), "mods=Caveman2Cosmos", "mods=Caveman2Cosmos,any"), r"c2c-latitude: sidecar bad-mods")
    case(scratch, describe_dir, "mods with an invalid folder name", lambda r, d: edit(sc(r, "c2c-latitude"), "mods=Caveman2Cosmos", "mods=Caveman2Cosmos?"), r"c2c-latitude: sidecar bad-mods")
    case(scratch, describe_dir, "an empty mods", lambda r, d: edit(sc(r, "bts-latitude"), "mods=base", "mods="), r"bts-latitude: sidecar bad-mods")
    case(scratch, describe_dir, "a bad requires", lambda r, d: edit(sc(r, "minimap"), "format=1", "format=1\nrequires=b,a"), r"minimap: sidecar bad-requires")
    # `mods` is not a descriptor field (SDK-004 item 9), so no descriptor says it; it is held to the module's own kMods list instead (CEF-003 item 5)
    case(scratch, describe_dir, "mods names another folder than the module's kMods lists", lambda r, d: edit(sc(r, "c2c-latitude"), "\nmods=Caveman2Cosmos\n", "\nmods=Other\n"), r"c2c-latitude: mods is 'Other' in the sidecar, the module's kMods lists")
    case(scratch, describe_dir, "mods absent for a module that stands down on other mods", lambda r, d: edit(sc(r, "c2c-latitude"), "mods=Caveman2Cosmos\n", ""), r"c2c-latitude: the module stands down on a mod it does not suit")
    # identities, in both directions
    case(scratch, describe_dir, "a missing identity section", lambda r, d: edit(sc(r, "bts-latitude"), "[identity.steam]\nguid=b13880fe-cb0d-40d9-b9a2-647a1e077283\nage=1\nmod=\n", ""), r"bts-latitude: the descriptor's identity b13880fe-cb0d-40d9-b9a2-647a1e077283:1 has no")
    case(scratch, describe_dir, "an identity the descriptor lacks", lambda r, d: edit(dc(d, "bts-latitude"), "identity=b13880fe-cb0d-40d9-b9a2-647a1e077283:1\n", ""), r"bts-latitude: the sidecar's identity b13880fe-cb0d-40d9-b9a2-647a1e077283:1 is not in the descriptor")
    case(scratch, describe_dir, "an identity with no mod key", lambda r, d: edit(sc(r, "bts-latitude"), "age=1\nmod=\n\n[identity.steam]", "age=1\n\n[identity.steam]"), r"bts-latitude: sidecar missing-key: .*\[identity\.gog\] lacks mod")
    case(scratch, describe_dir, "a malformed non-empty mod", lambda r, d: edit(sc(r, "bts-latitude"), "age=1\nmod=\n\n[identity.steam]", "age=1\nmod=Cave?man\n\n[identity.steam]"), r"bts-latitude: sidecar bad-mod")
    case(scratch, describe_dir, "a mod folder that ends with a dot", lambda r, d: edit(sc(r, "bts-latitude"), "age=1\nmod=\n\n[identity.steam]", "age=1\nmod=hidden.\n\n[identity.steam]"), r"bts-latitude: sidecar bad-mod")
    case(scratch, describe_dir, "an empty guid is still refused", lambda r, d: edit(sc(r, "bts-latitude"), "guid=8263f97a-31c1-4907-ba88-7df71fca058b", "guid="), r"bts-latitude: sidecar bad-guid")
    case(scratch, describe_dir, "a wrong guid", lambda r, d: edit(sc(r, "bts-latitude"), "guid=8263f97a", "guid=8263f97b"), r"bts-latitude: .*identity")
    case(scratch, describe_dir, "a wrong age", lambda r, d: edit(sc(r, "bts-latitude"), "guid=8263f97a-31c1-4907-ba88-7df71fca058b\nage=1", "guid=8263f97a-31c1-4907-ba88-7df71fca058b\nage=2"), r"bts-latitude: .*identity")
    # builds
    case(scratch, describe_dir, "a wrong exe build label", lambda r, d: edit(sc(r, "minimap"), "steam-53869b61", "steam-53869b62"), r"minimap: exe_builds")
    case(scratch, describe_dir, "a missing exe build label", lambda r, d: edit(sc(r, "minimap"), "exe_builds=gog-4a0c27e6,steam-53869b61", "exe_builds=gog-4a0c27e6"), r"minimap: exe_builds")
    case(scratch, describe_dir, "exe_builds=any for a module with an exe image set", lambda r, d: edit(sc(r, "minimap"), "exe_builds=gog-4a0c27e6,steam-53869b61", "exe_builds=any"), r"minimap: exe_builds")
    # default section against the options
    case(scratch, describe_dir, "an undeclared key in the default section", lambda r, d: edit(os.path.join(r, "modules/minimap/minimap.ini"), "divider=true", "divider=true\nundeclared=1"), r"minimap: the default section's key undeclared is not a declared option")
    case(scratch, describe_dir, "a changed default", lambda r, d: edit(os.path.join(r, "modules/minimap/minimap.ini"), "divider=true", "divider=false"), r"minimap: option divider: default is 'true' in the sidecar, 'false'")
    case(scratch, describe_dir, "a user option missing from the default section", lambda r, d: edit(os.path.join(r, "modules/minimap/minimap.ini"), "divider=true\n", ""), r"minimap: option divider .* does not appear")
    case(scratch, describe_dir, "an order key in the default section", lambda r, d: edit(os.path.join(r, "modules/minimap/minimap.ini"), "divider=true", "divider=true\norder=5"), r"minimap: the default section sets order")
    # the reader's rules
    case(scratch, describe_dir, "an unparseable sidecar", lambda r, d: write(sc(r, "minimap"), "[module]\nthis is not an ini line\n"), r"minimap: sidecar syntax-error")
    case(scratch, describe_dir, "an unknown key", lambda r, d: edit(sc(r, "minimap"), "format=1", "format=1\nbogus=1"), r"minimap: sidecar unknown-key")
    case(scratch, describe_dir, "a missing required key", lambda r, d: edit(sc(r, "minimap"), "title=Whole-map minimap\n", ""), r"minimap: sidecar missing-key")
    case(scratch, describe_dir, "a non-SemVer version", lambda r, d: edit(sc(r, "minimap"), "version=0.1.0", "version=1.0"), r"minimap: sidecar bad-version")
    case(scratch, describe_dir, "format 3", lambda r, d: edit(sc(r, "minimap"), "format=1", "format=3"), r"minimap: sidecar unsupported-format")
    case(scratch, describe_dir, "an option named for a loader key", lambda r, d: edit(sc(r, "minimap"), "[option.divider]", "[option.order]"), r"minimap: sidecar reserved-option")
    case(scratch, describe_dir, "capabilities back to none for a module that announces one", lambda r, d: edit(sc(r, "minimap"), "\ncapabilities=map-rows/1\n", "\ncapabilities=none\n"), r"minimap: capabilities is 'none' in the sidecar, the module announces 'map-rows/1'")
    case(scratch, describe_dir, "a capability the module does not announce", lambda r, d: edit(sc(r, "bts-latitude"), "capabilities=latitude-rows/1", "capabilities=latitude-rows/1,other/1"), r"bts-latitude: capabilities is")
    case(scratch, describe_dir, "an announced capability the sidecar lacks (the source changes)", lambda r, d: edit(os.path.join(r, "lib/latitude/host.cpp"), 'const char* const kCapabilityId = "latitude-rows/1";', 'const char* const kCapabilityId = "latitude-rows/2";'), r"c2c-latitude: capabilities is 'latitude-rows/1' in the sidecar, the module announces 'latitude-rows/2'")
    def plant_core(text):   # a capability_set call in a file under the module's core/ subdirectory (not beside module.cpp)
        def f(r, d):
            os.makedirs(os.path.join(r, "modules/minimap/core"), exist_ok=True)
            write(os.path.join(r, "modules/minimap/core/extra.cpp"), text)
        return f

    case(scratch, describe_dir, "an announcement in a module's core/ subdirectory", plant_core('void f(const CivmlHostApi* api, void* self) { api->capability_set(self, "extra/1", 0, 0); }\n'), r"minimap: capabilities is 'map-rows/1' in the sidecar, the module announces 'extra/1,map-rows/1'")
    case(scratch, describe_dir, "a capability_set call the scan cannot read", plant_core('void f(const CivmlHostApi* api, Shell* s) { api->capability_set(s->self(), "extra/1", 0, 0); }\n'), r"minimap: 2 capability_set call\(s\) in the sources, 1 of a form this scan reads")
    case(scratch, describe_dir, "a byte outside ASCII", lambda r, d: edit(sc(r, "minimap"), "Whole-map minimap", "Whole-map minimap\xe9"), r"minimap: .*(bad-encoding|cannot read)")
    case(scratch, describe_dir, "a sidecar named for another module", lambda r, d: edit(sc(r, "minimap"), "file=minimap.dll", "file=other.dll"), r"minimap: sidecar file-mismatch: line \d+: file is 'other\.dll'")
    # the manifest: a DLL with no sidecar line, a sidecar line with no DLL, a missing config line
    case(scratch, describe_dir, "a staged DLL with no sidecar line", lambda r, d: write(os.path.join(r, "tools", "stage-manifest.txt"), "\n".join(l for l in read(os.path.join(r, "tools", "stage-manifest.txt")).splitlines() if not l.startswith("sidecar modules/minimap")) + "\n"), r"minimap: the manifest stages civ4ml/modules/minimap\.dll and no `sidecar` line")
    case(scratch, describe_dir, "a sidecar line whose stem is not a staged DLL's", lambda r, d: write(os.path.join(r, "tools", "stage-manifest.txt"), "\n".join(l for l in read(os.path.join(r, "tools", "stage-manifest.txt")).splitlines() if not l.startswith("file build/bts-latitude")) + "\n"), r"bts-latitude: a `sidecar` line whose stem is not a staged DLL")
    case(scratch, describe_dir, "a sidecar staged away from its DLL", lambda r, d: edit(os.path.join(r, "tools", "stage-manifest.txt"), "civ4ml/modules/minimap.module.ini", "civ4ml/minimap.module.ini"), r"minimap: the sidecar is staged at civ4ml/minimap\.module\.ini")
    case(scratch, describe_dir, "no descriptor for a module", lambda r, d: os.remove(dc(d, "minimap")), r"minimap: no descriptor to compare with")

    # a staged tree: the staged sidecar must be byte-identical to its source and beside its DLL
    root, desc = fresh(scratch, describe_dir)
    stage = os.path.join(scratch, "stage")
    os.makedirs(os.path.join(stage, "civ4ml", "modules"))
    for n, src in SIDECARS.items():
        shutil.copy(os.path.join(root, src), os.path.join(stage, "civ4ml", "modules", n + ".module.ini"))
        write(os.path.join(stage, "civ4ml", "modules", n + ".dll"), "x")
    rc, out = run(root, desc, ("--stage", stage))
    RESULTS.append(("a staged tree whose sidecars equal their sources passes", rc == 0 and "staged copies match" in out))
    write(os.path.join(stage, "civ4ml", "modules", "minimap.module.ini"), read(os.path.join(root, SIDECARS["minimap"])) + "# changed\n")
    rc, out = run(root, desc, ("--stage", stage))
    RESULTS.append(("a staged sidecar that differs from its source fails", rc == 1 and "the staged civ4ml/modules/minimap.module.ini differs" in out))
    os.remove(os.path.join(stage, "civ4ml", "modules", "minimap.module.ini"))
    rc, out = run(root, desc, ("--stage", stage))
    RESULTS.append(("a staged DLL with no staged sidecar fails", rc == 1 and "the stage lacks civ4ml/modules/minimap.module.ini" in out))
    shutil.copy(os.path.join(root, SIDECARS["minimap"]), os.path.join(stage, "civ4ml", "modules", "minimap.module.ini"))
    os.remove(os.path.join(stage, "civ4ml", "modules", "minimap.dll"))
    rc, out = run(root, desc, ("--stage", stage))
    RESULTS.append(("a staged sidecar with no staged DLL fails", rc == 1 and "a sidecar and no DLL" in out))

    bad = [label for label, ok in RESULTS if not ok]
    print("test_repo_sidecars: %d case(s), %d failed%s" % (len(RESULTS), len(bad), "".join("\n  FAILED: " + b for b in bad)))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

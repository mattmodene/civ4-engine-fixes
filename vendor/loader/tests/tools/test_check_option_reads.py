#!/usr/bin/env python3
# tests/tools/test_check_option_reads.py
#
# Purpose: `make selftest-option-reads` (CML-005 item 8d): the self-test of the kit's option-reads check, tools/check-option-reads.py, a kit
#          file of role `gate-fixture` that runs from the listed kit files alone. In place of a module's recorder (tools/option-reads.cpp,
#          which needs a loader checkout and a module) it writes small fake recorders, scripts that answer the way the loader's
#          `option_get` does over the configuration they are given (ok with the value, `buffer` with the length when the value does not
#          fit the module's buffer, `not-found` when it is absent) and print the recorder's lines. It requires the clean tree to pass
#          (exit 0) and plants one fault at a time, requiring exit 1 with the fault named: an undeclared key read (also one that differs
#          only in case, and a cut key), a declared option never read, each grammar class of each option type missing (by a case list
#          that leaves it out, by a case list that mislabels it, and by a module that stops reading under it), a run whose module_init
#          never ran (a module with no option included), a recorder that fails or whose configuration the parser rejects, a missing
#          recorder and an unreadable sidecar. It also checks the classifier and the generated cases directly, the arguments taken
#          from the sidecar, `--write-cases` and the usage errors. Nothing of the loader's host, of a real module or of a consumer is read.
#          Usage: test_check_option_reads.py        (no arguments)
# Authors: Matt Modene (@mattmodene)

import importlib.util
import json
import os
import stat
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
KIT = os.path.dirname(os.path.dirname(HERE))   # the loader's root, or the root of the kit-only tree
CHECK = os.path.join(KIT, "tools", "check-option-reads.py")
RESULTS = []

DEMO_SIDECAR = """[module]
format=1
name=demo
file=demo.dll
version=0.1.0
abi_required=1.0
title=Demo
source=synthetic
target_kind=exe
effect=presentation
state=derived
needs=none
mod_scope=any
exe_builds=aa-1,bb-2
capabilities=none

[option.flag]
type=bool
default=true
title=Flag
exposure=user

[option.count]
type=int
default=3
min=0
max=10
title=Count
exposure=user

[option.mode]
type=enum
default=a
values=a,b,c
title=Mode
exposure=advanced

[option.label]
type=text
default=
max_len=12
title=Label
exposure=hidden
"""

BARE_SIDECAR = """[module]
format=1
name=bare
file=bare.dll
version=0.1.0
abi_required=1.1
title=Bare
source=synthetic
target_kind=mod-dll
effect=gamestate
state=derived
needs=gamedll-ready,mod-adapter
mod_scope=any
mods=base
exe_builds=any
capabilities=none
"""

MANIFEST = """file build/demo.dll civ4ml/modules/demo.dll
sidecar modules/demo/demo.module.ini civ4ml/modules/demo.module.ini
config modules/demo/demo.ini civ4ml/civ4ml.ini
file build/bare.dll civ4ml/modules/bare.dll
sidecar modules/bare/bare.module.ini civ4ml/modules/bare.module.ini
config modules/bare/bare.ini civ4ml/civ4ml.ini
"""

# The fake recorder: SPEC is {"stem", "keys" (asked in order), "cap" (the module's buffer), "init", "exit", "rejected", "skip" ({key: [values
# under which the module does not ask for key]}), "argv_log" (a file the arguments are appended to), "cut" (print a cut key), "answer" ({key:
# "not-found" | "changed"}: the host's answer the recorder prints for key under a configured value, in place of that value)}.
FAKE = r'''#!%(python)s -IB
import json, sys
SPEC = json.loads(%(spec)r)
args = sys.argv[1:]
if SPEC.get("argv_log"):
    with open(SPEC["argv_log"], "a") as f:
        f.write(json.dumps(args) + "\n")
config = {}
if "--config" in args:
    text = open(args[args.index("--config") + 1], "rb").read().decode("latin-1")
    for line in text.splitlines():
        if "=" in line and not line.startswith("["):
            k, v = line.split("=", 1)
            config[k.lower()] = v
if SPEC.get("rejected"):
    print("config=rejected reason=syntax-error")
    sys.exit(3)
print("module=%%s.dll" %% SPEC["stem"])
if SPEC.get("exit"):
    sys.stderr.write("the host refused the module\n")
    sys.exit(SPEC["exit"])
print("init=%%d" %% (1 if SPEC.get("init", True) else 0))
print("phases=loaded")
def esc(s):
    return "".join(c if 0x21 <= ord(c) <= 0x7e and c != "\\" else "\\x%%02x" %% ord(c) for c in s)
if SPEC.get("init", True):
    for key in SPEC["keys"]:
        v = config.get(key.lower())
        if v is not None and v in SPEC.get("skip", {}).get(key, []):
            continue
        answer = SPEC.get("answer", {}).get(key)
        if v is not None and answer == "not-found":
            v = None
        elif v is not None and answer == "changed":
            v = "0" + v
        if v is None:
            print("read key=%%s status=not-found len=0 value=" %% esc(key))
        elif len(v) + 1 > SPEC.get("cap", 64):
            print("read key=%%s status=buffer len=%%d value=" %% (esc(key), len(v)))
        else:
            print("read key=%%s status=ok len=%%d value=%%s" %% (esc(key), len(v), esc(v)))
    if SPEC.get("cut"):
        print("read key= key-cut=1 status=argument len=0 value=")
'''


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="latin-1") as f:
        f.write(text)


def fake(bindir, stem, **spec):
    spec.setdefault("keys", [])
    spec["stem"] = stem
    path = os.path.join(bindir, "option-reads-" + stem)
    write(path, FAKE % {"python": sys.executable, "spec": json.dumps(spec)})
    os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR)


DEMO_KEYS = ["flag", "count", "mode", "label"]


def fresh(scratch, name, demo=None, bare=None, demo_sidecar=DEMO_SIDECAR):
    root = os.path.join(scratch, name)
    write(os.path.join(root, "modules/demo/demo.module.ini"), demo_sidecar)
    write(os.path.join(root, "modules/bare/bare.module.ini"), BARE_SIDECAR)
    write(os.path.join(root, "manifest.txt"), MANIFEST)
    bindir = os.path.join(root, "bin")
    os.makedirs(bindir, exist_ok=True)
    fake(bindir, "demo", **(demo if demo is not None else {"keys": DEMO_KEYS, "cap": 16}))
    fake(bindir, "bare", **(bare if bare is not None else {}))
    return root, bindir


def run(root, bindir, *extra):
    p = subprocess.run([sys.executable, "-I", "-B", CHECK, "--manifest", os.path.join(root, "manifest.txt"), "--bin-dir", bindir,
                        "--root", root, "--work", os.path.join(root, "work")] + list(extra), capture_output=True, text=True)
    return p.returncode, p.stdout + p.stderr


def expect(label, rc, out, want_rc, needle):
    ok = rc == want_rc and (needle is None or needle in out)
    RESULTS.append((label, ok))
    if not ok:
        print("FAIL %s: exit %d (want %d), %r not in:\n%s" % (label, rc, want_rc, needle, out))


def load_check():
    spec = importlib.util.spec_from_file_location("kit_check_option_reads", CHECK)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def cases_without(chk, cls_of, drop, path):
    """The generated case list of the synthetic tree, less every case whose (key, class) is in DROP, written to PATH."""
    model_demo, _ = chk.sidecars.read_sidecar(DEMO_SIDECAR, "demo")
    model_bare, _ = chk.sidecars.read_sidecar(BARE_SIDECAR, "bare")
    cases = chk.make_cases("demo", model_demo) + chk.make_cases("bare", model_bare)
    kept = []
    for c in cases:
        cfg = c["config"]
        if cfg and c["module"] == "demo":
            (key, value), = cfg.items()
            if (key, cls_of(model_demo["options"][key], value)) in drop:
                continue
        kept.append(c)
    with open(path, "w", encoding="utf-8") as f:
        for c in kept:
            f.write(json.dumps(c) + "\n")
    return path


def main(argv):
    if argv:
        print("usage: test_check_option_reads.py", file=sys.stderr)
        return 2
    chk = load_check()
    with tempfile.TemporaryDirectory(prefix="check-option-reads-test-") as scratch:
        # the control
        root, b = fresh(scratch, "control")
        rc, out = run(root, b)
        expect("the clean tree passes (every option read in three classes; a module with no option reads nothing)", rc, out, 0,
               "bare: 2 run(s), no key read, 0 option(s) declared")

        # an undeclared key read
        root, b = fresh(scratch, "undeclared", demo={"keys": DEMO_KEYS + ["secret"], "cap": 16})
        rc, out = run(root, b)
        expect("a key read and not declared fails", rc, out, 1, "demo: undeclared-read: the module asks option_get for 'secret'")
        root, b = fresh(scratch, "undeclared-bare", bare={"keys": ["probe"]})
        rc, out = run(root, b)
        expect("a key read by a module that declares no option fails", rc, out, 1, "bare: undeclared-read: the module asks option_get for 'probe'")
        root, b = fresh(scratch, "case", demo={"keys": ["Flag", "count", "mode", "label"], "cap": 16})
        rc, out = run(root, b)
        expect("a key read in another case than declared fails, naming the declared spelling", rc, out, 1,
               "the sidecar declares no [option.Flag] (it declares 'flag': keys are spelled exactly)")
        root, b = fresh(scratch, "cut", demo={"keys": DEMO_KEYS, "cap": 16, "cut": True})
        rc, out = run(root, b)
        expect("a null or cut key fails", rc, out, 1, "demo: undeclared-read: no configuration: a null, unparsed or over-long key")

        # the host did not answer with the configured value: a read under a case counts only when the host's answer is that case's value
        root, b = fresh(scratch, "answer-not-found", demo={"keys": DEMO_KEYS, "cap": 16, "answer": {"flag": "not-found"}})
        rc, out = run(root, b)
        expect("a read the host answered not-found under a configured value does not count", rc, out, 1,
               "demo: grammar-case-missing: option flag: no run read a value of class in-range")
        root, b = fresh(scratch, "answer-changed", demo={"keys": DEMO_KEYS, "cap": 16, "answer": {"mode": "changed"}})
        rc, out = run(root, b)
        expect("a read the host answered with another value than the configured one does not count", rc, out, 1,
               "demo: grammar-case-missing: option mode: no run read a value of class in-range")

        # a manifest that names no module
        root, b = fresh(scratch, "no-modules")
        write(os.path.join(root, "manifest.txt"), "file build/demo.dll civ4ml/modules/demo.dll\n")
        rc, out = run(root, b)
        expect("a manifest with no sidecar line fails (nothing was run)", rc, out, 1, "no-modules: the manifest")

        # a declared option never read
        root, b = fresh(scratch, "never", demo={"keys": ["flag", "count", "label"], "cap": 16})
        rc, out = run(root, b)
        expect("a declared option that no run reads fails", rc, out, 1, "demo: never-read: [option.mode] is declared and no run read it")

        # each grammar class of each type missing, by a case list that leaves it out
        for key in ("flag", "count", "mode", "label"):
            for cls in chk.CLASSES:
                root, b = fresh(scratch, "missing-%s-%s" % (key, cls))
                cases = cases_without(chk, chk.classify, {(key, cls)}, os.path.join(root, "cases.jsonl"))
                rc, out = run(root, b, "--cases", cases)
                expect("a case list with no %s value of %s fails" % (cls, key), rc, out, 1,
                       "demo: grammar-case-missing: option %s: no run read a value of class %s" % (key, cls))
        # a mislabelled case list: the malformed slot of `count` holds an in-range value; the class is the check's, not the list's
        root, b = fresh(scratch, "mislabelled")
        path = cases_without(chk, chk.classify, {("count", "malformed")}, os.path.join(root, "cases.jsonl"))
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps({"module": "demo", "config": {"count": "7"}, "label": "malformed"}) + "\n")
        rc, out = run(root, b, "--cases", path)
        expect("an in-range value offered as the malformed case does not cover it", rc, out, 1,
               "option count: no run read a value of class malformed")
        # a module that stops reading an option under one class of value
        root, b = fresh(scratch, "skips", demo={"keys": DEMO_KEYS, "cap": 16, "skip": {"count": ["+1", "01", "-0", "1x", "0x10", "1.5"]}})
        rc, out = run(root, b)
        expect("a module that does not read an option under its malformed values fails", rc, out, 1,
               "option count: no run read a value of class malformed")
        # a value the host answers with `buffer` (longer than the module's buffer) still counts as read
        root, b = fresh(scratch, "buffer", demo={"keys": DEMO_KEYS, "cap": 4})
        rc, out = run(root, b)
        expect("a read answered `buffer` with the value's length counts as read", rc, out, 0, "every key")
        # a text option too long to run out of range
        root, b = fresh(scratch, "longtext", demo_sidecar=DEMO_SIDECAR.replace("max_len=12", "max_len=5000"))
        rc, out = run(root, b)
        expect("a text option whose max_len is over the longest case has no out-of-range run, and fails saying why", rc, out, 1,
               "option label: no run read a value of class out-of-range under its text grammar (max_len is over 4000")

        # runs that prove nothing
        root, b = fresh(scratch, "noinit", bare={"init": False})
        rc, out = run(root, b)
        expect("a run whose module_init never ran fails, for a module with no option too", rc, out, 1, "bare: init-not-run: no configuration")
        root, b = fresh(scratch, "exit", demo={"keys": DEMO_KEYS, "exit": 1})
        rc, out = run(root, b)
        expect("a recorder that exits non-zero fails", rc, out, 1, "demo: run-failed: no configuration: the recorder exited 1 (the host refused the module)")
        root, b = fresh(scratch, "rejected", demo={"keys": DEMO_KEYS, "rejected": True})
        rc, out = run(root, b)
        expect("a configuration the parser rejects fails", rc, out, 1, "the recorder exited 3 (config=rejected reason=syntax-error)")
        root, b = fresh(scratch, "nobin")
        os.remove(os.path.join(b, "option-reads-bare"))
        rc, out = run(root, b)
        expect("a module with no recorder fails", rc, out, 1, "bare: no recorder")
        root, b = fresh(scratch, "badsidecar", demo_sidecar=DEMO_SIDECAR.replace("type=enum", "type=list"))
        rc, out = run(root, b)
        expect("an unreadable sidecar fails, pointing at check-sidecars", rc, out, 1, "demo: the sidecar is not readable")

        # the arguments come from the sidecar
        root, b = fresh(scratch, "argv")
        log = os.path.join(root, "argv.log")
        fake(b, "demo", keys=DEMO_KEYS, cap=16, argv_log=log)
        fake(b, "bare", argv_log=log)
        rc, out = run(root, b)
        with open(log) as f:
            argvs = [json.loads(line) for line in f]
        RESULTS.append(("the exe build is the sidecar's first label", rc == 0 and all(a[:2] == ["--exe-build", "aa-1"] for a in argvs if "--mod-base" not in a)))
        RESULTS.append(("mods=base runs with --mod-base", any(a[:1] == ["--mod-base"] for a in argvs)))
        RESULTS.append(("the no-configuration case passes no --config", any("--config" not in a for a in argvs)))
        m, _ = chk.sidecars.read_sidecar(BARE_SIDECAR.replace("mods=base", "mods=Foo,Bar"), "bare")
        RESULTS.append(("mods=Foo,Bar runs with --mod-folder Foo", chk.run_args(m) == ["--mod-folder", "Foo"]))
        m, _ = chk.sidecars.read_sidecar(BARE_SIDECAR.replace("mods=base\n", ""), "bare")
        RESULTS.append(("no mods and exe_builds=any run with no argument", chk.run_args(m) == []))

        # the classifier and the generator, directly
        model, _ = chk.sidecars.read_sidecar(DEMO_SIDECAR, "demo")
        o = model["options"]
        table = [
            ("flag", "true", "in-range"), ("flag", "TRUE", "out-of-range"), ("flag", "yes", "out-of-range"), ("flag", "t?ue", "malformed"),
            ("count", "0", "in-range"), ("count", "10", "in-range"), ("count", "11", "out-of-range"), ("count", "-1", "out-of-range"),
            ("count", "-0", "malformed"), ("count", "01", "malformed"), ("count", "+1", "malformed"),
            ("mode", "b", "in-range"), ("mode", "d", "out-of-range"), ("mode", "B", "malformed"),
            ("label", "", "in-range"), ("label", "a" * 12, "in-range"), ("label", "a" * 13, "out-of-range"), ("label", "a\x7fb", "malformed"),
            ("label", " a", "malformed"),
        ]
        for key, value, cls in table:
            RESULTS.append(("classify %s=%r is %s" % (key, value, cls), chk.classify(o[key], value) == cls))
        wide = {"type": "int", "min": "-2147483648", "max": "2147483647", "default": "0"}
        vals = chk.option_values(wide)
        RESULTS.append(("a full 32-bit int range is run one past each edge, out of range",
                        "-2147483649" in vals and "2147483648" in vals and chk.classify(wide, "2147483648") == "out-of-range"))
        for key in DEMO_KEYS:
            got = {chk.classify(o[key], v) for v in chk.option_values(o[key])}
            RESULTS.append(("the generated values of %s (%s) cover the three classes" % (key, o[key]["type"]), got == set(chk.CLASSES)))

        # --write-cases runs nothing; usage errors
        root, b = fresh(scratch, "write", demo={"keys": DEMO_KEYS, "exit": 1})
        out_path = os.path.join(root, "cases.jsonl")
        rc, out = run(root, b, "--write-cases", out_path)
        with open(out_path) as f:
            n = sum(1 for _ in f)
        RESULTS.append(("--write-cases writes the cases and runs no recorder", rc == 0 and n > 4))
        p = subprocess.run([sys.executable, "-I", "-B", CHECK, "--manifest", os.path.join(scratch, "nope.txt"), "--bin-dir", scratch],
                           capture_output=True, text=True)
        RESULTS.append(("a missing manifest is a usage error (exit 2)", p.returncode == 2))
        bad = os.path.join(scratch, "bad.jsonl")
        write(bad, "[1, 2]\n")
        rc, out = run(root, b, "--cases", bad)
        RESULTS.append(("a malformed case list is a usage error (exit 2)", rc == 2))

    bad = [label for label, ok in RESULTS if not ok]
    print("test_check_option_reads: %d case(s), %d failed%s" % (len(RESULTS), len(bad), "".join("\n  FAILED: " + b for b in bad)))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

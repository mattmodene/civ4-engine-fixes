#!/usr/bin/env python3
# tools/check-option-reads.py
#
# Purpose: the option-reads check, a kit file of role `gate` (CML-005 item 8d). A consumer's `make check-option-reads` (mk/sidecars.mk) runs
#          it; tests/tools/test_check_option_reads.py is its self-test. It holds a module's `option_get` reads to its declared options
#          (SDK-004 item 7: "One section per option key the module reads through `option_get`"), from runs of the module's own code:
#          for every `sidecar` line of the manifest it runs the module's recorder (`<bin-dir>/option-reads-<stem>`, tools/option-reads.cpp:
#          the module's sources and the loader's own module host, compiled in place) once per configuration case, and fails (exit 1, one
#          line per fault naming the module) unless:
#            1. every run ran `module_init` (a run that never reached the module's code proves nothing about its reads: `init-not-run`)
#               and ended cleanly (exit 0, the configuration accepted by the loader's parser: `run-failed`);
#            2. every key the module asked option_get for, in any run, is a declared `[option.<key>]`, spelled exactly (`undeclared-read`);
#            3. every declared option was read in at least one run (`never-read`);
#            4. for every declared option, its value grammar was exercised in three classes, each by at least one run that set the
#               option to a value of that class and in which the module read the option and the host answered with that value
#               (`grammar-case-missing`): in-range (a value the grammar allows), out-of-range (the right lexical form outside the
#               declared set or range) and malformed (outside the lexical form). The class of a value is decided here from the declared
#               grammar, never taken from the case list, so a mislabelled or missing case cannot pass. A read under a case counts only
#               when the host answered `ok` with the case's value, or `buffer` with its length: a not-found answer or another value (a
#               section the host did not match, a value its parser dropped) does not;
#            5. the manifest names at least one module (`no-modules`: a run that checks nothing is not a pass).
#          The cases. Unless --cases names a list, they are made from each sidecar's option schema: no configuration at all; the
#          module's section with `enabled=true` alone; then, one option at a time, each value below (the other options absent):
#            bool  in-range true, false; out-of-range TRUE, yes, 1 and a long word (longer than any value of the grammar); malformed
#                  `t?ue`, `true!`
#            int   in-range min, max and default; out-of-range min-1 and max+1 where they are 32-bit, and one past the 32-bit edge
#                  where the range reaches it; malformed +1, 01, -0, 1x, 0x10, 1.5
#            enum  in-range every value; out-of-range a word of the value grammar that is not a value, short and long; malformed the
#                  first value in upper case (or `A`), `x y`, `x!`
#            text  in-range the empty value, a short value and one of exactly max_len (when max_len is at most CASE_TEXT_MAX); out-of-range
#                  one byte over max_len (same bound); malformed a value holding a DEL byte and one holding a non-ASCII byte
#          A text option whose max_len is over CASE_TEXT_MAX has no out-of-range case, and fails (4) with that said: a value that long is
#          not run here.
#          The run's arguments come from the sidecar too: `--mod-folder` the first folder of `mods` (`--mod-base` for `base`; nothing for
#          `any` or no `mods`), `--exe-build` the first label of `exe_builds` (nothing for `any`).
#          The run is of the module's sources as given to the recorder's build: a consumer builds it from the sources it ships (a for-play
#          manifest); a read made only by a test build is not in that run, and an option that only a test build reads is not declared in
#          the for-play sidecar.
#          Usage: check-option-reads.py --manifest FILE --bin-dir DIR [--root DIR] [--work DIR] [--cases FILE] [--write-cases FILE]
#                 --root      the tree the manifest's paths are read in (default: the current directory)
#                 --work      where the case configurations are written (default: DIR/option-reads)
#                 --cases     a case list (JSON lines: {"module": STEM, "config": null | {KEY: VALUE, ...}}) instead of the generated one
#                 --write-cases  write the generated case list there and stop (exit 0), running nothing
#          Exit 0 ok, 1 a fault, 2 bad usage or an unreadable file.
# Authors: Matt Modene (@mattmodene)

import argparse
import importlib.util
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
CLASSES = ("in-range", "out-of-range", "malformed")
INT32_MIN, INT32_MAX = -2147483648, 2147483647
CASE_TEXT_MAX = 4000            # the longest text case run here: below the recorder's value capacity (tools/option-reads.cpp kValueCap)
RUN_TIMEOUT = 120               # seconds for one run of a recorder
INT_FORM = re.compile(r"^-?(0|[1-9][0-9]*)$")
BOOL_WORD = re.compile(r"^[A-Za-z0-9]+$")
ENUM_VALUE = re.compile(r"^[a-z0-9._-]+$")
PRINTABLE = re.compile(r"^[\x20-\x7e]*$")


def _load_reader():
    """The kit's one sidecar reader (tools/check-sidecars.py, beside this file): no second reader of the format is written here."""
    spec = importlib.util.spec_from_file_location("kit_check_sidecars", os.path.join(HERE, "check-sidecars.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


sidecars = _load_reader()


def classify(option, value):
    """The class of VALUE under OPTION's declared grammar (SDK-004 item 7): `in-range`, `out-of-range` or `malformed`."""
    t = option.get("type")
    if t == "bool":
        if value in ("true", "false"):
            return "in-range"
        return "out-of-range" if BOOL_WORD.match(value) else "malformed"
    if t == "int":
        if not INT_FORM.match(value) or value == "-0":
            return "malformed"
        lo, hi = int(option.get("min", INT32_MIN)), int(option.get("max", INT32_MAX))
        return "in-range" if lo <= int(value) <= hi else "out-of-range"
    if t == "enum":
        if not ENUM_VALUE.match(value):
            return "malformed"
        return "in-range" if value in option.get("values", "").split(",") else "out-of-range"
    if t == "text":
        if not PRINTABLE.match(value) or value[:1] in (" ", "\t") or value[-1:] in (" ", "\t"):
            return "malformed"
        return "in-range" if len(value) <= int(option.get("max_len", "0")) else "out-of-range"
    return "malformed"


def option_values(option):
    """The generated values of one option, in the order they are run (see the header)."""
    t = option.get("type")
    if t == "bool":
        return ["true", "false", "TRUE", "yes", "1", "z" * 300, "t?ue", "true!"]
    if t == "int":
        lo, hi = int(option["min"]), int(option["max"])
        vals = [str(lo), str(hi), option["default"]]
        vals += [str(lo - 1)] if lo > INT32_MIN else ["-2147483649"]
        vals += [str(hi + 1)] if hi < INT32_MAX else ["2147483648"]
        vals += ["+1", "01", "-0", "1x", "0x10", "1.5"]
    elif t == "enum":
        values = option["values"].split(",")
        other = "zz-not-a-value"
        while other in values:
            other += "-x"
        upper = values[0].upper() if values[0].upper() != values[0] else "A"
        vals = values + [other, other + "-" + "y" * 300, upper, "x y", "x!"]
    elif t == "text":
        n = int(option["max_len"])
        vals = ["", "a" * min(n, 8)]
        if n <= CASE_TEXT_MAX:
            vals += ["a" * n, "a" * (n + 1)]
        vals += ["a\x7fb", "a\xe9b"]
    else:
        return []
    out = []
    for v in vals:            # one run per distinct value
        if v not in out:
            out.append(v)
    return out


def make_cases(stem, model):
    cases = [{"module": stem, "config": None}, {"module": stem, "config": {}}]
    for key in sorted(model["options"]):
        for v in option_values(model["options"][key]):
            cases.append({"module": stem, "config": {key: v}})
    return cases


def run_args(model):
    m = model["module"]
    args = []
    mods = [x for x in m.get("mods", "any").split(",") if x]
    if mods and mods[0] != "any":
        args += ["--mod-base"] if mods[0].lower() == "base" else ["--mod-folder", mods[0]]
    builds = m.get("exe_builds", "any").split(",")
    if builds and builds[0] not in ("any", ""):
        args += ["--exe-build", builds[0]]
    return args


def config_text(stem, config):
    lines = ["[%s]" % stem, "enabled=true"]
    lines += ["%s=%s" % (k, v) for k, v in sorted(config.items())]
    return ("\n".join(lines) + "\n").encode("latin-1")


def _unescape(text):
    return re.sub(r"\\x([0-9a-f]{2})", lambda mm: chr(int(mm.group(1), 16)), text)


def parse_run(out):
    """The recorder's lines: {"init": bool, "phases": str, "reads": [(key, status, len, value, cut)], "dropped": bool}."""
    run = {"init": False, "phases": "none", "reads": [], "dropped": False, "config": None}
    for line in out.splitlines():
        if line.startswith("init="):
            run["init"] = line == "init=1"
        elif line.startswith("phases="):
            run["phases"] = line[len("phases="):]
        elif line.startswith("reads-dropped="):
            run["dropped"] = True
        elif line.startswith("config=rejected"):
            run["config"] = line
        elif line.startswith("read "):
            mm = re.match(r"^read key=(\S*)( key-cut=1)? status=(\S+) len=([0-9]+) value=(\S*)$", line)
            if mm is None:
                run["reads"].append(("", "unparsed", 0, "", True))
                continue
            run["reads"].append((_unescape(mm.group(1)), mm.group(3), int(mm.group(4)), _unescape(mm.group(5)), mm.group(2) is not None))
    return run


def describe_case(config):
    if config is None:
        return "no configuration"
    if not config:
        return "the section alone"
    return ", ".join("%s=%r" % (k, v if len(v) <= 24 else v[:12] + "...(%d bytes)" % len(v)) for k, v in sorted(config.items()))


def evaluate(stem, model, runs):
    """Every fault of one module's runs: [(config, run)] -> [line]."""
    faults = []
    declared = model["options"]
    read_keys = {}
    covered = {k: set() for k in declared}
    for config, run in runs:
        where = describe_case(config)
        if run.get("error"):
            faults.append("%s: run-failed: %s: %s" % (stem, where, run["error"]))
            continue
        if not run["init"]:
            faults.append("%s: init-not-run: %s: module_init never ran (phases %s), so the run proves nothing about the module's reads"
                          % (stem, where, run["phases"]))
            continue
        if run["dropped"]:
            faults.append("%s: run-failed: %s: the module made more option_get calls than the recorder keeps" % (stem, where))
        for key, status, length, value, cut in run["reads"]:
            if cut:
                faults.append("%s: undeclared-read: %s: a null, unparsed or over-long key was asked for" % (stem, where))
                continue
            read_keys.setdefault(key, where)
            if key in declared and config and key in config:
                want = config[key]
                answered = (status == "ok" and value == want) or (status == "buffer" and length == len(want.encode("latin-1")))
                if answered:
                    covered[key].add(classify(declared[key], want))
    for key in sorted(read_keys):
        if key not in declared:
            near = [d for d in declared if d.lower() == key.lower()]
            faults.append("%s: undeclared-read: the module asks option_get for %r (%s) and the sidecar declares no [option.%s]%s"
                          % (stem, key, read_keys[key], key, " (it declares %r: keys are spelled exactly)" % near[0] if near else ""))
    for key in sorted(declared):
        if key not in read_keys:
            faults.append("%s: never-read: [option.%s] is declared and no run read it" % (stem, key))
            continue
        for cls in CLASSES:
            if cls not in covered[key]:
                extra = ""
                if (declared[key].get("type") == "text" and cls == "out-of-range" and declared[key].get("max_len", "0").isdigit()
                        and int(declared[key]["max_len"]) > CASE_TEXT_MAX):
                    extra = " (max_len is over %d, the longest value run here)" % CASE_TEXT_MAX
                faults.append("%s: grammar-case-missing: option %s: no run read a value of class %s under its %s grammar%s"
                              % (stem, key, cls, declared[key].get("type"), extra))
    return faults, sorted(read_keys)


def run_case(binary, stem, config, args, work, n):
    cmd = [binary] + args
    if config is not None:
        path = os.path.join(work, "%s-%03d.ini" % (stem, n))
        with open(path, "wb") as f:
            f.write(config_text(stem, config))
        cmd += ["--config", path]
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=RUN_TIMEOUT)
    except (OSError, subprocess.TimeoutExpired) as e:
        return {"error": "the recorder did not run: %s" % e}
    out = p.stdout.decode("latin-1")
    run = parse_run(out)
    if p.returncode != 0:
        why = run["config"] or (p.stderr.decode("latin-1", "replace").strip().splitlines() or ["no output"])[-1]
        return {"error": "the recorder exited %d (%s)" % (p.returncode, why)}
    return run


def read_cases(path):
    cases = []
    with open(path, "r", encoding="utf-8") as f:
        for n, line in enumerate(f, 1):
            if not line.strip():
                continue
            c = json.loads(line)
            if not isinstance(c, dict) or not isinstance(c.get("module"), str) or not (c.get("config") is None or isinstance(c["config"], dict)):
                raise ValueError("%s line %d: expected {\"module\": STEM, \"config\": null | {KEY: VALUE}}" % (path, n))
            cases.append(c)
    return cases


def main(argv):
    ap = argparse.ArgumentParser(prog="check-option-reads.py", add_help=False)
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--bin-dir", required=True)
    ap.add_argument("--root", default=".")
    ap.add_argument("--work")
    ap.add_argument("--cases")
    ap.add_argument("--write-cases")
    try:
        a = ap.parse_args(argv)
        man = sidecars.parse_manifest(a.manifest)
        given = read_cases(a.cases) if a.cases else None
    except (SystemExit, ValueError, OSError) as e:
        print("check-option-reads: %s" % (e if not isinstance(e, SystemExit) else "bad usage"), file=sys.stderr)
        return 2
    work = a.work or os.path.join(a.bin_dir, "option-reads")
    faults, summary, generated = [], [], []
    for src, _ in man["sidecar"]:
        stem = os.path.basename(src)[:-len(".module.ini")] if src.endswith(".module.ini") else None
        if stem is None:
            faults.append("%s: a sidecar source is named <name>.module.ini" % src)
            continue
        try:
            text = sidecars.read(os.path.join(a.root, src)).decode("ascii")
        except (OSError, UnicodeDecodeError) as e:
            faults.append("%s: cannot read %s: %s" % (stem, src, e))
            continue
        model, sf = sidecars.read_sidecar(text, stem)
        if sf:
            faults.append("%s: the sidecar is not readable (%s); check-sidecars names every fault" % (stem, sf[0]))
            continue
        cases = [c for c in given if c["module"] == stem] if given is not None else make_cases(stem, model)
        if a.write_cases:
            generated += cases
            continue
        binary = os.path.join(a.bin_dir, "option-reads-" + stem)
        if not os.path.isfile(binary):
            faults.append("%s: no recorder %s (mk/sidecars.mk builds one per `sd_module` line)" % (stem, binary))
            continue
        os.makedirs(work, exist_ok=True)
        args = run_args(model)
        runs = [(c["config"], run_case(binary, stem, c["config"], args, work, n)) for n, c in enumerate(cases)]
        mf, keys = evaluate(stem, model, runs)
        faults += mf
        summary.append("%s: %d run(s), %s read, %d option(s) declared" % (
            stem, len(runs), ", ".join(keys) if keys else "no key", len(model["options"])))
    if not man["sidecar"]:
        faults.append("no-modules: the manifest %s names no `sidecar` line, so no module was run (a run that checks nothing is not a pass)"
                      % a.manifest)
    if a.write_cases:
        with open(a.write_cases, "w", encoding="utf-8") as f:
            for c in generated:
                f.write(json.dumps(c, sort_keys=True) + "\n")
        return 0
    if faults:
        for line in faults:
            print("check-option-reads: " + line)
        return 1
    for line in summary:
        print("check-option-reads: " + line)
    print("check-option-reads: every key each module read is a declared option, and every declared option was read in-range, "
          "out-of-range and malformed")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

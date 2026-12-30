#!/usr/bin/env python3
# tests/tools/test_sidecar_corpus.py
#
# Purpose: `make test-sidecar-corpus` (CML-005 item 8c; CEF-004 part A item 5 and SDK-004 item 10, route R1 "Sequencing"): a kit file of role
#          `gate-fixture`, generalised from civ4-engine-fixes' test of the same name. It runs the kit's reader, `read_sidecar` of
#          tools/check-sidecars.py, over every case of the loader's module-sidecar conformance corpus (tests/fixtures/sidecar-corpus/ beside
#          this file's tests/ directory: in the loader's own tree, or vendored and pinned under a consumer's vendor/loader/) and compare, case by case, its
#          verdict, its first reason word, the line it names (SDK-004 item 4) and (for an accepted file) its records, rendered as the corpus's
#          `key=value` lines, with the case's `.expect`. The corpus is the loader's; this runner never edits it and never links the loader's
#          reference reader (SDK-004 item 10).
#          Every disagreement is a finding, owned by one side or by an open choice (README of the corpus, "Rules the reference reader
#          fixes where the record is open"). The findings are listed in tests/tools/sidecar-corpus-findings.txt, one line per
#          disagreement; the run FAILS on a disagreement that is not listed and on a listed one that no longer occurs, so a new
#          disagreement cannot arrive unseen and a fixed one is removed from the list in the change that fixes it. When the list is
#          empty the reader agrees with every case and the "reference reader not built" notes may go (CEF-004, AGENTS.md).
#          Kinds: verdict (accepted against refused), reason (the first fault's reason word differs; `+later` when the expected word is
#          among the later faults, i.e. only the order differs), line (the reader names a line and it is another), records (both accept,
#          the record lines differ). The line is compared for every refusal: the corpus's `line=` (0 for a fault about the whole file, where the
#          reader names none) against the line the reader's first fault names.
#          Also checked, as the corpus README step 3 and 4 require: every `.module.ini` has a `.expect` and the reverse, the denominator
#          is the corpus's own count, every reason word of the README has a case and no `.expect` names another, and the corpus's own
#          PIN.txt holds (`files` and `corpus-sha256`).
#          The corpus is not a kit file, so in the kit-only tree (`make selftest-build-kit`) there is none: without --require the run says
#          SKIPPED and exits 0; the make target passes --require, so a tree that should hold the corpus and does not fails.
#          Usage: test_sidecar_corpus.py [--require] [--print]   (--print writes the findings lines to stdout and exits 0)
#          Exit 0 the findings list is exactly what the run found (or the corpus is absent and not required), 1 it is not, 2 a corpus that
#          cannot be read or one that is required and absent.
# Authors: Matt Modene (@mattmodene)

import argparse
import hashlib
import importlib.util
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))        # the loader's root, or vendor/loader/ of a consumer
CORPUS = os.path.join(REPO, "tests", "fixtures", "sidecar-corpus")
FINDINGS = os.path.join(HERE, "sidecar-corpus-findings.txt")

REASONS = (
    "bad-encoding syntax-error key-outside-section conflicting-key unknown-section duplicate-section missing-section unknown-key "
    "missing-key unsupported-format bad-name bad-file bad-version bad-abi bad-title bad-source bad-target-kind bad-effect bad-state "
    "bad-needs bad-mod-scope bad-exe-builds bad-capabilities bad-summary bad-arena-budget bad-default-order bad-requires bad-mods bad-confirmed-builds "
    "file-mismatch bad-guid bad-age bad-mod bad-identity-count inconsistent bad-option-name reserved-option bad-option-type "
    "bad-option-default bad-option-title bad-option-exposure bad-option-min bad-option-max bad-option-values bad-option-max-len "
    "bad-option-summary bad-option-key").split()

MODULE_ORDER = ("format", "name", "file", "version", "abi_required", "title", "source", "target_kind", "effect", "state", "needs",
                "mod_scope", "exe_builds", "capabilities", "summary", "arena_budget_bytes", "default_order", "requires", "mods",
                "confirmed_builds")
OPTION_ORDER = ("type", "default", "title", "exposure", "min", "max", "values", "max_len", "summary")


def load_reader():
    spec = importlib.util.spec_from_file_location("check_sidecars", os.path.join(REPO, "tools", "check-sidecars.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def records(model):
    """The corpus's shared record form (corpus README, "<case>.expect"), made from this reader's model."""
    out = ["verdict=ok"]
    m = model["module"]
    for k in MODULE_ORDER:
        if k in m:
            out.append("module.%s=%s" % (k, m[k]))
    for n, (iid, ident) in enumerate(model["identities"].items(), 1):
        out.append("identity.%d.id=%s" % (n, iid))
        for k in ("guid", "age", "mod"):
            out.append("identity.%d.%s=%s" % (n, k, ident.get(k, "")))
    for n, (okey, o) in enumerate(model["options"].items(), 1):
        out.append("option.%d.key=%s" % (n, okey))
        for k in OPTION_ORDER:
            if k in o:
                out.append("option.%d.%s=%s" % (n, k, o[k]))
    return "\n".join(out) + "\n"


def verdict_of(reader, data, stem):
    """(reason, line or None, records text or None). The bytes are read whole and passed as latin-1, so the reader's own printable-ASCII
    test (not a decode error) is what refuses a byte-order mark or a non-ASCII byte."""
    model, faults = reader.read_sidecar(data.decode("latin-1"), stem)
    if not faults:
        return None, None, records(model), []
    first = faults[0]
    reason = first.split(":", 1)[0]
    m = re.match(r"^[a-z0-9-]+: line (\d+)\b", first)
    return reason, (int(m.group(1)) if m else None), None, [f.split(":", 1)[0] for f in faults]


def parse_expect(text):
    kv = [ln.split("=", 1) for ln in text.split("\n") if ln]
    return dict(kv), text


def corpus_hash(root):
    """The corpus's own pin: sha256 of `<file sha256>  <path>\\n` lines, every file but PIN.txt, in byte order of the path."""
    rows = []
    for dp, _dn, fn in os.walk(root):
        for n in fn:
            full = os.path.join(dp, n)
            rel = os.path.relpath(full, root).replace(os.sep, "/")
            if rel == "PIN.txt":
                continue
            with open(full, "rb") as f:
                rows.append((rel.encode(), hashlib.sha256(f.read()).hexdigest()))
    rows.sort()
    text = "".join("%s  %s\n" % (h, p.decode()) for p, h in rows)
    return len(rows), hashlib.sha256(text.encode()).hexdigest()


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--require", action="store_true")
    ap.add_argument("--print", action="store_true", dest="print_only")
    args = ap.parse_args(argv)
    corpus = CORPUS
    if not os.path.isdir(corpus):
        if args.require:
            print("test_sidecar_corpus: the corpus %s is absent" % corpus, file=sys.stderr)
            return 2
        print("test_sidecar_corpus: SKIPPED: no corpus at %s (it is not a kit file)" % corpus)
        return 0
    cases_dir = os.path.join(corpus, "cases")
    try:
        names = sorted(os.listdir(cases_dir))
    except OSError as exc:
        print("test_sidecar_corpus: cannot read %s: %s" % (cases_dir, exc), file=sys.stderr)
        return 2
    problems = []
    inis = {n[:-len(".module.ini")] for n in names if n.endswith(".module.ini")}
    exps = {n[:-len(".expect")] for n in names if n.endswith(".expect")}
    for n in sorted(inis - exps):
        problems.append("%s: a .module.ini with no .expect" % n)
    for n in sorted(exps - inis):
        problems.append("%s: an .expect with no .module.ini" % n)
    stray = [n for n in names if not (n.endswith(".module.ini") or n.endswith(".expect"))]
    for n in stray:
        problems.append("cases/%s: neither a .module.ini nor an .expect" % n)
    try:
        with open(os.path.join(corpus, "PIN.txt"), "r", encoding="ascii") as f:
            pin = dict(ln.split(": ", 1) for ln in f.read().split("\n") if ln and not ln.startswith("#"))
        count, digest = corpus_hash(corpus)
        if int(pin["files"]) != count or pin["corpus-sha256"] != digest:
            problems.append("the corpus does not match its own PIN.txt (files %s against %d; corpus-sha256 %s against %s)"
                            % (pin["files"], count, pin["corpus-sha256"], digest))
    except (OSError, KeyError, ValueError) as exc:
        print("test_sidecar_corpus: cannot read the corpus pin: %s" % exc, file=sys.stderr)
        return 2

    reader = load_reader()
    found = []                       # (case, kind, expected, got)
    seen_reasons = set()
    accepted = rejected = 0
    for case in sorted(inis & exps):
        with open(os.path.join(cases_dir, case + ".module.ini"), "rb") as f:
            data = f.read()
        with open(os.path.join(cases_dir, case + ".expect"), "rb") as f:
            exp, exp_text = parse_expect(f.read().decode("ascii"))
        reason, line, rec, all_reasons = verdict_of(reader, data, case)
        if exp["verdict"] == "ok":
            accepted += 1
            if reason is not None:
                found.append((case, "verdict", "ok", "reject %s" % reason))
            elif rec != exp_text:
                want, got = exp_text.split("\n"), rec.split("\n")
                diff = next((i for i in range(max(len(want), len(got)))
                             if (want[i] if i < len(want) else None) != (got[i] if i < len(got) else None)), 0)
                found.append((case, "records", want[diff] if diff < len(want) else "(end)", got[diff] if diff < len(got) else "(end)"))
            continue
        rejected += 1
        seen_reasons.add(exp["reason"])
        if rec is not None:
            found.append((case, "verdict", "reject %s" % exp["reason"], "ok"))
        elif reason != exp["reason"]:
            later = "+later" if exp["reason"] in all_reasons else ""
            found.append((case, "reason" + later, exp["reason"], reason))
        elif (line or 0) != int(exp["line"]):
            # SDK-004 item 4: each verdict names its line, 0 for a fault about the whole file; the reader names a line exactly then.
            found.append((case, "line", "%s line %s" % (exp["reason"], exp["line"]), "line %s" % (line if line is not None else "none")))
    for w in sorted(set(REASONS) - seen_reasons):
        problems.append("reason word %s has no case" % w)
    for w in sorted(seen_reasons - set(REASONS)):
        problems.append("an .expect names %s, which is not a reason word of the corpus README" % w)

    lines = ["%s\t%s\t%s\t%s" % f for f in found]
    if args.print_only:
        print("\n".join(lines))
        print("# cases %d accepted %d rejected %d disagreements %d" % (accepted + rejected, accepted, rejected, len(found)), file=sys.stderr)
        return 0
    try:
        with open(FINDINGS, "r", encoding="ascii") as f:
            # A line is `case TAB kind TAB expected TAB got TAB owner`; the fifth field (which side the disagreement is for, or the open
            # choice it falls on) is the finding's classification and is not compared.
            known = ["\t".join(ln.split("\t")[:4]) for ln in f.read().split("\n") if ln and not ln.startswith("#")]
    except OSError as exc:
        print("test_sidecar_corpus: cannot read %s: %s" % (FINDINGS, exc), file=sys.stderr)
        return 2
    for ln in sorted(set(lines) - set(known)):
        problems.append("NEW disagreement, not in sidecar-corpus-findings.txt: %s" % ln.replace("\t", " | "))
    for ln in sorted(set(known) - set(lines)):
        problems.append("STALE finding (the reader now agrees, or the case is gone): %s" % ln.replace("\t", " | "))
    print("test_sidecar_corpus: %d cases (%d accepted, %d rejected), %d disagreements (all listed: %s)"
          % (accepted + rejected, accepted, rejected, len(found), "yes" if not problems else "no"))
    for p in problems:
        print("FAIL %s" % p)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

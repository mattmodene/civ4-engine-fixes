#!/usr/bin/env python3
"""tools/check-manager-contract.py

Purpose: the gate that holds the harness's copy of civ4ml-manager's client-contract fixtures (CMM-011 Appendix A.7, CEF-007) equal to
         the manager's own. The fake manager of the harness tests (tests/harness/fake_manager.py) plays back the files in
         tests/harness/manager-contract/; the manager's own tests produce them, in its tests/data/harness-contract/. A drift between
         the two means the harness is tested against output the real binary no longer prints: the set of `*.json` files must be the
         same and every file the same bytes.
Authors: Matt Modene (@mattmodene)

Usage:
  tools/check-manager-contract.py [--manager-repo DIR] [--ours DIR]   compare (default: $CIV4ML_MANAGER_REPO, else ../civ4ml-manager)
  tools/check-manager-contract.py --selftest                           prove a changed, a missing and an extra file each fail

Exit status: 0 the copies agree; 1 they differ (each difference named); 2 the check could not run (no manager checkout: a missing
checkout fails, it is never a skip). Standard library only; reads files, writes only in --selftest's own temporary folder.
"""

from __future__ import annotations

import argparse
import os
import pathlib
import shutil
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
OURS = ROOT / "tests" / "harness" / "manager-contract"
THEIRS_REL = pathlib.Path("tests") / "data" / "harness-contract"


def fixtures(folder: pathlib.Path) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in sorted(folder.glob("*.json")) if p.is_file()}


def differences(ours: pathlib.Path, theirs: pathlib.Path) -> list[str]:
    a, b = fixtures(ours), fixtures(theirs)
    out = [f"{n}: in the manager's fixtures, not in the harness's copy" for n in sorted(set(b) - set(a))]
    out += [f"{n}: in the harness's copy, not in the manager's fixtures" for n in sorted(set(a) - set(b))]
    out += [f"{n}: the bytes differ" for n in sorted(set(a) & set(b)) if a[n] != b[n]]
    if not b:
        out.append(f"{theirs} holds no fixture")
    return out


def check(ours: pathlib.Path, repo: pathlib.Path) -> int:
    theirs = repo / THEIRS_REL
    if not theirs.is_dir():
        print(f"check-manager-contract: the civ4ml-manager checkout is missing ({theirs} not found); set CIV4ML_MANAGER_REPO or "
              "--manager-repo to it", file=sys.stderr)
        return 2
    bad = differences(ours, theirs)
    for line in bad:
        print(f"check-manager-contract: {line}", file=sys.stderr)
    if bad:
        print(f"check-manager-contract: FAIL: copy {theirs}/*.json into {ours} and update the client in the same change "
              "(CMM-011 A.7)", file=sys.stderr)
        return 1
    print(f"check-manager-contract: ok ({len(fixtures(ours))} fixtures equal to {theirs})")
    return 0


def selftest() -> int:
    with tempfile.TemporaryDirectory(prefix="cmc-selftest-") as tmp:
        base = pathlib.Path(tmp)
        repo, ours = base / "manager", base / "ours"
        (repo / THEIRS_REL).mkdir(parents=True)
        ours.mkdir()
        for name, text in (("a.json", '{"format":1}\n'), ("b.json", '{"format":1,"outcome":"x"}\n')):
            (repo / THEIRS_REL / name).write_text(text)
            (ours / name).write_text(text)
        results = {"clean": differences(ours, repo / THEIRS_REL) == []}
        (ours / "a.json").write_text('{"format":2}\n')
        results["changed"] = differences(ours, repo / THEIRS_REL) == ["a.json: the bytes differ"]
        shutil.copyfile(repo / THEIRS_REL / "a.json", ours / "a.json")
        (ours / "b.json").rename(base / "b.json")
        results["missing"] = differences(ours, repo / THEIRS_REL) == ["b.json: in the manager's fixtures, not in the harness's copy"]
        (base / "b.json").rename(ours / "b.json")
        (ours / "c.json").write_text("{}\n")
        results["extra"] = differences(ours, repo / THEIRS_REL) == ["c.json: in the harness's copy, not in the manager's fixtures"]
        results["no checkout"] = check(ours, base / "absent") == 2
    for name, ok in results.items():
        print(f"check-manager-contract selftest: {name}: {'ok' if ok else 'FAILED'}")
    return 0 if all(results.values()) else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Hold the harness's copy of civ4ml-manager's contract fixtures equal to the manager's own.")
    ap.add_argument("--manager-repo", type=pathlib.Path, default=None,
                    help="the civ4ml-manager checkout (default: $CIV4ML_MANAGER_REPO, else the sibling ../civ4ml-manager)")
    ap.add_argument("--ours", type=pathlib.Path, default=OURS, help="the harness's copy (default: tests/harness/manager-contract)")
    ap.add_argument("--selftest", action="store_true", help="prove a changed, a missing and an extra fixture each fail")
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()
    repo = args.manager_repo or pathlib.Path(os.environ.get("CIV4ML_MANAGER_REPO") or ROOT.parent / "civ4ml-manager")
    return check(args.ours, repo)


if __name__ == "__main__":
    raise SystemExit(main())

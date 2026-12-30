"""The plan for the tall and marker saves: sizes, plots, the size policy's plan, the marker plots, save names,
and the checks that can be made without the game. Prints the table (for the runbook and the operator script) and the
exact driver commands. Launches nothing, writes nothing.

Sizes come from FIX-001 (Spike and Verification Obligations; The Deterministic Overlay-Alignment Test). The scale and
block come from civ4-engine-fixes' tests/minimap/size_policy_vectors.txt through the driver's own `size_plan`, never
from a copy here; a grid with no line there is reported (add the line by running the C++ policy, not by computing it).

Usage:  python3 -I saves_plan.py [--saves-dir DIR] [--table | --commands]
"""

from __future__ import annotations

import argparse
import dataclasses
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))  # python3 -I does not add the script folder: the harness folder

import markers as s  # noqa: E402
import probe_size  # noqa: E402

MEMORY_KNOWN_GOOD = 52_224    # 256x204 loads
MEMORY_KNOWN_BAD = 65_280     # 320x204 fails with a memory allocation error (the size probe's own findings, docs/minimap-engine-findings.md)
SAVE_EXT = ".CivBeyondSwordSave"


@dataclasses.dataclass(frozen=True)
class Entry:
    name: str          # the empty save made by make-save
    w: int
    h: int
    case: str          # which FIX-001 case it serves
    probe: str         # "stock" (land block in the lower rows: orientation is visible) or "landfull" (markers)
    markers: str | None = None   # place-markers --name, when the overlay test uses this size

    @property
    def plots(self) -> int:
        return self.w * self.h


# Order: smallest risk first. The tall plain saves use the stock probe (an asymmetric picture shows orientation);
# the marker maps use the land-to-the-top variant (every marker plot is land, no snapping).
PLAN: tuple[Entry, ...] = (
    Entry("civml-tall-232x208", 232, 208, "208 rows (tall, wide, scale 8)", "stock"),
    Entry("civml-tall-128x300", 128, 300, "300 rows (tall, scale 6)", "stock"),
    Entry("civml-tall-128x400", 128, 400, "400 rows (tall, scale 5)", "stock"),
    Entry("civml-mk-132x88", 132, 88, "overlay control (fits stock; module disabled run)", "landfull", "civml-mk-132x88"),
    Entry("civml-mk-256x204", 256, 204, "overlay, 204 rows (stock path unchanged), 52k", "landfull", "civml-mk-256x204"),
    Entry("civml-mk-400x128", 400, 128, "overlay, wide", "landfull", "civml-mk-400x128"),
    Entry("civml-mk-232x224", 232, 224, "overlay, above 207 rows", "landfull", "civml-mk-232x224"),
    Entry("civml-mk-128x400", 128, 400, "overlay, tall", "landfull", "civml-mk-128x400"),
)

# Existing saves that already serve a case (checked against the game's folder).
EXISTING = {
    "civml-spike-wide-232x204": (232, 204, "the 232-wide case"),
    "civml-spike-204rows-128x204": (128, 204, "the 204-row case (stock path)"),
    "civml-spike-52k": (256, 204, "the 52,000-plot case"),
}


def problems(entries: tuple[Entry, ...] = PLAN, saves_dir: pathlib.Path | None = None,
             engine_fixes: pathlib.Path = s.DEFAULT_ENGINE_FIXES) -> list[str]:
    """What is wrong with the plan before any game runs: a size the probe cannot make, no size-policy line for a
    marker grid, a plot count past the known memory failure, a name used twice or already present in the saves."""
    out: list[str] = []
    names = [n for e in entries for n in (e.name,) + ((e.markers + "-baseline", e.markers + "-markers") if e.markers else ())]
    for n in sorted({n for n in names if names.count(n) > 1}):
        out.append(f"the name {n} is used twice")
    vectors = s.size_vectors(engine_fixes)
    for e in entries:
        try:
            probe_size.parse_probe_size(f"{e.w}x{e.h}")
        except s.HarnessError as exc:
            out.append(f"{e.name}: {exc}")
        if e.plots >= MEMORY_KNOWN_BAD:
            out.append(f"{e.name}: {e.plots} plots is at or over the known memory failure ({MEMORY_KNOWN_BAD})")
        elif e.plots > MEMORY_KNOWN_GOOD:
            out.append(f"{e.name}: {e.plots} plots is over the largest map known to load ({MEMORY_KNOWN_GOOD})")
        if e.markers and (e.w, e.h) not in vectors:
            out.append(f"{e.name}: no size-policy vector line for {e.w}x{e.h} (place-markers needs one)")
    if saves_dir is not None:
        for n in names:
            if (saves_dir / (n + SAVE_EXT)).exists():
                out.append(f"{n} already exists in {saves_dir}; nothing is overwritten (pick another name)")
    return out


def table(entries: tuple[Entry, ...] = PLAN, engine_fixes: pathlib.Path = s.DEFAULT_ENGINE_FIXES) -> str:
    vectors = s.size_vectors(engine_fixes)
    rows = ["| Save | Width x height | Plots | Plan (scale, block) | Marker plots (x, y) | Serves |",
            "|---|---|---|---|---|---|"]
    for e in entries:
        plan = vectors.get((e.w, e.h))
        mk = ", ".join(f"({x}, {y})" for x, y in s.marker_plots(e.w, e.h)) if e.markers else "none"
        rows.append(f"| `{e.name}` | {e.w} x {e.h} | {e.plots:,} | {f'{plan[0]}, {plan[1]}' if plan else 'no line'} | {mk} | {e.case} |")
    return "\n".join(rows)


def commands(entries: tuple[Entry, ...] = PLAN) -> str:
    lines = []
    for e in entries:
        src = "" if e.probe == "stock" else " --probe-source <work>/saves-prep/probe/SizeProbe.py"
        lines.append(f"civ4-test spike make-save --run-dir <profile run> --name {e.name} "
                     f"--probe-size {e.w}x{e.h}{src} --dry-run")
    for e in entries:
        if e.markers:
            lines.append(f"civ4-test spike place-markers --map {e.w}x{e.h} --name {e.markers} --dry-run")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--saves-dir", type=pathlib.Path, help="the game's Saves/single folder (checks the names are free)")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--table", action="store_true")
    g.add_argument("--commands", action="store_true")
    args = p.parse_args(argv)
    if args.table:
        print(table())
    elif args.commands:
        print(commands())
    found = problems(saves_dir=args.saves_dir)
    for f in found:
        print("PROBLEM: " + f, file=sys.stderr)
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main())

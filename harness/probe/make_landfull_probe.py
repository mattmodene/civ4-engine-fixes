"""Make the "land to the top" variant of the owner's size probe, for the overlay-alignment marker saves.

Why: FIX-001 puts three of its five marker plots in the upper three quarters of the grid, (W/2, H-3), (3W/4, 3H/4)
and (W/5, H/2). The stock size probe makes land only in a block of max(12, H/4) rows above two ocean rows, so
`civ4-test spike place-markers` finds no land within three plots of those three and stops. The variant changes one line,
the row count of the land block, so land runs from row 2 to row H-3 (the probe's own cap `last = min(.., height-3)`).
Everything else (the size from SIZEPROBE_PLOTS, the file and map script name SizeProbe, the log lines) is
byte for byte the owner's probe, so `make-save --probe-source` installs it under the name the tools expect.

The output goes under the harness's output root (outside every repository) and is never copied into one. Standard library only.

Usage:  python3 -I make_landfull_probe.py [--source PATH] [--out DIR]
"""

from __future__ import annotations

import argparse
import hashlib
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))  # python3 -I does not add the script folder: the harness folder

import config  # noqa: E402

DEFAULT_SOURCE = HERE / "SizeProbe.py"
DEFAULT_OUT = config.saves_run_dir().parent / "probe"
OLD = "    rows = max(MIN_LAND_ROWS, height // 4)\n"
NEW = "    rows = height  # land-to-the-top variant (saves-prep): the cap below ends the block at row height - 3\n"


def make_variant(text: str) -> str:
    """The probe's text with its land block widened to the top of the map. Refuses a source that does not hold the
    expected line exactly once (the probe changed: look before patching)."""
    if text.count(OLD) != 1:
        raise ValueError(f"expected exactly one {OLD.strip()!r} in the probe, found {text.count(OLD)}")
    return text.replace(OLD, NEW)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--source", type=pathlib.Path, default=DEFAULT_SOURCE)
    p.add_argument("--out", type=pathlib.Path, default=DEFAULT_OUT, help="folder for SizeProbe.py (default: <work>/saves-prep/probe)")
    args = p.parse_args(argv)
    if args.source.is_symlink() or not args.source.is_file():
        print(f"not a regular file: {args.source}", file=sys.stderr)
        return 2
    try:
        text = make_variant(args.source.read_text(encoding="utf-8"))
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 3
    target = args.out / args.source.name
    if target.exists():
        print(f"{target} exists; never overwritten (remove it by hand to regenerate)", file=sys.stderr)
        return 4
    args.out.mkdir(parents=True, exist_ok=True)
    with open(target, "x", encoding="utf-8") as fh:
        fh.write(text)
    print(f"wrote {target}\nsha256 {hashlib.sha256(text.encode('utf-8')).hexdigest()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

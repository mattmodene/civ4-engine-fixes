"""Read-only checks of a loader log and of the saves record, for the session script: each is a pass or a fail with the
line that decided it, never a guess. Reads files, prints, writes nothing. Standard library only.

  cap LOG        release build: `fill log: first 4 fills logged, the rest silent` exactly once, after exactly four `fill drawn`
                 lines and with none after it (needs five or more fills in the process; fewer is "not exercised", exit 3)
  disabled LOG   module-off control (the profile does not list the minimap, so no DLL is installed): the loader ran
                 (`config: found=1 enabled=1`), the log names no minimap module (the old `module=minimap not-loaded
                 reason=enabled-false` line is still accepted), and no `create takes over`
  textures LOG   FIX-001 item 5 ceiling: every `texture=WxH` of a create line is at most 64 MiB at 4 bytes a texel
  oracle LOG     stride by the corrected rule (25 on the 208x128 terrain save), phase-x and phase-y at least 12/16, rows complete, failed=0, normal-mismatch=0, max-byte-diff=0, nonflat>0, no `oracle: not run`
  timing LOG     the CIV4CEF-TEST-FILL lines: n, path, rect, us (first fill and unchanged rebuilds)
  trace-shade LOG   row 15 (test build): every logged `CIV4CEF-TEST-TRACE fill` line has shade=0x00000000
  trace-direct LOG  row 15: at least one fill with in-create=0 (a direct caller), each with shade=0x00000000
  trace-tex LOG     row 24: the last `tex at=fill` line shows renderer data, a non-null device texture and a clear fallback flag
  trace-reset LOG [--since-byte N] [--until-byte M]   row 24: at least two complete `reset n= at=enter|exit` pairs between the
                 before and after captures of `spike device-reset` (the byte range its reset-verdict.json records)
  saves          the new saves' name, size, plots, sha256 (checked against the file) and marker plots, as table rows
Exit: 0 pass, 1 fail, 3 not exercised / nothing to check, 2 usage or unreadable file.
"""

from __future__ import annotations

import argparse
import hashlib
import math
import json
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))  # python3 -I does not add the script folder: the harness folder

import config  # noqa: E402

CAP_LINE = "fill log: first 4 fills logged, the rest silent"
DISABLED_LINE = "policy: level=info module=minimap not-loaded reason=enabled-false"
MIB64 = 64 * 1024 * 1024
PASS, FAIL, NOT_EXERCISED = 0, 1, 3


def _lines(text: str) -> list[str]:
    return text.splitlines()


def cap_check(text: str) -> tuple[int, str]:
    lines = _lines(text)
    draws = [i for i, ln in enumerate(lines) if "module=minimap fill drawn" in ln]
    caps = [i for i, ln in enumerate(lines) if CAP_LINE in ln]
    if not caps:
        return (NOT_EXERCISED if len(draws) <= 4 else FAIL,
                f"no cap line; {len(draws)} fill-drawn line(s): " + ("fewer than five fills happened, not exercised"
                                                                     if len(draws) <= 4 else "MORE than four are logged"))
    if len(caps) != 1:
        return FAIL, f"the cap line appears {len(caps)} times, expected once"
    before = [i for i in draws if i < caps[0]]
    after = [i for i in draws if i > caps[0]]
    if after:
        return FAIL, f"{len(after)} fill-drawn line(s) after the cap line (line {after[0] + 1})"
    if len(before) != 4:
        return FAIL, f"{len(before)} fill-drawn line(s) before the cap line, expected four"
    return PASS, f"cap line once (line {caps[0] + 1}) after four fill-drawn lines, none after it"


def disabled_check(text: str) -> tuple[int, str]:
    if "config: found=1 enabled=1" not in text:
        why = "enabled=0" if re.search(r"config: found=\d+ enabled=0", text) else "no config line"
        return FAIL, f"the loader's own config line did not show it running ({why}): the loader may be off, which is not the control"
    if "create takes over" in text:
        return FAIL, "a `create takes over` line appears although the module is off"
    if "module=minimap" in text and DISABLED_LINE not in text:
        return FAIL, "the log names the minimap module although the profile does not list it"
    return PASS, "loader on, minimap not listed (no DLL installed), no takeover"


def texture_check(text: str) -> tuple[int, str]:
    found = re.findall(r"create takes over grid=(\d+)x(\d+) .*?texture=(\d+)x(\d+)", text)
    if not found:
        return NOT_EXERCISED, "no create line"
    worst = max(int(a) * int(b) * 4 for _gw, _gh, a, b in found)
    bad = [f"{gw}x{gh} texture {a}x{b}" for gw, gh, a, b in found if int(a) * int(b) * 4 > MIB64]
    if bad:
        return FAIL, "over the 64 MiB ceiling: " + ", ".join(bad)
    return PASS, f"{len(found)} create line(s); largest planned texture {worst / (1024 * 1024):.1f} MiB (ceiling 64 MiB)"


ORACLE_START_STRIDE, ORACLE_MAX_SAMPLES = 16, 4096     # the test build's config in modules/minimap/module.cpp: {16, 4096, 0}
VERTICES_PER_PLOT = 16                                 # the terrain has 16 * (grid + 1) + 1 vertices a side (FIX-001 Verification)
FULL_PHASES, TERRAIN_GRID = 16, (208, 128)             # the terrain save must reach every slice of a cell on both axes
MIN_PHASES = 12                                        # of 16 slices of a cell, each axis (the task's coverage floor)


def _oracle_stride(image_w: int, image_h: int, coprime_ok) -> int:
    big, s = max(image_w, image_h), ORACLE_START_STRIDE
    while True:
        fits = s >= big or -(-image_w // s) * -(-image_h // s) <= ORACLE_MAX_SAMPLES
        if fits and coprime_ok(s):
            return s
        s += 1


def expected_oracle_stride(image_w: int, image_h: int, grid_w: int, grid_h: int) -> int:
    """The stride of the corrected test build (the G1 correction, sha256 5091ef08...): the smallest from 16 up whose walk fits the
    4096-sample cap and which is coprime to q on each axis, q = image / gcd(image, cells), cells = 16 * (grid + 1) vertex cells.
    A sample's place in its cell then takes q / gcd(s, q) distinct fractions; an axis with q = 1 is unconstrained. On the 208x128
    terrain save (1872x1152) q is 117 and 24, and the stride is 25."""
    cells_x, cells_y = VERTICES_PER_PLOT * (grid_w + 1), VERTICES_PER_PLOT * (grid_h + 1)
    qx, qy = image_w // math.gcd(image_w, cells_x), image_h // math.gcd(image_h, cells_y)
    return _oracle_stride(image_w, image_h, lambda s: (qx <= 1 or math.gcd(s, qx) == 1) and (qy <= 1 or math.gcd(s, qy) == 1))


def expected_oracle_stride_legacy(image_w: int, image_h: int, grid_w: int, grid_h: int) -> int:
    """The rule of the build before the correction (sha256 5349006e...), kept to judge its historical log: coprime to the rounded
    texels per vertex cell, which is 1 on every real save, so the cap alone decided (24 on the terrain save)."""
    cells_x, cells_y = VERTICES_PER_PLOT * (grid_w + 1), VERTICES_PER_PLOT * (grid_h + 1)
    ct_x, ct_y = (image_w + cells_x // 2) // cells_x, (image_h + cells_y // 2) // cells_y
    return _oracle_stride(image_w, image_h, lambda s: (ct_x <= 1 or math.gcd(s, ct_x) == 1) and (ct_y <= 1 or math.gcd(s, ct_y) == 1))


def oracle_check(text: str, legacy: bool = False) -> tuple[int, str]:
    """Judge the oracle line. By default it is the corrected build's: the stride is the new rule's and the line must carry
    `phase-x=<n>/16 phase-y=<n>/16` with both at least 12. `legacy=True` judges a line of the earlier build (no phase fields; the
    old stride rule), which is the historical record of the first D run and says nothing about the vertical blend."""
    lines = [ln for ln in _lines(text) if "CIV4CEF-TEST-ORACLE" in ln]
    if any("oracle: not run" in ln for ln in lines):
        return FAIL, "the oracle did not run: " + next(ln for ln in lines if "oracle: not run" in ln)[:200]
    got = [ln for ln in lines if "oracle: stride=" in ln]
    if not got:
        return NOT_EXERCISED, "no oracle line"
    ln = got[0]
    kv = dict(re.findall(r"([a-z-]+)=(\S+)", ln))
    rows = re.search(r"rows=(\d+)/(\d+)", ln)
    problems = []
    # the image the oracle walked: the create line before it (grid x scale); without one the stride is only checked to be a
    # plausible one (at least the starting stride)
    before = text[:text.find(ln)] if ln in text else text
    made = re.findall(r"create takes over grid=(\d+)x(\d+) scale=(\d+)", before)
    if made:
        gw, gh, sc = (int(v) for v in made[-1])
        rule = expected_oracle_stride_legacy if legacy else expected_oracle_stride
        want_stride = str(rule(gw * sc, gh * sc, gw, gh))
    else:
        want_stride = kv.get("stride", "") if kv.get("stride", "").isdigit() and int(kv["stride"]) >= ORACLE_START_STRIDE else ">= 16"
    for key, want in (("stride", want_stride), ("failed", "0"), ("normal-mismatch", "0"), ("max-byte-diff", "0")):
        if kv.get(key) != want:
            problems.append(f"{key}={kv.get(key)} (want {want})")
    if not rows or rows.group(1) != rows.group(2):
        problems.append(f"rows={rows.group(0) if rows else None} (want complete)")
    if not kv.get("nonflat", "0").isdigit() or int(kv.get("nonflat", "0")) <= 0:
        problems.append(f"nonflat={kv.get('nonflat')} (want > 0)")
    if not legacy:
        # the terrain save is the one the oracle is run on and the one whose coverage is designed to be complete (16 of 16 on
        # both axes); another grid needs the floor only (256x204 reaches 15 of 16 row phases)
        need = FULL_PHASES if made and (int(made[-1][0]), int(made[-1][1])) == TERRAIN_GRID else MIN_PHASES
        for axis in ("x", "y"):
            m = re.search(rf"phase-{axis}=(\d+)/16", ln)
            if not m:
                problems.append(f"phase-{axis} missing (the corrected build logs it; this looks like the earlier build)")
            elif int(m.group(1)) < need:
                problems.append(f"phase-{axis}={m.group(1)}/16 (want at least {need}/16: the blend is not covered)")
    return (FAIL, "; ".join(problems) + " :: " + ln[:300]) if problems else (PASS, ln[:300])


def timing_rows(text: str) -> list[dict]:
    return [{"n": int(n), "path": p, "rect": r, "us": int(us)}
            for n, p, r, us in re.findall(r"CIV4CEF-TEST-FILL n=(\d+) path=(\w+) rect=(\S+) us=(\d+)", text)]


TRACE_MARK = "CIV4CEF-TEST-TRACE"
NOT_A_VALUE = ("unreadable", "n/a")


def trace_fills(text: str) -> list[dict[str, str]]:
    """The test build's fill lines (`CIV4CEF-TEST-TRACE fill n= k= caller-rva=|caller-va= label= in-create= shade= x0= x1= y0= y1= A= B=`,
    modules/minimap/core/fill_trace.h) as key/value dicts, in log order."""
    return [dict(re.findall(r"([\w-]+)=(\S+)", ln.split(f"{TRACE_MARK} fill", 1)[1]))
            for ln in _lines(text) if f"{TRACE_MARK} fill " in ln]


def trace_texes(text: str) -> list[dict[str, str]]:
    """The test build's texture lines (`CIV4CEF-TEST-TRACE tex at=fill|create-end ... why= holder= tex= data= data-set= dev= dev-w=
    dev-h= flag= [changed=] [prev-dev=] [gap-ms=]`) as key/value dicts, in log order."""
    return [dict(re.findall(r"([\w-]+)=(\S+)", ln.split(f"{TRACE_MARK} tex", 1)[1]))
            for ln in _lines(text) if f"{TRACE_MARK} tex " in ln]


def _caller(f: dict[str, str]) -> str:
    return f"caller-rva={f['caller-rva']}" if "caller-rva" in f else f"caller-va={f.get('caller-va', '?')}"


def _word(v: str | None) -> int | None:
    """A trace `0x<8 hex>` word as a number; None for `unreadable`, `n/a`, anything else or absent."""
    return int(v, 16) if v and re.fullmatch(r"0x[0-9a-fA-F]{8}", v) else None   # exactly 8 digits: a line cut short must not read as 0


def trace_shade_check(text: str) -> tuple[int, str]:
    """FIX-001 ledger row 15, the flag half: every fill line of the log text has the raw shade word 0x00000000. One line with another
    value fails and is quoted. Only the logged fills are judged (the test build logs the first 8 in-create and the first 64 direct
    fills in full, then every 64th and 16th), which the message says; a log with no fill line is not exercised."""
    fills = trace_fills(text)
    if not fills:
        return NOT_EXERCISED, "no CIV4CEF-TEST-TRACE fill line"
    bad = [f for f in fills if _word(f.get("shade")) != 0]
    if bad:
        f = bad[0]
        return FAIL, (f"{len(bad)} of {len(fills)} logged fill(s) carry a non-zero or unreadable shade word: n={f.get('n')} "
                      f"in-create={f.get('in-create')} shade={f.get('shade')} {_caller(f)}")
    made = sum(1 for f in fills if f.get("in-create") == "1")
    return PASS, f"{len(fills)} logged fill(s) ({made} inside create, {len(fills) - made} direct): every shade=0x00000000"


def trace_direct_check(text: str) -> tuple[int, str]:
    """FIX-001 ledger row 15, the trigger half: at least one fill that did not run inside the engine's create (`in-create=0`: a direct
    caller), and the shade word on every such fill is 0x00000000. No such line yet is not exercised (the trigger has not run)."""
    direct = [f for f in trace_fills(text) if f.get("in-create") == "0"]
    if not direct:
        return NOT_EXERCISED, "no direct fill (in-create=0) line yet"
    bad = [f for f in direct if _word(f.get("shade")) != 0]
    lead = "; ".join(f"n={f.get('n')} {_caller(f)} label={f.get('label')} shade={f.get('shade')} "
                     f"rect={f.get('x0')},{f.get('x1')},{f.get('y0')},{f.get('y1')} A={f.get('A')} B={f.get('B')}" for f in direct[:3])
    if bad:
        return FAIL, f"{len(bad)} of {len(direct)} direct fill(s) carry a non-zero or unreadable shade word: {lead}"
    return PASS, f"{len(direct)} direct fill(s), shade=0x00000000: {lead}"


def trace_events(text: str) -> list[tuple[str, dict[str, str]]]:
    """The test build's `fill` and `tex` lines together, in log order, as ("fill"|"tex", fields). Lines of other kinds are skipped."""
    out: list[tuple[str, dict[str, str]]] = []
    for ln in _lines(text):
        for kind in ("fill", "tex"):
            if f"{TRACE_MARK} {kind} " in ln:
                out.append((kind, dict(re.findall(r"([\w-]+)=(\S+)", ln.split(f"{TRACE_MARK} {kind}", 1)[1]))))
                break
    return out


def direct_fill_pairs(text: str) -> list[tuple[dict[str, str], dict[str, str] | None]]:
    """Each direct fill (`in-create=0`) with the texture line written for it, in log order; the texture line is None when none is paired.

    The pairing is by order and number, never by the caller's label (a Steam line says `label=none`): `modules/minimap/module.cpp`
    `trace_fill_hook` writes the fill line and then, in the same call, the `tex at=fill` line with the same `n=` (the count of fills
    seen), so a `tex at=fill` line belongs to the fill line IMMEDIATELY before it in the trace (other log lines may lie between) when
    their `n=` is equal. A fill whose line is rate-limited has no fill line but may have a tex line; that tex line follows no
    equal-`n` fill line and is paired with nothing. Residual ambiguity: the trace cannot say WHO called a direct fill, so a direct
    fill the engine makes by itself between the operator's block and the operator's action is indistinguishable from the one the
    operator triggered; the check judges the last direct fill and says how many there were."""
    pairs: list[tuple[dict[str, str], dict[str, str] | None]] = []
    prev: tuple[str, dict[str, str]] | None = None
    for kind, f in trace_events(text):
        if kind == "tex" and f.get("at") == "fill" and prev is not None and prev[0] == "fill" and prev[1].get("n") == f.get("n") \
                and prev[1].get("in-create") == "0" and pairs and pairs[-1][0] is prev[1]:
            pairs[-1] = (prev[1], f)
        if kind == "fill" and f.get("in-create") == "0":
            pairs.append((f, None))
        prev = (kind, f)
    return pairs


_ACCEPTED_ANY = re.compile(r"automation: accepted command=")


def command_slice(text: str, name: str, seq: int) -> str | None:
    """The part of `text` that belongs to one automation command: from just after its `accepted command=<name> seq=<seq>` line to the next
    `accepted` line of any command (or the end). None when that accepted line is not in `text` yet.

    The module calls a fill routine synchronously between its `accepted` line and its `result=called` line, so the fill trace line lies
    BEFORE the result line (seen live, row 15). Anchoring on the accepted line and the seq keeps a fill of an earlier command out (it
    precedes the accepted line) and a fill of a later one out (it follows that command's own accepted line)."""
    m = re.search(rf"automation: accepted command={re.escape(name)} seq={int(seq)}(?!\d).*\n?", text)
    if m is None:
        return None
    rest = text[m.end():]
    nxt = _ACCEPTED_ANY.search(rest)
    return rest if nxt is None else rest[:nxt.start()]


def direct_fills_of_command(text: str, name: str, seq: int) -> list[dict[str, str]]:
    """The direct fills (`in-create=0`) logged within the command's slice (`command_slice`): after its `accepted` line, before or after its
    `result=` line, and before the next command's `accepted` line. Empty when the accepted line is not in `text`. Used by `fix001 provoke`."""
    part = command_slice(text, name, seq)
    return [] if part is None else [f for f in trace_fills(part) if f.get("in-create") == "0"]


RESET_LINE = re.compile(r"CIV4CEF-TEST-TRACE reset n=(\d+) at=(enter|exit)\b")
RESET_OFF = re.compile(r"CIV4CEF-TEST-TRACE reset trace off reason=(\S+)")


def reset_pairs(text: str) -> tuple[int, list[str]]:
    """(complete enter/exit pairs, problems) of the test build's reset lines in `text`: each `at=enter` must be followed by the `at=exit`
    with the same `n=` before the next enter (the routine is never nested); an exit with no open enter, a second enter while one is open
    and an enter left open at the end are each a problem."""
    pairs, problems, open_n = 0, [], None
    for n, at in RESET_LINE.findall(text):
        if at == "enter":
            if open_n is not None:
                problems.append(f"enter n={n} while n={open_n} is still open")
            open_n = n
        elif open_n == n:
            pairs += 1
            open_n = None
        else:
            problems.append(f"exit n={n} with " + (f"n={open_n} open" if open_n else "no open enter"))
    if open_n is not None:
        problems.append(f"enter n={open_n} has no exit")
    return pairs, problems


def trace_reset_check(text: str) -> tuple[int, str]:
    """FIX-001 ledger row 24, the reset itself (the test-build trace of the renderer's reset routine): at least two complete
    `CIV4CEF-TEST-TRACE reset n=<n> at=enter|exit` pairs in `text`, which is the log BETWEEN the before and after captures (the caller cuts
    it; `device-reset` records the byte range). Two, because the mode change and its restore each reset the device. Unbalanced lines fail;
    a `reset trace off` line or no reset line at all is not exercised (the trace is not built or did not arm)."""
    off = RESET_OFF.search(text)
    pairs, problems = reset_pairs(text)
    if problems:
        return FAIL, f"{pairs} complete pair(s), unbalanced reset lines: " + "; ".join(problems[:3])
    if pairs == 0:
        return NOT_EXERCISED, (f"the reset trace is off ({off.group(1)})" if off else "no CIV4CEF-TEST-TRACE reset line in the range")
    if pairs < 2:
        return FAIL, f"only {pairs} complete reset pair in the range (the change and the restore should each reset the device)"
    return PASS, f"{pairs} complete reset pair(s) in the range"


def _byte_slice(path: pathlib.Path, since: int | None, until: int | None) -> str:
    data = path.read_bytes()
    return data[since or 0:until if until is not None else len(data)].decode("utf-8", errors="replace")


def _count(v: str | None) -> int | None:
    return int(v) if v and v.isdigit() else None


def trace_tex_check(text: str) -> tuple[int, str]:
    """FIX-001 ledger row 24, the state half: the `tex at=fill` line PAIRED with the direct fill (`in-create=0`) seen in the log text
    (see `direct_fill_pairs`; with more than one direct fill the last is judged and the count is said). The line is read at the fill's
    entry, so before that fill draws anything. It must show a texture that still has its renderer data, a non-null device texture
    with a non-zero device size, and a clear fallback flag. No renderer data, a null device texture, a pointer with a zero device
    width or height, or a set flag FAILS (the texture is returned with no usable device texture); an `unreadable` field, no direct
    fill yet or a direct fill with no paired line is not exercised. What changed since the previous reading (`changed=`, `prev-dev=`)
    is carried in the message, never judged."""
    pairs = direct_fill_pairs(text)
    if not pairs:
        return NOT_EXERCISED, "no direct fill (in-create=0) yet, so there is no texture line to judge"
    fill, t = pairs[-1]
    many = f"; {len(pairs)} direct fills, the last judged" if len(pairs) > 1 else ""
    if t is None:
        return NOT_EXERCISED, f"the direct fill n={fill.get('n')} has no `tex at=fill` line of its own (an equal n= right after it){many}"
    dev, flag = _word(t.get("dev")), _word(t.get("flag"))
    note = (f"fill n={fill.get('n')} why={t.get('why')} data-set={t.get('data-set')} dev={t.get('dev')} size={t.get('dev-w')}x{t.get('dev-h')} "
            f"flag={t.get('flag')}" + (f" changed={t['changed']}" if "changed" in t else "")
            + (f" prev-dev={t['prev-dev']}" if "prev-dev" in t else "") + many)
    if t.get("data-set") == "no":   # first: the formatter then writes dev, size and flag as `n/a` (the chain ended at a null pointer)
        return FAIL, f"the texture has no renderer data ({note})"
    if any(t.get(k) in NOT_A_VALUE or t.get(k) is None for k in ("data-set", "dev", "flag")):
        return NOT_EXERCISED, f"a field could not be read ({note})"
    if dev is None or dev == 0:
        return FAIL, f"the texture has no device texture ({note})"
    w, h = _count(t.get("dev-w")), _count(t.get("dev-h"))
    if w is None or h is None:
        return NOT_EXERCISED, f"the device size could not be read ({note})"
    if w == 0 or h == 0:
        return FAIL, f"a device texture pointer is set but the device size is {w}x{h} ({note})"
    if flag != 0:
        return FAIL, f"the renderer data's fallback flag is set ({note})"
    return PASS, f"device texture present with a size, fallback flag clear ({note})"


def saves_rows(record_dirs: list[pathlib.Path], marker_dir: pathlib.Path) -> tuple[list[str], list[str]]:
    """(table rows, problems) from the saves records (`*.json` of make-save, multi_maps and place-markers). A record whose
    file is gone or whose sha256 no longer matches is a problem. Marker plots come from the marker list, not from pixels."""
    rows, problems = [], []
    for d in record_dirs:
        for rec_path in sorted(d.glob("*.json")):
            rec = json.loads(rec_path.read_text())
            path = pathlib.Path(rec.get("path", ""))
            if not path.is_file():
                problems.append(f"{rec.get('name')}: file {path.name} is gone")
                continue
            sha = hashlib.sha256(path.read_bytes()).hexdigest()
            if sha != rec.get("sha256"):
                problems.append(f"{rec.get('name')}: sha256 differs from its record (the file changed)")
            w, h = rec.get("grid_w"), rec.get("grid_h")
            plots = rec.get("plots") or (w * h if w and h else None)
            markers = ""
            lst = marker_dir / f"{str(rec.get('name', '')).rsplit('-', 1)[0]}-markers.txt"
            if str(rec.get("name", "")).endswith(("-baseline", "-markers")) and lst.is_file():
                markers = "; ".join(f"{m[1]} ({m[2]}, {m[3]})" for m in
                                    (ln.split()[:4] for ln in lst.read_text().splitlines() if ln.startswith("marker ")))
            rows.append(f"| `{rec.get('name')}` | {w} x {h} | {plots:,} | {sha[:12]} | {markers or 'none'} |"
                        if plots else f"| `{rec.get('name')}` | ? | ? | {sha[:12]} | {markers or 'none'} |")
    return rows, problems


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("cap", "disabled", "textures", "oracle", "timing", "trace-shade", "trace-direct", "trace-tex"):
        sub.add_parser(name).add_argument("log", type=pathlib.Path)
    tr = sub.add_parser("trace-reset")
    tr.add_argument("log", type=pathlib.Path)
    tr.add_argument("--since-byte", type=int, help="the byte offset of the before capture (device-reset's reset-verdict.json, log.since)")
    tr.add_argument("--until-byte", type=int, help="the byte offset of the after capture (log.until)")
    sv = sub.add_parser("saves")
    sv.add_argument("--records", type=pathlib.Path, action="append")
    sv.add_argument("--marker-dir", type=pathlib.Path)
    args = ap.parse_args(argv)
    try:
        if args.cmd == "saves":
            dirs = args.records or [config.saves_run_dir() / "spike-saves", config.spike_saves_dir()]
            rows, problems = saves_rows(dirs, args.marker_dir or config.spike_saves_dir())
            print("| Save | Width x height | Plots | sha256 (12) | Marker plots (plot coordinates) |\n|---|---|---|---|---|")
            print("\n".join(rows))
            for p in problems:
                print("PROBLEM: " + p, file=sys.stderr)
            return FAIL if problems else (PASS if rows else NOT_EXERCISED)
        if args.cmd == "trace-reset":
            code, why = trace_reset_check(_byte_slice(args.log, args.since_byte, args.until_byte))
            print(("PASS" if code == PASS else "FAIL" if code == FAIL else "NOT EXERCISED") + f": {why}")
            return code
        text = args.log.read_text(errors="replace")
    except (OSError, ValueError) as exc:
        print(f"unreadable: {exc}", file=sys.stderr)
        return 2
    if args.cmd == "timing":
        rows = timing_rows(text)
        for r in rows:
            print(r)
        return PASS if rows else NOT_EXERCISED
    code, why = {"cap": cap_check, "disabled": disabled_check, "textures": texture_check, "oracle": oracle_check,
                 "trace-shade": trace_shade_check, "trace-direct": trace_direct_check, "trace-tex": trace_tex_check}[args.cmd](text)
    print(("PASS" if code == PASS else "FAIL" if code == FAIL else "NOT EXERCISED") + f": {why}")
    return code


if __name__ == "__main__":
    raise SystemExit(main())

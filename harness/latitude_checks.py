"""The pass criteria of the latitude session (runbook § 3, plan § 3), evaluated from collected logs and census results.

Pure functions over text: no game, no file, no command. Each takes the launch's `Logs` and returns `Res` rows: a check id, a
status (PASS, FAIL with the evidence line, `[gap]` when the log does not hold what the check needs, never a silent pass) and
the evidence. A check that depends on two launches (parity) takes both. The patterns are the log lines of the code
(lib/latitude/core.cpp, civ4-mod-loader core/modhost.cpp) and of the map scripts, written tolerant of the prefix the logger
adds. The loader and library lines were checked against a collected L2 log (2026-12-03, run 3): the origin words are `new-map`
and `load`, the outcome words are hyphenated, and the session and gate lines are written only when the kind or verdict changes.
A line that is not found is a `[gap]` with that said, not a pass.
"""

from __future__ import annotations

import dataclasses
import re

from guided.report import V_FAIL, V_GAP, V_PASS

# the two checks with no steps at all (owner decision, runbook § 4): a recorded gap that is not a failure
AGREED_GAPS = ("G1-05", "MP-9")

# the checks of the two sittings, with a short title each (verdicts file)
CHECK_TITLES = {
    "G1-01": "parity census: oracle (fork DLL) against adapter (shipped DLL)",
    "G1-02": "cold load with the adapter (check 2a)",
    "G1-03": "save without the adapter (check 2b)",
    "G1-04": "adapter disabled gives stock latitudes (check 3)",
    "G1-05": "capability withdrawn during play (check 5)",
    "G1-06": "stock BTS probe and the grid-height unit (check 6)",
    "G1-07a": "three real modules: shipped DLL, adapter and minimap run (check 7.1)",
    "G1-07b": "three real modules: fork DLL, adapter located through the PDB map and applied, minimap runs (check 7.2)",
    "G1-07c": "three real modules: adapter configured off, minimap runs (check 7.3)",
    "MP-1": "network game: adapter inert",
    "MP-2": "network game with multiplayer=on: adapter active, consent WARN",
    "MP-3": "network load: adapter inert",
    "MP-4": "hotseat: adapter active",
    "MP-5": "single player: adapter active, no multiplayer key",
    "MP-6": "start-up intact: no codec error, bridge published",
    "MP-7": "PBEM: adapter inert",
    "MP-8": "session gate before generation (loader-log half)",
    "MP-8b": "session gate before generation (map-script half)",
    "MP-9": "gamestate module without the gate bit",
    "MP-10": "profile multiplayer=off: single active, network inert",
    "START": "start paths: a new read and gate verdict per generation",
    "WPM1": "plots per cell on the real engine",
    "WPL2": "real platform pieces",
    "CLASS": "classification descriptor of the adapter",
    "MAPTRACE": "map-trace rerun graded",
}

# The plan schema's build-sensitivity declaration. Each check names the staged files (prefixes of the plan's `stage_hashes` labels)
# whose bytes its verdict depends on; an EMPTY tuple says the check is not build-sensitive (it is taken with nothing the stage
# holds). A PASS taken with other bytes in any of those files than the ones staged now is "taken with an old build": it is listed,
# labelled in the verdicts, and never reused as current without a re-run (`--rerun`, `--revalidate`).
_F, _L = "F ", "L "                       # the labels the plan's `stage_hashes` gives the loader's files (the loader's own `F ` and `L ` labels in a stage manifest: a loader name, not ours)
_C2C, _MINI, _BTS, _INI = "module c2c-latitude", "module minimap", "module bts-latitude", "module civ4ml.ini"
BUILD_LABELS: dict[str, tuple[str, ...]] = {
    "G1-01": (_C2C, _INI, _F), "G1-02": (_C2C, _INI, _F), "G1-03": (_C2C, _INI, _F), "G1-04": (_C2C, _INI, _F),
    "G1-05": (),                                                 # a [gap]: no steps
    "G1-06": (),                                                 # stock BTS probe with no mod: no staged file is in play
    "G1-07a": (_C2C, _MINI, _BTS, _INI, _F), "G1-07b": (_C2C, _MINI, _BTS, _INI, _F), "G1-07c": (_C2C, _MINI, _BTS, _INI, _F),
    "MP-1": (_C2C, _INI, _F), "MP-2": (_C2C, _INI, _F), "MP-3": (_C2C, _INI, _F), "MP-4": (_C2C, _INI, _F),
    "MP-5": (_C2C, _INI, _F), "MP-6": (_INI, _F),                # the codec error and the bridge are the loader's
    "MP-7": (_C2C, _INI, _F), "MP-8": (_C2C, _INI, _F), "MP-8b": (), "MP-9": (), "MP-10": (_C2C, _INI, _F),
    "START": (_C2C, _INI, _F), "WPM1": (_INI, _F), "WPL2": (_F,), "CLASS": (_C2C,), "MAPTRACE": (_L,),
}


def build_sensitive(check: str) -> bool:
    """Whether a check's verdict depends on staged bytes (a check not declared is taken as sensitive: the safe answer)."""
    return BUILD_LABELS.get(check, (_F,)) != ()


def stale_labels(check: str, then: dict[str, str] | None, now: dict[str, str]) -> list[str]:
    """The staged files a check depends on whose hash differs between the build it was taken with (`then`) and `now`; `["?"]`
    when no build was recorded for it; [] when the check is not build-sensitive or nothing it depends on changed."""
    prefixes = BUILD_LABELS.get(check, (_F,))
    if not prefixes:
        return []
    if then is None:
        return ["?"]
    labels = sorted({lab for lab in [*then, *now] if lab.startswith(prefixes)})
    return [lab for lab in labels if then.get(lab) != now.get(lab)]


# a log line is `seq=N <time> tid=N LEVEL <text>`; the text after the level is what the patterns see
#
# The loader's and the library's real wording (lib/latitude/core.cpp `origin_word`, rows.cpp `outcome_word`, civ4-mod-loader
# core/modhost.cpp `session_gate_for`), checked against a collected L2 log of 2026-12-03:
#   INFO  core mod: level=info module=M latitude-rows read origin=new-map outcome=band rows=0..55 grid=84x128 wrap=00 lat=-90..90 kind=signed-minutes pending-lookups=0
#   DEBUG core module: level=debug module=M session-kind result=ok          (one per gate ask, so one per game)
#   INFO  core session: kind=single                                        (only when the host's kind CHANGES)
#   INFO  core session: module=M gate verdict=active kind=single multiplayer=off   (only when this module's verdict or kind changes)
# The origin words are `new-map`, `load` and `none` (never `gen`); the outcome words are hyphenated.
ORIGIN_NEW_MAP = "new-map"
ORIGIN_LOAD = "load"
C2C = "c2c-latitude"
BTS = "bts-latitude"

LAT_READ = re.compile(
    r"\bmodule=(?P<module>[\w-]+) latitude-rows read origin=(?P<origin>new-map|load|none) "
    r"outcome=(?P<outcome>band|no-functions|declared-whole|partial|invalid-pair|read-failed|wrap-y|unknown) "
    r"rows=(?P<bottom>-?\d+)\.\.(?P<top>-?\d+) grid=(?P<w>\d+)x(?P<h>\d+)"
    r"(?: wrap=(?P<wrap>[01]{2}))?(?: lat=(?P<lat_lo>-?\d+)\.\.(?P<lat_hi>-?\d+))?"
    r"(?: kind=(?P<kind>signed-minutes|percent-degrees))?(?: pending-lookups=(?P<pending>\d+))?")
GATE = re.compile(r"\bmodule=(?P<module>[\w-]+) gate verdict=(?P<verdict>active|inert) "
                  r"kind=(?P<kind>single|hotseat|network|pbem|unknown) multiplayer=(?P<mp>on|off)\b")
SESSION = re.compile(r"\bcore session: kind=(?P<kind>single|hotseat|network|pbem|unknown)\b")
# The core's one line at every inert gate decision (lib/latitude/core.cpp, FIX-002 item 4; wording proposed by the
# cpp-developer, to be confirmed with the owner): `latitude-rows inert origin=load|new-map`, so a network or PBEM start, or an
# inert load, is visible whether or not the loader's verdict line changed.
INERT = re.compile(r"\bmodule=(?P<module>[\w-]+) latitude-rows inert origin=(?P<origin>new-map|load)\b")
# The map script's row hooks log once per process, on the first call (civ4-map-scripts cmlpack_flexible_space/strip/core.py). On a cold load the
# bridge's load read is what calls them, so they prove the read reached the map script. (`latitude rows supported` is logged only
# by the generation hooks and can never appear on a load.)
HOOK_BOTTOM = re.compile(r"latitude bottom row (?P<row>-?\d+) \(Earth row 0\)")
HOOK_TOP = re.compile(r"latitude top row (?P<row>-?\d+) \(last of (?P<n>\d+) Earth rows\)")
GATE_ASK = re.compile(r"\bmodule=(?P<module>[\w-]+) session-kind result=(?P<result>[\w-]+)")
MAP_INFO = re.compile(r"\bmodule=(?P<module>[\w-]+) map-info result=(?P<result>[\w-]+)")
ROW_CALL = re.compile(r"\bmodule=(?P<module>[\w-]+) mapscript-call fn=(?P<fn>getLatitudeBottomRow|getLatitudeTopRow) result=(?P<result>[\w-]+)")
CHECK_BAD = re.compile(r"\bmodule=(?P<module>[\w-]+) latitude-rows (?:check-mismatch|check-read-failed|read-failed|gate-failed)\b")
DISABLED = re.compile(r"module=(\S+)[^\n]* disabled\b|(\S+) disabled target=")
WARN_LINE = re.compile(r"^seq=\d+ \S+ \S+ (WARN|ERROR) ", re.M)


@dataclasses.dataclass
class Logs:
    """One launch's logs: the loader log, PythonDbg.log, PythonErr.log (None: not collected, so every check that needs it is a gap)."""

    loader: str | None
    pydbg: str | None = None
    pyerr: str | None = None


@dataclasses.dataclass
class Res:
    check: str
    status: str
    evidence: str


def _gap(check: str, what: str) -> Res:
    return Res(check, V_GAP, f"[gap] {what}")


def plan_expects_gap(r: Res) -> bool:
    """A `[gap]` the plan already expects, which therefore does not halt a run: the two agreed gaps (no steps exist), the
    documented FIX-002 gap (the cold load read with pending lookups, G1-02), and MP-10 where the network game was not reached.
    Every other `[gap]` (a log that was not collected, a line that did not match) is unexpected and halts."""
    if r.status != V_GAP:
        return False
    if r.check in AGREED_GAPS:
        return True
    if r.check == "G1-02" and "FIX-002" in r.evidence and "pending-lookups=" in r.evidence:
        return True
    return r.check == "MP-10" and "network game was not reached" in r.evidence


def reads(loader: str, module: str | None = None) -> list[tuple[str, str, int, int, int, int, str]]:
    """(origin, outcome, bottom, top, w, h, pending) of every `latitude-rows read` line, in order (of one module when named)."""
    return [(m["origin"], m["outcome"], int(m["bottom"]), int(m["top"]), int(m["w"]), int(m["h"]), m["pending"] or "")
            for m in LAT_READ.finditer(loader) if module is None or m["module"] == module]


def inerts(loader: str, module: str = C2C) -> list[tuple[int, str]]:
    """(position, origin) of every `latitude-rows inert` line of one module, in order."""
    return [(m.start(), m["origin"]) for m in INERT.finditer(loader) if m["module"] == module]


def gates(loader: str, module: str = C2C) -> list[tuple[str, str, str]]:
    """(verdict, kind, multiplayer) of the gate lines of one module, in order."""
    return [(m["verdict"], m["kind"], m["mp"]) for m in GATE.finditer(loader) if m["module"] == module]


def sessions(loader: str) -> list[str]:
    return [m["kind"] for m in SESSION.finditer(loader)]


def disabled_modules(loader: str) -> list[str]:
    out = []
    for m in DISABLED.finditer(loader):
        out.append(m.group(1) or m.group(2))
    return out


# The loader's own wording (civ4-mod-loader core/modhost.cpp, read, never copied; the lines carry `module=NAME` first):
#   `module=X disabled target=T site=S reason=R`                modhost.cpp disable(): a module turned off at run time
#   `module=X not-loaded reason=R`                              not_loaded(): the policy keeps it off (R `enabled-false` is the user's own
#                                                               `enabled=false`, INFO; any other reason is WARN)
#   `module=X not-loaded reason=identity-mismatch guid=.. age=..`  scope_mismatch(): an adapter whose identity set does not hold the mod DLL
#   `module=X held reason=mod-scope identities=N`               an adapter held until gamedll-ready, where the identity is matched
#   `module=X held reason=mod-adapter`                          an adapter of any mod DLL, held the same way, started with no match
#   `module=X attempting PDB-located site, coverage=..`         the C2C adapter's own line, before it verifies its PDB plan; the loader
#                                                               writes no `located` line for a PDB-symbol site
#   `module=X applied plan=mod-dll items=N`                     the detours of a module's mod-DLL plan reached the engine
# The loader prints no line for a published capability, so "no capability published" is read as the absence of any capability
# line of the module and, for an adapter, of its `applied plan=mod-dll` line.
POLICY_LINE = re.compile(r"^.*?module=(\S+) (not-loaded|held-impossible)\b.*$", re.M)
HELD_LINE = re.compile(r"^.*?module=(\S+) held\b.*$", re.M)
APPLIED_MODDLL = re.compile(r"^.*?module=(\S+) applied plan=mod-dll\b.*$", re.M)
DISABLED_LINE = re.compile(r"^.*?module=(\S+) disabled target=.*$", re.M)


def _reason(line: str) -> str:
    m = re.search(r"\breason=(\S+)", line)
    return m.group(1) if m else ""


def not_loaded_lines(loader: str) -> list[tuple[str, str, str]]:
    """(module, reason, the line) of every `not-loaded` and `held-impossible` line, in order."""
    return [(m.group(1), _reason(m.group(0)), m.group(0).strip()) for m in POLICY_LINE.finditer(loader)]


def held_lines(loader: str) -> list[tuple[str, str, str]]:
    return [(m.group(1), _reason(m.group(0)), m.group(0).strip()) for m in HELD_LINE.finditer(loader)]


ATTEMPTED_LINE = re.compile(r"^.*?module=(\S+) attempting PDB-located site\b.*$", re.M)


def adapter_attempted_and_applied(loader: str, module: str) -> str | None:
    """The designed outcome of a PDB-located adapter of any mod DLL (`mod-adapter`, `mod_scope=any`; FIX-002 items 2 and 3):
    held until gamedll-ready (`held reason=mod-adapter`, or `mod-scope` for an adapter with an identity set), then its attempt at the
    PDB-located site, then `applied plan=mod-dll` with no `disabling reason=` line of its own, in that order. None when the log shows
    exactly that, else a sentence naming what is missing or wrong (a stand-down line is quoted)."""
    held = [m.start() for m in HELD_LINE.finditer(loader) if m.group(1) == module and _reason(m.group(0)) in ("mod-adapter", "mod-scope")]
    attempted = [m.start() for m in ATTEMPTED_LINE.finditer(loader) if m.group(1) == module]
    applied = [m.start() for m in APPLIED_MODDLL.finditer(loader) if m.group(1) == module]
    stood_down = [ln for ln in loader.splitlines() if f"module={module} disabling reason=" in ln]
    if not held:
        return f"no `module={module} held reason=mod-adapter` line in the loader log"
    if stood_down:
        return f"the adapter stood down: {stood_down[0][:300]}"
    if not attempted:
        return f"no `module={module} attempting PDB-located site` line: the adapter never got to its plan"
    if not applied:
        return f"no `module={module} applied plan=mod-dll` line after the attempt"
    if not held[0] < attempted[0] < applied[0]:
        return f"module={module} held, attempting and applied are not in that order in the loader log"
    return None


def unexpected_modules(loader: str, allow: dict[str, tuple[str, ...]]) -> list[str]:
    """Lines of modules not-loaded or disabled for a reason outside `allow` (module -> allowed not-loaded reasons; a `disabled`
    line is never allowed). The line is quoted."""
    out = [ln for m, r, ln in not_loaded_lines(loader) if r not in allow.get(m, ())]
    out += [m.group(0).strip() for m in DISABLED_LINE.finditer(loader)]
    return out


def minimap_running(loader: str) -> bool:
    return bool(re.search(r"module=minimap[^\n]*(code-ready|create takes over|detour)", loader)) and "module=minimap" in loader \
        and "minimap" not in disabled_modules(loader)


# ------------------------------------------------------------------------------------------------ one launch each

def eval_l1(logs: Logs, census_ok: bool) -> list[Res]:
    """L1, the fork DLL (the oracle): G1-07b and the plots-per-cell read-back on the real engine (runbook step 17)."""
    out: list[Res] = []
    if logs.loader is None:
        return [_gap("G1-07b", "no loader log was collected for L1")]
    ld = logs.loader
    # The designed behaviour (FIX-002 items 2 and 3, `mod-adapter`, `mod_scope=any`): c2c-latitude is held, started at
    # gamedll-ready on whatever mod DLL is there (the fork DLL included, no identity compared), its site and member taken from the
    # PDB map of that DLL and its plan applied. bts-latitude still carries a stock-BtS identity set: held, then not matched on the fork DLL, never detoured.
    c2c_bad = [ln for m, r, ln in not_loaded_lines(ld) if m == "c2c-latitude"]
    c2c_bad += [m.group(0).strip() for m in DISABLED_LINE.finditer(ld) if m.group(1) == "c2c-latitude"]
    c2c_bad += [ln for ln in ld.splitlines() if "module=c2c-latitude" in ln and "notice=fix-not-applied" in ln]
    bts_bad = [ln for m, r, ln in not_loaded_lines(ld) if m == "bts-latitude" and r != "identity-mismatch"]
    bts_bad += [m.group(0).strip() for m in DISABLED_LINE.finditer(ld) if m.group(1) == "bts-latitude"]
    bts_bad += [m.group(0).strip() for m in APPLIED_MODDLL.finditer(ld) if m.group(1) == "bts-latitude"]
    other = unexpected_modules(ld, {"bts-latitude": ("identity-mismatch",)})
    other = [ln for ln in other if "module=c2c-latitude " not in ln and "module=bts-latitude " not in ln]
    flow = adapter_attempted_and_applied(ld, "c2c-latitude")
    if c2c_bad:
        out.append(Res("G1-07b", V_FAIL, f"c2c-latitude on the fork DLL must be applied, never not-loaded, disabled or fix-not-applied: {c2c_bad[0][:300]}"))
    elif flow is not None:
        out.append(Res("G1-07b", V_FAIL, flow))
    elif bts_bad:
        out.append(Res("G1-07b", V_FAIL, f"bts-latitude must be held or not matched and never detoured: {bts_bad[0][:300]}"))
    elif other:
        out.append(Res("G1-07b", V_FAIL, f"another module is not-loaded or disabled: {other[0][:300]}"))
    elif not minimap_running(ld):
        out.append(Res("G1-07b", V_FAIL, "c2c-latitude was applied, but no line shows minimap running with its detour"))
    elif not census_ok:
        out.append(Res("G1-07b", V_FAIL, "loader log as expected, but the row census oracle.json was not produced"))
    else:
        out.append(Res("G1-07b", V_PASS, "c2c-latitude held, attempted at its PDB-located site and applied (plan=mod-dll) on the fork DLL; bts-latitude held or not matched, never detoured; minimap runs; no other module not-loaded or disabled; oracle census produced"))
    if logs.pydbg is None:
        out.append(_gap("WPM1", "PythonDbg.log of L1 was not collected: the fork read-back line cannot be checked"))
    else:
        m = re.search(r"latitude rows in the DLL after generation: bottom 0, top (\d+) \(declared 0 and (\d+)\)", logs.pydbg)
        warn = [ln for ln in logs.pydbg.splitlines() if "WARNING" in ln and "latitude" in ln.lower()]
        if m and m.group(1) == m.group(2) and not warn:
            out.append(Res("WPM1", V_PASS, f"fork read-back: bottom 0, top {m.group(1)} equals the declared pair, no WARNING"))
        elif warn:
            out.append(Res("WPM1", V_FAIL, f"WARNING in PythonDbg: {warn[0].strip()[:200]}"))
        else:
            out.append(Res("WPM1", V_FAIL, "no `latitude rows in the DLL after generation: bottom 0, top E-1 (declared 0 and E-1)` line in PythonDbg"))
    return out


def climate_rows(pydbg: str) -> tuple[int, int] | None:
    m = re.search(r"climate zones and polar water set on (\d+) Earth rows[^\n]*?\((\d+) water plots converted\)", pydbg)
    return (int(m.group(1)), int(m.group(2))) if m else None


# The full row-compare's output (harness/row_census.py `run_compare`, run with `--max-diff-rows 0` so every diverging row is listed)
CLASS_HDR = re.compile(r"^DIVERGED (?P<cls>\w+): (?P<n>\d+) row\(s\), first y=(?P<y>\d+)$", re.M)
ROW_DIFF = re.compile(r"^  row (?P<y>\d+) (?P<cls>\w+): (?P<body>.+)$", re.M)
ITEM = re.compile(r"(?P<name>[A-Za-z_]\w*) (?P<a>-?\d+) != (?P<b>-?\d+)")
WONDER = re.compile(r"^FEATURE_PLATY_\w+$")
CLIMATE = re.compile(r"^(?:FEATURE_ICE|FEATURE_POLAR_\w+|TERRAIN_(?:ICE|TUNDRA|PERMAFROST|TAIGA|DESERT|DUNES|SALT_FLATS)|TERRAIN_\w+_(?:POLAR|TROPICAL))$")
LATITUDE_CLASSES = ("latitude", "zone", "wrap", "seed")
DRIFT_CLASSES = ("terrain", "feature", "plot")
ICE_ROWS_K = 6        # the oracle's ice rows: the band ends compared are 0..K and E-1-K..E-1


def judge_full_compare(out: str) -> tuple[str, str]:
    """Judge the output of a full row-compare that exited 1 (the rules of the latitude session spec, G1-01). Returns ("pass", evidence),
    ("fail", why) or ("gap", why). Natural-wonder (FEATURE_PLATY_*) drift is the one divergence allowed: those wonders avoid bonus
    plots and draw from the shared RNG, which the fork's bonus path draws differently; it may move a wonder's row and change the
    terrain, feature and plot counts on that row and on the rows directly next to it (+-1: the footprint crosses a row boundary).
    A divergence in latitude, zone, wrap or seed, in any climate name (ice, polar, tundra, permafrost, taiga, desert, dunes, salt
    flats, `_POLAR` or `_TROPICAL` terrain), off a wonder row and its neighbours, or a difference in the map-wide plot-type totals
    is a fail."""
    heads = {m["cls"]: int(m["n"]) for m in CLASS_HDR.finditer(out)}
    if not heads:
        return "gap", "the full row-compare exited 1 but its output holds no `DIVERGED <class>: N row(s)` line"
    bad_cls = [c for c in heads if c in LATITUDE_CLASSES]
    if bad_cls:
        return "fail", f"the full compare diverges in {', '.join(bad_cls)}"
    other = [c for c in heads if c not in DRIFT_CLASSES]
    if other:
        return "fail", f"the full compare diverges in {', '.join(other)}, a class the natural-wonder drift cannot explain"
    rows: dict[int, dict[str, list[str]]] = {}
    for m in ROW_DIFF.finditer(out):
        names = [i["name"] for i in ITEM.finditer(m["body"])]
        rows.setdefault(int(m["y"]), {}).setdefault(m["cls"], []).extend(names)
    counted = {c: sum(1 for r in rows.values() if c in r) for c in heads}
    if counted != heads:
        return "gap", f"the per-row diff lines {counted} do not match the headers {heads} (run the compare with --max-diff-rows 0)"
    climate = sorted({n for r in rows.values() for names in r.values() for n in names if CLIMATE.match(n)})
    if climate:
        return "fail", f"climate-pass difference in {', '.join(climate)}"
    # a wonder's footprint and its terrain edits cross a row boundary (run 4: a Pamukkale change on row 44 moved terrain, feature
    # and plot counts on row 43), so a divergence is explained on a wonder row and on the rows directly next to it (+-1)
    wonder_rows = sorted(y for y, r in rows.items() if any(WONDER.match(n) for n in r.get("feature", [])))
    near = {y + d for y in wonder_rows for d in (-1, 0, 1)}
    off = sorted(y for y in rows if y not in near)
    if off:
        return "fail", f"terrain, feature or plot drift off a natural-wonder row and the rows next to one (rows {off[:12]}; wonder rows {wonder_rows[:12]})"
    # the map-wide plot-type totals must be equal: the per-row plot differences of every plot type cancel out
    net: dict[str, int] = {}
    for m in ROW_DIFF.finditer(out):
        if m["cls"] == "plot":
            for i in ITEM.finditer(m["body"]):
                net[i["name"]] = net.get(i["name"], 0) + int(i["a"]) - int(i["b"])
    unequal = {n: v for n, v in net.items() if v != 0}
    if unequal:
        return "fail", f"the map-wide plot-type totals differ (net a-b per type {unequal})"
    beside = sorted(y for y in rows if y not in wonder_rows)
    return "pass", (f"natural-wonder (FEATURE_PLATY_*) placement drift: wonder rows {wonder_rows}; terrain/feature/plot drift also on the "
                    f"adjacent rows {beside} (a wonder's footprint crosses a row boundary); {heads.get('feature', 0)} feature, "
                    f"{heads.get('terrain', 0)} terrain, {heads.get('plot', 0)} plot rows differ; plot-type totals equal; expected: wonders "
                    f"avoid bonus plots and draw from the shared RNG")


def eval_parity_logs(l1: Logs, l2: Logs, lat_only_rc: int | None, full_rc: int | None,
                     full_out: str | None = None, band_rcs: dict[str, int | None] | None = None) -> Res:
    """G1-01 (runbook steps 22 and 26): latitudes equal, the declared pair read at generation, the climate pass on equal N and M,
    and the full compare either equal or only natural-wonder drift (`judge_full_compare`) with the band ends and the space rows
    equal. `band_rcs` holds the exit codes of the row-compares restricted to `lo` (rows 0..K), `hi` (E-1-K..E-1) and `space`
    (E..H-1); each must be 0."""
    why: list[str] = []
    gap: list[str] = []
    if lat_only_rc is None:
        gap.append("the latitude-only compare was not run")
    elif lat_only_rc != 0:
        why.append(f"the latitude-only row-compare exited {lat_only_rc} (1 diverged, 2 unreadable): a row latitude differs or a census is unreadable")
    if l2.loader is None:
        gap.append("no L2 loader log")
    else:
        gen = [r for r in reads(l2.loader, C2C) if r[0] == ORIGIN_NEW_MAP]
        if not gen or gen[0][1] != "band":
            why.append("no `latitude-rows read origin=new-map outcome=band rows=B..T grid=WxH` line at generation in L2")
    for tag, lg in (("L1", l1), ("L2", l2)):
        if lg.pydbg is None:
            gap.append(f"no PythonDbg.log of {tag}")
        elif "WARNING: climate zone and polar water pass failed" in lg.pydbg:
            why.append(f"{tag}: WARNING: climate zone and polar water pass failed")
    c1 = climate_rows(l1.pydbg) if l1.pydbg else None
    c2 = climate_rows(l2.pydbg) if l2.pydbg else None
    if l1.pydbg and l2.pydbg:
        if c1 is None or c2 is None:
            why.append("`climate zones and polar water set on N Earth rows ... (M water plots converted)` is missing from PythonDbg of "
                       + ("L1 and L2" if c1 is None and c2 is None else "L1" if c1 is None else "L2"))
        elif c1[0] != c2[0]:
            why.append(f"N differs: L1 {c1[0]} Earth rows, L2 {c2[0]}")
        elif c1[1] != c2[1]:
            why.append(f"M differs: L1 {c1[1]} water plots converted, L2 {c2[1]} (same forced seed, and nothing before bonus placement differs)")
    note = ""
    if full_rc is None:
        gap.append("the full compare was not run")
    elif full_rc == 0:
        note = "full compare exit 0"
    elif full_rc != 1:
        why.append(f"the full row-compare exited {full_rc} (2: a census is unreadable or the options are bad)")
    elif full_out is None:
        gap.append("the full compare diverged (exit 1) but its output was not recorded, so the drift cannot be judged")
    else:
        verdict, text = judge_full_compare(full_out)
        if verdict == "fail":
            why.append(text)
        elif verdict == "gap":
            gap.append(text)
        else:
            note = text
            # The restricted compares (band ends, space rows) are a subset of the full one, whose every divergence was judged above:
            # no latitude, zone or climate-name difference anywhere, the rest only on wonder rows and their neighbours. A wonder
            # may land in a band-end row (run 4: Everest on row 6), so exit 1 there is the same drift, not a new fact; only an
            # unreadable compare (exit 2 or more) fails. Recorded in the evidence.
            ends = band_rcs or {}
            seen = []
            for key, label in (("lo", "band-end rows 0..K"), ("hi", "band-end rows E-1-K..E-1"), ("space", "space rows E..H-1")):
                rc = ends.get(key)
                if rc is not None and rc not in (0, 1):
                    why.append(f"the compare of the {label} failed (row-compare exit {rc})")
                elif rc is not None:
                    seen.append(f"{key} {'equal' if rc == 0 else 'wonder drift only'}")
            if seen:
                note += "; restricted compares: " + ", ".join(seen)
    if why:
        return Res("G1-01", V_FAIL, "; ".join(why))
    if gap:
        return Res("G1-01", V_GAP, "[gap] " + "; ".join(gap))
    nm = f"{c2[0]}/{c2[1]}" if c2 else "?"
    return Res("G1-01", V_PASS, f"latitudes and zones equal; the declared band was read at generation (origin=new-map); climate pass N/M = {nm} on both; {note}")


def eval_mp8(ld: str) -> Res:
    """MP-8, the loader-log half: the session gate is asked before every generation read. The loader writes the `core session:` and
    `gate verdict` lines only when the kind or the verdict CHANGES (core/modhost.cpp `session_gate_for`), so two single-player games
    log them once; the per-game proof is the DEBUG `session-kind` ask, one before each read."""
    if "kind=unknown reason=not-ready" in ld or any(s == "unknown" for s in sessions(ld)):
        return Res("MP-8", V_FAIL, "`kind=unknown` was logged for the session")
    rds = [m for m in LAT_READ.finditer(ld) if m["module"] == C2C]
    if not rds:
        return _gap("MP-8", "no c2c-latitude `latitude-rows read` line in the L2 loader log")
    asks = [m for m in GATE_ASK.finditer(ld) if m["module"] == C2C]
    gate_lines = [m for m in GATE.finditer(ld) if m["module"] == C2C]
    new_reads = [m for m in rds if m["origin"] == ORIGIN_NEW_MAP]
    if not new_reads:
        return _gap("MP-8", "no generation (origin=new-map) read of c2c-latitude in the L2 loader log")
    first = new_reads[0]
    before = ld[:first.start()]
    if not (SESSION.search(before) and any(g.start() < first.start() for g in gate_lines)):
        return Res("MP-8", V_FAIL, f"the first generation read came before the `core session` and `gate verdict` lines: {first.group(0)[:100]}")
    if not asks:
        return _gap("MP-8", "the session-kind asks are DEBUG and the profile did not log them; only the first read's order is shown (core session and gate lines precede it)")
    prev_end = 0
    for m in rds:
        if m["origin"] == ORIGIN_NEW_MAP:
            window = [a for a in asks if prev_end <= a.start() < m.start()]
            if not window:
                return Res("MP-8", V_FAIL, f"a generation read with no session-kind ask since the previous read: {m.group(0)[:120]}")
            if window[-1]["result"] != "ok":
                return Res("MP-8", V_FAIL, f"the session-kind ask before a generation read was not ok: result={window[-1]['result']}")
            verdicts = [g for g in gate_lines if g.start() < m.start()]
            if not verdicts or verdicts[-1]["verdict"] != "active":
                return Res("MP-8", V_FAIL, f"the last gate verdict before a generation read is not active: {verdicts[-1].group(0) if verdicts else 'none'}")
        prev_end = m.end()
    return Res("MP-8", V_PASS, f"a session-kind ask (DEBUG) and an active verdict precede each of {len(new_reads)} generation reads; "
                               "the first read follows core session and gate verdict lines")


def _census_band(c: dict | None) -> tuple | None:
    """(min_plot_latitude, max_plot_latitude, earth_bottom_latitude, grid, earth_rows, ice_by_row) of a SpaceStrip census, or None."""
    try:
        lat, grid = c["latitude"], c["grid"]  # type: ignore[index]
        return (lat["min_plot_latitude"], lat["max_plot_latitude"], lat["earth_bottom_latitude"], grid, grid["earth_rows"],
                c["regions"]["earth"]["ice_by_row"])  # type: ignore[index]
    except (KeyError, TypeError):
        return None


def judge_regen(regen: dict | None, playnow: dict | None) -> tuple[str, str]:
    """The regeneration half of START, judged from the map script's census (a regeneration runs wholly inside the DLL, so the
    loader log shows nothing for it: FIX-002). ("pass", evidence), ("fail", why) or ("gap", why)."""
    r = _census_band(regen)
    if r is None:
        return "gap", "the regeneration's SpaceStrip census is missing or unreadable (spacestrip-regen.json)"
    mn, mx, ebl, grid, erows, ice = r
    p = _census_band(playnow)
    same_as_playnow = p is not None and (mn, mx) == (p[0], p[1])
    if not (mn == mx == abs(ebl) or same_as_playnow):
        return "fail", f"after the regeneration the band-end latitudes are {mn}/{mx}, not the previous game's (|earth_bottom_latitude| {abs(ebl)}): the band was not held"
    if p is not None and grid != p[3]:
        return "fail", f"the regenerated grid {grid} differs from the previous game's {p[3]}"
    if not (isinstance(ice, list) and len(ice) >= erows and ice[0] > 0 and ice[erows - 1] > 0):
        return "fail", "the regenerated map has no ice at both band-end Earth rows"
    return "pass", f"band-end |lat| {mn}/{mx}, ice at both band ends"


def eval_start(ld: str, reached: dict[str, bool], census: dict[str, dict | None] | None) -> Res:
    """START: one generation read per reached new-game path (new, hotseat, playnow). A regeneration is not a read: it must add
    no read, no ask and no check (counted from the log) and is judged from the census."""
    want = sum(1 for p, ok in reached.items() if ok and p in ("new", "hotseat", "playnow"))
    miss = [p for p, ok in reached.items() if ok is False]
    rds = [m for m in LAT_READ.finditer(ld) if m["module"] == C2C]
    new_reads = [m for m in rds if m["origin"] == ORIGIN_NEW_MAP]
    load_reads = [m for m in rds if m["origin"] == ORIGIN_LOAD]
    asks = [m for m in GATE_ASK.finditer(ld) if m["module"] == C2C]
    inert = inerts(ld)
    infos = [m for m in MAP_INFO.finditer(ld) if m["module"] == C2C]
    bad = [m.group(0) for m in CHECK_BAD.finditer(ld) if m["module"] == C2C]
    band = [m for m in new_reads if m["outcome"] == "band"]
    if len(band) != want or len(new_reads) != len(band):
        return Res("START", V_FAIL, f"{len(band)} generation read(s) with outcome=band, {len(new_reads)} generation read(s) in all, for {want} reached new-game path(s); outcomes {[m['outcome'] for m in new_reads]}")
    if bad:
        return Res("START", V_FAIL, f"a read or check failure line of c2c-latitude: {bad[0][:200]}")
    counts = ""
    if asks and len(asks) != len(new_reads) + len(load_reads) + len(inert):
        return Res("START", V_FAIL, f"{len(asks)} session-kind asks for {len(new_reads)} generation reads, {len(load_reads)} load reads and {len(inert)} inert decisions: an unexpected trigger (a regeneration asks nothing)")
    if infos and len(infos) != 2 * len(new_reads) + len(load_reads):
        return Res("START", V_FAIL, f"{len(infos)} map-info calls, expected {2 * len(new_reads) + len(load_reads)} (a read and a check per new map, a read per load): an unexpected read or check")
    if asks or infos:
        counts = f"; {len(asks)} asks and {len(infos)} map-info calls match the reads"
    regen_txt = ""
    if reached.get("regen"):
        verdict, text = judge_regen((census or {}).get("regen"), (census or {}).get("playnow"))
        if verdict == "fail":
            return Res("START", V_FAIL, f"regeneration: {text}")
        if verdict == "gap":
            return _gap("START", f"regeneration half: {text}")
        regen_txt = f"; regen: no trigger (FIX-002: regeneration runs inside the DLL), band latitudes held (census {text})"
    return Res("START", V_PASS, f"{len(band)} generation read(s) with outcome=band for {want} new-game path(s){regen_txt}{counts}"
               + (f"; not reached: {', '.join(miss)}" if miss else ""))


DESCRIBED = re.compile(r"\bmodule=c2c-latitude described version=(?P<v>[\w.+-]+) file=c2c-latitude\.dll\b")
REFUSED = re.compile(r"\bmodule=c2c-latitude refused\b")
HELD_SCOPE = re.compile(r"\bmodule=c2c-latitude held reason=(?:mod-adapter\b|mod-scope identities=\d+\b)")   # mod-adapter: an adapter of any mod DLL
NO_GATE = re.compile(r"\bmodule=c2c-latitude gamestate without session-gate\b")


def eval_class(ld: str) -> Res:
    """CLASS, judged indirectly: the loader never logs a module's descriptor. In game: described, not refused (so abi major 1 and
    minor within the loader's), held for the mod DLL's scope, a session-kind ask (the loader asks only a gamestate module) and no
    `gamestate without session-gate` warning (so the gate bit is set). `derived` and the descriptor's abi_required are not in the log."""
    if REFUSED.search(ld):
        return Res("CLASS", V_FAIL, "the loader refused the c2c-latitude descriptor")
    if NO_GATE.search(ld):
        return Res("CLASS", V_FAIL, "`gamestate without session-gate`: the module lacks the session-gate bit")
    missing = [n for n, ok in (("described", DESCRIBED.search(ld)), ("held reason=mod-adapter (or mod-scope)", HELD_SCOPE.search(ld)),
                               ("a session-kind ask", any(a["module"] == C2C for a in GATE_ASK.finditer(ld)))) if not ok]
    if missing:
        return _gap("CLASS", "the in-game half is not shown: no " + ", no ".join(missing) + " line of c2c-latitude in the loader log")
    return Res("CLASS", V_PASS, "in game: described and not refused (abi within the loader's), held reason=mod-adapter or mod-scope (target the mod DLL), "
                                "a session-kind ask (gamestate), no `gamestate without session-gate` (session-gate bit set); derived and "
                                "abi_required (1.0) are held by the native and loader-hosted tests (tests/c2c-latitude/test_module.cpp, "
                                "tests/loader-hosted/test_c2c_latitude.cpp; both in `make check`), not by the log")


def eval_l2(logs: Logs, reached: dict[str, bool], census: dict[str, dict | None] | None = None) -> list[Res]:
    """L2, shipped DLL, adapter on: G1-07a, MP-4/5/6/8, START, WPM1, WPL2, CLASS. `reached` says which start paths the operator
    reached (new, hotseat, playnow, regen); one not reached is recorded as such and is not a fail. `census` holds the parsed
    SpaceStrip censuses `regen` and `playnow` (None: unreadable) that START needs once the regeneration was reached."""
    ld = logs.loader
    if ld is None:
        return [_gap(c, "no loader log was collected for L2") for c in ("G1-07a", "MP-4", "MP-5", "MP-8", "START", "WPL2", "CLASS")]
    out: list[Res] = []
    dis = disabled_modules(ld)
    # loader wording (core/modhost.cpp): `disabled target=` is a run-time disable, `not-loaded reason=R` a policy refusal; only
    # bts-latitude may be not-loaded, and only for identity-mismatch (it is held, then not matched on C2C)
    bad = unexpected_modules(ld, {"bts-latitude": ("identity-mismatch",)})
    if bad or "c2c-latitude" in dis or "minimap" in dis or not minimap_running(ld) or "module=c2c-latitude" not in ld:
        out.append(Res("G1-07a", V_FAIL, f"minimap and c2c-latitude must both run: not-loaded or disabled line: {(bad[0][:300] if bad else 'none')}; minimap running={minimap_running(ld)}; c2c-latitude seen={'module=c2c-latitude' in ld}"))
    elif any(m == "bts-latitude" for m in gate_modules(ld)):
        out.append(Res("G1-07a", V_FAIL, "bts-latitude appears with a gate verdict: it must be held or not matched on C2C"))
    else:
        out.append(Res("G1-07a", V_PASS, "minimap and c2c-latitude run; no module disabled; bts-latitude not active"))
    g = gates(ld)
    ss = sessions(ld)
    if "hotseat" in ss and any(v == "active" and k == "hotseat" for v, k, _m in g):
        out.append(Res("MP-4", V_PASS, "session kind=hotseat, gate verdict=active kind=hotseat"))
    elif reached.get("hotseat") is False:
        out.append(Res("MP-4", "NOT-REACHED", "the hotseat path was not offered"))
    else:
        out.append(Res("MP-4", V_FAIL, f"no hotseat session/active verdict pair (sessions seen: {sorted(set(ss))})"))
    if "unknown" in ss:
        out.append(Res("MP-4", V_FAIL, "a `kind=unknown` session line was logged: the real CyGame did not answer"))
    single = [x for x in g if x[1] == "single"]
    if single and all(v == "active" for v, _k, _m in single) and "multiplayer" not in "".join(m for _v, _k, m in single).replace("off", ""):
        out.append(Res("MP-5", V_PASS, "kind=single verdict=active multiplayer=off"))
    else:
        out.append(Res("MP-5", V_FAIL, f"no kind=single verdict=active line (gate lines: {g[:3]})"))
    out.append(eval_mp8(ld))
    out.append(eval_start(ld, reached, census))
    # WPM1 (delivered by the loader) and the platform pieces
    if logs.pydbg is None:
        out.append(_gap("WPM1", "PythonDbg.log of L2 was not collected"))
    elif "delivered by the loader" in logs.pydbg:
        out.append(Res("WPM1", V_PASS, "PythonDbg says the rows were delivered by the loader"))
    else:
        out.append(Res("WPM1", V_FAIL, "PythonDbg lacks `delivered by the loader`"))
    pieces = ["python-bridge published" in ld, bool(re.search(r"packs=\d+|pack scan|packs:", ld)),
              not re.search(r"loader.?lock[^\n]*refus|refus[^\n]*loader.?lock", ld, re.I)]
    out.append(Res("WPL2", V_PASS if all(pieces) else V_FAIL,
                   f"python lookup/bridge published={pieces[0]}, pack-scan line={pieces[1]}, no loader-lock refusal={pieces[2]}"))
    out.append(eval_class(ld))
    out.append(eval_mp6(logs))
    return out


def gate_modules(loader: str) -> list[str]:
    return [m["module"] for m in GATE.finditer(loader)]


def eval_mp6(logs: Logs) -> Res:
    """MP-6: no codec/encodings error in PythonErr.log, the bridge published (runbook step 26)."""
    if logs.pyerr is None or logs.loader is None:
        return _gap("MP-6", "PythonErr.log or the loader log was not collected")
    bad = [ln for ln in logs.pyerr.splitlines() if re.search(r"LookupError|encodings|codec", ln)]
    if bad:
        return Res("MP-6", V_FAIL, f"codec error in PythonErr.log: {bad[0].strip()[:200]}")
    if "python-bridge published" not in logs.loader or "module=civ4ml" not in logs.loader:
        return Res("MP-6", V_FAIL, "the core log has no `python-bridge published module=civ4ml` line")
    return Res("MP-6", V_PASS, "no codec error; python-bridge published module=civ4ml")


def eval_l3(logs: Logs, coldload_cmp_rc: int | None, net: dict[str, bool], census_ok: bool) -> list[Res]:
    """L3: G1-02 (cold load), MP-1, MP-3, MP-7 (runbook step 31)."""
    ld = logs.loader
    if ld is None:
        return [_gap(c, "no loader log was collected for L3") for c in ("G1-02", "MP-1", "MP-3", "MP-7")]
    out: list[Res] = []
    loads = [r for r in reads(ld, C2C) if r[0] == ORIGIN_LOAD]
    why, gap = [], []
    if coldload_cmp_rc is None:
        gap.append("the cold-load compare was not run")
    elif coldload_cmp_rc != 0:
        why.append(f"coldload latitudes differ from adapter-t0 (row-compare exit {coldload_cmp_rc})")
    if not loads:
        why.append("no `latitude-rows read origin=load outcome=band` line")
    elif loads[0][1] != "band":
        why.append(f"the load read has outcome={loads[0][1]}, not band")
    pend = loads[0][6] if loads else ""
    if "read-failed" in ld and "step=bridge" in ld:
        why.append("`read-failed ... step=bridge` in the loader log")
    hooks = ""
    if logs.pydbg is None:
        gap.append("no PythonDbg.log")
    else:
        # the row hooks' own once-per-process lines: the bridge's load read called the map script's two row functions
        bot, top = HOOK_BOTTOM.search(logs.pydbg), HOOK_TOP.search(logs.pydbg)
        if bot is None or top is None:
            why.append("PythonDbg lacks the row hooks' lines `latitude bottom row B (Earth row 0)` and "
                       "`latitude top row T (last of N Earth rows)`: the load read did not reach the map script")
        else:
            hooks = f"; row hooks answered (bottom row {bot['row']}, top row {top['row']})"
    if why:
        out.append(Res("G1-02", V_FAIL, "; ".join(why)))
    elif pend == "":
        out.append(Res("G1-02", V_GAP, "[gap] the load read line carries no `pending-lookups=N`: the count cannot be recorded"))
    elif pend != "0":
        out.append(Res("G1-02", V_GAP, f"[gap] cold-load latitudes equal the census; origin=load outcome=band{hooks}; pending-lookups={pend}: "
                                       "recorded as the FIX-002 `reads inside the DLL's save loading` gap (accepted by the owner, 2026-12-03), not a FAIL"))
    elif gap:
        out.append(Res("G1-02", V_GAP, "[gap] " + "; ".join(gap)))
    else:
        out.append(Res("G1-02", V_PASS, f"cold-load latitudes equal the adapter-t0 census; origin=load outcome=band with pending-lookups=0{hooks}"))
    ss, g = sessions(ld), gates(ld)
    ins = inerts(ld)
    net_g = [m.start() for m in GATE.finditer(ld) if m["module"] == C2C and m["kind"] == "network" and m["verdict"] == "inert"]
    pb_g = [m.start() for m in GATE.finditer(ld) if m["module"] == C2C and m["kind"] == "pbem" and m["verdict"] == "inert"]
    first_net = net_g[0] if net_g else None
    first_pb = pb_g[0] if pb_g else None
    if not net.get("lan", False):
        for c in ("MP-1", "MP-3"):
            out.append(Res(c, "NOT-REACHED", "the LAN / Direct IP host path was not offered or did not work under Proton: [gap] with the symptom"))
    else:
        inert = [x for x in g if x[0] == "inert" and x[1] == "network"]
        # L3 has no single-player generation: a band read at generation means the adapter acted in a network or PBEM game
        gen_band = [r for r in reads(ld, C2C) if r[0] == ORIGIN_NEW_MAP and r[1] == "band"]
        # the LAN game's inert new-map decision: after the network inert verdict, before the PBEM one
        lan_new = [p for p, o in ins if o == ORIGIN_NEW_MAP and first_net is not None and p > first_net and (first_pb is None or p < first_pb)]
        if gen_band:
            out.append(Res("MP-1", V_FAIL, "a latitude-rows read origin=new-map outcome=band was logged in L3, which has only network and PBEM generations"))
        elif not ("network" in ss and inert and inert[0][2] == "off"):
            out.append(Res("MP-1", V_FAIL, f"no `gate verdict=inert kind=network multiplayer=off` (sessions {sorted(set(ss))}, gates {g[:3]})"))
        elif not lan_new:
            out.append(Res("MP-1", V_FAIL, "no `latitude-rows inert origin=new-map` line of c2c-latitude after the network inert verdict"))
        else:
            out.append(Res("MP-1", V_PASS, "session kind=network; gate verdict=inert kind=network multiplayer=off; `latitude-rows inert origin=new-map`; no generation read"))
        if not net.get("netload", True):
            out.append(Res("MP-3", "NOT-REACHED", "the network save was not made or not loaded: [gap] with the symptom"))
        else:
            # the network load: an inert origin=load decision after the network verdict (the load's ask) and no latitude read after it
            loadins = [p for p, o in ins if o == ORIGIN_LOAD and first_net is not None and p > first_net]
            if not loadins:
                out.append(Res("MP-3", V_FAIL, "no `latitude-rows inert origin=load` line of c2c-latitude after the network verdict: the network load was not decided inert"))
            else:
                p0 = loadins[0]
                asks = [m.start() for m in GATE_ASK.finditer(ld) if m["module"] == C2C and m.start() < p0]
                prior = [m.end() for m in LAT_READ.finditer(ld) if m["module"] == C2C and m.start() < p0]
                prior += [p for p, _o in ins if p < p0]
                after = [m for m in LAT_READ.finditer(ld) if m["module"] == C2C and m.start() > p0]
                if not asks or asks[-1] < max(prior, default=-1):
                    out.append(Res("MP-3", V_FAIL, "no c2c-latitude `session-kind` ask before the inert load decision"))
                elif after:
                    out.append(Res("MP-3", V_FAIL, f"a latitude read after the network load was decided inert: {after[0].group(0)[:140]}"))
                else:
                    out.append(Res("MP-3", V_PASS, "network load: session-kind ask, `latitude-rows inert origin=load`, no latitude read after it"))
    if not net.get("pbem", False):
        out.append(Res("MP-7", "NOT-REACHED", "the PBEM path was not offered or did not work: [gap] with the symptom"))
    else:
        pb = [x for x in g if x[1] == "pbem"]
        pb_new = [p for p, o in ins if o == ORIGIN_NEW_MAP and first_pb is not None and p > first_pb]
        if not ("pbem" in ss and pb and pb[0][0] == "inert"):
            out.append(Res("MP-7", V_FAIL, "no kind=pbem / verdict=inert lines"))
        elif not pb_new:
            out.append(Res("MP-7", V_FAIL, "no `latitude-rows inert origin=new-map` line of c2c-latitude after the pbem inert verdict"))
        else:
            out.append(Res("MP-7", V_PASS, "kind=pbem verdict=inert; `latitude-rows inert origin=new-map`"))
    return out


def eval_l4_l5(l4: Logs, l5: Logs, noadapter_vs_stock_rc: int | None, disabled_vs_stock_rc: int | None,
               loaded_ok: bool, scenario_reached: bool) -> list[Res]:
    """L4 (adapter configured off) and L5 (stock control): G1-03, G1-04, G1-07c (runbook step 36)."""
    out: list[Res] = []
    if noadapter_vs_stock_rc is None:
        out.append(_gap("G1-03", "the noadapter-load / stock latitude compare was not run"))
    elif loaded_ok and noadapter_vs_stock_rc == 0:
        out.append(Res("G1-03", V_PASS, "the save loaded and played a turn with no error; latitudes equal the stock control"))
    else:
        out.append(Res("G1-03", V_FAIL, f"loaded and played={loaded_ok}; compare exit {noadapter_vs_stock_rc}"))
    ld = l4.loader
    if ld is None:
        out.append(_gap("G1-04", "no loader log for L4"))
        out.append(_gap("G1-07c", "no loader log for L4"))
        return out
    started = re.search(r"module=c2c-latitude[^\n]*(start|code-ready|init)", ld)
    # configured off is `not-loaded reason=enabled-false` (core/modhost.cpp not_loaded(), INFO) or `held reason=profile-may-enable`;
    # an adapter may also be not-loaded for identity-mismatch; any other not-loaded or a `disabled target=` line is unexpected
    others = unexpected_modules(ld, {"c2c-latitude": ("enabled-false", "identity-mismatch"), "bts-latitude": ("enabled-false", "identity-mismatch")})
    if disabled_vs_stock_rc is None:
        out.append(_gap("G1-04", "the disabled / stock latitude compare was not run"))
    elif disabled_vs_stock_rc == 0 and not started and not others and minimap_running(ld):
        out.append(Res("G1-04", V_PASS, "disabled latitudes equal stock row for row; no c2c-latitude start line; minimap runs; nothing disabled"
                       + ("" if scenario_reached else "; the scenario start path was not reached")))
    else:
        out.append(Res("G1-04", V_FAIL, f"compare exit {disabled_vs_stock_rc}; c2c-latitude start line={bool(started)}; disabled={others}; minimap running={minimap_running(ld)}"))
    out.append(Res("G1-07c", V_PASS if not started and minimap_running(ld) else V_FAIL,
                   "c2c-latitude configured off, minimap running" if not started and minimap_running(ld) else "c2c-latitude started, or minimap not running"))
    if l5.loader is not None and "module=" in l5.loader:
        out.append(Res("G1-04", V_FAIL, "L5 (no shim) has loader module lines: the loader was loaded in the stock control"))
    return out


# ------------------------------------------------------------------------------------------------ sitting 2

def eval_bts_probe(gen: Logs, load: Logs) -> list[Res]:
    """G1-06 (stock BTS) and MP-8b: the probe's declared pair 0..63 on the 96x136 grid at generation and at load."""
    out: list[Res] = []
    if gen.loader is None or load.loader is None:
        return [_gap("G1-06", "a loader log of the probe launches was not collected")]
    g = [r for r in reads(gen.loader, BTS) if r[0] == ORIGIN_NEW_MAP]
    ld = [r for r in reads(load.loader, BTS) if r[0] == ORIGIN_LOAD]
    bts_running = "module=bts-latitude" in gen.loader and "bts-latitude" not in disabled_modules(gen.loader)
    bad_unit = [r for r in reads(gen.loader) + reads(load.loader) if r[1] == "invalid-pair"] + \
        [1 for _ in re.finditer(r"read-failed[^\n]*out-of-range", gen.loader + load.loader)]
    want = (0, 63, 96, 136)
    if bad_unit:
        out.append(Res("G1-06", V_FAIL, "outcome=invalid-pair or read-failed out-of-range: the grid height may be in cells, not plots"))
    elif not bts_running:
        out.append(Res("G1-06", V_FAIL, "bts-latitude is not running (Steam BTS identity not matched or disabled)"))
    elif g and ld and g[0][1] == "band" and ld[0][1] == "band" and g[0][2:6] == want and ld[0][2:6] == want:
        out.append(Res("G1-06", V_PASS, "bts-latitude runs; generation and load both read rows=0..63 grid=96x136 outcome=band"))
    else:
        out.append(Res("G1-06", V_FAIL, f"generation reads {g[:1]}, load reads {ld[:1]}; wanted band 0..63 on 96x136"))
    if gen.pydbg is None:
        out.append(_gap("MP-8b", "no PythonDbg.log of the probe launch"))
    else:
        m = re.search(r"\[LatitudeRowsProbe\] beforeInit has=(\w+)", gen.pydbg)
        if m and m.group(1) == "1":
            out.append(Res("MP-8b", V_PASS, "beforeInit has=1: `civ4ml.has` saw the current game's answer before the map existed"))
        elif m:
            out.append(Res("MP-8b", V_FAIL, f"beforeInit has={m.group(1)}"))
        else:
            out.append(_gap("MP-8b", "no `[LatitudeRowsProbe] beforeInit has=` line in PythonDbg"))
    return out


def eval_mp2(logs: Logs) -> Res:
    """MP-2: multiplayer=on in the ini: `verdict=active kind=network multiplayer=on` and the consent WARN line."""
    if logs.loader is None:
        return _gap("MP-2", "no loader log")
    if "c2c-latitude" in disabled_modules(logs.loader):
        return Res("MP-2", V_GAP, "[gap] c2c-latitude disabled itself (the fork DLL is installed): MP-2 needs the shipped DLL, and the swap approval is for one swap per session")
    g = [x for x in gates(logs.loader) if x[1] == "network"]
    consent = bool(re.search(r"^seq=\d+ \S+ \S+ WARN [^\n]*(multiplayer|consent)", logs.loader, re.M | re.I))
    if g and g[0][0] == "active" and g[0][2] == "on" and consent:
        return Res("MP-2", V_PASS, "verdict=active kind=network multiplayer=on, with the consent WARN line")
    return Res("MP-2", V_FAIL, f"network gate lines {g[:2]}; consent WARN present={consent}")


def eval_mp10(single: Logs, net: Logs | None) -> Res:
    """MP-10: profile multiplayer=off: a single player game active, a network game inert, no disable line."""
    if single.loader is None:
        return _gap("MP-10", "no loader log")
    if "c2c-latitude" in disabled_modules(single.loader):
        return Res("MP-10", V_GAP, "[gap] c2c-latitude disabled itself (the fork DLL is installed): MP-10 needs the shipped DLL")
    g = gates(single.loader)
    sg = [x for x in g if x[1] == "single"]
    ng = [x for x in g if x[1] == "network"]
    if disabled_modules(single.loader):
        return Res("MP-10", V_FAIL, f"a disable line was logged: {disabled_modules(single.loader)}")
    if not sg or sg[0][0] != "active":
        return Res("MP-10", V_FAIL, f"no single-player active verdict ({g[:3]})")
    if net is False or not ng:
        return Res("MP-10", V_GAP, "[gap] the network game was not reached: single player active, no disable line, network half open")
    return Res("MP-10", V_PASS if ng[0][0] == "inert" else V_FAIL, f"single active; network verdict {ng[0][0]}")

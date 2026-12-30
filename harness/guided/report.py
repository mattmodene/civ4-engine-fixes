"""Verdict lines, rows and the verdicts file of a guided session.

Two shapes share this module. A saves-session phase (fix001) produces `Row`s, one per step, appended to a Markdown table
by `write_verdicts`. A check-based session (latitude) records one `Verdict` per runbook check in a `VerdictStore`, which
keeps a JSON file (the resume state's evidence) and renders the same Markdown table. Both end in the same exit codes.
"""

from __future__ import annotations

import dataclasses
import json
import os
import pathlib
import time

from .game import FAIL, NOTEX, PASS, UNREAD

EXIT_INTERRUPTED = 130   # a signal reached the driver: it stopped watching; the game was left alone
EXIT_CLEANUP = 5         # the run was fine but the session could not be uninstalled (the game still ran, or the tool failed)
EXIT_STOP = 4            # refused before any change, or halted on a driver STOP


@dataclasses.dataclass
class Row:
    step: str
    save: str
    status: str
    detail: list[str]


def worst_status(results: list[tuple[str, int, str]]) -> str:
    """The step status of a list of (name, result code, message): the worst wins, FAIL over unreadable over not exercised."""
    worst = max((rc for _n, rc, _m in results), default=PASS, key=lambda r: {PASS: 0, NOTEX: 1, UNREAD: 2, FAIL: 3}[r])
    return {PASS: "PASS", FAIL: "FAIL", UNREAD: "FAIL", NOTEX: "NOT-EXERCISED"}[worst]


def result_lines(results: list[tuple[str, int, str]]) -> list[str]:
    return [f"{n}: {'PASS' if rc == 0 else 'FAIL' if rc in (1, 2) else 'NOT EXERCISED'}: {m}" for n, rc, m in results]


def exit_for(rows: list[Row]) -> int:
    """0 every step passed, 1 a step failed, 3 something was not exercised."""
    worst = {r.status for r in rows}
    if "FAIL" in worst:
        return 1
    return 3 if worst & {"NOT-EXERCISED", "MISSED"} else 0


def write_verdicts(path: pathlib.Path | None, title: str, rows: list[Row], resumed: bool = False) -> None:
    """Append one table to the Markdown verdicts file (None: write nothing)."""
    if path is None:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(f"\n## {title}{' (resumed)' if resumed else ''} ({time.strftime('%Y-%m-%d %H:%M')})\n\n"
                 "| step | save | result | evidence |\n|---|---|---|---|\n")
        for r in rows:
            fh.write(f"| {r.step} | {r.save} | {r.status} | " + " <br> ".join(x.replace('|', '/') for x in r.detail) + " |\n")


# ------------------------------------------------------------------------------------------------ check-based verdicts

V_PASS, V_FAIL, V_GAP, V_NOT_REACHED, V_NOT_OFFERED = "PASS", "FAIL", "[gap]", "NOT-REACHED", "NOT-OFFERED"
VERDICT_STATUSES = (V_PASS, V_FAIL, V_GAP, V_NOT_REACHED, V_NOT_OFFERED)


@dataclasses.dataclass
class Verdict:
    """The current verdict of a check (`status`, `evidence`: the latest attempt's) and every attempt that was ever taken, oldest
    first. An attempt is {attempt, status, evidence, at, build (a build-set id or None: not recorded), note}."""

    check: str
    status: str
    evidence: list[str]
    history: list[dict] = dataclasses.field(default_factory=list)


def build_id(builds: dict[str, str]) -> str:
    """The id of a set of staged-file hashes: the first 12 hex digits of the sha256 of their canonical JSON."""
    import hashlib
    return hashlib.sha256(json.dumps(builds, sort_keys=True).encode()).hexdigest()[:12]


class VerdictStore:
    """One verdict per check id, kept in a JSON file (written atomically after every change, so a crash loses nothing) and
    rendered to a Markdown table. A later record for the same check replaces the earlier one, except that FAIL is never
    replaced by PASS: a failed check stays failed until its record is removed on purpose.

    Attempts: every record belongs to an attempt (its time, its status and evidence, and the id of the staged build set it was
    taken with). In a re-run (`begin(..., rerun=True)`) the first record of a check in this session is a NEW attempt that
    supersedes the current verdict; the earlier attempts stay in `history`, FAIL included, and are never deleted. A check carried
    from an earlier attempt whose build-sensitive staged files changed since is shown as taken with an old build (`stale_fn`)."""

    def __init__(self, json_path: pathlib.Path, md_path: pathlib.Path, titles: dict[str, str] | None = None):
        self.json_path, self.md_path, self.titles = json_path, md_path, titles or {}
        self.items: dict[str, Verdict] = {}
        self.build_sets: dict[str, dict[str, str]] = {}
        self.ctx_build: str | None = None      # the build set of this session's attempts
        self.ctx_at: str | None = None
        self.rerun = False
        self.note = ""
        self.touched: set[str] = set()         # checks already recorded in this session
        self.stale_fn = None                   # (check, then-builds | None, now-builds) -> labels that changed ("?" = not recorded)
        self.preserved: pathlib.Path | None = None   # where the bytes of an unreadable verdicts file were kept
        if json_path.is_file():
            try:
                data = json.loads(json_path.read_text())
                self.build_sets = {k: dict(v) for k, v in data.get("build_sets", {}).items()}
                for k, v in data.get("verdicts", {}).items():
                    hist = [dict(a) for a in v.get("history", [])]
                    if not hist:   # a file of a run before attempts were kept: its one verdict is attempt 1, time and build unknown
                        hist = [{"attempt": 1, "status": v["status"], "evidence": list(v["evidence"]), "at": None, "build": None, "note": ""}]
                    self.items[k] = Verdict(k, v["status"], list(v["evidence"]), hist)
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                # a verdicts file that cannot be read is never silently replaced by an empty one (the next save would delete every
                # attempt, FAILs included): its bytes are kept under a name of their own, and the store starts empty
                self.items, self.build_sets = {}, {}
                self.preserved = self._preserve_unreadable()

    def _preserve_unreadable(self) -> pathlib.Path | None:
        """Copy the unreadable verdicts file to `<name>.unreadable-N` (exclusive create, never over an earlier copy); None when
        even that cannot be done (the file is then left in place and the first save would replace it: say so loudly)."""
        for n in range(1, 1000):
            dest = self.json_path.with_name(f"{self.json_path.name}.unreadable-{n}")
            try:
                with open(self.json_path, "rb") as fin, open(dest, "xb") as fout:
                    fout.write(fin.read())
                return dest
            except FileExistsError:
                continue
            except OSError:
                return None
        return None

    def begin(self, builds: dict[str, str], rerun: bool = False, note: str = "") -> str:
        """Start this session's attempts with `builds` (label -> sha256 of every staged file). Returns the build-set id."""
        bid = build_id(builds)
        self.build_sets[bid] = dict(builds)
        self.ctx_build, self.rerun, self.note = bid, rerun, note
        self.ctx_at = time.strftime("%Y-%m-%d %H:%M:%S")
        self.touched = set()
        return bid

    def fill_unrecorded(self, builds: dict[str, str], note: str) -> int:
        """A run that did not record builds: attempts with no build set get `builds` (named by the owner, `note` says how)."""
        bid = build_id(builds)
        self.build_sets[bid] = dict(builds)
        n = 0
        for v in self.items.values():
            for a in v.history:
                if a.get("build") is None:
                    a["build"], a["note"] = bid, (a.get("note") or "") + note
                    n += 1
        if n:
            self.save()
        return n

    def record(self, check: str, status: str, evidence: str | list[str]) -> Verdict:
        if status not in VERDICT_STATUSES:
            raise ValueError(f"unknown verdict status {status!r}")
        ev = [evidence] if isinstance(evidence, str) else list(evidence)
        old = self.items.get(check)
        supersede = old is not None and self.rerun and check not in self.touched
        if old is not None and not supersede and old.status == V_FAIL and status == V_PASS:
            ev = [*old.evidence, "(a later PASS record does not clear the FAIL above)", *ev]
            status = V_FAIL
        elif old is not None and not supersede and old.status == status:
            ev = [*old.evidence, *[e for e in ev if e not in old.evidence]]
        v = Verdict(check, status, ev, old.history if old is not None else [])
        att = {"attempt": 1, "status": status, "evidence": ev, "at": time.strftime("%Y-%m-%d %H:%M:%S"),
               "build": self.ctx_build, "note": self.note}
        if not v.history:
            v.history.append(att)                                             # the first record of a check: attempt 1
        elif supersede:
            v.history.append(att | {"attempt": v.history[-1]["attempt"] + 1})  # a re-run: a new attempt, the earlier ones stay
        else:
            v.history[-1] = att | {"attempt": v.history[-1]["attempt"]}       # more evidence for the same attempt
        self.items[check] = v
        self.touched.add(check)
        self.save()
        return v

    def status_of(self, check: str) -> str | None:
        v = self.items.get(check)
        return v.status if v else None

    # ---- what was taken with which build
    def stale(self, now: dict[str, str] | None) -> dict[str, list[str]]:
        """Checks whose CURRENT verdict is a PASS taken with a build that differs, in a file the check depends on, from `now`
        (label list), or with no recorded build (`["?"]`). Only a PASS can be stale: a FAIL or a gap is not being reused."""
        out: dict[str, list[str]] = {}
        if self.stale_fn is None or now is None:
            return out
        for k, v in self.items.items():
            if v.status != V_PASS or k in self.touched:
                continue
            bid = v.history[-1].get("build") if v.history else None
            labels = self.stale_fn(k, self.build_sets.get(bid) if bid else None, now)
            if labels:
                out[k] = labels
        return out

    def save(self) -> None:
        self.json_path.parent.mkdir(parents=True, exist_ok=True)
        used = {a.get("build") for v in self.items.values() for a in v.history} - {None}
        blob = json.dumps({"schema": 2, "build_sets": {k: self.build_sets[k] for k in sorted(used) if k in self.build_sets},
                           "verdicts": {k: dataclasses.asdict(v) for k, v in sorted(self.items.items())}}, indent=2) + "\n"
        tmp = self.json_path.with_name(self.json_path.name + ".tmp")
        tmp.write_text(blob, encoding="utf-8")
        os.replace(tmp, self.json_path)
        self.md_path.parent.mkdir(parents=True, exist_ok=True)
        self.md_path.write_text(self.render(), encoding="utf-8")

    def render(self, now: dict[str, str] | None = None) -> str:
        now = now if now is not None else (self.build_sets.get(self.ctx_build) if self.ctx_build else None)
        stale = self.stale(now)
        lines = ["# Verdicts", "", "| check | what | result | evidence |", "|---|---|---|---|"]
        for k in sorted(self.items):
            v = self.items[k]
            res = v.status
            if k in stale:
                res += " [old build: build not recorded]" if stale[k] == ["?"] else f" [old build: {', '.join(stale[k])}]"
            if len(v.history) > 1:
                res += f" (attempt {v.history[-1]['attempt']} of {len(v.history)})"
            lines.append(f"| {k} | {self.titles.get(k, '')} | {res} | " + " <br> ".join(e.replace("|", "/") for e in v.evidence) + " |")
        multi = [k for k in sorted(self.items) if len(self.items[k].history) > 1]
        if multi:
            lines += ["", "## Attempt history", "", "A re-run supersedes the current verdict; every earlier attempt stays recorded as it was.", ""]
            for k in multi:
                lines.append(f"### {k}")
                for a in self.items[k].history:
                    lines.append(f"- attempt {a['attempt']}: {a['status']} at {a.get('at') or 'time not recorded'}, build "
                                 f"{a.get('build') or 'not recorded'}" + (f" ({a['note']})" if a.get("note") else "") + ": "
                                 + " / ".join(e.replace("|", "/") for e in a["evidence"]))
        if stale:
            lines += ["", "## Carried from an older build", "",
                      "These PASS verdicts were taken with staged files that differ from the build now staged (or whose build was not recorded). "
                      "They are not current until re-run (`--rerun` / `--revalidate`).", ""]
            for k in sorted(stale):
                a = self.items[k].history[-1]
                lines.append(f"- {k}: attempt {a['attempt']}, build {a.get('build') or 'not recorded'}: "
                             + ("build not recorded" if stale[k] == ["?"] else "changed: " + ", ".join(stale[k])))
        used = sorted({a.get("build") for v in self.items.values() for a in v.history} - {None})
        if used:
            lines += ["", "## Builds (the staged files of each attempt)", ""]
            for b in used:
                lines.append(f"- {b}: " + "; ".join(f"{lab}={sha}" for lab, sha in sorted(self.build_sets.get(b, {}).items())))
        return "\n".join(lines) + "\n"

    def exit_code(self, expected: list[str], agreed_gaps: tuple[str, ...] = ()) -> int:
        """0 every expected check PASS (or not offered, or a gap the plan agreed to: `agreed_gaps`), 1 a FAIL, 3 something is not
        reached, has no record, or is a `[gap]` nobody agreed to (a log pattern that did not match is never a green run)."""
        got = {c: self.status_of(c) for c in expected}
        if any(s == V_FAIL for s in got.values()):
            return 1
        if any(s in (None, V_NOT_REACHED) or (s == V_GAP and c not in agreed_gaps) for c, s in got.items()):
            return 3
        return 0

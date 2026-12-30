"""Reading the `[cmlspike]` lines the pack-spike stubs write, and the answers the run records.

The stubs (`probe/CmlSpikeStub.py`) print `[cmlspike] <tag> <what> t=<epoch>` into PythonDbg.log: one `import` line when the
engine imports the script, and one line per call the engine makes into it. Which tags were asked for a description, in what order,
which imported first, which options were asked for: that is how the pack spikes read the game instead of asking the operator.

An answer carries an evidence label, never a bare claim:
  [log]       a line a game or helper wrote (PythonDbg.log, the loader log, launch_hold.log), seen while the game ran
  [log, after exit]  the same log read complete after the game exited: the only label an answer that rests on a line's ABSENCE
              may carry (while the game runs the log may not be flushed, so an absence is a [gap] until then)
  [console]   the AgentRepl console answered (only where a game with a console is up)
  [manager]   civ4ml-manager's own read-only `status --json` of the game folder (through `civ4-test profile status --json`): what is applied,
              each pack's version and state and each script's availability and unmet requirements
  [folder]    a read-only look at a file in the game or documents folder (a stub is there or is not)
  [process]   observed on the running system: the exe pid, the window list
  [screenshot] a PNG of the game window (the file is named; the reading of it is a person's, later)
  [operator]  what the operator said (an ack's text); the only label that rests on a person
  [inferred]  reasoned from the rest, the reasoning stated
  [gap]       not established
"""

from __future__ import annotations

import dataclasses
import json
import os
import pathlib
import re
from collections import Counter

# `log+inferred` (shown `[log]+[inferred]`): a log line plus an inference from a calibration, never a bare log fact: the phase-5 catalogue check
# (a script's start-up `EntryPoint module:` line stands for its entry in the Map list, calibrated on the unmodded list in run 20261216-005715)
LABELS = ("log", "log, after exit", "log+inferred", "console", "manager", "folder", "process", "screenshot", "operator", "inferred", "gap")
NEEDS_EVIDENCE = ("log", "log, after exit", "log+inferred", "console", "manager", "folder", "process", "screenshot")   # each names the line, file or observation it rests on


def show_label(label: str) -> str:
    """The label as the results show it: `[log]`, and `[log]+[inferred]` for the combined one."""
    return "+".join(f"[{part}]" for part in label.split("+"))

LINE = re.compile(r"^\[cmlspike\] (\S+) (.*?)(?: t=([0-9.]+))?\s*$")


@dataclasses.dataclass(frozen=True)
class Line:
    tag: str
    msg: str
    t: float | None

    @property
    def event(self) -> str:
        """The first word of the message: `import`, `getDescription`, `call`, `modprobe`, `raising`, ..."""
        return self.msg.split(None, 1)[0] if self.msg else ""


def parse(text: str | None) -> list[Line]:
    """Every `[cmlspike]` line of a PythonDbg.log text, in file order."""
    out = []
    for ln in (text or "").splitlines():
        m = LINE.match(ln.strip())
        if m:
            out.append(Line(m.group(1), m.group(2), float(m.group(3)) if m.group(3) else None))
    return out


def first_order(lines: list[Line], event: str) -> list[str]:
    """The tags that logged `event`, each once, in the order of their first such line."""
    seen: list[str] = []
    for ln in lines:
        if ln.event == event and ln.tag not in seen:
            seen.append(ln.tag)
    return seen


def listed(lines: list[Line]) -> list[str]:
    """The tags the engine asked for a description (it builds the Map dropdown from these), in the order it asked."""
    return first_order(lines, "getDescription")


def imported(lines: list[Line]) -> list[str]:
    return first_order(lines, "import")


def clash_winner(lines: list[Line], prefix: str) -> str | None:
    """The first imported tag that starts with `prefix` (the stubs of one clash share a module name: the first import wins)."""
    return next((t for t in imported(lines) if t.startswith(prefix)), None)


def import_counts(lines: list[Line]) -> Counter:
    """How many times each tag was imported: more than once in one log means the engine imported the scripts again."""
    return Counter(ln.tag for ln in lines if ln.event == "import")


def first_description(lines: list[Line]) -> Line | None:
    return next((ln for ln in lines if ln.event == "getDescription"), None)


def civ4ml_of(line: Line | None) -> str | None:
    """The `civ4ml=` value of a stub line (`yes target=...` or `no(<error>)`), None when the line has none."""
    if line is None:
        return None
    m = re.search(r"civ4ml=(.*)$", line.msg)
    return m.group(1).strip() if m else None


def cwd_of(lines: list[Line], prefix: str) -> str | None:
    """The `cwd=` of the first `import` line of a tag that starts with `prefix` (the game's working directory inside the game)."""
    for ln in lines:
        if ln.event == "import" and ln.tag.startswith(prefix):
            m = re.search(r"cwd=(['\"])(.*?)\1 civ4ml=", ln.msg)
            if m:
                return m.group(2).replace("\\\\", "\\")
    return None


def calls(lines: list[Line], tag: str) -> list[str]:
    """What the engine called in the script of `tag`: the message of each line after its import, in order."""
    return [ln.msg for ln in lines if ln.tag == tag and ln.event != "import"]


def option_indexes(lines: list[Line], tag: str) -> list[int]:
    """The option indexes the engine asked a name for (`getCustomMapOptionName (i,)`), each once, in order."""
    out: list[int] = []
    for msg in calls(lines, tag):
        m = re.match(r"getCustomMapOptionName \[?\(?\[?(\d+)", msg)
        if m and int(m.group(1)) not in out:
            out.append(int(m.group(1)))
    return out


def post_import_calls(lines: list[Line], tag_prefix: str, skip: int = 0) -> list[Line]:
    """Calls (not imports) of tags starting with `tag_prefix`, from the `skip`-th such call on."""
    ls = [ln for ln in lines if ln.tag.startswith(tag_prefix) and ln.event != "import"]
    return ls[skip:]


def func_names(lines: list[Line], tag: str) -> list[str]:
    """The script functions the engine called in `tag`: the name of each `call <name> args=...` line, else the line's first word."""
    return sorted({m.split(None, 2)[1] if m.startswith("call ") else m.split(None, 1)[0] for m in calls(lines, tag)})


HOOK_LINE = re.compile(r"^hook (getTopLatitude|getBottomLatitude) opt=(\S+) ret=(-?\d+)$")


def hook_lines(lines: list[Line], tag: str) -> list[tuple[str, str, int]]:
    """(function, the option value the stub READ, the latitude it answered) of each load-time hook call of `tag`, in order."""
    return [(m.group(1), m.group(2), int(m.group(3))) for msg in calls(lines, tag) if (m := HOOK_LINE.match(msg))]


def module_lines(text: str, module: str) -> list[str]:
    """The engine's own lines about loading the map script `module` (a missing script of a saved game), from PythonDbg.log / PythonErr.log text:
    `load_module <module>`, `Failed to load python module ...<module>`, `Can't find module <module>`, `ERR: ...<module>`. Only a line that names
    that module counts: the C2C start-up `import failed` (it is in every launch, before BugCore init), another script's `load_module` and the
    console probe's `script=<module>` say nothing about it. Order kept, repeats dropped."""
    name = re.escape(module)
    pat = re.compile(rf"^(load_module {name}|Failed to load python module.*\b{name}\b.*|Can't find module .*\b{name}\b.*|ERR: .*\b{name}\b.*)\s*$", re.M)
    return list(dict.fromkeys(m.group(0).strip() for m in pat.finditer(text)))


def evaluate(kind: str, arg: str, lines: list[Line]) -> tuple[str, bool]:
    """(answer, seen) of a question whose answer may rest on a line's absence. `seen` is True when the answer rests on a line that
    exists (it can be given at once, label [log]); False when it rests on none (it waits for the complete log after the exit)."""
    if kind == "listed":
        ok = arg in listed(lines)
        return ("yes" if ok else "no"), ok
    if kind == "raise-absent":
        ok = arg in listed(lines)
        return ("no: it was listed" if ok else "yes (never asked for a description)"), ok
    if kind == "functions":
        funcs = func_names(lines, arg)
        return (", ".join(funcs) or "none logged"), bool(funcs)
    if kind == "functions-new":   # arg: `tag|a,b,c`: the functions of `tag` first logged after the prompt, not among a, b, c (the start-up enumeration)
        tag, _, known = arg.partition("|")
        new = sorted(set(func_names(lines, tag)) - set(filter(None, known.split(","))))
        return (", ".join(new) or "none new: only the calls already logged when the prompt was shown"), bool(new)
    if kind == "any-description":
        ok = bool(listed(lines))
        return ("yes" if ok else "no getDescription line anywhere in the complete log"), ok
    if kind in ("hook-calls", "hook-read-back"):   # arg: `tag|mark` or `tag|mark|opt0`: the hook calls after the first `mark` (the ones before the prompt are not this load's)
        tag, mark, opt0 = (arg.split("|") + ["", ""])[:3]
        new = hook_lines(lines, tag)[int(mark or 0):]
        if kind == "hook-calls":
            uniq = list(dict.fromkeys(f"{f} read opt={o} answered {r}" for f, o, r in new))
            return ("; ".join(uniq) + f" ({len(new)} call(s))" if new else "no hook line after the prompt in the complete log"), bool(new)
        read = sorted({o for _f, o, _r in new})
        same = f"; the option value set at generation was {opt0}" if opt0 not in ("", "None") else ""
        return (f"the hook read opt={', '.join(read)} after the load{same}" if new else "no hook line after the load prompt in the complete log"), bool(new)
    if kind == "hidden-count":
        ok = "getNumHiddenCustomMapOptions" in {c.split(None, 1)[0] for c in calls(lines, arg)}
        return ("yes" if ok else "no"), ok
    if kind == "option-names":
        asked = option_indexes(lines, arg)
        return (str(asked) if asked else "none"), bool(asked)
    raise ValueError(kind)


def established(kind: str, lines: list[Line]) -> bool:
    """Whether a log without the line can say anything. The engine builds the Map list from module names and never calls
    getDescription, so with no getDescription line at all "was X asked for a description" is not established either way. A hook row
    is always established: the stub logs every hook call, and the missing-script launch has no stub line by design (the script is gone)."""
    if kind in ("listed", "raise-absent"):
        return bool(listed(lines))
    return True


def short(items: list[str], limit: int = 12) -> str:
    return ", ".join(items[:limit]) + (f" (+{len(items) - limit} more)" if len(items) > limit else "") if items else "none"


# ------------------------------------------------------------------------------------------------ the answers

@dataclasses.dataclass
class Answer:
    id: str
    section: str
    question: str
    answer: str
    label: str
    evidence: str = ""


class Results:
    """The run's answers, written to `results.json` and `results.md` in the run folder after every answer (a run that stops keeps
    what it learned). An answer id given again replaces the earlier one (a resumed step)."""

    def __init__(self, folder: pathlib.Path | None, run_id: str = ""):
        self.folder, self.run_id = folder, run_id
        self.items: dict[str, Answer] = {}
        self.notes: list[str] = []
        if folder is not None and (folder / "results.json").is_file():
            try:
                data = json.loads((folder / "results.json").read_text())
                self.items = {a["id"]: Answer(**a) for a in data.get("answers", [])}
                self.notes = list(data.get("notes", []))
                self.run_id = data.get("run", run_id)
            except (OSError, ValueError, TypeError, KeyError):
                pass

    def add(self, id_: str, section: str, question: str, answer: str, label: str, evidence: str = "") -> Answer:
        if label not in LABELS:
            raise ValueError(f"unknown evidence label {label!r}")
        if label in NEEDS_EVIDENCE and not evidence.strip():
            raise ValueError(f"answer {id_}: the label [{label}] needs an evidence reference (a log line, a file or a pid observation)")
        a = Answer(id_, section, question, answer, label, evidence)
        self.items[id_] = a
        self.save()
        return a

    def note(self, text: str) -> None:
        if text not in self.notes:
            self.notes.append(text)
            self.save()

    def markdown(self) -> str:
        out = [f"# Pack spikes results: run {self.run_id}", "",
               "Evidence labels: " + ", ".join(show_label(x) for x in LABELS) + ". Every answer states which.", ""]
        for sec in sorted({a.section for a in self.items.values()}):
            out += [f"## Section {sec}", "", "| id | question | answer | evidence |", "|---|---|---|---|"]
            for a in sorted((x for x in self.items.values() if x.section == sec), key=lambda x: x.id):
                cell = lambda s: s.replace("|", "\\|").replace("\n", " ")  # noqa: E731
                out.append(f"| {a.id} | {cell(a.question)} | {cell(a.answer)} {show_label(a.label)} | {cell(a.evidence)} |")
            out.append("")
        if self.notes:
            out += ["## Notes", "", *(f"- {n}" for n in self.notes), ""]
        return "\n".join(out)

    def save(self) -> None:
        if self.folder is None:
            return
        self.folder.mkdir(parents=True, exist_ok=True)
        data = {"run": self.run_id, "answers": [dataclasses.asdict(a) for a in self.items.values()], "notes": self.notes}
        for name, text in (("results.json", json.dumps(data, indent=2) + "\n"), ("results.md", self.markdown())):
            tmp = self.folder / (name + ".tmp")
            tmp.write_text(text)
            os.replace(tmp, self.folder / name)

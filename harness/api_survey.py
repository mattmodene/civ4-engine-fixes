"""``civ4-test spike api-survey``: the names the loaded game's Python interface offers, read only.

One read-only console request lists ``dir()`` of the exe-exported interface classes (``CyEngine``, ``CyGame``, ``CyInterface``,
``CyGlobalContext``, ``CyUserProfile``, ``CyCamera`` by default; ``--class`` names more) and writes them as JSON outside every repository
(``--out FILE``; never overwritten). This is introspection of a published surface, not reverse engineering: nothing is called but
``dir``. Two questions are flagged in the output for the first live run: a binding that runs a console command string (it would replace
the automation module's fill commands), and the exact names of ``CyUserProfile``'s resolution and anti-aliasing methods (device-reset).

The request is never a write: this tool passes no ``--write`` and refuses to send code that carries the ``#@`` marker. It needs the console
on (``ENABLE``) and a fresh heartbeat; write mode is not needed. Exit 0 written, 2 usage, 4 refused (the output path), 5 file error,
12 the console not ready or did not answer. Standard library only.

**A class on AgentRepl's refuse list cannot be surveyed** (H3, 2026-12-16). The survey is a read-only request, and AgentRepl scans a read-only
request's source for its refuse words (among them ``CyMessageControl`` and ``sendModNetMessage``) and answers ``refused by the game: contains
'<word>'`` (exit 5 here, shown as exit 12) for the whole request, which in the M0 re-run of 2026-12-16 stopped the run at the survey. So
``--class CyMessageControl`` is not a survey and never was one. The route that sends a mod network message is a **write request**:
``#@ write`` with ``ENABLE_WRITE`` on, which AgentRepl does not scan (its own test ``test_write_mode_does_not_apply_the_refuse_list_to_mod_net_messages``),
and the M0 spike's later runs sent messages that way (``CyMessageControl().sendModNetMessage(a, b, c, d, e)`` from a write snippet, the handler
seeing the same five integers in the game's Python debug log). This tool never sends a write, so it does not carry that route; a run that needs
the message class sends it from its own write snippet.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import re
import sys
import time

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))  # python3 -I does not add the script folder
import capture  # noqa: E402
import config  # noqa: E402
from common import EXIT_IO, EXIT_OK, HarnessError  # noqa: E402
from config import ConfigError  # noqa: E402

EXIT_USAGE, EXIT_REFUSED, EXIT_REPL = 2, 4, 12
DEFAULT_CLASSES = ("CyEngine", "CyGame", "CyInterface", "CyGlobalContext", "CyUserProfile", "CyCamera")
CLASS_RE = re.compile(r"Cy[A-Za-z0-9]+")
WRITE_MARK = "#@"
FLAGS = {
    "console_exec": re.compile(r"console|command|exec|cheat|rebuild", re.I),
    "resolution": re.compile(r"resolution|antialias|fullscreen|graphic", re.I),
}


def survey_code(classes: list[str]) -> str:
    """The one request (Python 2.4, read only: `dir`, `print`, `try`). A class the build lacks prints `missing NAME`."""
    lines = []
    for cls in classes:
        if not CLASS_RE.fullmatch(cls):
            raise HarnessError(f"--class wants an interface class name such as CyMap: {cls!r}", EXIT_USAGE)
        lines.append(f"try:\n    for n in dir({cls}):\n        print('name {cls} %s' % n)\nexcept NameError:\n    print('missing {cls}')\n")
    code = "".join(lines)
    if WRITE_MARK in code:
        raise HarnessError("the survey never sends a write request", EXIT_REFUSED)
    return code


def parse_survey(text: str, classes: list[str]) -> dict:
    names: dict[str, list[str]] = {c: [] for c in classes}
    missing = []
    for line in text.splitlines():
        m = re.match(r"^name (Cy[A-Za-z0-9]+) (\S+)$", line)
        if m and m.group(1) in names:
            names[m.group(1)].append(m.group(2))
            continue
        m = re.match(r"^missing (Cy[A-Za-z0-9]+)$", line)
        if m:
            missing.append(m.group(1))
    public = {c: sorted(n for n in v if not n.startswith("_")) for c, v in names.items() if c not in missing}
    flags = {key: sorted(f"{c}.{n}" for c, v in public.items() for n in v if rx.search(n)) for key, rx in FLAGS.items()}
    return {"classes": public, "missing": sorted(missing), "flags": flags}


def send(repl, code: str, timeout: float) -> tuple[int, str, str]:
    """The one request, read only. Refuses code with the write marker before anything is sent."""
    if WRITE_MARK in code:
        raise HarnessError("the survey never sends a write request", EXIT_REFUSED)
    return repl.request(code, write=False, timeout=timeout)


def output_path(text: str) -> pathlib.Path:
    out = pathlib.Path(text)
    why = capture.outside_every_repo(out.parent if out.parent != pathlib.Path("") else pathlib.Path("."))
    if why:
        raise HarnessError(why.replace("captures", "survey output"), EXIT_REFUSED)
    return out


def run(args: argparse.Namespace, repl=None) -> int:
    classes = list(dict.fromkeys([*DEFAULT_CLASSES, *(args.cls or [])]))
    code = survey_code(classes)
    out = output_path(args.out)
    if out.exists() or out.is_symlink():
        raise HarnessError(f"{out} exists; the survey output is never overwritten", EXIT_REFUSED)
    if repl is None:
        import repl_client  # noqa: PLC0415

        repl = repl_client.make_repl(args)
    rc, fields = repl.status_fields()
    if rc != 0 or fields.get("ENABLE") != "present":
        print(f"api-survey: the console is not ready (status exit {rc}, ENABLE {fields.get('ENABLE')}); nothing was asked", file=sys.stderr)
        return EXIT_REPL
    rc, text, err = send(repl, code, args.repl_timeout)
    if rc != 0:
        answer = (err or text).strip()
        print(f"api-survey: the console answered exit {rc}: {answer[:300]}", file=sys.stderr)
        if "refused by the game" in answer:
            print("api-survey: a read-only request is scanned against AgentRepl's refuse list; a class that names a refused word (such as "
                  "CyMessageControl) cannot be surveyed read-only (see this module's docstring)", file=sys.stderr)
        return EXIT_REPL
    doc = {"schema": "civ4-api-survey", "version": 1, "taken": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "context": fields.get("context"),
           "session": fields.get("session"), "evidence": "dir() of the loaded game's exported classes, read only (introspection)",
           **parse_survey(text, classes)}
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "x", encoding="utf-8") as fh:
        fh.write(json.dumps(doc, indent=2, sort_keys=True) + "\n")
    print(f"api-survey: {sum(len(v) for v in doc['classes'].values())} names of {len(doc['classes'])} classes -> {out}"
          + (f"; missing: {', '.join(doc['missing'])}" if doc["missing"] else ""))
    for key, hits in doc["flags"].items():
        print(f"api-survey: {key}: " + (", ".join(hits) if hits else "none"))
    return EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="civ4-test spike api-survey", description=__doc__.split("\n\n")[0])
    p.add_argument("--out", required=True, help="the JSON file (outside every repository, or under the output root; never overwritten)")
    p.add_argument("--class", dest="cls", action="append", metavar="CyName", help="one more class to list (repeatable)")
    p.add_argument("--repl-timeout", type=float, default=60.0, help="seconds for the request (default 60)")
    p.add_argument("--debug-tools", default=None, help=f"the civ4-debug-tools checkout (default: {config.ENV_DEBUG_TOOLS} or [paths] debug_tools)")
    p.add_argument("--mod-root", help=f"the installed mod (default: {config.ENV_MOD_ROOT} or [paths] mod_root)")
    return p


def main(argv: list[str] | None = None, repl=None) -> int:
    try:
        return run(build_parser().parse_args(argv), repl)
    except (HarnessError, ConfigError) as exc:
        print(f"api-survey: {exc}", file=sys.stderr)
        return exc.code
    except OSError as exc:
        print(f"api-survey: a file operation failed: {exc}", file=sys.stderr)
        return EXIT_IO


if __name__ == "__main__":
    raise SystemExit(main())

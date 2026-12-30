"""Re-running selected steps of a monitored session (`--rerun`, `--rerun-launch`, `--revalidate`).

A run folder whose launch FAILed used to be dead: a FAIL verdict is never overwritten, so the only way on was to move it aside
and start over. This module holds what a re-run is made of, as pure functions and small helpers (the session wires them):

* `plan_scope` works out, from what each step declares (`Step.needs`, `.launch`, `.role`), which steps run again: the ones named
  or the named launch's, with the steps they need (the launch, the swap, the install, the preflight) and the steps that settle the
  launch (collect the logs, evaluate the checks). Every other step keeps its done record and its verdicts, as they are.
* `tree_hash` and `file_hash` are the digests of the artifacts earlier steps made (census files, saves, collected logs): they are
  recorded when made, and a re-run refuses an input that is missing or no longer matches.
* `old_enough` is the rule for a run that did not record them yet: an input counts as unchanged when it was last modified no later
  than the step that made it finished.

Nothing here touches the game or the machine; it reads files and returns text.
"""

from __future__ import annotations

import dataclasses
import hashlib
import pathlib
import time

from .runner import Step, Stop

EXIT_USAGE = 2


@dataclasses.dataclass
class Scope:
    run: list[str]                 # the ids of the steps that run again, in the session's order
    why: dict[str, str]            # id -> why it is in the scope
    launches: list[str]            # launches whose launch step runs again (a new game: the launch gets a new attempt)
    targets: list[str] = dataclasses.field(default_factory=list)   # the steps that were asked for (the rest of `run` is what they need)
    # steps that are not done and not in `run`: the run goes on to them fresh (the THEN steps). Their checks are written normally:
    # the re-run's scope filter limits only what replaces an earlier, carried verdict, never a step that has not run yet.
    fresh: list[str] = dataclasses.field(default_factory=list)
    # every step to run again is a pure check over collected evidence (no needs, not risky, no launch): nothing is launched,
    # installed or swapped, so the run needs no game, swap or ledger and ends after those steps
    checks_only: bool = False


def plan_scope(steps: list[Step], settle: dict[str, tuple[str, ...]], rerun: tuple[str, ...] = (), launch: str = "",
               only: tuple[str, ...] = ()) -> Scope:
    """The steps a re-run runs. `rerun`: named steps. `launch` (with optional `only`): that launch's steps, or only the named
    ones among them. Each chosen step brings the steps it `needs` (transitively, always run again: they are the machine state a
    launch stands on, and the risky ones are reconciled with the real state, so one already in place is not repeated) and, for
    every launch it belongs to, that launch's `settle` steps (collect, evaluate) with their needs."""
    by = {s.id: s for s in steps}
    order = {s.id: i for i, s in enumerate(steps)}
    if launch and rerun:
        raise Stop("--rerun and --rerun-launch together: name steps or a launch, not both", "NEXT: use one of them", EXIT_USAGE)
    if only and not launch:
        raise Stop("--only goes with --rerun-launch", "NEXT: add --rerun-launch L3, or name the steps with --rerun", EXIT_USAGE)
    why: dict[str, str] = {}
    if launch:
        members = [s.id for s in steps if s.launch == launch]
        if not members:
            known = sorted({s.launch for s in steps if s.launch})
            raise Stop(f"--rerun-launch {launch}: no such launch (known: {', '.join(known)})", "NEXT: use one of them", EXIT_USAGE)
        bad = [t for t in only if t not in members]
        if bad:
            raise Stop(f"--only {', '.join(bad)}: not a step of launch {launch} ({', '.join(members)})", "NEXT: name steps of that launch", EXIT_USAGE)
        for t in (only or members):
            why[t] = f"named ({launch})" if only else f"launch {launch}"
    else:
        bad = [t for t in rerun if t not in by]
        if bad:
            raise Stop(f"--rerun {', '.join(bad)}: no such step", "NEXT: use step ids from --dry-run", EXIT_USAGE)
        if not rerun:
            raise Stop("nothing to re-run: name steps with --rerun or a launch with --rerun-launch", "NEXT: see --help", EXIT_USAGE)
        for t in rerun:
            why[t] = "named"

    def need(sid: str) -> None:
        for n in by[sid].needs:
            if n not in by:
                raise Stop(f"{sid} declares an unknown prerequisite {n}", "NEXT: fix the step table", EXIT_USAGE)
            if n not in why:
                why[n] = f"needed by {sid}"
                need(n)

    targets = sorted(why, key=order.__getitem__)
    for sid in list(why):
        need(sid)
    for lname in sorted({by[sid].launch for sid in list(why) if by[sid].launch}):
        for sid in settle.get(lname, ()):
            if sid not in why:
                why[sid] = f"settles launch {lname}"
                need(sid)
    run = sorted(why, key=order.__getitem__)
    launches = [by[sid].launch for sid in run if by[sid].role == "launch" and by[sid].launch]
    checks_only = bool(run) and all(by[sid].role == "check" and not by[sid].needs and not by[sid].risky and not by[sid].launch for sid in run)
    return Scope(run, why, launches, targets, checks_only=checks_only)


# ------------------------------------------------------------------------------------------------ digests

def file_hash(path: pathlib.Path) -> str | None:
    """sha256 of a file; None when it is not a readable file."""
    if not path.is_file():
        return None
    h = hashlib.sha256()
    try:
        with open(path, "rb") as fh:
            for blk in iter(lambda: fh.read(1 << 20), b""):
                h.update(blk)
    except OSError:
        return None
    return h.hexdigest()


def tree_hash(root: pathlib.Path) -> str | None:
    """sha256 over the sorted (relative path, file sha256) of every file under a folder; None when it is not a folder."""
    if not root.is_dir():
        return None
    h = hashlib.sha256()
    for p in sorted(q for q in root.rglob("*") if q.is_file() and not q.is_symlink()):
        h.update(f"{p.relative_to(root).as_posix()}\0{file_hash(p)}\n".encode())
    return h.hexdigest()


def digest(path: pathlib.Path) -> str | None:
    return tree_hash(path) if path.is_dir() else file_hash(path)


def newest_mtime(path: pathlib.Path) -> float | None:
    """The latest modification time of a file, or of any file under a folder (None: nothing there)."""
    try:
        files = [q for q in path.rglob("*") if q.is_file()] if path.is_dir() else [path]
        return max((f.stat().st_mtime for f in files), default=None)
    except OSError:
        return None


def stamp_epoch(text: str | None) -> float | None:
    """The epoch of a done record's `at` (local time, `%Y-%m-%dT%H:%M:%S`)."""
    if not text:
        return None
    try:
        return time.mktime(time.strptime(text, "%Y-%m-%dT%H:%M:%S"))
    except ValueError:
        return None


def old_enough(path: pathlib.Path, made_at: str | None, slack: float = 2.0) -> bool:
    """For an artifact with no recorded hash (a run before hashes were kept): it counts as unchanged when nothing in it was
    modified after the step that made it finished (`made_at`, the step's done time)."""
    done, newest = stamp_epoch(made_at), newest_mtime(path)
    return done is not None and newest is not None and newest <= done + slack

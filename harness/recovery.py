"""The one text that says how a run that did not finish is ended, and the commands it names. Every message that prints a recovery takes it here.

The order matters: ``CivilizationIV.ini``, then the ``Saves`` folder, then the profile, and only once no game is running (a game that is up
rewrites the ini when it exits). The restore of the profile ends the run and compares the ini with the one from before it, so
``profile_run.restore`` refuses, changing nothing, while either of the other two is still open. A command whose part is already done does nothing
and exits 0, so the whole list can always be run.

A run touches only its own ini backups: each launch records the name of the backup it made in the run folder (``ini-backups.json``), and only a
recorded name is restored by ``--restore-ini`` or holds ``profile restore`` back. Any other ``pre-saves-hold`` backup beside the ini is an
earlier run's: what it holds may be weeks old, so it is left for the owner to compare by hand, and no run starts beside one.

Standard library only; nothing here runs anything, and the only file written is that record.
"""

from __future__ import annotations

import json
import os
import pathlib
import shlex

INI_TAG = "pre-saves-hold"   # the ini backups of every launch the harness makes
INI_RECORD = "ini-backups.json"   # in the run folder: the names of the ini backups this run's launches made
INI_SCHEMA = "civ4-ini-backups"


class IniRecordError(Exception):
    """The run's record of its ini backups cannot be read, so which backup is the run's is not known."""


def _word(run_dir: str | os.PathLike[str]) -> str:
    """The run folder as one word of a shell command; a placeholder (``<its run folder>``) stays readable."""
    text = str(run_dir)
    return text if text.startswith("<") else shlex.quote(text)


def ini_cmd(run_dir: str | os.PathLike[str]) -> str:
    return f"civ4-test launch-hold --run-dir {_word(run_dir)} --restore-ini --yes"


def saves_cmd(run_dir: str | os.PathLike[str]) -> str:
    """The Saves recovery that lists only; ``--yes`` after it does it."""
    return f"civ4-test launch-hold --run-dir {_word(run_dir)} --restore-saves"


def profile_cmd(run_dir: str | os.PathLike[str]) -> str:
    return f"civ4-test profile restore --run-dir {_word(run_dir)}"


def launch_steps(run_dir: str | os.PathLike[str]) -> str:
    """What a launch may have left open, for a run that goes on after it."""
    return (f"once no game is running, in this order: `{ini_cmd(run_dir)}`, then `{saves_cmd(run_dir)} --yes` (it names each save that changed "
            "since and then needs --overwrite-changed or --keep-current too)")


def steps(run_dir: str | os.PathLike[str]) -> str:
    """The whole recovery: it ends the run."""
    return f"{launch_steps(run_dir)}, then {loader_recover(run_dir)}`{profile_cmd(run_dir)}`"


def loader_recover(run_dir: str | os.PathLike[str]) -> str:
    """What comes before ``profile restore`` when the run's own apply was cut short, which can leave the install's ledger with an open run that
    ``profile restore`` refuses; "" otherwise, and for a folder that holds no run."""
    import profile_run as pr   # it imports this module
    try:
        run = pr.Run.load(pathlib.Path(run_dir))
    except (pr.RunError, OSError, ValueError):   # a placeholder folder, or one whose record is not readable
        return ""
    if not pr.apply_interrupted(run):
        return ""
    t = run.target
    command = [str(run.manager_bin), "loader", "recover", "--store", t.store, "--game-dir", str(t.game_dir), "--prefix",
               run.prefix or "<the game's Proton prefix>"]
    return (f"(the run's apply was cut short) the owner runs `{shlex.join(command)}`, reads its plan and runs it again with `--yes DIGEST` "
            "(a plan with no action: go on), then ")


def ini_backups(ini: pathlib.Path) -> list[pathlib.Path]:
    """The harness's ini backups left beside the ini, oldest first (the name carries a sortable timestamp)."""
    return sorted(ini.parent.glob(f"{ini.name}.bak-*-{INI_TAG}*"))


def recorded_ini_backups(run_dir: str | os.PathLike[str]) -> list[str]:
    """The names the run recorded, in the order they were made; [] when it made none. Raises IniRecordError."""
    path = pathlib.Path(run_dir) / INI_RECORD
    if not os.path.lexists(path):
        return []
    way_out = (f". The way out, by hand: compare each {INI_TAG} backup beside CivilizationIV.ini with it, copy back what you want, move those "
               f"backups out of that folder and {path} out of the run folder, then run this again")
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise IniRecordError(f"{path} cannot be read ({exc}){way_out}") from exc
    names = d.get("backups") if isinstance(d, dict) and d.get("schema") == INI_SCHEMA else None
    if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
        raise IniRecordError(f"{path} is not a record of ini backups{way_out}")
    return names


def record_ini_backup(run_dir: str | os.PathLike[str], backup: pathlib.Path) -> None:
    """Add ``backup``'s name to the run's record, atomically. Raises IniRecordError or OSError; the caller then edits no ini."""
    names = recorded_ini_backups(run_dir)
    folder = pathlib.Path(run_dir)
    folder.mkdir(parents=True, exist_ok=True)
    tmp = folder / f"{INI_RECORD}.{os.getpid()}.part"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump({"schema": INI_SCHEMA, "backups": [*names, backup.name]}, fh)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, folder / INI_RECORD)


def run_ini_backups(run_dir: str | os.PathLike[str], ini: pathlib.Path) -> list[pathlib.Path]:
    """The backups of ``ini_backups`` that this run made, oldest first. With none beside the ini the record is not read, so a damaged record
    holds nothing back then. Raises IniRecordError."""
    left = ini_backups(ini)
    if not left:
        return []
    mine = set(recorded_ini_backups(run_dir))
    return [b for b in left if b.name in mine]


def by_hand(ini: pathlib.Path, backups: list[pathlib.Path]) -> str:
    """What to do about backups that are not this run's: nothing in the harness puts one back."""
    return (f"{', '.join(b.name for b in backups)} beside {ini} is not this run's backup and may be weeks old: compare it with {ini.name} "
            "by hand, copy back what you want, then move the backup out of that folder")
